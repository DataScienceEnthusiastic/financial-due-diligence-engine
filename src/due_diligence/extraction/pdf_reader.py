"""PDF document extraction reader built over a replaceable layout backend."""

import mimetypes
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import pdfplumber
from pypdf import PdfReader as PyPdfReader

from due_diligence.config.settings import ExtractionSettings
from due_diligence.extraction.coordinates import (
    CANONICAL_COORDINATE_SYSTEM,
    bbox_area,
    from_pdfplumber_bbox,
    intersection_over_block_area,
    intersection_over_union,
    union_bbox_area_fraction,
    validate_bbox,
)
from due_diligence.extraction.exceptions import (
    CorruptDocumentError,
    EncryptedDocumentError,
    InputNotFoundError,
    ResourceLimitExceededError,
)
from due_diligence.extraction.pdf_backend import PDFLayoutBackend, PDFPageGeometry
from due_diligence.extraction.provenance import (
    compute_file_sha256,
    make_asset_id,
    make_block_id,
    make_cell_id,
    make_source_id,
    make_table_id,
)
from due_diligence.extraction.pymupdf_backend import PyMuPDFBackend
from due_diligence.extraction.schemas import (
    BlockType,
    BoundingBox,
    Confidence,
    ContentBlock,
    DocumentMetadata,
    ExtractedAsset,
    ExtractedCell,
    ExtractedDocument,
    ExtractedTable,
    ExtractionStatus,
    ExtractionWarning,
    PageStatus,
    SourceLocation,
)


def _cell_matrix_similarity(rows_a: list[list[Any]], rows_b: list[list[Any]]) -> float:
    """Compute normalized cell-text similarity between two extracted table matrices."""
    if not rows_a and not rows_b:
        return 1.0
    if not rows_a or not rows_b:
        return 0.0
    max_rows = max(len(rows_a), len(rows_b))
    max_cols = max(
        max((len(r) for r in rows_a), default=0),
        max((len(r) for r in rows_b), default=0),
    )
    if max_rows == 0 or max_cols == 0:
        return 1.0

    matches = 0
    total = max_rows * max_cols
    for r in range(max_rows):
        row_a = rows_a[r] if r < len(rows_a) else []
        row_b = rows_b[r] if r < len(rows_b) else []
        for c in range(max_cols):
            val_a = str(row_a[c] if c < len(row_a) and row_a[c] is not None else "").strip()
            val_b = str(row_b[c] if c < len(row_b) and row_b[c] is not None else "").strip()
            if val_a == val_b:
                matches += 1
    return matches / total


def _non_empty_cell_count(rows: list[list[Any]]) -> int:
    return sum(1 for row in rows for val in row if val is not None and str(val).strip() != "")


