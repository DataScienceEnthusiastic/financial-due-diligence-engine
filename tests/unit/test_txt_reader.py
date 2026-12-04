"""Unit tests for TXTReader."""

from pathlib import Path

import pytest

from due_diligence.extraction.exceptions import InputNotFoundError
from due_diligence.extraction.schemas import BlockType, ExtractionStatus
from due_diligence.extraction.txt_reader import TXTReader


def test_txt_utf8_headings_paragraphs_and_offsets(tmp_path: Path) -> None:
    content = (
        "# FINANCIAL OVERVIEW\r\n"
        "\r\n"
        "Revenue grew by $12,500.00 (15.4%).\r\n"
        "Operating margin remained steady.\r\n"
        "\r\n"
        "BALANCE SHEET NOTES\r\n"
        "Cash balance: $4,200,000\r\n"
    )
    txt_file = tmp_path / "overview.txt"
    txt_file.write_bytes(content.encode("utf-8"))

    doc = TXTReader().read(txt_file)
    assert doc.metadata.extraction_status == ExtractionStatus.SUCCESS
    assert doc.source_representation is not None
    assert doc.source_representation.encoding == "utf-8"
    assert doc.source_representation.bom_present is False
    assert doc.source_representation.newline_styles == ["CRLF"]
    assert doc.source_representation.decoded_text == content

    headings = [b for b in doc.content_blocks if b.block_type == BlockType.HEADING]
    paragraphs = [b for b in doc.content_blocks if b.block_type == BlockType.PARAGRAPH]
    assert len(headings) == 2
    assert len(paragraphs) == 2

    first_heading = headings[0]
    assert first_heading.source_location.start_line == 1
    assert first_heading.source_location.end_line == 1
    assert content[
        first_heading.source_location.character_start : first_heading.source_location.character_end
    ] == first_heading.content

    first_para = paragraphs[0]
    assert first_para.source_location.start_line == 3
    assert first_para.source_location.end_line == 4
    assert "$12,500.00" in first_para.content
    assert content[
        first_para.source_location.character_start : first_para.source_location.character_end
    ] == first_para.content


def test_txt_utf8_bom_and_mixed_newlines(tmp_path: Path) -> None:
    text = "EXECUTIVE SUMMARY\nLine two\r\nLine three\n"
    bom_bytes = b"\xef\xbb\xbf" + text.encode("utf-8")
    txt_file = tmp_path / "bom.txt"
    txt_file.write_bytes(bom_bytes)

    doc = TXTReader().read(txt_file)
    assert doc.source_representation is not None
    assert doc.source_representation.bom_present is True
    assert doc.source_representation.bom_type == "UTF-8-BOM"
    assert doc.source_representation.encoding == "utf-8-sig"
    assert set(doc.source_representation.newline_styles) == {"CRLF", "LF"}
    assert doc.source_representation.decoded_text == text


def test_txt_empty_file(tmp_path: Path) -> None:
    empty_file = tmp_path / "empty.txt"
    empty_file.write_bytes(b"")

    doc = TXTReader().read(empty_file)
    assert doc.metadata.extraction_status == ExtractionStatus.EMPTY
    assert doc.content_blocks == []


def test_txt_non_utf8_encoding_warning_and_aligned_text(tmp_path: Path) -> None:
    # Windows-1252 bytes with British pound and aligned pseudo-table
    raw_text = (
        "Summary\n"
        "=======\n"
        "\n"
        "Item          FY2024    FY2025\n"
        "Cash          £1,200    £1,450\n"
        "Debt          £500      £400\n"
    )
    txt_file = tmp_path / "cp1252.txt"
    txt_file.write_bytes(raw_text.encode("cp1252"))

    doc = TXTReader().read(txt_file)
    assert doc.source_representation is not None
    assert doc.source_representation.encoding != "utf-8"
    assert any(w.code == "TXT_ENCODING_FALLBACK" for w in doc.warnings)
    assert doc.tables == []
    assert any(b.block_type == BlockType.TEXT for b in doc.content_blocks)
    assert any(w.code == "TXT_ALIGNED_TEXT_NOT_PARSED_AS_TABLE" for w in doc.warnings)


def test_txt_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(InputNotFoundError):
        TXTReader().read(tmp_path / "missing.txt")
