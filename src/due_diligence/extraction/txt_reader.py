"""Plain-text document extraction reader."""

import mimetypes
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from charset_normalizer import from_bytes

from due_diligence.config.settings import ExtractionSettings
from due_diligence.extraction.exceptions import InputNotFoundError
from due_diligence.extraction.provenance import (
    compute_file_sha256,
    compute_text_sha256,
    make_block_id,
    make_source_id,
)
from due_diligence.extraction.schemas import (
    BlockType,
    Confidence,
    ContentBlock,
    DocumentMetadata,
    ExtractedDocument,
    ExtractionStatus,
    ExtractionWarning,
    SourceLocation,
    SourceRepresentation,
)

BOM_SIGNATURES: list[tuple[bytes, str, str]] = [
    (b"\xef\xbb\xbf", "utf-8-sig", "UTF-8-BOM"),
    (b"\xff\xfe\x00\x00", "utf-32-le", "UTF-32-LE-BOM"),
    (b"\x00\x00\xfe\xff", "utf-32-be", "UTF-32-BE-BOM"),
    (b"\xff\xfe", "utf-16-le", "UTF-16-LE-BOM"),
    (b"\xfe\xff", "utf-16-be", "UTF-16-BE-BOM"),
]

_MARKDOWN_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+\S")
_NUMBERED_HEADING_RE = re.compile(r"^(?:\d+(?:\.\d+)*\.?\s+|[IVXLC]+\.\s+)[A-Z][^\n]{1,100}$")
_MULTI_SPACE_COL_RE = re.compile(r"\S+\s{2,}\S+")


def detect_newline_styles(text: str) -> list[str]:
    """Identify newline conventions present in decoded text without altering them."""
    styles: list[str] = []
    if "\r\n" in text:
        styles.append("CRLF")
    stripped_crlf = text.replace("\r\n", "")
    if "\n" in stripped_crlf:
        styles.append("LF")
    if "\r" in stripped_crlf:
        styles.append("CR")
    return styles


def decode_text_bytes(raw_bytes: bytes) -> tuple[SourceRepresentation, list[ExtractionWarning]]:
    """Decode raw bytes into text while preserving BOM, newline, and confidence metadata."""
    warnings: list[ExtractionWarning] = []
    if not raw_bytes:
        return (
            SourceRepresentation(
                encoding="utf-8",
                encoding_confidence=1.0,
                bom_present=False,
                bom_type=None,
                newline_styles=[],
                decoded_text="",
                decoded_text_sha256=compute_text_sha256(""),
                decoding_warnings=[],
            ),
            warnings,
        )

    for bom_bytes, codec, bom_label in BOM_SIGNATURES:
        if raw_bytes.startswith(bom_bytes):
            decoded = raw_bytes.decode(codec)
            rep = SourceRepresentation(
                encoding=codec,
                encoding_confidence=1.0,
                bom_present=True,
                bom_type=bom_label,
                newline_styles=detect_newline_styles(decoded),
                decoded_text=decoded,
                decoded_text_sha256=compute_text_sha256(decoded),
                decoding_warnings=[],
            )
            return rep, warnings

    # Strict UTF-8 check first so pure UTF-8 without BOM is never mislabelled.
    try:
        decoded = raw_bytes.decode("utf-8")
        rep = SourceRepresentation(
            encoding="utf-8",
            encoding_confidence=1.0,
            bom_present=False,
            bom_type=None,
            newline_styles=detect_newline_styles(decoded),
            decoded_text=decoded,
            decoded_text_sha256=compute_text_sha256(decoded),
            decoding_warnings=[],
        )
        return rep, warnings
    except UnicodeDecodeError:
        pass

    detection = from_bytes(raw_bytes).best()
    if detection is not None:
        encoding_name = detection.encoding
        confidence = float(max(0.0, min(1.0, 1.0 - detection.chaos)))
        try:
            decoded = raw_bytes.decode(encoding_name)
            warn = ExtractionWarning(
                code="TXT_ENCODING_FALLBACK",
                severity="warning" if confidence < 0.85 else "info",
                message=f"Decoded non-UTF-8 text using detected encoding '{encoding_name}' (confidence={confidence:.2f}).",
                recommended_action="Verify character fidelity if source contains locale-specific currency or punctuation.",
            )
            warnings.append(warn)
            rep = SourceRepresentation(
                encoding=encoding_name,
                encoding_confidence=confidence,
                bom_present=False,
                bom_type=None,
                newline_styles=detect_newline_styles(decoded),
                decoded_text=decoded,
                decoded_text_sha256=compute_text_sha256(decoded),
                decoding_warnings=[warn],
            )
            return rep, warnings
        except UnicodeDecodeError:
            pass

    decoded = raw_bytes.decode("latin-1", errors="replace")
    warn = ExtractionWarning(
        code="TXT_ENCODING_FALLBACK",
        severity="warning",
        message="Unable to confidently detect text encoding; fell back to latin-1 decoding.",
        recommended_action="Inspect decoded characters for mojibake or specify source encoding.",
    )
    warnings.append(warn)
    rep = SourceRepresentation(
        encoding="latin-1",
        encoding_confidence=0.25,
        bom_present=False,
        bom_type=None,
        newline_styles=detect_newline_styles(decoded),
        decoded_text=decoded,
        decoded_text_sha256=compute_text_sha256(decoded),
        decoding_warnings=[warn],
    )
    return rep, warnings


