"""Unit tests for Component 01 Pydantic schemas and configuration."""

import pytest
from pydantic import ValidationError

from due_diligence.config.settings import ExtractionSettings
from due_diligence.extraction.schemas import (
    EXTRACTION_ENGINE_VERSION,
    SCHEMA_VERSION,
    BlockType,
    BoundingBox,
    Confidence,
    ContentBlock,
    CoordinateSystem,
    DocumentMetadata,
    ExtractedCell,
    ExtractedDocument,
    ExtractedTable,
    ExtractionStatus,
    ExtractionWarning,
    PageStatus,
    SourceLocation,
    SourceRepresentation,
)


def test_schema_and_engine_versions_present() -> None:
    meta = DocumentMetadata(
        source_id="abc123",
        file_name="sample.txt",
        file_type="txt",
        file_extension=".txt",
        file_size_bytes=10,
        file_hash="abc123",
        extraction_status=ExtractionStatus.SUCCESS,
        extraction_timestamp="2026-12-04T00:00:00+00:00",
    )
    doc = ExtractedDocument(metadata=meta)
    assert doc.schema_version == SCHEMA_VERSION == "1.0"
    assert doc.extraction_engine_version == EXTRACTION_ENGINE_VERSION == "0.1.0"
    assert doc.metadata.company is None
    assert doc.metadata.fiscal_period is None
    assert doc.metadata.publication_date is None


def test_invalid_schema_rejected() -> None:
    with pytest.raises(ValidationError):
        ExtractedDocument(
            metadata={
                "source_id": "abc",
                "file_name": "bad.pdf",
                # missing required file_type, file_extension, file_size_bytes, file_hash, etc.
            }
        )

    with pytest.raises(ValidationError):
        ExtractionWarning(
            code="WARN_TEST",
            severity="critical",  # invalid literal
            message="Invalid severity",
        )


def test_table_supports_headers_none_and_cell_evidence() -> None:
    loc = SourceLocation(sheet_name="Financials", cell_range="Financials!A1:B2")
    cell_loc = SourceLocation(sheet_name="Financials", cell_reference="Financials!B2", row_number=2, column_index=1)
    cell = ExtractedCell(
        cell_id="cell_001",
        table_id="tbl_001",
        row_index=0,
        column_index=1,
        value=1500.5,
        source_location=cell_loc,
        bounding_box=None,
        formula="=SUM(B1:B1)",
        cached_value=1500.5,
        cached_value_available=True,
        number_format="$#,##0.00",
        data_type="f",
        extraction_method="openpyxl_normal",
        confidence=Confidence.HIGH,
    )
    table = ExtractedTable(
        table_id="tbl_001",
        headers=None,
        rows=[["Revenue", 1500.5]],
        cells=[cell],
        row_count=1,
        column_count=2,
        source_location=loc,
        extraction_method="openpyxl_normal",
        confidence=Confidence.HIGH,
    )
    assert table.headers is None
    assert table.cells[0].source_location.cell_reference == "Financials!B2"
    assert table.cells[0].formula == "=SUM(B1:B1)"
    assert table.cells[0].cached_value == 1500.5


def test_enums_and_source_representation_models() -> None:
    assert ExtractionStatus.REQUIRES_OCR.value == "requires_ocr"
    assert PageStatus.SUSPECTED_SCANNED.value == "suspected_scanned"
    assert BlockType.CELL_RANGE.value == "cell_range"
    cs = CoordinateSystem()
    assert cs.origin == "top-left"
    assert cs.units == "points"
    assert cs.page_indexing == "1-based"
    assert cs.bbox_format == "x0,y0,x1,y1"

    bbox = BoundingBox(x0=1.0, y0=2.0, x1=10.0, y1=20.0)
    block = ContentBlock(
        block_id="blk_1",
        block_type=BlockType.TEXT,
        content="Hello",
        source_location=SourceLocation(page_number=1, bounding_box=bbox, coordinate_system=cs),
        extraction_method="test",
    )
    assert block.source_location.bounding_box == bbox

    sr = SourceRepresentation(
        encoding="utf-8",
        encoding_confidence=1.0,
        bom_present=False,
        newline_styles=["LF"],
        decoded_text="a,b\n1,2\n",
        decoded_text_sha256="deadbeef",
    )
    assert sr.decoded_text == "a,b\n1,2\n"


def test_settings_defaults_and_overrides() -> None:
    settings = ExtractionSettings(pdf_max_pages=42, xlsx_hard_max_cells=1000)
    assert settings.schema_version == "1.0"
    assert settings.extraction_engine_version == "0.1.0"
    assert settings.pdf_max_pages == 42
    assert settings.xlsx_hard_max_cells == 1000
    assert settings.pdf_table_overlap_threshold == 0.70
