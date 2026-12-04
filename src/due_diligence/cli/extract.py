"""Command-line entrypoint for Component 01 multi-format document extraction."""

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Optional, Sequence

from pydantic import ValidationError

from due_diligence.config.settings import ExtractionSettings
from due_diligence.extraction.exceptions import (
    ConfigurationOrGateError,
    ExtractionError,
    InputNotFoundError,
    ResourceLimitExceededError,
    UnsupportedFormatError,
)
from due_diligence.extraction.extraction_service import ExtractionService
from due_diligence.extraction.provenance import compute_file_sha256, short_id
from due_diligence.extraction.schemas import ExtractedDocument, ExtractionStatus

EXIT_SUCCESS = 0
EXIT_PARTIAL_OR_WARNING = 1
EXIT_FAILED = 2
EXIT_UNSUPPORTED = 3
EXIT_NOT_FOUND = 4
EXIT_RESOURCE_LIMIT = 5
EXIT_CONFIG_OR_GATE = 6


def _resolve_output_dir(base_dir: Path, input_path: Path, source_hash: str) -> Path:
    """Resolve deterministic output directory with collision handling across different files."""
    base_dir.mkdir(parents=True, exist_ok=True)
    existing_doc = base_dir / "extracted_document.json"
    if not existing_doc.exists():
        return base_dir

    try:
        payload = json.loads(existing_doc.read_text(encoding="utf-8"))
        existing_hash = payload.get("metadata", {}).get("file_hash")
        if existing_hash == source_hash:
            return base_dir
    except Exception:
        pass

    safe_stem = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in input_path.stem)
    candidate = base_dir / f"{safe_stem}_{source_hash[:8]}"
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


def _format_cell_location(loc: Any) -> str:
    parts: list[str] = []
    if loc.page_number is not None:
        parts.append(f"p.{loc.page_number}")
    if loc.sheet_name is not None:
        parts.append(loc.cell_reference or loc.sheet_name)
    elif loc.row_number is not None:
        col_part = f"c.{loc.column_index}" if loc.column_index is not None else ""
        parts.append(f"r.{loc.row_number}{(' ' + col_part) if col_part else ''}")
    if loc.bounding_box is not None:
        bb = loc.bounding_box
        parts.append(f"bbox=({bb.x0:.1f},{bb.y0:.1f},{bb.x1:.1f},{bb.y1:.1f})")
    return ", ".join(parts) if parts else "n/a"