def _is_heading_line(line: str, next_line: Optional[str] = None) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    if _MARKDOWN_HEADING_RE.match(stripped):
        return True
    if next_line is not None:
        next_stripped = next_line.strip()
        if len(next_stripped) >= 3 and (set(next_stripped) <= {"="} or set(next_stripped) <= {"-"}):
            return True
    if len(stripped) <= 90 and not stripped.endswith((".", ",", ";", ":")):
        letters = [ch for ch in stripped if ch.isalpha()]
        if len(letters) >= 3 and all(ch.isupper() for ch in letters):
            return True
    if _NUMBERED_HEADING_RE.match(stripped) and len(stripped) <= 90 and not stripped.endswith("."):
        return True
    return False


def _is_aligned_table_like(lines: list[str]) -> bool:
    if len(lines) < 2:
        return False
    multi_col_lines = sum(1 for ln in lines if _MULTI_SPACE_COL_RE.search(ln.strip()) or "\t" in ln)
    return multi_col_lines >= max(2, len(lines) // 2)


class TXTReader:
    """Extracts plain-text documents while preserving raw offsets and structure."""

    extraction_method = "txt_reader_v1"

    def __init__(self, settings: Optional[ExtractionSettings] = None) -> None:
        self.settings = settings or ExtractionSettings()

    def read(self, file_path: Path) -> ExtractedDocument:
        """Read a TXT file and return an ExtractedDocument without normalising text."""
        path = Path(file_path)
        if not path.is_file():
            raise InputNotFoundError(f"TXT file not found: {path}")

        raw_bytes = path.read_bytes()
        file_hash = compute_file_sha256(path)
        source_id = make_source_id(file_hash)
        mime_type, _ = mimetypes.guess_type(path.name)

        source_rep, doc_warnings = decode_text_bytes(raw_bytes)
        decoded_text = source_rep.decoded_text or ""

        content_blocks: list[ContentBlock] = []
        lines_with_ends = decoded_text.splitlines(keepends=True)

        if decoded_text.strip() == "":
            status = ExtractionStatus.EMPTY
        else:
            content_blocks, parse_warnings = self._segment_blocks(source_id, lines_with_ends)
            doc_warnings.extend(parse_warnings)
            has_warning = any(w.severity in ("warning", "error") for w in doc_warnings)
            status = ExtractionStatus.PARTIAL if has_warning else ExtractionStatus.SUCCESS

        metadata = DocumentMetadata(
            source_id=source_id,
            file_name=path.name,
            file_type="txt",
            file_extension=path.suffix.lower() or ".txt",
            file_size_bytes=path.stat().st_size,
            file_hash=file_hash,
            mime_type=mime_type or "text/plain",
            extraction_status=status,
            extraction_timestamp=datetime.now(timezone.utc).isoformat(),
            row_count=len(lines_with_ends),
        )

        return ExtractedDocument(
            schema_version=self.settings.schema_version,
            extraction_engine_version=self.settings.extraction_engine_version,
            metadata=metadata,
            source_representation=source_rep,
            content_blocks=content_blocks,
            tables=[],
            assets=[],
            capabilities={
                "text_extraction": True,
                "table_extraction": False,
                "cell_provenance": False,
                "coordinates": False,
                "encoding_metadata": True,
                "raw_decoded_parsed_distinction": True,
            },
            extraction_summary={
                "line_count": len(lines_with_ends),
                "character_count": len(decoded_text),
                "block_count": len(content_blocks),
                "heading_count": sum(1 for b in content_blocks if b.block_type == BlockType.HEADING),
                "warning_count": len(doc_warnings),
            },
            warnings=doc_warnings,
        )

    def _segment_blocks(
        self,
        source_id: str,
        lines_with_ends: list[str],
    ) -> tuple[list[ContentBlock], list[ExtractionWarning]]:
        """Group lines into heading, paragraph, or raw aligned-text blocks with exact offsets."""
        blocks: list[ContentBlock] = []
        warnings: list[ExtractionWarning] = []

        line_records: list[tuple[int, int, int, str]] = []
        cursor = 0
        for idx, raw_line in enumerate(lines_with_ends, start=1):
            start_char = cursor
            end_char = cursor + len(raw_line)
            cursor = end_char
            line_records.append((idx, start_char, end_char, raw_line))

        n = len(line_records)
        i = 0
        sequence = 0
        while i < n:
            line_no, char_start, char_end, raw_line = line_records[i]
            if raw_line.strip() == "":
                i += 1
                continue

            next_raw = line_records[i + 1][3] if i + 1 < n else None
            if _is_heading_line(raw_line, next_raw):
                # Include setext underline if present without rewriting text
                if next_raw is not None and len(next_raw.strip()) >= 3 and (
                    set(next_raw.strip()) <= {"="} or set(next_raw.strip()) <= {"-"}
                ):
                    end_line_no = line_records[i + 1][0]
                    end_char = line_records[i + 1][2]
                    raw_content = raw_line + next_raw
                    i += 2
                else:
                    end_line_no = line_no
                    end_char = char_end
                    raw_content = raw_line
                    i += 1

                location = SourceLocation(
                    start_line=line_no,
                    end_line=end_line_no,
                    character_start=char_start,
                    character_end=end_char,
                )
                blocks.append(
                    ContentBlock(
                        block_id=make_block_id(source_id, BlockType.HEADING.value, location, sequence),
                        block_type=BlockType.HEADING,
                        content=raw_content,
                        source_location=location,
                        extraction_method=self.extraction_method,
                        confidence=Confidence.MEDIUM,
                    )
                )
                sequence += 1
                continue

            # Accumulate contiguous non-blank lines until blank line or next heading
            para_lines: list[tuple[int, int, int, str]] = []
            while i < n:
                cur_no, cur_cs, cur_ce, cur_raw = line_records[i]
                if cur_raw.strip() == "":
                    break
                cur_next = line_records[i + 1][3] if i + 1 < n else None
                if para_lines and _is_heading_line(cur_raw, cur_next):
                    break
                para_lines.append((cur_no, cur_cs, cur_ce, cur_raw))
                i += 1

            raw_chunk = "".join(item[3] for item in para_lines)
            plain_lines = [item[3].rstrip("\r\n") for item in para_lines]
            location = SourceLocation(
                start_line=para_lines[0][0],
                end_line=para_lines[-1][0],
                character_start=para_lines[0][1],
                character_end=para_lines[-1][2],
            )

            if _is_aligned_table_like(plain_lines):
                block_type = BlockType.TEXT
                block_id = make_block_id(source_id, block_type.value, location, sequence)
                warn = ExtractionWarning(
                    code="TXT_ALIGNED_TEXT_NOT_PARSED_AS_TABLE",
                    severity="info",
                    message="Detected space- or tab-aligned lines; preserved as raw text without inventing table structure.",
                    source_location=location,
                    affected_item_id=block_id,
                )
                warnings.append(warn)
                block_warnings = [warn]
            else:
                block_type = BlockType.PARAGRAPH
                block_id = make_block_id(source_id, block_type.value, location, sequence)
                block_warnings = []

            blocks.append(
                ContentBlock(
                    block_id=block_id,
                    block_type=block_type,
                    content=raw_chunk,
                    source_location=location,
                    extraction_method=self.extraction_method,
                    confidence=Confidence.HIGH,
                    warnings=block_warnings,
                )
            )
            sequence += 1

        return blocks, warnings
