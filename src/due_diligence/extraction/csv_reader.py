"""CSV document extraction reader using Python's standard csv module."""

import csv
import io
import mimetypes
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from due_diligence.config.settings import ExtractionSettings
from due_diligence.extraction.exceptions import InputNotFoundError
from due_diligence.extraction.provenance import (
    compute_file_sha256,
    make_cell_id,
    make_source_id,
    make_table_id,
)
from due_diligence.extraction.schemas import (
    Confidence,
    DocumentMetadata,
    ExtractedCell,
    ExtractedDocument,
    ExtractedTable,
    ExtractionStatus,
    ExtractionWarning,
    SourceLocation,
    SourceRepresentation,
)
from due_diligence.extraction.txt_reader import decode_text_bytes

CANDIDATE_DELIMITERS = [",", ";", "\t", "|"]


def _set_csv_field_limit(max_field_size: int) -> None:
    """Safely configure Python's csv field size limit within platform C-long bounds."""
    target = min(max_field_size, sys.maxsize)
    while target > 0:
        try:
            csv.field_size_limit(target)
            return
        except OverflowError:
            target //= 2


def _detect_csv_dialect(decoded_text: str) -> tuple[str, str, bool, Optional[str], str]:
    """Detect delimiter and quoting parameters across comma, semicolon, tab, and pipe."""
    sample = decoded_text[:16384]
    sniffer = csv.Sniffer()
    try:
        sniffed = sniffer.sniff(sample, delimiters="".join(CANDIDATE_DELIMITERS))
        return (
            sniffed.delimiter,
            sniffed.quotechar or '"',
            bool(sniffed.doublequote),
            sniffed.escapechar,
            "sniffer",
        )
    except csv.Error:
        pass

    # Fallback heuristic: score each candidate by consistency across non-empty sample lines.
    sample_lines = [line for line in sample.splitlines() if line.strip()][:20]
    best_delim = ","
    best_score = -1.0
    for delim in CANDIDATE_DELIMITERS:
        counts = [line.count(delim) for line in sample_lines]
        if not counts or max(counts) == 0:
            continue
        non_zero = sum(1 for c in counts if c > 0)
        avg = sum(counts) / len(counts)
        variance = sum((c - avg) ** 2 for c in counts) / len(counts)
        score = non_zero * 10.0 + avg - variance
        if score > best_score:
            best_score = score
            best_delim = delim

    return best_delim, '"', True, None, "heuristic_fallback"


def _parse_physical_records(
    decoded_text: str,
    delimiter: str,
    quotechar: str,
    doublequote: bool,
    escapechar: Optional[str],
) -> tuple[list[tuple[int, list[str]]], list[tuple[int, str, str]]]:
    """Parse CSV rows while tracking 1-based physical starting line numbers.

    Returns (parsed_rows_with_line_no, malformed_errors).
    Each entry in parsed_rows_with_line_no is (physical_start_line, row_values).
    """
    stream = io.StringIO(decoded_text, newline="")
    reader = csv.reader(
        stream,
        delimiter=delimiter,
        quotechar=quotechar,
        doublequote=doublequote,
        escapechar=escapechar,
        strict=True,
    )

    parsed_rows: list[tuple[int, list[str]]] = []
    malformed: list[tuple[int, str, str]] = []
    prev_line_num = 1

    while True:
        try:
            row = next(reader)
            # reader.line_num is the ending line number of the just-consumed record.
            start_line = prev_line_num
            prev_line_num = reader.line_num + 1
            parsed_rows.append((start_line, [str(cell) for cell in row]))
        except StopIteration:
            break
        except csv.Error as exc:
            err_line = max(prev_line_num, reader.line_num)
            malformed.append((err_line, str(exc), ""))
            break

    return parsed_rows, malformed


