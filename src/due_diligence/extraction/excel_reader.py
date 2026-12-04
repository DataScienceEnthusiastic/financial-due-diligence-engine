"""Excel (.xlsx and .xls) document extraction reader with preflight safety checks."""

import mimetypes
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from xml.etree import ElementTree as ET

import openpyxl
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.utils.cell import range_boundaries
import xlrd

from due_diligence.config.settings import ExtractionSettings
from due_diligence.extraction.exceptions import (
    CorruptDocumentError,
    EncryptedDocumentError,
    InputNotFoundError,
    ResourceLimitExceededError,
)
from due_diligence.extraction.provenance import (
    compute_bytes_sha256,
    compute_file_sha256,
    make_asset_id,
    make_block_id,
    make_cell_id,
    make_source_id,
    make_table_id,
)
from due_diligence.extraction.schemas import (
    BlockType,
    Confidence,
    ContentBlock,
    DocumentMetadata,
    ExtractedAsset,
    ExtractedCell,
    ExtractedDocument,
    ExtractedTable,
    ExtractionStatus,
    ExtractionWarning,
    SourceLocation,
)

_CELL_TAG_RE = re.compile(rb"<c[\s>]")
_XLRD_TYPE_MAP = {
    xlrd.XL_CELL_EMPTY: "empty",
    xlrd.XL_CELL_TEXT: "text",
    xlrd.XL_CELL_NUMBER: "number",
    xlrd.XL_CELL_DATE: "date",
    xlrd.XL_CELL_BOOLEAN: "boolean",
    xlrd.XL_CELL_ERROR: "error",
    xlrd.XL_CELL_BLANK: "blank",
}


@dataclass
class SheetPreflightInfo:
    """Preflight metadata discovered from XLSX XML before workbook allocation."""

    name: str
    sheet_index: int
    visibility: str
    xml_path: Optional[str]
    reported_dimension: Optional[str]
    reported_cell_count: int
    actual_xml_cell_count: int
    dimension_unreliable: bool
    has_table_parts: bool
    has_drawings: bool


@dataclass
class XlsxPreflightResult:
    """Overall preflight inspection result for an XLSX ZIP archive."""

    file_size_bytes: int
    compressed_bytes: int
    uncompressed_bytes: int
    compression_ratio: float
    selected_mode: str
    sheets: list[SheetPreflightInfo]
    total_reported_cells: int
    total_actual_xml_cells: int
    warnings: list[ExtractionWarning]


def _estimate_range_cells(ref: Optional[str]) -> int:
    """Compute rectangular cell span from an A1-style Excel range or single cell."""
    if not ref:
        return 0
    try:
        min_col, min_row, max_col, max_row = range_boundaries(ref)
        return max(0, (max_col - min_col + 1) * (max_row - min_row + 1))
    except Exception:
        return 0


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def run_xlsx_preflight(path: Path, settings: ExtractionSettings) -> XlsxPreflightResult:
    """Inspect XLSX ZIP and XML structures before allocating openpyxl workbook objects."""
    file_size = path.stat().st_size
    try:
        zf = zipfile.ZipFile(path, "r")
    except zipfile.BadZipFile as exc:
        # Check for OLE2 encrypted wrapper header (D0 CF 11 E0)
        header = path.read_bytes()[:8]
        if header.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            raise EncryptedDocumentError(f"XLSX appears to be encrypted in an OLE2 container: {path.name}") from exc
        raise CorruptDocumentError(f"Invalid XLSX ZIP archive {path.name}: {exc}") from exc

    warnings: list[ExtractionWarning] = []
    with zf:
        infos = zf.infolist()
        compressed_bytes = sum(info.compress_size for info in infos)
        uncompressed_bytes = sum(info.file_size for info in infos)
        compression_ratio = uncompressed_bytes / max(1, compressed_bytes)

        if uncompressed_bytes > 1024 * 1024 and compression_ratio > settings.xlsx_suspicious_compression_ratio:
            raise ResourceLimitExceededError(
                f"Suspicious XLSX compression ratio {compression_ratio:.1f}x exceeds limit "
                f"{settings.xlsx_suspicious_compression_ratio:.1f}x."
            )

        name_to_member = {info.filename: info for info in infos}
        sheet_entries: list[tuple[str, str, Optional[str]]] = []

        if "xl/workbook.xml" in name_to_member:
            wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
            rels_map: dict[str, str] = {}
            if "xl/_rels/workbook.xml.rels" in name_to_member:
                rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
                for rel in rels_root:
                    rid = rel.attrib.get("Id")
                    target = rel.attrib.get("Target", "")
                    if rid:
                        norm = target.lstrip("/")
                        if not norm.startswith("xl/"):
                            norm = f"xl/{norm}"
                        rels_map[rid] = norm

            for elem in wb_root.iter():
                if _local_name(elem.tag) == "sheet":
                    name = elem.attrib.get("name", "Sheet")
                    state = elem.attrib.get("state", "visible")
                    rid = next(
                        (v for k, v in elem.attrib.items() if k.endswith("}id") or k == "r:id"),
                        None,
                    )
                    xml_path = rels_map.get(rid) if rid else None
                    sheet_entries.append((name, state, xml_path))

        sheets_info: list[SheetPreflightInfo] = []
        total_reported = 0
        total_actual = 0

        for idx, (s_name, s_state, xml_path) in enumerate(sheet_entries):
            reported_dim: Optional[str] = None
            has_tables = False
            has_drawings = False
            actual_cells = 0

            if xml_path and xml_path in name_to_member:
                raw_xml = zf.read(xml_path)
                actual_cells = len(_CELL_TAG_RE.findall(raw_xml))
                try:
                    ws_root = ET.fromstring(raw_xml)
                    for elem in ws_root.iter():
                        lname = _local_name(elem.tag)
                        if lname == "dimension" and reported_dim is None:
                            reported_dim = elem.attrib.get("ref")
                        elif lname == "tableParts":
                            has_tables = True
                        elif lname == "drawing":
                            has_drawings = True
                except ET.ParseError:
                    pass

            reported_cells = _estimate_range_cells(reported_dim)
            dim_unreliable = False
            if reported_dim and actual_cells > 0:
                if reported_cells > max(actual_cells * 20, 10_000) or reported_cells < actual_cells:
                    dim_unreliable = True
            elif reported_dim and reported_cells > 10_000 and actual_cells == 0:
                dim_unreliable = True

            if dim_unreliable:
                warnings.append(
                    ExtractionWarning(
                        code="XLSX_DIMENSIONS_UNRELIABLE",
                        severity="warning",
                        message=(
                            f"Sheet '{s_name}' reports dimension '{reported_dim}' ({reported_cells} cells), "
                            f"but XML contains {actual_cells} populated cell tags."
                        ),
                        source_location=SourceLocation(sheet_name=s_name),
                        recommended_action="Verify actual used range in worksheet.",
                    )
                )

            if actual_cells > settings.xlsx_hard_max_cells:
                raise ResourceLimitExceededError(
                    f"Sheet '{s_name}' contains {actual_cells} XML cells, exceeding "
                    f"xlsx_hard_max_cells={settings.xlsx_hard_max_cells}."
                )
            if not dim_unreliable and reported_cells > settings.xlsx_hard_max_cells:
                raise ResourceLimitExceededError(
                    f"Sheet '{s_name}' reported dimension '{reported_dim}' ({reported_cells} cells) "
                    f"exceeds xlsx_hard_max_cells={settings.xlsx_hard_max_cells}."
                )

            total_reported += reported_cells
            total_actual += actual_cells
            sheets_info.append(
                SheetPreflightInfo(
                    name=s_name,
                    sheet_index=idx,
                    visibility=s_state,
                    xml_path=xml_path,
                    reported_dimension=reported_dim,
                    reported_cell_count=reported_cells,
                    actual_xml_cell_count=actual_cells,
                    dimension_unreliable=dim_unreliable,
                    has_table_parts=has_tables,
                    has_drawings=has_drawings,
                )
            )

        if total_actual > settings.xlsx_hard_max_cells:
            raise ResourceLimitExceededError(
                f"Workbook contains {total_actual} XML cells, exceeding "
                f"xlsx_hard_max_cells={settings.xlsx_hard_max_cells}."
            )

        effective_cells = max(
            total_actual,
            sum(s.reported_cell_count for s in sheets_info if not s.dimension_unreliable),
        )
        if (
            file_size > settings.xlsx_normal_mode_max_bytes
            or effective_cells > settings.xlsx_normal_mode_max_cells
        ):
            selected_mode = "streaming"
        else:
            selected_mode = "normal"

        return XlsxPreflightResult(
            file_size_bytes=file_size,
            compressed_bytes=compressed_bytes,
            uncompressed_bytes=uncompressed_bytes,
            compression_ratio=compression_ratio,
            selected_mode=selected_mode,
            sheets=sheets_info,
            total_reported_cells=total_reported,
            total_actual_xml_cells=total_actual,
            warnings=warnings,
        )