def _is_meaningful_header_row(row: list[Any]) -> bool:
    """Heuristically check whether the first row looks like a header row."""
    if not row:
        return False
    non_empty = [str(cell).strip() for cell in row if cell is not None and str(cell).strip() != ""]
    if not non_empty:
        return False
    alpha_cells = sum(1 for cell in non_empty if any(ch.isalpha() for ch in cell))
    return alpha_cells >= max(1, len(non_empty) // 2)


class _TableCandidate:
    """Internal representation of a pdfplumber table candidate."""

    def __init__(
        self,
        strategy: str,
        bbox: BoundingBox,
        rows: list[list[Any]],
        cell_bboxes: list[list[Optional[BoundingBox]]],
        confidence: Confidence,
    ) -> None:
        self.strategy = strategy
        self.bbox = bbox
        self.rows = rows
        self.cell_bboxes = cell_bboxes
        self.confidence = confidence


class PDFReader:
    """Multi-page PDF extractor combining a replaceable layout backend with pdfplumber."""

    extraction_method = "pdf_reader_v1"

    def __init__(
        self,
        settings: Optional[ExtractionSettings] = None,
        backend: Optional[PDFLayoutBackend] = None,
    ) -> None:
        self.settings = settings or ExtractionSettings()
        self._backend_override = backend

    def _create_backend(self) -> PDFLayoutBackend:
        if self._backend_override is not None:
            return self._backend_override
        return PyMuPDFBackend(asset_max_bytes=self.settings.asset_max_bytes)

    def read(
        self,
        file_path: Path,
        asset_dir: Optional[Path] = None,
    ) -> ExtractedDocument:
        """Extract text blocks, tables, and assets from a PDF file page by page."""
        path = Path(file_path)
        if not path.is_file():
            raise InputNotFoundError(f"PDF file not found: {path}")

        file_hash = compute_file_sha256(path)
        source_id = make_source_id(file_hash)
        file_size = path.stat().st_size
        mime_type, _ = mimetypes.guess_type(path.name)

        warnings: list[ExtractionWarning] = []
        pypdf_meta: dict[str, Any] = {}
        try:
            pypdf_reader = PyPdfReader(str(path))
            if pypdf_reader.is_encrypted:
                raise EncryptedDocumentError(f"PDF is encrypted and cannot be read without a password: {path.name}")
            if pypdf_reader.metadata:
                pypdf_meta = {
                    str(k): str(v)
                    for k, v in pypdf_reader.metadata.items()
                    if v is not None
                }
        except EncryptedDocumentError:
            raise
        except Exception as exc:
            warnings.append(
                ExtractionWarning(
                    code="PDF_METADATA_PRECHECK_WARNING",
                    severity="info",
                    message=f"pypdf precheck raised non-fatal error: {exc}",
                )
            )

        backend = self._create_backend()
        try:
            backend.open(path)
        except EncryptedDocumentError:
            raise
        except Exception as exc:
            raise CorruptDocumentError(f"Unable to open PDF {path.name}: {exc}") from exc

        try:
            if backend.is_encrypted():
                raise EncryptedDocumentError(f"PDF is encrypted and requires credentials: {path.name}")
            total_pages = backend.page_count()
            if total_pages > self.settings.pdf_max_pages:
                raise ResourceLimitExceededError(
                    f"PDF has {total_pages} pages, exceeding pdf_max_pages={self.settings.pdf_max_pages}."
                )

            content_blocks: list[ContentBlock] = []
            tables: list[ExtractedTable] = []
            assets: list[ExtractedAsset] = []
            page_summaries: list[dict[str, Any]] = []

            plumber_doc = None
            try:
                plumber_doc = pdfplumber.open(str(path))
            except Exception as exc:
                warnings.append(
                    ExtractionWarning(
                        code="PDF_TABLE_ENGINE_OPEN_FAILED",
                        severity="warning",
                        message=f"pdfplumber could not open document for table extraction: {exc}",
                        recommended_action="Verify PDF cross-reference table integrity.",
                    )
                )

            try:
                for page_idx in range(total_pages):
                    page_num = page_idx + 1
                    try:
                        page_blocks, page_tables, page_assets, page_warns, page_info = self._process_page(
                            source_id=source_id,
                            page_idx=page_idx,
                            backend=backend,
                            plumber_doc=plumber_doc,
                            asset_dir=asset_dir,
                        )
                        content_blocks.extend(page_blocks)
                        tables.extend(page_tables)
                        assets.extend(page_assets)
                        warnings.extend(page_warns)
                        page_summaries.append(page_info)
                    except Exception as exc:
                        err_loc = SourceLocation(
                            page_number=page_num,
                            coordinate_system=CANONICAL_COORDINATE_SYSTEM,
                        )
                        fail_warn = ExtractionWarning(
                            code="PDF_PAGE_EXTRACTION_FAILED",
                            severity="error",
                            message=f"Extraction failed on page {page_num}: {exc}",
                            source_location=err_loc,
                            recoverable=True,
                            recommended_action="Inspect page stream for corruption or malformed objects.",
                        )
                        warnings.append(fail_warn)
                        page_summaries.append(
                            {
                                "page_number": page_num,
                                "status": PageStatus.EXTRACTION_FAILED.value,
                                "non_whitespace_chars": 0,
                                "text_block_count": 0,
                                "table_count": 0,
                                "image_count": 0,
                                "drawing_count": 0,
                                "combined_image_coverage": 0.0,
                                "largest_image_coverage": 0.0,
                                "error": str(exc),
                            }
                        )
            finally:
                if plumber_doc is not None:
                    plumber_doc.close()
        finally:
            backend.close()

        doc_status = self._determine_document_status(total_pages, page_summaries, warnings)
        status_counts: dict[str, int] = {}
        for info in page_summaries:
            st = info["status"]
            status_counts[st] = status_counts.get(st, 0) + 1

        suspected_scanned_pages = [
            p["page_number"] for p in page_summaries if p["status"] == PageStatus.SUSPECTED_SCANNED.value
        ]
        empty_pages = [p["page_number"] for p in page_summaries if p["status"] == PageStatus.EMPTY.value]
        failed_pages = [
            p["page_number"] for p in page_summaries if p["status"] == PageStatus.EXTRACTION_FAILED.value
        ]
        total_cells = sum(len(tbl.cells) for tbl in tables)

        metadata = DocumentMetadata(
            source_id=source_id,
            file_name=path.name,
            file_type="pdf",
            file_extension=path.suffix.lower() or ".pdf",
            file_size_bytes=file_size,
            file_hash=file_hash,
            mime_type=mime_type or "application/pdf",
            extraction_status=doc_status,
            extraction_timestamp=datetime.now(timezone.utc).isoformat(),
            page_count=total_pages,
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
                "text_extraction": True,
                "table_extraction": True,
                "cell_provenance": True,
                "coordinates": True,
                "images": True,
                "vector_graphics_detection": True,
                "ocr_performed": False,
                "layout_backend": getattr(backend, "backend_name", "custom"),
                "table_engine": "pdfplumber",
                "pypdf_metadata": pypdf_meta,
            },
            extraction_summary={
                "page_count": total_pages,
                "page_status_counts": status_counts,
                "pages": page_summaries,
                "suspected_scanned_pages": suspected_scanned_pages,
                "requires_ocr_pages": suspected_scanned_pages,
                "empty_pages": empty_pages,
                "failed_pages": failed_pages,
                "block_count": len(content_blocks),
                "table_count": len(tables),
                "cell_count": total_cells,
                "asset_count": len(assets),
                "warning_count": len(warnings),
            },
            warnings=warnings,
        )

    def _process_page(
        self,
        source_id: str,
        page_idx: int,
        backend: PDFLayoutBackend,
        plumber_doc: Any,
        asset_dir: Optional[Path],
    ) -> tuple[
        list[ContentBlock],
        list[ExtractedTable],
        list[ExtractedAsset],
        list[ExtractionWarning],
        dict[str, Any],
    ]:
        geometry = backend.get_page_geometry(page_idx)
        page_num = geometry.page_number
        raw_text_blocks = backend.extract_text_blocks(page_idx)
        images = backend.extract_images(page_idx, asset_dir)
        drawings = backend.extract_drawings(page_idx)

        page_warnings: list[ExtractionWarning] = []
        blocks: list[ContentBlock] = []

        for seq, raw_blk in enumerate(raw_text_blocks):
            loc = SourceLocation(
                page_number=page_num,
                bounding_box=raw_blk.bounding_box,
                coordinate_system=CANONICAL_COORDINATE_SYSTEM,
                page_width=geometry.width,
                page_height=geometry.height,
                page_rotation=geometry.rotation,
            )
            blk_id = make_block_id(source_id, BlockType.TEXT.value, loc, seq)
            blk_warns: list[ExtractionWarning] = []
            if raw_blk.is_zero_area:
                zero_warn = ExtractionWarning(
                    code="PDF_ZERO_AREA_BBOX",
                    severity="warning",
                    message=f"Text block {blk_id} on page {page_num} has zero-area bounding box.",
                    source_location=loc,
                    affected_item_id=blk_id,
                )
                blk_warns.append(zero_warn)
                page_warnings.append(zero_warn)

            blocks.append(
                ContentBlock(
                    block_id=blk_id,
                    block_type=BlockType.TEXT,
                    content=raw_blk.text,
                    source_location=loc,
                    extraction_method=f"{getattr(backend, 'backend_name', 'backend')}_text_dict",
                    confidence=Confidence.HIGH,
                    warnings=blk_warns,
                )
            )

        extracted_tables: list[ExtractedTable] = []
        if plumber_doc is not None and page_idx < len(plumber_doc.pages):
            plumber_page = plumber_doc.pages[page_idx]
            extracted_tables, tbl_warns = self._extract_page_tables(
                source_id=source_id,
                geometry=geometry,
                plumber_page=plumber_page,
            )
            page_warnings.extend(tbl_warns)

        # Link text blocks that materially overlap extracted table bboxes without discarding text.
        for blk in blocks:
            blk_bbox = blk.source_location.bounding_box
            if blk_bbox is None or bbox_area(blk_bbox) <= 0.0:
                continue
            for tbl in extracted_tables:
                tbl_bbox = tbl.source_location.bounding_box
                if tbl_bbox is None or bbox_area(tbl_bbox) <= 0.0:
                    continue
                overlap_ratio = intersection_over_block_area(blk_bbox, tbl_bbox)
                if overlap_ratio >= self.settings.pdf_table_overlap_threshold:
                    blk.overlaps_table_ids.append(tbl.table_id)
                    tbl.overlapping_block_ids.append(blk.block_id)
                    overlap_warn = ExtractionWarning(
                        code="PDF_TEXT_TABLE_OVERLAP",
                        severity="info",
                        message=(
                            f"Text block overlaps table {tbl.table_id} by {overlap_ratio:.0%}; "
                            "both retained for provenance."
                        ),
                        source_location=blk.source_location,
                        affected_item_id=blk.block_id,
                    )
                    blk.warnings.append(overlap_warn)
                    page_warnings.append(overlap_warn)

        page_assets: list[ExtractedAsset] = []
        for img in images:
            loc = SourceLocation(
                page_number=page_num,
                bounding_box=img.bounding_box,
                coordinate_system=CANONICAL_COORDINATE_SYSTEM,
                page_width=geometry.width,
                page_height=geometry.height,
                page_rotation=geometry.rotation,
            )
            asset_ref = f"img_{img.image_index}_xref_{img.xref}"
            asset_id = make_asset_id(source_id, loc, asset_ref)
            asset_mime = f"image/{img.image_ext}" if img.image_ext else None
            page_assets.append(
                ExtractedAsset(
                    asset_id=asset_id,
                    asset_type="raster_image",
                    original_filename=img.saved_filename,
                    relative_file_path=img.saved_relative_path,
                    mime_type=asset_mime,
                    source_location=loc,
                    extraction_method=f"{getattr(backend, 'backend_name', 'backend')}_image",
                    metadata={
                        "xref": img.xref,
                        "pixel_width": img.pixel_width,
                        "pixel_height": img.pixel_height,
                        "colorspace": img.colorspace,
                        "bits_per_component": img.bits_per_component,
                        "skipped_reason": img.skipped_reason,
                    },
                    file_hash=img.file_hash,
                    size_bytes=img.size_bytes,
                )
            )
            if img.skipped_reason == "asset_max_bytes limit exceeded":
                page_warnings.append(
                    ExtractionWarning(
                        code="RESOURCE_LIMIT_EXCEEDED",
                        severity="warning",
                        message=f"Image asset on page {page_num} skipped because asset_max_bytes was exceeded.",
                        source_location=loc,
                        affected_item_id=asset_id,
                    )
                )

        # Classify page status using text, raster coverage, and drawing evidence.
        non_ws_chars = sum(len("".join(b.content.split())) for b in blocks if isinstance(b.content, str))
        img_boxes = [img.bounding_box for img in images if img.bounding_box is not None]
        combined_img_cov = union_bbox_area_fraction(img_boxes, geometry.width, geometry.height)
        page_area = max(1e-9, geometry.width * geometry.height)
        largest_img_cov = max(
            (min(1.0, bbox_area(b) / page_area) for b in img_boxes),
            default=0.0,
        )

        page_status = self._classify_page_status(
            non_ws_chars=non_ws_chars,
            image_count=len(images),
            combined_img_cov=combined_img_cov,
            largest_img_cov=largest_img_cov,
            drawing_count=len(drawings),
            images_have_page_raster=any(
                (img.pixel_width or 0) >= 200 and (img.pixel_height or 0) >= 200 for img in images
            ),
        )

        page_loc = SourceLocation(
            page_number=page_num,
            coordinate_system=CANONICAL_COORDINATE_SYSTEM,
            page_width=geometry.width,
            page_height=geometry.height,
            page_rotation=geometry.rotation,
        )
        if page_status == PageStatus.SUSPECTED_SCANNED:
            page_warnings.append(
                ExtractionWarning(
                    code="PDF_SUSPECTED_SCANNED_PAGE",
                    severity="warning",
                    message=(
                        f"Page {page_num} has {non_ws_chars} non-whitespace text chars and "
                        f"raster coverage combined={combined_img_cov:.0%}, largest={largest_img_cov:.0%}. "
                        "OCR is not performed in Component 01."
                    ),
                    source_location=page_loc,
                    recommended_action="Route page to OCR pipeline in a later component.",
                )
            )
        elif page_status == PageStatus.LOW_TEXT_WITH_IMAGES:
            page_warnings.append(
                ExtractionWarning(
                    code="PDF_LOW_TEXT_WITH_IMAGES",
                    severity="info",
                    message=(
                        f"Page {page_num} contains limited text ({non_ws_chars} chars) alongside images "
                        f"(combined coverage={combined_img_cov:.0%})."
                    ),
                    source_location=page_loc,
                    recommended_action="Review page visually to confirm whether OCR is required.",
                )
            )

        page_info = {
            "page_number": page_num,
            "status": page_status.value,
            "width": geometry.width,
            "height": geometry.height,
            "rotation": geometry.rotation,
            "cropbox": list(geometry.cropbox),
            "non_whitespace_chars": non_ws_chars,
            "text_block_count": len(blocks),
            "table_count": len(extracted_tables),
            "image_count": len(images),
            "drawing_count": len(drawings),
            "combined_image_coverage": round(combined_img_cov, 4),
            "largest_image_coverage": round(largest_img_cov, 4),
        }
        return blocks, extracted_tables, page_assets, page_warnings, page_info

    def _classify_page_status(
        self,
        non_ws_chars: int,
        image_count: int,
        combined_img_cov: float,
        largest_img_cov: float,
        drawing_count: int,
        images_have_page_raster: bool,
    ) -> PageStatus:
        min_chars = self.settings.pdf_min_meaningful_text_chars
        if non_ws_chars >= min_chars:
            return PageStatus.TEXT_EXTRACTED

        if image_count > 0:
            high_coverage = (
                combined_img_cov >= self.settings.pdf_suspected_scan_combined_image_coverage
                or largest_img_cov >= self.settings.pdf_suspected_scan_largest_image_coverage
            )
            if high_coverage and images_have_page_raster:
                return PageStatus.SUSPECTED_SCANNED
            return PageStatus.LOW_TEXT_WITH_IMAGES

        if drawing_count > 0:
            return PageStatus.GRAPHICS_ONLY

        if non_ws_chars > 0:
            return PageStatus.TEXT_EXTRACTED

        return PageStatus.EMPTY

    def _extract_page_tables(
        self,
        source_id: str,
        geometry: PDFPageGeometry,
        plumber_page: Any,
    ) -> tuple[list[ExtractedTable], list[ExtractionWarning]]:
        """Run line-based and text-alignment table strategies, comparing and deduplicating candidates."""
        warnings: list[ExtractionWarning] = []
        line_candidates = self._run_plumber_strategy(
            plumber_page=plumber_page,
            geometry=geometry,
            strategy_name="pdfplumber_lines",
            table_settings={"vertical_strategy": "lines", "horizontal_strategy": "lines"},
            confidence=Confidence.HIGH,
        )
        text_candidates = self._run_plumber_strategy(
            plumber_page=plumber_page,
            geometry=geometry,
            strategy_name="pdfplumber_text",
            table_settings={"vertical_strategy": "text", "horizontal_strategy": "text"},
            confidence=Confidence.MEDIUM,
        )

        # Start with all line-based candidates, then compare against text-alignment candidates.
        accepted: list[_TableCandidate] = list(line_candidates)
        for text_cand in text_candidates:
            matched_line: Optional[_TableCandidate] = None
            best_iou = 0.0
            for line_cand in line_candidates:
                iou = intersection_over_union(text_cand.bbox, line_cand.bbox)
                if iou > best_iou:
                    best_iou = iou
                    matched_line = line_cand

            if matched_line is not None and best_iou >= self.settings.pdf_table_candidate_iou_threshold:
                sim = _cell_matrix_similarity(matched_line.rows, text_cand.rows)
                if sim < 0.75:
                    warnings.append(
                        ExtractionWarning(
                            code="PDF_TABLE_CANDIDATE_CONFLICT",
                            severity="warning",
                            message=(
                                f"Page {geometry.page_number}: line-based and text-based table strategies "
                                f"overlapped (IoU={best_iou:.2f}) but produced differing cell matrices "
                                f"(similarity={sim:.2f}); keeping line-based candidate."
                            ),
                            source_location=SourceLocation(
                                page_number=geometry.page_number,
                                bounding_box=matched_line.bbox,
                                coordinate_system=CANONICAL_COORDINATE_SYSTEM,
                                page_width=geometry.width,
                                page_height=geometry.height,
                                page_rotation=geometry.rotation,
                            ),
                            recommended_action="Verify extracted columns/rows against original PDF table.",
                        )
                    )
                continue

            # Partial overlap below deduplication threshold -> record conflict if overlapping materially
            if matched_line is not None and best_iou > 0.25:
                warnings.append(
                    ExtractionWarning(
                        code="PDF_TABLE_CANDIDATE_CONFLICT",
                        severity="warning",
                        message=(
                            f"Page {geometry.page_number}: text-alignment table candidate partially overlaps "
                            f"line-based table (IoU={best_iou:.2f}); retaining line-based candidate."
                        ),
                        source_location=SourceLocation(
                            page_number=geometry.page_number,
                            bounding_box=text_cand.bbox,
                            coordinate_system=CANONICAL_COORDINATE_SYSTEM,
                            page_width=geometry.width,
                            page_height=geometry.height,
                            page_rotation=geometry.rotation,
                        ),
                    )
                )
                continue

            # Accept text-alignment table in uncovered region if it has meaningful multi-column rows.
            if len(text_cand.rows) >= 2 and max((len(r) for r in text_cand.rows), default=0) >= 2:
                if _non_empty_cell_count(text_cand.rows) >= 2:
                    accepted.append(text_cand)

        tables: list[ExtractedTable] = []
        for seq, cand in enumerate(accepted):
            tbl_loc = SourceLocation(
                page_number=geometry.page_number,
                bounding_box=cand.bbox,
                coordinate_system=CANONICAL_COORDINATE_SYSTEM,
                page_width=geometry.width,
                page_height=geometry.height,
                page_rotation=geometry.rotation,
            )
            table_id = make_table_id(source_id, tbl_loc, cand.strategy, seq)

            headers: Optional[list[Any]] = None
            data_rows = cand.rows
            row_offset = 0
            if cand.rows and _is_meaningful_header_row(cand.rows[0]) and len(cand.rows) > 1:
                headers = list(cand.rows[0])
                data_rows = cand.rows[1:]
                row_offset = 1

            col_count = max((len(r) for r in cand.rows), default=0)
            cells: list[ExtractedCell] = []
            tbl_warnings: list[ExtractionWarning] = []
            missing_bbox_warned = False

            for r_idx, row in enumerate(data_rows):
                source_row_idx = r_idx + row_offset
                for c_idx, val in enumerate(row):
                    cell_bbox: Optional[BoundingBox] = None
                    if source_row_idx < len(cand.cell_bboxes) and c_idx < len(cand.cell_bboxes[source_row_idx]):
                        cell_bbox = cand.cell_bboxes[source_row_idx][c_idx]

                    cell_loc = SourceLocation(
                        page_number=geometry.page_number,
                        bounding_box=cell_bbox,
                        coordinate_system=CANONICAL_COORDINATE_SYSTEM,
                        page_width=geometry.width,
                        page_height=geometry.height,
                        page_rotation=geometry.rotation,
                        row_number=r_idx + 1,
                        column_index=c_idx,
                    )
                    cell_id = make_cell_id(table_id, r_idx, c_idx, cell_loc)
                    cell_warns: list[ExtractionWarning] = []
                    if cell_bbox is None:
                        bbox_warn = ExtractionWarning(
                            code="PDF_CELL_BBOX_UNAVAILABLE",
                            severity="info",
                            message="pdfplumber did not expose exact cell coordinates; bounding_box left as None.",
                            source_location=cell_loc,
                            affected_item_id=cell_id,
                        )
                        cell_warns.append(bbox_warn)
                        if not missing_bbox_warned:
                            tbl_warnings.append(bbox_warn)
                            warnings.append(bbox_warn)
                            missing_bbox_warned = True

                    cells.append(
                        ExtractedCell(
                            cell_id=cell_id,
                            table_id=table_id,
                            row_index=r_idx,
                            column_index=c_idx,
                            value="" if val is None else str(val),
                            source_location=cell_loc,
                            bounding_box=cell_bbox,
                            data_type="string",
                            extraction_method=cand.strategy,
                            confidence=cand.confidence,
                            warnings=cell_warns,
                        )
                    )

            tables.append(
                ExtractedTable(
                    table_id=table_id,
                    headers=headers,
                    rows=[[("" if v is None else str(v)) for v in row] for row in data_rows],
                    cells=cells,
                    row_count=len(data_rows),
                    column_count=col_count,
                    source_location=tbl_loc,
                    extraction_method=cand.strategy,
                    confidence=cand.confidence,
                    candidate_strategy=cand.strategy,
                    extraction_warnings=tbl_warnings,
                )
            )

        return tables, warnings

    def _run_plumber_strategy(
        self,
        plumber_page: Any,
        geometry: PDFPageGeometry,
        strategy_name: str,
        table_settings: dict[str, Any],
        confidence: Confidence,
    ) -> list[_TableCandidate]:
        candidates: list[_TableCandidate] = []
        try:
            found_tables = plumber_page.find_tables(table_settings=table_settings) or []
        except Exception:
            return candidates

        cropbox = geometry.cropbox
        for tbl in found_tables:
            raw_bbox = getattr(tbl, "bbox", None)
            if not raw_bbox or len(raw_bbox) != 4:
                continue
            canon_bbox = from_pdfplumber_bbox(raw_bbox, cropbox_bbox=cropbox)
            canon_bbox, is_zero = validate_bbox(
                canon_bbox,
                page_width=geometry.width,
                page_height=geometry.height,
                clamp_to_page=True,
            )
            if is_zero:
                continue

            extracted_rows = tbl.extract() or []
            if not extracted_rows:
                continue

            # Extract real per-cell bounding boxes exposed by pdfplumber rows/cells if available.
            cell_bboxes: list[list[Optional[BoundingBox]]] = []
            tbl_rows = getattr(tbl, "rows", None)
            if tbl_rows and len(tbl_rows) == len(extracted_rows):
                for row_obj in tbl_rows:
                    row_boxes: list[Optional[BoundingBox]] = []
                    for raw_cell in getattr(row_obj, "cells", []):
                        if raw_cell is not None and len(raw_cell) == 4:
                            cb = from_pdfplumber_bbox(raw_cell, cropbox_bbox=cropbox)
                            cb, cb_zero = validate_bbox(
                                cb,
                                page_width=geometry.width,
                                page_height=geometry.height,
                                clamp_to_page=True,
                            )
                            row_boxes.append(None if cb_zero else cb)
                        else:
                            row_boxes.append(None)
                    cell_bboxes.append(row_boxes)
            else:
                cell_bboxes = [[None for _ in row] for row in extracted_rows]

            candidates.append(
                _TableCandidate(
                    strategy=strategy_name,
                    bbox=canon_bbox,
                    rows=extracted_rows,
                    cell_bboxes=cell_bboxes,
                    confidence=confidence,
                )
            )
        return candidates

    def _determine_document_status(
        self,
        total_pages: int,
        page_summaries: list[dict[str, Any]],
        warnings: list[ExtractionWarning],
    ) -> ExtractionStatus:
        if total_pages == 0:
            return ExtractionStatus.EMPTY

        statuses = [p["status"] for p in page_summaries]
        if all(s == PageStatus.EXTRACTION_FAILED.value for s in statuses):
            return ExtractionStatus.FAILED

        if all(s == PageStatus.EMPTY.value for s in statuses):
            return ExtractionStatus.EMPTY

        meaningful_statuses = [s for s in statuses if s != PageStatus.EMPTY.value]
        if meaningful_statuses and all(s == PageStatus.SUSPECTED_SCANNED.value for s in meaningful_statuses):
            return ExtractionStatus.REQUIRES_OCR

        uncertain_page_states = {
            PageStatus.EXTRACTION_FAILED.value,
            PageStatus.SUSPECTED_SCANNED.value,
            PageStatus.LOW_TEXT_WITH_IMAGES.value,
        }
        if any(s in uncertain_page_states for s in statuses):
            return ExtractionStatus.PARTIAL

        if any(w.severity in ("warning", "error") for w in warnings):
            return ExtractionStatus.PARTIAL

        return ExtractionStatus.SUCCESS