class CSVReader:
    """Extracts CSV/TSV/delimited text tables preserving string fidelity and provenance."""

    extraction_method = "csv_reader_v1"

    def __init__(self, settings: Optional[ExtractionSettings] = None) -> None:
        self.settings = settings or ExtractionSettings()

    def read(self, file_path: Path) -> ExtractedDocument:
        """Read a CSV file without mutating cell values, headers, or original bytes."""
        path = Path(file_path)
        if not path.is_file():
            raise InputNotFoundError(f"CSV file not found: {path}")

        _set_csv_field_limit(self.settings.csv_max_field_size)

        raw_bytes = path.read_bytes()
        file_hash = compute_file_sha256(path)
        source_id = make_source_id(file_hash)
        mime_type, _ = mimetypes.guess_type(path.name)

        source_rep, decode_warnings = decode_text_bytes(raw_bytes)
        warnings: list[ExtractionWarning] = []
        for warn in decode_warnings:
            if warn.code == "TXT_ENCODING_FALLBACK":
                warnings.append(
                    ExtractionWarning(
                        code="CSV_ENCODING_UNCERTAIN",
                        severity="warning",
                        message=warn.message,
                        recommended_action=warn.recommended_action,
                    )
                )
            else:
                warnings.append(warn)

        decoded_text = source_rep.decoded_text or ""
        if decoded_text.strip() == "":
            source_rep.parser_dialect = {
                "delimiter": None,
                "quotechar": None,
                "byte_for_byte_reconstructable": False,
            }
            metadata = DocumentMetadata(
                source_id=source_id,
                file_name=path.name,
                file_type="csv",
                file_extension=path.suffix.lower() or ".csv",
                file_size_bytes=path.stat().st_size,
                file_hash=file_hash,
                mime_type=mime_type or "text/csv",
                extraction_status=ExtractionStatus.EMPTY,
                extraction_timestamp=datetime.now(timezone.utc).isoformat(),
                row_count=0,
            )
            return ExtractedDocument(
                schema_version=self.settings.schema_version,
                extraction_engine_version=self.settings.extraction_engine_version,
                metadata=metadata,
                source_representation=source_rep,
                content_blocks=[],
                tables=[],
                assets=[],
                capabilities={
                    "text_extraction": False,
                    "table_extraction": True,
                    "cell_provenance": True,
                    "coordinates": False,
                    "encoding_metadata": True,
                    "raw_decoded_parsed_distinction": True,
                    "byte_for_byte_reconstructable": False,
                },
                extraction_summary={
                    "row_count": 0,
                    "table_count": 0,
                    "cell_count": 0,
                    "warning_count": len(warnings),
                },
                warnings=warnings,
            )

        delimiter, quotechar, doublequote, escapechar, dialect_strategy = _detect_csv_dialect(decoded_text)
        source_rep.parser_dialect = {
            "delimiter": delimiter,
            "quotechar": quotechar,
            "doublequote": doublequote,
            "escapechar": escapechar,
            "detection_strategy": dialect_strategy,
            "byte_for_byte_reconstructable": False,
        }

        parsed_rows, malformed_errors = _parse_physical_records(
            decoded_text,
            delimiter=delimiter,
            quotechar=quotechar,
            doublequote=doublequote,
            escapechar=escapechar,
        )

        for err_line, err_msg, _ in malformed_errors:
            warnings.append(
                ExtractionWarning(
                    code="CSV_MALFORMED_ROW",
                    severity="error",
                    message=f"CSV parsing stopped or failed near line {err_line}: {err_msg}",
                    source_location=SourceLocation(row_number=err_line),
                    recoverable=False,
                    recommended_action="Inspect quoting and delimiters around the reported line.",
                )
            )

        tables: list[ExtractedTable] = []
        total_cells = 0
        duplicate_header_map: dict[int, str] = {}

        if parsed_rows:
            _, original_headers = parsed_rows[0]
            data_records = parsed_rows[1:]
            header_count = len(original_headers)

            # Build unique internal references in metadata ONLY; never modify original_headers.
            seen_headers: dict[str, int] = {}
            duplicate_names: list[str] = []
            for col_idx, col_name in enumerate(original_headers):
                occurrence = seen_headers.get(col_name, 0) + 1
                seen_headers[col_name] = occurrence
                if occurrence == 1:
                    duplicate_header_map[col_idx] = col_name
                else:
                    duplicate_header_map[col_idx] = f"{col_name}__dup_{occurrence}"
                    if col_name not in duplicate_names:
                        duplicate_names.append(col_name)

            table_location = SourceLocation(
                start_row=1,
                end_row=parsed_rows[-1][0],
                start_column=0,
                end_column=max(len(r[1]) for r in parsed_rows) - 1,
            )
            table_id = make_table_id(source_id, table_location, dialect_strategy, 0)

            table_warnings: list[ExtractionWarning] = []
            if duplicate_names:
                dup_warn = ExtractionWarning(
                    code="CSV_DUPLICATE_HEADERS",
                    severity="warning",
                    message=f"Duplicate CSV header(s) preserved verbatim: {duplicate_names}.",
                    source_location=SourceLocation(row_number=1),
                    affected_item_id=table_id,
                    recommended_action="Reference columns by column_index or internal unique reference.",
                )
                warnings.append(dup_warn)
                table_warnings.append(dup_warn)

            cells: list[ExtractedCell] = []
            row_matrix: list[list[str]] = []
            max_cols = max(header_count, max((len(r[1]) for r in data_records), default=0))

            for logical_row_idx, (physical_line, row_values) in enumerate(data_records):
                row_matrix.append(list(row_values))
                if len(row_values) != header_count:
                    ragged_warn = ExtractionWarning(
                        code="CSV_RAGGED_ROW",
                        severity="warning",
                        message=(
                            f"Row at physical line {physical_line} has {len(row_values)} column(s), "
                            f"expected {header_count}."
                        ),
                        source_location=SourceLocation(row_number=physical_line),
                        affected_item_id=table_id,
                        recommended_action="Verify delimiter or unquoted separator in this row.",
                    )
                    warnings.append(ragged_warn)
                    table_warnings.append(ragged_warn)

                for col_idx, cell_val in enumerate(row_values):
                    orig_col = original_headers[col_idx] if col_idx < header_count else None
                    unique_col = duplicate_header_map.get(col_idx)
                    cell_loc = SourceLocation(
                        row_number=physical_line,
                        column_index=col_idx,
                        column_name=unique_col,
                        original_column_name=orig_col,
                    )
                    cell_id = make_cell_id(table_id, logical_row_idx, col_idx, cell_loc)
                    cells.append(
                        ExtractedCell(
                            cell_id=cell_id,
                            table_id=table_id,
                            row_index=logical_row_idx,
                            column_index=col_idx,
                            value=str(cell_val),
                            source_location=cell_loc,
                            bounding_box=None,
                            data_type="string",
                            extraction_method=self.extraction_method,
                            confidence=Confidence.HIGH if len(row_values) == header_count else Confidence.MEDIUM,
                        )
                    )

            total_cells = len(cells)
            tables.append(
                ExtractedTable(
                    table_id=table_id,
                    headers=list(original_headers),
                    rows=row_matrix,
                    cells=cells,
                    row_count=len(row_matrix),
                    column_count=max_cols,
                    source_location=table_location,
                    extraction_method=self.extraction_method,
                    confidence=Confidence.HIGH if not malformed_errors else Confidence.LOW,
                    candidate_strategy=dialect_strategy,
                    extraction_warnings=table_warnings,
                )
            )

        if malformed_errors and not parsed_rows:
            status = ExtractionStatus.FAILED
        elif malformed_errors or any(w.severity in ("warning", "error") for w in warnings):
            status = ExtractionStatus.PARTIAL
        elif not parsed_rows:
            status = ExtractionStatus.EMPTY
        else:
            status = ExtractionStatus.SUCCESS

        metadata = DocumentMetadata(
            source_id=source_id,
            file_name=path.name,
            file_type="csv",
            file_extension=path.suffix.lower() or ".csv",
            file_size_bytes=path.stat().st_size,
            file_hash=file_hash,
            mime_type=mime_type or "text/csv",
            extraction_status=status,
            extraction_timestamp=datetime.now(timezone.utc).isoformat(),
            row_count=len(parsed_rows),
        )

        return ExtractedDocument(
            schema_version=self.settings.schema_version,
            extraction_engine_version=self.settings.extraction_engine_version,
            metadata=metadata,
            source_representation=source_rep,
            content_blocks=[],
            tables=tables,
            assets=[],
            capabilities={
                "text_extraction": False,
                "table_extraction": True,
                "cell_provenance": True,
                "coordinates": False,
                "encoding_metadata": True,
                "raw_decoded_parsed_distinction": True,
                "byte_for_byte_reconstructable": False,
            },
            extraction_summary={
                "physical_record_count": len(parsed_rows),
                "data_row_count": max(0, len(parsed_rows) - 1),
                "table_count": len(tables),
                "cell_count": total_cells,
                "internal_column_references": {str(k): v for k, v in duplicate_header_map.items()},
                "warning_count": len(warnings),
            },
            warnings=warnings,
        )