def _format_cell_ref(sheet_name: str, row_1b: int, col_1b: int) -> str:
    return f"{sheet_name}!{get_column_letter(col_1b)}{row_1b}"


def _format_range_ref(sheet_name: str, min_row: int, min_col: int, max_row: int, max_col: int) -> str:
    start = f"{get_column_letter(min_col)}{min_row}"
    end = f"{get_column_letter(max_col)}{max_row}"
    return f"{sheet_name}!{start}:{end}"


def _serialize_cell_value(val: Any) -> Any:
    if val is None or isinstance(val, (str, int, float, bool)):
        return val
    if hasattr(val, "isoformat"):
        return val.isoformat()
    return str(val)


def _is_header_like_row(cells_row: list[Any]) -> bool:
    non_empty = [c for c in cells_row if c is not None and str(c).strip() != ""]
    if not non_empty:
        return False
    text_like = sum(1 for c in non_empty if isinstance(c, str) and any(ch.isalpha() for ch in c))
    return text_like >= max(1, len(non_empty) // 2)


def _describe_anchor(anchor: Any) -> Optional[str]:
    """Safely format an openpyxl drawing/chart anchor without calling broken Serialisable.__repr__."""
    if anchor is None:
        return None
    if isinstance(anchor, str):
        return anchor
    from_marker = getattr(anchor, "_from", None)
    to_marker = getattr(anchor, "_to", None)
    if from_marker is not None:
        start = f"{get_column_letter(from_marker.col + 1)}{from_marker.row + 1}"
        if to_marker is not None:
            end = f"{get_column_letter(to_marker.col + 1)}{to_marker.row + 1}"
            return f"{start}:{end}"
        return start
    return type(anchor).__name__


class ExcelReader:
    """Extracts .xlsx (normal and streaming modes) and legacy .xls workbooks."""

    extraction_method = "excel_reader_v1"

    def __init__(self, settings: Optional[ExtractionSettings] = None) -> None:
        self.settings = settings or ExtractionSettings()

    def read(
        self,
        file_path: Path,
        asset_dir: Optional[Path] = None,
    ) -> ExtractedDocument:
        """Read an .xlsx or .xls workbook into ExtractedDocument."""
        path = Path(file_path)
        if not path.is_file():
            raise InputNotFoundError(f"Excel file not found: {path}")

        ext = path.suffix.lower()
        if ext == ".xls":
            return self._read_xls(path)
        return self._read_xlsx(path, asset_dir=asset_dir)

    def _read_xlsx(self, path: Path, asset_dir: Optional[Path]) -> ExtractedDocument:
        file_hash = compute_file_sha256(path)
        source_id = make_source_id(file_hash)
        mime_type, _ = mimetypes.guess_type(path.name)

        preflight = run_xlsx_preflight(path, self.settings)
        warnings: list[ExtractionWarning] = list(preflight.warnings)

        if preflight.selected_mode == "streaming":
            return self._read_xlsx_streaming(
                path=path,
                source_id=source_id,
                file_hash=file_hash,
                mime_type=mime_type,
                preflight=preflight,
                warnings=warnings,
            )

        return self._read_xlsx_normal(
            path=path,
            source_id=source_id,
            file_hash=file_hash,
            mime_type=mime_type,
            preflight=preflight,
            warnings=warnings,
            asset_dir=asset_dir,
        )

    def _read_xlsx_normal(
        self,
        path: Path,
        source_id: str,
        file_hash: str,
        mime_type: Optional[str],
        preflight: XlsxPreflightResult,
        warnings: list[ExtractionWarning],
        asset_dir: Optional[Path],
    ) -> ExtractedDocument:
        try:
            wb_formulas = openpyxl.load_workbook(path, data_only=False, read_only=False)
            wb_values = openpyxl.load_workbook(path, data_only=True, read_only=False)
        except Exception as exc:
            raise CorruptDocumentError(f"Failed to load XLSX workbook {path.name}: {exc}") from exc

        try:
            tables: list[ExtractedTable] = []
            content_blocks: list[ContentBlock] = []
            assets: list[ExtractedAsset] = []
            sheet_summaries: list[dict[str, Any]] = []
            cumulative_asset_bytes = 0

            named_ranges_by_sheet = self._collect_named_ranges(wb_formulas)

            for sheet_idx, sheet_name in enumerate(wb_formulas.sheetnames):
                ws_f = wb_formulas[sheet_name]
                ws_v = wb_values[sheet_name] if sheet_name in wb_values.sheetnames else None
                merged_ranges = [str(rng) for rng in ws_f.merged_cells.ranges]
                merged_lookup = self._build_merged_lookup(ws_f)

                # Extract explicit tables, named ranges, and regional tables
                sheet_tables, covered_coords, region_warns = self._extract_sheet_regions_normal(
                    source_id=source_id,
                    sheet_name=sheet_name,
                    ws_f=ws_f,
                    ws_v=ws_v,
                    named_ranges=named_ranges_by_sheet.get(sheet_name, []),
                    merged_lookup=merged_lookup,
                )
                tables.extend(sheet_tables)
                warnings.extend(region_warns)

                # Extract images and chart metadata without semantic interpretation
                ws_images = list(getattr(ws_f, "_images", []))
                for img_idx, img in enumerate(ws_images):
                    asset_loc = SourceLocation(sheet_name=sheet_name)
                    asset_id = make_asset_id(source_id, asset_loc, f"{sheet_name}_img_{img_idx}")
                    img_bytes: Optional[bytes] = None
                    try:
                        img_bytes = img._data()
                    except Exception:
                        img_bytes = None

                    rel_path = None
                    saved_name = None
                    img_hash = None
                    size_bytes = len(img_bytes) if img_bytes is not None else None
                    skipped_reason = None

                    if img_bytes is not None:
                        img_hash = compute_bytes_sha256(img_bytes)
                        ext = (getattr(img, "format", None) or "png").lower()
                        if asset_dir is not None:
                            if cumulative_asset_bytes + len(img_bytes) > self.settings.asset_max_bytes:
                                skipped_reason = "asset_max_bytes limit exceeded"
                            else:
                                asset_dir.mkdir(parents=True, exist_ok=True)
                                safe_sheet = re.sub(r"[^A-Za-z0-9_-]", "_", sheet_name)
                                saved_name = f"sheet_{sheet_idx + 1:02d}_{safe_sheet}_img_{img_idx:03d}.{ext}"
                                (asset_dir / saved_name).write_bytes(img_bytes)
                                cumulative_asset_bytes += len(img_bytes)
                                rel_path = f"assets/{saved_name}"

                    assets.append(
                        ExtractedAsset(
                            asset_id=asset_id,
                            asset_type="embedded_image",
                            original_filename=saved_name,
                            relative_file_path=rel_path,
                            mime_type=f"image/{(getattr(img, 'format', None) or 'png').lower()}",
                            source_location=asset_loc,
                            extraction_method="openpyxl_normal_image",
                            metadata={
                                "width": getattr(img, "width", None),
                                "height": getattr(img, "height", None),
                                "anchor": _describe_anchor(getattr(img, "anchor", None)),
                                "skipped_reason": skipped_reason,
                            },
                            file_hash=img_hash,
                            size_bytes=size_bytes,
                        )
                    )

                ws_charts = list(getattr(ws_f, "_charts", []))
                for chart_idx, chart in enumerate(ws_charts):
                    chart_loc = SourceLocation(sheet_name=sheet_name)
                    chart_title = self._extract_chart_title(chart)
                    chart_meta = {
                        "chart_type": type(chart).__name__,
                        "title": chart_title,
                        "anchor": _describe_anchor(getattr(chart, "anchor", None)),
                    }
                    content_blocks.append(
                        ContentBlock(
                            block_id=make_block_id(source_id, BlockType.CHART.value, chart_loc, chart_idx),
                            block_type=BlockType.CHART,
                            content=chart_meta,
                            source_location=chart_loc,
                            extraction_method="openpyxl_chart_metadata",
                            confidence=Confidence.MEDIUM,
                        )
                    )

                sheet_summaries.append(
                    {
                        "sheet_name": sheet_name,
                        "sheet_index": sheet_idx,
                        "sheet_state": ws_f.sheet_state,
                        "reported_dimension": ws_f.calculate_dimension() if ws_f.max_row else "A1",
                        "max_row": ws_f.max_row,
                        "max_column": ws_f.max_column,
                        "merged_cell_ranges": merged_ranges,
                        "explicit_tables": list(ws_f.tables.keys()),
                        "table_count": len(sheet_tables),
                        "image_count": len(ws_images),
                        "chart_count": len(ws_charts),
                        "covered_non_empty_cells": len(covered_coords),
                    }
                )
        finally:
            wb_formulas.close()
            wb_values.close()

        total_cells = sum(len(t.cells) for t in tables)
        if not tables and not content_blocks and not assets:
            status = ExtractionStatus.EMPTY
        elif any(w.severity in ("warning", "error") for w in warnings):
            status = ExtractionStatus.PARTIAL
        else:
            status = ExtractionStatus.SUCCESS

        metadata = DocumentMetadata(
            source_id=source_id,
            file_name=path.name,
            file_type="xlsx",
            file_extension=".xlsx",
            file_size_bytes=preflight.file_size_bytes,
            file_hash=file_hash,
            mime_type=mime_type or "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            extraction_status=status,
            extraction_timestamp=datetime.now(timezone.utc).isoformat(),
            sheet_count=len(sheet_summaries),
        )

        return ExtractedDocument(
            schema_version=self.settings.schema_version,
            extraction_engine_version=self.settings.extraction_engine_version,
            metadata=metadata,
            source_representation=None,
            content_blocks=content_blocks,
            tables=tables,
            assets=assets,
            capabilities={
                "mode": "xlsx_normal",
                "text_extraction": True,
                "table_extraction": True,
                "cell_provenance": True,
                "coordinates": True,
                "formulas": True,
                "cached_values": True,
                "images": True,
                "charts_metadata": True,
                "number_formats": True,
                "merged_cells": True,
                "hidden_sheets": True,
            },
            extraction_summary={
                "mode": "normal",
                "preflight": {
                    "compressed_bytes": preflight.compressed_bytes,
                    "uncompressed_bytes": preflight.uncompressed_bytes,
                    "compression_ratio": round(preflight.compression_ratio, 3),
                    "total_reported_cells": preflight.total_reported_cells,
                    "total_actual_xml_cells": preflight.total_actual_xml_cells,
                },
                "sheet_count": len(sheet_summaries),
                "sheets": sheet_summaries,
                "table_count": len(tables),
                "cell_count": total_cells,
                "asset_count": len(assets),
                "warning_count": len(warnings),
            },
            warnings=warnings,
        )

    def _collect_named_ranges(self, wb: Any) -> dict[str, list[tuple[str, str]]]:
        by_sheet: dict[str, list[tuple[str, str]]] = {}
        for def_name in wb.defined_names.values():
            try:
                for title, coord in def_name.destinations:
                    by_sheet.setdefault(title, []).append((def_name.name, coord))
            except Exception:
                continue
        return by_sheet

    def _build_merged_lookup(self, ws: Any) -> dict[tuple[int, int], str]:
        lookup: dict[tuple[int, int], str] = {}
        for rng in ws.merged_cells.ranges:
            rng_str = str(rng)
            for r in range(rng.min_row, rng.max_row + 1):
                for c in range(rng.min_col, rng.max_col + 1):
                    lookup[(r, c)] = rng_str
        return lookup

    def _extract_chart_title(self, chart: Any) -> Optional[str]:
        title = getattr(chart, "title", None)
        if title is None:
            return None
        if isinstance(title, str):
            return title
        try:
            tx = getattr(title, "tx", None)
            rich = getattr(tx, "rich", None)
            if rich and rich.p:
                parts = []
                for p in rich.p:
                    for r in getattr(p, "r", []):
                        if getattr(r, "t", None):
                            parts.append(r.t)
                if parts:
                    return "".join(parts)
        except Exception:
            pass
        return None

    def _extract_sheet_regions_normal(
        self,
        source_id: str,
        sheet_name: str,
        ws_f: Any,
        ws_v: Any,
        named_ranges: list[tuple[str, str]],
        merged_lookup: dict[tuple[int, int], str],
    ) -> tuple[list[ExtractedTable], set[tuple[int, int]], list[ExtractionWarning]]:
        tables: list[ExtractedTable] = []
        warnings: list[ExtractionWarning] = []
        claimed_coords: set[tuple[int, int]] = set()
        seq = 0

        # 1. Explicit Excel tables
        for tbl_name, tbl_obj in ws_f.tables.items():
            ref = tbl_obj if isinstance(tbl_obj, str) else getattr(tbl_obj, "ref", None)
            if not ref:
                continue
            try:
                min_col, min_row, max_col, max_row = range_boundaries(ref)
            except Exception:
                continue
            extracted_tbl, tbl_warns = self._build_table_from_bounds(
                source_id=source_id,
                sheet_name=sheet_name,
                ws_f=ws_f,
                ws_v=ws_v,
                bounds=(min_row, min_col, max_row, max_col),
                strategy=f"excel_explicit_table:{tbl_name}",
                sequence=seq,
                confidence=Confidence.HIGH,
                merged_lookup=merged_lookup,
            )
            seq += 1
            tables.append(extracted_tbl)
            warnings.extend(tbl_warns)
            for r in range(min_row, max_row + 1):
                for c in range(min_col, max_col + 1):
                    claimed_coords.add((r, c))

        # 2. Multi-cell named ranges not overlapping claimed coordinates
        for nr_name, nr_coord in named_ranges:
            clean_coord = nr_coord.replace("$", "")
            if ":" not in clean_coord:
                continue
            try:
                min_col, min_row, max_col, max_row = range_boundaries(clean_coord)
            except Exception:
                continue
            coords = {
                (r, c)
                for r in range(min_row, max_row + 1)
                for c in range(min_col, max_col + 1)
            }
            if coords & claimed_coords:
                continue
            extracted_tbl, tbl_warns = self._build_table_from_bounds(
                source_id=source_id,
                sheet_name=sheet_name,
                ws_f=ws_f,
                ws_v=ws_v,
                bounds=(min_row, min_col, max_row, max_col),
                strategy=f"excel_named_range:{nr_name}",
                sequence=seq,
                confidence=Confidence.HIGH,
                merged_lookup=merged_lookup,
            )
            seq += 1
            tables.append(extracted_tbl)
            warnings.extend(tbl_warns)
            claimed_coords.update(coords)

        # 3. Remaining non-empty cells: check region cell limit before occupancy grid
        non_empty_coords: set[tuple[int, int]] = set()
        for row in ws_f.iter_rows():
            for cell in row:
                if (cell.row, cell.column) in claimed_coords:
                    continue
                if cell.value is not None:
                    non_empty_coords.add((cell.row, cell.column))

        if not non_empty_coords:
            return tables, claimed_coords | non_empty_coords, warnings

        min_r = min(r for r, _ in non_empty_coords)
        max_r = max(r for r, _ in non_empty_coords)
        min_c = min(c for _, c in non_empty_coords)
        max_c = max(c for _, c in non_empty_coords)
        bounding_cells = (max_r - min_r + 1) * (max_c - min_c + 1)

        if bounding_cells > self.settings.xlsx_region_max_cells:
            warn = ExtractionWarning(
                code="XLSX_REGION_DETECTION_UNCERTAIN",
                severity="warning",
                message=(
                    f"Sheet '{sheet_name}' unclaimed span ({bounding_cells} cells) exceeds "
                    f"xlsx_region_max_cells={self.settings.xlsx_region_max_cells}; falling back to "
                    "compact row-wise raw extraction."
                ),
                source_location=SourceLocation(sheet_name=sheet_name),
            )
            warnings.append(warn)
            tbl, tbl_warns = self._build_table_from_bounds(
                source_id=source_id,
                sheet_name=sheet_name,
                ws_f=ws_f,
                ws_v=ws_v,
                bounds=(min_r, min_c, max_r, max_c),
                strategy="raw_sheet_grid_fallback",
                sequence=seq,
                confidence=Confidence.LOW,
                merged_lookup=merged_lookup,
            )
            tbl.extraction_warnings.append(warn)
            tables.append(tbl)
            warnings.extend(tbl_warns)
            return tables, claimed_coords | non_empty_coords, warnings

        regions, uncertain_warns = self._detect_regions_from_occupancy(
            sheet_name=sheet_name,
            ws_f=ws_f,
            non_empty_coords=non_empty_coords,
        )
        warnings.extend(uncertain_warns)

        for region_bounds, strategy_label, conf in regions:
            tbl, tbl_warns = self._build_table_from_bounds(
                source_id=source_id,
                sheet_name=sheet_name,
                ws_f=ws_f,
                ws_v=ws_v,
                bounds=region_bounds,
                strategy=strategy_label,
                sequence=seq,
                confidence=conf,
                merged_lookup=merged_lookup,
            )
            seq += 1
            tables.append(tbl)
            warnings.extend(tbl_warns)

        return tables, claimed_coords | non_empty_coords, warnings

    def _detect_regions_from_occupancy(
        self,
        sheet_name: str,
        ws_f: Any,
        non_empty_coords: set[tuple[int, int]],
    ) -> tuple[list[tuple[tuple[int, int, int, int], str, Confidence]], list[ExtractionWarning]]:
        """Detect rectangular regions separated by blank rows/cols or adjacent style/header boundaries."""
        warnings: list[ExtractionWarning] = []
        visited: set[tuple[int, int]] = set()
        components: list[set[tuple[int, int]]] = []

        # 4-connected clustering for occupied cells
        for coord in sorted(non_empty_coords):
            if coord in visited:
                continue
            stack = [coord]
            comp: set[tuple[int, int]] = set()
            while stack:
                cur_r, cur_c = stack.pop()
                if (cur_r, cur_c) in visited or (cur_r, cur_c) not in non_empty_coords:
                    continue
                visited.add((cur_r, cur_c))
                comp.add((cur_r, cur_c))
                for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    nxt = (cur_r + dr, cur_c + dc)
                    if nxt in non_empty_coords and nxt not in visited:
                        stack.append(nxt)
            components.append(comp)

        # Merge vertically adjacent components separated by a single blank row if they share
        # the exact same column footprint and the lower component has no bold/header row.
        boxes = [
            (
                min(r for r, _ in comp),
                min(c for _, c in comp),
                max(r for r, _ in comp),
                max(c for _, c in comp),
            )
            for comp in components
        ]
        boxes.sort()

        merged_boxes: list[tuple[tuple[int, int, int, int], str, Confidence]] = []
        idx = 0
        while idx < len(boxes):
            r0, c0, r1, c1 = boxes[idx]
            strategy = "contiguous_region"
            conf = Confidence.MEDIUM

            while idx + 1 < len(boxes):
                nr0, nc0, nr1, nc1 = boxes[idx + 1]
                # Single blank row gap with identical column span
                if nc0 == c0 and nc1 == c1 and nr0 == r1 + 2:
                    lower_top_cells = [ws_f.cell(row=nr0, column=c) for c in range(nc0, nc1 + 1)]
                    lower_is_bold_header = any(
                        bool(getattr(getattr(c, "font", None), "bold", False))
                        for c in lower_top_cells
                        if c.value is not None
                    )
                    lower_top_vals = [c.value for c in lower_top_cells]
                    # Intentional blank row inside a table if lower top row has numeric values or non-header continuation
                    has_numbers = any(isinstance(v, (int, float)) for v in lower_top_vals)
                    if not lower_is_bold_header and has_numbers:
                        r1 = nr1
                        idx += 1
                        strategy = "contiguous_region_with_internal_blank_row"
                        continue
                break

            # Split horizontally or vertically if adjacent tables touch without blank rows
            sub_boxes = self._split_adjacent_tables_if_needed(ws_f, (r0, c0, r1, c1))
            if len(sub_boxes) > 1:
                warnings.append(
                    ExtractionWarning(
                        code="XLSX_REGION_DETECTION_UNCERTAIN",
                        severity="info",
                        message=(
                            f"Sheet '{sheet_name}' range {_format_range_ref(sheet_name, r0, c0, r1, c1)} "
                            f"split into {len(sub_boxes)} adjacent sub-regions by header/style transition."
                        ),
                        source_location=SourceLocation(
                            sheet_name=sheet_name,
                            cell_range=_format_range_ref(sheet_name, r0, c0, r1, c1),
                        ),
                    )
                )
                for sb in sub_boxes:
                    merged_boxes.append((sb, "adjacent_style_split_region", Confidence.MEDIUM))
            else:
                merged_boxes.append(((r0, c0, r1, c1), strategy, conf))
            idx += 1

        return merged_boxes, warnings

    def _split_adjacent_tables_if_needed(
        self,
        ws_f: Any,
        bounds: tuple[int, int, int, int],
    ) -> list[tuple[int, int, int, int]]:
        """Detect adjacent side-by-side or stacked tables touching without blank separators."""
        r0, c0, r1, c1 = bounds
        width = c1 - c0 + 1
        height = r1 - r0 + 1
        if width < 4 and height < 4:
            return [bounds]

        # Check for a strong horizontal split where an interior row repeats bold text headers
        if height >= 4:
            first_row_bold = sum(
                1
                for c in range(c0, c1 + 1)
                if ws_f.cell(row=r0, column=c).value is not None
                and bool(getattr(getattr(ws_f.cell(row=r0, column=c), "font", None), "bold", False))
            )
            if first_row_bold >= 2:
                split_rows = [r0]
                for r in range(r0 + 2, r1):
                    row_cells = [ws_f.cell(row=r, column=c) for c in range(c0, c1 + 1)]
                    bold_text = sum(
                        1
                        for cell in row_cells
                        if isinstance(cell.value, str)
                        and bool(getattr(getattr(cell, "font", None), "bold", False))
                    )
                    prev_has_numeric = any(
                        isinstance(ws_f.cell(row=r - 1, column=c).value, (int, float))
                        for c in range(c0, c1 + 1)
                    )
                    if bold_text >= 2 and prev_has_numeric:
                        split_rows.append(r)
                if len(split_rows) > 1:
                    result: list[tuple[int, int, int, int]] = []
                    for i, sr in enumerate(split_rows):
                        er = split_rows[i + 1] - 1 if i + 1 < len(split_rows) else r1
                        result.append((sr, c0, er, c1))
                    return result

        # Check for side-by-side tables separated by a sharp column header reset (two bold text headers
        # in the top row separated by a non-bold/text-label column starting a second label column)
        if width >= 4 and height >= 2:
            # Look for a column c > c0 + 1 where column c has text labels and c-1 has numeric values in data rows
            for split_c in range(c0 + 2, c1):
                prev_col_vals = [ws_f.cell(row=r, column=split_c - 1).value for r in range(r0 + 1, r1 + 1)]
                cur_col_vals = [ws_f.cell(row=r, column=split_c).value for r in range(r0 + 1, r1 + 1)]
                prev_is_num = sum(1 for v in prev_col_vals if isinstance(v, (int, float))) >= max(1, (height - 1) // 2)
                cur_is_text = sum(
                    1 for v in cur_col_vals if isinstance(v, str) and any(ch.isalpha() for ch in v)
                ) >= max(1, (height - 1) // 2)
                cur_header_bold = bool(
                    getattr(getattr(ws_f.cell(row=r0, column=split_c), "font", None), "bold", False)
                )
                left_header_bold = bool(
                    getattr(getattr(ws_f.cell(row=r0, column=c0), "font", None), "bold", False)
                )
                if prev_is_num and cur_is_text and cur_header_bold and left_header_bold:
                    return [(r0, c0, r1, split_c - 1), (r0, split_c, r1, c1)]

        return [bounds]

    def _build_table_from_bounds(
        self,
        source_id: str,
        sheet_name: str,
        ws_f: Any,
        ws_v: Any,
        bounds: tuple[int, int, int, int],
        strategy: str,
        sequence: int,
        confidence: Confidence,
        merged_lookup: dict[tuple[int, int], str],
    ) -> tuple[ExtractedTable, list[ExtractionWarning]]:
        min_row, min_col, max_row, max_col = bounds
        range_ref = _format_range_ref(sheet_name, min_row, min_col, max_row, max_col)
        tbl_loc = SourceLocation(
            sheet_name=sheet_name,
            cell_range=range_ref,
            start_row=min_row,
            end_row=max_row,
            start_column=min_col,
            end_column=max_col,
        )
        table_id = make_table_id(source_id, tbl_loc, strategy, sequence)

        raw_matrix: list[list[Any]] = []
        for r in range(min_row, max_row + 1):
            raw_matrix.append([_serialize_cell_value(ws_f.cell(row=r, column=c).value) for c in range(min_col, max_col + 1)])

        headers: Optional[list[Any]] = None
        data_start_row = min_row
        if len(raw_matrix) > 1 and _is_header_like_row(raw_matrix[0]):
            headers = raw_matrix[0]
            data_start_row = min_row + 1

        rows_out: list[list[Any]] = []
        cells: list[ExtractedCell] = []
        tbl_warnings: list[ExtractionWarning] = []
        missing_cache_warned = False

        for r_idx, abs_row in enumerate(range(data_start_row, max_row + 1)):
            row_vals: list[Any] = []
            for c_idx, abs_col in enumerate(range(min_col, max_col + 1)):
                cell_f = ws_f.cell(row=abs_row, column=abs_col)
                cell_v = ws_v.cell(row=abs_row, column=abs_col) if ws_v is not None else None
                raw_val = cell_f.value
                is_formula = isinstance(raw_val, str) and raw_val.startswith("=")
                formula = raw_val if is_formula else None
                cached_val = _serialize_cell_value(cell_v.value) if (is_formula and cell_v is not None) else None
                cached_avail = (cached_val is not None) if is_formula else None

                display_val = cached_val if (is_formula and cached_avail) else _serialize_cell_value(raw_val)
                row_vals.append(display_val)

                cell_ref = _format_cell_ref(sheet_name, abs_row, abs_col)
                cell_loc = SourceLocation(
                    sheet_name=sheet_name,
                    cell_reference=cell_ref,
                    cell_range=merged_lookup.get((abs_row, abs_col)),
                    row_number=abs_row,
                    column_index=abs_col - 1,
                )
                cell_id = make_cell_id(table_id, r_idx, c_idx, cell_loc)
                cell_warns: list[ExtractionWarning] = []

                if is_formula and not cached_avail:
                    cache_warn = ExtractionWarning(
                        code="XLSX_FORMULA_CACHE_MISSING",
                        severity="warning",
                        message=f"Formula at {cell_ref} has no cached value in workbook; formula is not evaluated.",
                        source_location=cell_loc,
                        affected_item_id=cell_id,
                        recommended_action="Open and save workbook in Excel to populate cached formula values if needed.",
                    )
                    cell_warns.append(cache_warn)
                    if not missing_cache_warned:
                        tbl_warnings.append(cache_warn)
                        missing_cache_warned = True

                cells.append(
                    ExtractedCell(
                        cell_id=cell_id,
                        table_id=table_id,
                        row_index=r_idx,
                        column_index=c_idx,
                        value=display_val,
                        source_location=cell_loc,
                        bounding_box=None,
                        formula=formula,
                        cached_value=cached_val,
                        cached_value_available=cached_avail,
                        number_format=getattr(cell_f, "number_format", None),
                        data_type=str(getattr(cell_f, "data_type", "")),
                        extraction_method="openpyxl_normal",
                        confidence=confidence,
                        warnings=cell_warns,
                    )
                )
            rows_out.append(row_vals)

        table = ExtractedTable(
            table_id=table_id,
            headers=headers,
            rows=rows_out,
            cells=cells,
            row_count=len(rows_out),
            column_count=(max_col - min_col + 1),
            source_location=tbl_loc,
            extraction_method="openpyxl_normal",
            confidence=confidence,
            candidate_strategy=strategy,
            extraction_warnings=tbl_warnings,
        )
        return table, tbl_warnings

    def _read_xlsx_streaming(
        self,
        path: Path,
        source_id: str,
        file_hash: str,
        mime_type: Optional[str],
        preflight: XlsxPreflightResult,
        warnings: list[ExtractionWarning],
    ) -> ExtractedDocument:
        stream_warn = ExtractionWarning(
            code="XLSX_STREAMING_MODE_LIMITATION",
            severity="warning",
            message=(
                "Workbook exceeded normal-mode threshold; opened in streaming read_only mode. "
                "Images, charts, complete style metadata, merged-cell ranges, and full region analysis "
                "are degraded or unavailable."
            ),
            recommended_action="Increase xlsx_normal_mode_max_cells / bytes only if sufficient RAM is available.",
        )
        warnings.append(stream_warn)

        try:
            wb = openpyxl.load_workbook(path, read_only=True, data_only=False)
        except Exception as exc:
            raise CorruptDocumentError(f"Failed to stream XLSX workbook {path.name}: {exc}") from exc

        tables: list[ExtractedTable] = []
        sheet_summaries: list[dict[str, Any]] = []
        try:
            for sheet_idx, sheet_name in enumerate(wb.sheetnames):
                ws = wb[sheet_name]
                rows_matrix: list[list[Any]] = []
                max_cols = 0
                for row_cells in ws.iter_rows(values_only=False):
                    row_vals = [_serialize_cell_value(c.value) for c in row_cells]
                    if any(v is not None for v in row_vals):
                        rows_matrix.append(row_vals)
                        max_cols = max(max_cols, len(row_vals))

                if rows_matrix:
                    tbl_loc = SourceLocation(
                        sheet_name=sheet_name,
                        cell_range=_format_range_ref(sheet_name, 1, 1, len(rows_matrix), max_cols),
                        start_row=1,
                        end_row=len(rows_matrix),
                        start_column=1,
                        end_column=max_cols,
                    )
                    table_id = make_table_id(source_id, tbl_loc, "streaming_sheet_rows", sheet_idx)
                    cells: list[ExtractedCell] = []
                    for r_idx, row_vals in enumerate(rows_matrix):
                        for c_idx in range(max_cols):
                            val = row_vals[c_idx] if c_idx < len(row_vals) else None
                            abs_row = r_idx + 1
                            abs_col = c_idx + 1
                            cell_ref = _format_cell_ref(sheet_name, abs_row, abs_col)
                            cell_loc = SourceLocation(
                                sheet_name=sheet_name,
                                cell_reference=cell_ref,
                                row_number=abs_row,
                                column_index=c_idx,
                            )
                            is_formula = isinstance(val, str) and val.startswith("=")
                            cells.append(
                                ExtractedCell(
                                    cell_id=make_cell_id(table_id, r_idx, c_idx, cell_loc),
                                    table_id=table_id,
                                    row_index=r_idx,
                                    column_index=c_idx,
                                    value=val,
                                    source_location=cell_loc,
                                    formula=val if is_formula else None,
                                    cached_value=None,
                                    cached_value_available=False if is_formula else None,
                                    extraction_method="openpyxl_streaming",
                                    confidence=Confidence.MEDIUM,
                                )
                            )
                    tables.append(
                        ExtractedTable(
                            table_id=table_id,
                            headers=None,
                            rows=rows_matrix,
                            cells=cells,
                            row_count=len(rows_matrix),
                            column_count=max_cols,
                            source_location=tbl_loc,
                            extraction_method="openpyxl_streaming",
                            confidence=Confidence.MEDIUM,
                            candidate_strategy="streaming_sheet_rows",
                            extraction_warnings=[stream_warn],
                        )
                    )

                sheet_summaries.append(
                    {
                        "sheet_name": sheet_name,
                        "sheet_index": sheet_idx,
                        "sheet_state": ws.sheet_state,
                        "non_empty_rows": len(rows_matrix),
                        "max_column": max_cols,
                    }
                )
        finally:
            wb.close()

        total_cells = sum(len(t.cells) for t in tables)
        metadata = DocumentMetadata(
            source_id=source_id,
            file_name=path.name,
            file_type="xlsx",
            file_extension=".xlsx",
            file_size_bytes=preflight.file_size_bytes,
            file_hash=file_hash,
            mime_type=mime_type or "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            extraction_status=ExtractionStatus.PARTIAL if tables else ExtractionStatus.EMPTY,
            extraction_timestamp=datetime.now(timezone.utc).isoformat(),
            sheet_count=len(sheet_summaries),
        )

        return ExtractedDocument(
            schema_version=self.settings.schema_version,
            extraction_engine_version=self.settings.extraction_engine_version,
            metadata=metadata,
            source_representation=None,
            content_blocks=[],
            tables=tables,
            assets=[],
            capabilities={
                "mode": "xlsx_streaming",
                "text_extraction": True,
                "table_extraction": True,
                "cell_provenance": True,
                "coordinates": True,
                "formulas": True,
                "cached_values": False,
                "images": False,
                "charts_metadata": False,
                "number_formats": False,
                "merged_cells": False,
                "hidden_sheets": True,
            },
            extraction_summary={
                "mode": "streaming",
                "preflight": {
                    "compressed_bytes": preflight.compressed_bytes,
                    "uncompressed_bytes": preflight.uncompressed_bytes,
                    "compression_ratio": round(preflight.compression_ratio, 3),
                    "total_reported_cells": preflight.total_reported_cells,
                    "total_actual_xml_cells": preflight.total_actual_xml_cells,
                },
                "sheet_count": len(sheet_summaries),
                "sheets": sheet_summaries,
                "table_count": len(tables),
                "cell_count": total_cells,
                "asset_count": 0,
                "warning_count": len(warnings),
            },
            warnings=warnings,
        )

    def _read_xls(self, path: Path) -> ExtractedDocument:
        file_hash = compute_file_sha256(path)
        source_id = make_source_id(file_hash)
        file_size = path.stat().st_size
        mime_type, _ = mimetypes.guess_type(path.name)

        warnings: list[ExtractionWarning] = []
        formatting_available = True
        try:
            wb = xlrd.open_workbook(str(path), formatting_info=True)
        except NotImplementedError:
            formatting_available = False
            wb = xlrd.open_workbook(str(path), formatting_info=False)
        except Exception as exc:
            msg = str(exc).lower()
            if "encrypted" in msg or "password" in msg:
                raise EncryptedDocumentError(f"XLS workbook is encrypted: {path.name}") from exc
            raise CorruptDocumentError(f"Failed to open legacy XLS workbook {path.name}: {exc}") from exc

        xls_warn = ExtractionWarning(
            code="XLS_FEATURE_UNSUPPORTED",
            severity="warning",
            message=(
                "Legacy .xls format read via xlrd: raw formula strings, embedded images, "
                "and chart definitions are not supported; only cached/evaluated cell values are exposed."
            ),
            recommended_action="Convert legacy .xls to .xlsx in Excel if formulas or charts are required.",
        )
        warnings.append(xls_warn)

        tables: list[ExtractedTable] = []
        sheet_summaries: list[dict[str, Any]] = []

        for sheet_idx in range(wb.nsheets):
            sheet = wb.sheet_by_index(sheet_idx)
            nrows = sheet.nrows
            ncols = sheet.ncols
            total_sheet_cells = nrows * ncols
            if total_sheet_cells > self.settings.xlsx_hard_max_cells:
                raise ResourceLimitExceededError(
                    f"XLS sheet '{sheet.name}' ({total_sheet_cells} cells) exceeds hard_max_cells={self.settings.xlsx_hard_max_cells}."
                )

            visibility_map = {0: "visible", 1: "hidden", 2: "veryHidden"}
            sheet_state = visibility_map.get(getattr(sheet, "visibility", 0), "visible")
            merged_ranges: list[str] = []
            merged_lookup: dict[tuple[int, int], str] = {}
            if formatting_available:
                for rlo, rhi, clo, chi in getattr(sheet, "merged_cells", []):
                    rng_str = _format_range_ref(sheet.name, rlo + 1, clo + 1, rhi, chi)
                    merged_ranges.append(rng_str)
                    for r in range(rlo + 1, rhi + 1):
                        for c in range(clo + 1, chi + 1):
                            merged_lookup[(r, c)] = rng_str

            if nrows > 0 and ncols > 0:
                raw_matrix: list[list[Any]] = []
                for r in range(nrows):
                    row_vals = [sheet.cell_value(r, c) for c in range(ncols)]
                    raw_matrix.append(["" if (sheet.cell_type(r, c) == xlrd.XL_CELL_EMPTY) else row_vals[c] for c in range(ncols)])

                headers: Optional[list[Any]] = None
                data_start = 0
                if len(raw_matrix) > 1 and _is_header_like_row(raw_matrix[0]):
                    headers = raw_matrix[0]
                    data_start = 1

                tbl_loc = SourceLocation(
                    sheet_name=sheet.name,
                    cell_range=_format_range_ref(sheet.name, 1, 1, nrows, ncols),
                    start_row=1,
                    end_row=nrows,
                    start_column=1,
                    end_column=ncols,
                )
                table_id = make_table_id(source_id, tbl_loc, "xls_sheet_grid", sheet_idx)
                cells: list[ExtractedCell] = []
                rows_out: list[list[Any]] = []

                for r_idx, abs_row_0 in enumerate(range(data_start, nrows)):
                    row_out: list[Any] = []
                    for c_idx in range(ncols):
                        ctype = sheet.cell_type(abs_row_0, c_idx)
                        cval = None if ctype == xlrd.XL_CELL_EMPTY else sheet.cell_value(abs_row_0, c_idx)
                        row_out.append(cval)

                        num_fmt = None
                        if formatting_available:
                            try:
                                xf_idx = sheet.cell_xf_index(abs_row_0, c_idx)
                                xf = wb.xf_list[xf_idx]
                                fmt_obj = wb.format_map.get(xf.format_key)
                                num_fmt = fmt_obj.format_str if fmt_obj else None
                            except Exception:
                                num_fmt = None

                        abs_row_1 = abs_row_0 + 1
                        abs_col_1 = c_idx + 1
                        cell_loc = SourceLocation(
                            sheet_name=sheet.name,
                            cell_reference=_format_cell_ref(sheet.name, abs_row_1, abs_col_1),
                            cell_range=merged_lookup.get((abs_row_1, abs_col_1)),
                            row_number=abs_row_1,
                            column_index=c_idx,
                        )
                        cells.append(
                            ExtractedCell(
                                cell_id=make_cell_id(table_id, r_idx, c_idx, cell_loc),
                                table_id=table_id,
                                row_index=r_idx,
                                column_index=c_idx,
                                value=cval,
                                source_location=cell_loc,
                                formula=None,
                                cached_value=None,
                                cached_value_available=None,
                                number_format=num_fmt,
                                data_type=_XLRD_TYPE_MAP.get(ctype, "unknown"),
                                extraction_method="xlrd",
                                confidence=Confidence.MEDIUM,
                            )
                        )
                    rows_out.append(row_out)

                tables.append(
                    ExtractedTable(
                        table_id=table_id,
                        headers=headers,
                        rows=rows_out,
                        cells=cells,
                        row_count=len(rows_out),
                        column_count=ncols,
                        source_location=tbl_loc,
                        extraction_method="xlrd",
                        confidence=Confidence.MEDIUM,
                        candidate_strategy="xls_sheet_grid",
                        extraction_warnings=[xls_warn],
                    )
                )

            sheet_summaries.append(
                {
                    "sheet_name": sheet.name,
                    "sheet_index": sheet_idx,
                    "sheet_state": sheet_state,
                    "nrows": nrows,
                    "ncols": ncols,
                    "merged_cell_ranges": merged_ranges,
                }
            )

        wb.release_resources()
        total_cells = sum(len(t.cells) for t in tables)
        metadata = DocumentMetadata(
            source_id=source_id,
            file_name=path.name,
            file_type="xls",
            file_extension=".xls",
            file_size_bytes=file_size,
            file_hash=file_hash,
            mime_type=mime_type or "application/vnd.ms-excel",
            extraction_status=ExtractionStatus.PARTIAL if tables else ExtractionStatus.EMPTY,
            extraction_timestamp=datetime.now(timezone.utc).isoformat(),
            sheet_count=len(sheet_summaries),
        )

        return ExtractedDocument(
            schema_version=self.settings.schema_version,
            extraction_engine_version=self.settings.extraction_engine_version,
            metadata=metadata,
            source_representation=None,
            content_blocks=[],
            tables=tables,
            assets=[],
            capabilities={
                "mode": "xls_legacy",
                "text_extraction": True,
                "table_extraction": True,
                "cell_provenance": True,
                "coordinates": True,
                "formulas": False,
                "cached_values": True,
                "images": False,
                "charts_metadata": False,
                "number_formats": formatting_available,
                "merged_cells": formatting_available,
                "hidden_sheets": True,
            },
            extraction_summary={
                "mode": "xls",
                "sheet_count": len(sheet_summaries),
                "sheets": sheet_summaries,
                "table_count": len(tables),
                "cell_count": total_cells,
                "asset_count": 0,
                "warning_count": len(warnings),
            },
            warnings=warnings,
        )