def render_extraction_preview(doc: ExtractedDocument) -> str:
    """Render a human-readable Markdown preview of an ExtractedDocument."""
    meta = doc.metadata
    lines: list[str] = [
        f"# Extraction Preview: {meta.file_name}",
        "",
        "## Document Metadata",
        f"- **Schema Version**: `{doc.schema_version}`",
        f"- **Engine Version**: `{doc.extraction_engine_version}`",
        f"- **Extraction Status**: `{meta.extraction_status.value}`",
        f"- **Source ID**: `{meta.source_id}`",
        f"- **File Type**: `{meta.file_type}` (`{meta.file_extension}`)",
        f"- **File Size (bytes)**: {meta.file_size_bytes}",
        f"- **SHA-256**: `{meta.file_hash}`",
        f"- **MIME Type**: `{meta.mime_type}`",
        f"- **Timestamp (UTC)**: `{meta.extraction_timestamp}`",
    ]
    if meta.page_count is not None:
        lines.append(f"- **Page Count**: {meta.page_count}")
    if meta.sheet_count is not None:
        lines.append(f"- **Sheet Count**: {meta.sheet_count}")
    if meta.row_count is not None:
        lines.append(f"- **Row Count**: {meta.row_count}")

    if doc.source_representation is not None:
        sr = doc.source_representation
        lines.extend(
            [
                "",
                "## Source Representation",
                f"- **Encoding**: `{sr.encoding}` (confidence={sr.encoding_confidence})",
                f"- **BOM Present**: {sr.bom_present} (`{sr.bom_type}`)",
                f"- **Newline Styles**: {sr.newline_styles}",
                f"- **Decoded Text SHA-256**: `{sr.decoded_text_sha256}`",
            ]
        )
        if sr.parser_dialect is not None:
            lines.append(f"- **Parser Dialect**: `{json.dumps(sr.parser_dialect)}`")

    lines.extend(["", "## Content Blocks"])
    if not doc.content_blocks:
        lines.append("_No content blocks extracted._")
    else:
        grouped: dict[str, list[Any]] = {}
        for blk in doc.content_blocks:
            loc = blk.source_location
            if loc.page_number is not None:
                group_key = f"Page {loc.page_number}"
            elif loc.sheet_name is not None:
                group_key = f"Sheet {loc.sheet_name}"
            elif loc.start_line is not None:
                group_key = f"Lines {loc.start_line}-{loc.end_line}"
            else:
                group_key = "General"
            grouped.setdefault(group_key, []).append(blk)

        for group_key, blks in grouped.items():
            lines.append(f"### {group_key}")
            for blk in blks[:25]:
                preview_text = (
                    blk.content if isinstance(blk.content, str) else json.dumps(blk.content)
                )
                snippet = preview_text.replace("\r", "\\r").replace("\n", "\\n")
                if len(snippet) > 180:
                    snippet = snippet[:177] + "..."
                lines.append(
                    f"- `{short_id(blk.block_id)}` [{blk.block_type.value}] "
                    f"({blk.extraction_method}, conf={blk.confidence.value}): `{snippet}`"
                )
            if len(blks) > 25:
                lines.append(f"- _... {len(blks) - 25} additional block(s) omitted from preview._")

    lines.extend(["", "## Extracted Tables"])
    if not doc.tables:
        lines.append("_No tables extracted._")
    else:
        for idx, tbl in enumerate(doc.tables, start=1):
            loc_label = tbl.source_location.cell_range or (
                f"Page {tbl.source_location.page_number}"
                if tbl.source_location.page_number is not None
                else "Table"
            )
            lines.extend(
                [
                    f"### Table {idx}: `{short_id(tbl.table_id)}` ({loc_label})",
                    f"- **Dimensions**: {tbl.row_count} data row(s) x {tbl.column_count} column(s)",
                    f"- **Strategy / Method**: `{tbl.candidate_strategy}` / `{tbl.extraction_method}`",
                    f"- **Confidence**: `{tbl.confidence.value}`",
                    "",
                ]
            )
            preview_headers = tbl.headers or [f"Col {i}" for i in range(tbl.column_count)]
            if preview_headers:
                escaped_headers = [str(h).replace("|", "\\|").replace("\n", " ") for h in preview_headers]
                lines.append("| " + " | ".join(escaped_headers) + " |")
                lines.append("| " + " | ".join("---" for _ in escaped_headers) + " |")
                for row in tbl.rows[:10]:
                    padded = list(row) + [""] * max(0, len(escaped_headers) - len(row))
                    escaped_row = [
                        ("" if v is None else str(v)).replace("|", "\\|").replace("\n", " ")
                        for v in padded[: len(escaped_headers)]
                    ]
                    lines.append("| " + " | ".join(escaped_row) + " |")
                if len(tbl.rows) > 10:
                    lines.append(f"_({len(tbl.rows) - 10} additional row(s) omitted from preview)_")
                lines.append("")

            if tbl.cells:
                lines.append("#### Representative Cell Provenance")
                for cell in tbl.cells[:5]:
                    lines.append(
                        f"- `{short_id(cell.cell_id)}` row={cell.row_index}, col={cell.column_index}, "
                        f"val=`{cell.value}`, formula=`{cell.formula}`, "
                        f"cached=`{cell.cached_value}`, fmt=`{cell.number_format}`, "
                        f"loc=({_format_cell_location(cell.source_location)})"
                    )
                lines.append("")

    lines.extend(["", "## Extracted Assets"])
    if not doc.assets:
        lines.append("_No binary assets extracted._")
    else:
        for ast in doc.assets:
            lines.append(
                f"- `{short_id(ast.asset_id)}` [{ast.asset_type}] path=`{ast.relative_file_path}` "
                f"mime=`{ast.mime_type}` size={ast.size_bytes} hash=`{ast.file_hash}`"
            )

    lines.extend(["", "## Extraction Warnings"])
    if not doc.warnings:
        lines.append("_No warnings recorded._")
    else:
        for warn in doc.warnings:
            lines.append(
                f"- **[{warn.severity.upper()}] `{warn.code}`**: {warn.message}"
            )

    return "\n".join(lines) + "\n"


def build_extraction_report(doc: ExtractedDocument, duration_seconds: float) -> dict[str, Any]:
    """Build structured extraction_report.json payload."""
    summary = doc.extraction_summary or {}
    meta = doc.metadata
    total_cells = sum(len(t.cells) for t in doc.tables)
    warning_dicts = [w.model_dump(mode="json") for w in doc.warnings]
    error_dicts = [w for w in warning_dicts if w.get("severity") == "error"]

    unsupported_features: list[str] = []
    if meta.file_type == "pdf":
        unsupported_features.append("ocr_not_performed")
    if meta.file_type == "xls":
        unsupported_features.extend(["raw_formulas", "embedded_images", "chart_definitions"])
    if doc.capabilities.get("mode") == "xlsx_streaming":
        unsupported_features.extend(["images", "charts_metadata", "merged_cells", "full_region_analysis"])

    return {
        "schema_version": doc.schema_version,
        "extraction_engine_version": doc.extraction_engine_version,
        "source_id": meta.source_id,
        "original_filename": meta.file_name,
        "file_type": meta.file_type,
        "file_hash": meta.file_hash,
        "file_size_bytes": meta.file_size_bytes,
        "page_count": meta.page_count,
        "sheet_count": meta.sheet_count,
        "row_count": meta.row_count,
        "content_block_count": len(doc.content_blocks),
        "table_count": len(doc.tables),
        "cell_count": total_cells,
        "asset_count": len(doc.assets),
        "empty_page_count": len(summary.get("empty_pages", [])),
        "pages_suspected_scanned": summary.get("suspected_scanned_pages", []),
        "pages_requiring_ocr": summary.get("requires_ocr_pages", []),
        "warning_count": len(warning_dicts),
        "parsing_warnings": warning_dicts,
        "extraction_errors": error_dicts,
        "processing_status": meta.extraction_status.value,
        "capabilities": doc.capabilities,
        "unsupported_features": unsupported_features,
        "duration_seconds": round(duration_seconds, 4),
    }


def write_extraction_outputs(
    doc: ExtractedDocument,
    output_dir: Path,
    duration_seconds: float,
) -> dict[str, Path]:
    """Write extracted_document.json, extraction_preview.md, and extraction_report.json."""
    output_dir.mkdir(parents=True, exist_ok=True)
    doc_path = output_dir / "extracted_document.json"
    preview_path = output_dir / "extraction_preview.md"
    report_path = output_dir / "extraction_report.json"

    doc_path.write_text(doc.model_dump_json(indent=2), encoding="utf-8")
    preview_path.write_text(render_extraction_preview(doc), encoding="utf-8")
    report_payload = build_extraction_report(doc, duration_seconds=duration_seconds)
    report_path.write_text(json.dumps(report_payload, indent=2), encoding="utf-8")

    return {
        "extracted_document": doc_path,
        "extraction_preview": preview_path,
        "extraction_report": report_path,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="due_diligence.cli.extract",
        description="Component 01 Multi-Format Document Extraction Engine CLI",
    )
    parser.add_argument("--input", required=True, type=Path, help="Path to input document.")
    parser.add_argument("--output-dir", required=True, type=Path, help="Directory for output artifacts.")
    parser.add_argument(
        "--pdf-backend",
        default="pymupdf",
        help="PDF layout backend identifier (default: pymupdf).",
    )
    parser.add_argument(
        "--fail-on-warning",
        action="store_true",
        help="Return exit code 1 if any extraction warning is recorded.",
    )
    parser.add_argument(
        "--max-xlsx-cells",
        type=int,
        default=None,
        help="Override xlsx_hard_max_cells limit.",
    )
    parser.add_argument(
        "--max-pdf-pages",
        type=int,
        default=None,
        help="Override pdf_max_pages limit.",
    )
    parser.add_argument(
        "--no-assets",
        action="store_true",
        help="Disable writing extracted raster image assets to disk.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress console summary output.",
    )
    return parser


def run_cli(argv: Optional[Sequence[str]] = None) -> int:
    """Execute extraction CLI and return documented exit code."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    input_path: Path = args.input
    if not input_path.exists() or not input_path.is_file():
        if not args.quiet:
            print(f"Error: input file not found: {input_path}", file=sys.stderr)
        return EXIT_NOT_FOUND

    if args.pdf_backend != "pymupdf":
        if not args.quiet:
            print(f"Error: unsupported PDF backend '{args.pdf_backend}'.", file=sys.stderr)
        return EXIT_CONFIG_OR_GATE

    try:
        overrides: dict[str, Any] = {}
        if args.max_xlsx_cells is not None:
            overrides["xlsx_hard_max_cells"] = args.max_xlsx_cells
        if args.max_pdf_pages is not None:
            overrides["pdf_max_pages"] = args.max_pdf_pages
        settings = ExtractionSettings(**overrides)
    except ValidationError as exc:
        if not args.quiet:
            print(f"Configuration error: {exc}", file=sys.stderr)
        return EXIT_CONFIG_OR_GATE

    source_hash = compute_file_sha256(input_path)
    target_dir = _resolve_output_dir(args.output_dir, input_path, source_hash)
    asset_dir = None if args.no_assets else (target_dir / "assets")

    service = ExtractionService(settings=settings)
    start_time = time.perf_counter()
    try:
        doc = service.extract(input_path, asset_dir=asset_dir)
    except InputNotFoundError as exc:
        if not args.quiet:
            print(f"Input not found: {exc}", file=sys.stderr)
        return EXIT_NOT_FOUND
    except UnsupportedFormatError as exc:
        if not args.quiet:
            print(f"Unsupported format: {exc}", file=sys.stderr)
        return EXIT_UNSUPPORTED
    except ResourceLimitExceededError as exc:
        if not args.quiet:
            print(f"Resource limit exceeded: {exc}", file=sys.stderr)
        return EXIT_RESOURCE_LIMIT
    except ConfigurationOrGateError as exc:
        if not args.quiet:
            print(f"Configuration or licensing gate unresolved: {exc}", file=sys.stderr)
        return EXIT_CONFIG_OR_GATE
    except ExtractionError as exc:
        if not args.quiet:
            print(f"Extraction failed: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except Exception as exc:
        if not args.quiet:
            print(f"Unexpected extraction failure: {exc}", file=sys.stderr)
        return EXIT_FAILED

    duration = time.perf_counter() - start_time
    outputs = write_extraction_outputs(doc, target_dir, duration_seconds=duration)

    if not args.quiet:
        print(
            f"Extracted {input_path.name} -> status={doc.metadata.extraction_status.value}, "
            f"blocks={len(doc.content_blocks)}, tables={len(doc.tables)}, "
            f"assets={len(doc.assets)}, warnings={len(doc.warnings)} "
            f"({outputs['extracted_document']})"
        )

    if doc.metadata.extraction_status == ExtractionStatus.FAILED:
        return EXIT_FAILED
    if doc.metadata.extraction_status in (ExtractionStatus.PARTIAL, ExtractionStatus.REQUIRES_OCR):
        return EXIT_PARTIAL_OR_WARNING
    if any(w.severity in ("warning", "error") for w in doc.warnings):
        return EXIT_PARTIAL_OR_WARNING
    if args.fail_on_warning and doc.warnings:
        return EXIT_PARTIAL_OR_WARNING
    return EXIT_SUCCESS


def main() -> None:
    raise SystemExit(run_cli())


if __name__ == "__main__":
    main()
