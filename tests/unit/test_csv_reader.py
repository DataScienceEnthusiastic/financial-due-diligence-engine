"""Unit tests for CSVReader."""

from pathlib import Path

import pytest

from due_diligence.extraction.csv_reader import CSVReader
from due_diligence.extraction.exceptions import InputNotFoundError
from due_diligence.extraction.schemas import ExtractionStatus


def test_csv_standard_quoted_escaped_multiline_and_leading_zeros(tmp_path: Path) -> None:
    csv_text = (
        'AccountID,Description,Amount,Notes\n'
        '00142,"Cash, ""Operating""",001250.50,"Line one\nLine two"\n'
        '00999,"Trailing blank",,\n'
    )
    csv_file = tmp_path / "ledger.csv"
    csv_file.write_text(csv_text, encoding="utf-8", newline="")

    doc = CSVReader().read(csv_file)
    assert doc.metadata.extraction_status == ExtractionStatus.SUCCESS
    assert doc.source_representation is not None
    assert doc.source_representation.decoded_text == csv_text
    assert doc.source_representation.parser_dialect["delimiter"] == ","
    assert doc.source_representation.parser_dialect["byte_for_byte_reconstructable"] is False
    assert doc.capabilities["byte_for_byte_reconstructable"] is False

    assert len(doc.tables) == 1
    tbl = doc.tables[0]
    assert tbl.headers == ["AccountID", "Description", "Amount", "Notes"]
    assert tbl.rows[0] == ["00142", 'Cash, "Operating"', "001250.50", "Line one\nLine two"]
    assert tbl.rows[1] == ["00999", "Trailing blank", "", ""]
    assert all(isinstance(cell.value, str) for cell in tbl.cells)
    assert tbl.cells[0].source_location.row_number == 2
    assert tbl.cells[4].source_location.row_number == 4


@pytest.mark.parametrize(
    ("delim", "filename"),
    [
        (";", "semi.csv"),
        ("\t", "tab.csv"),
        ("|", "pipe.csv"),
    ],
)
def test_csv_delimiters(tmp_path: Path, delim: str, filename: str) -> None:
    text = f"Account{delim}FY24{delim}FY25\n100{delim}10.50{delim}12.00\n200{delim}20.00{delim}21.00\n"
    f = tmp_path / filename
    f.write_text(text, encoding="utf-8", newline="")

    doc = CSVReader().read(f)
    assert doc.source_representation is not None
    assert doc.source_representation.parser_dialect["delimiter"] == delim
    assert doc.tables[0].headers == ["Account", "FY24", "FY25"]
    assert doc.tables[0].rows[0] == ["100", "10.50", "12.00"]


def test_csv_duplicate_headers_and_ragged_rows_and_bom(tmp_path: Path) -> None:
    text = "Metric,Amount,Amount\nRevenue,100,200\nEBITDA,50\n"
    f = tmp_path / "dup_ragged.csv"
    f.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))

    doc = CSVReader().read(f)
    assert doc.metadata.extraction_status == ExtractionStatus.PARTIAL
    assert doc.source_representation is not None
    assert doc.source_representation.bom_present is True
    assert doc.source_representation.bom_type == "UTF-8-BOM"
    assert doc.tables[0].headers == ["Metric", "Amount", "Amount"]
    codes = {w.code for w in doc.warnings}
    assert "CSV_DUPLICATE_HEADERS" in codes
    assert "CSV_RAGGED_ROW" in codes
    assert doc.extraction_summary["internal_column_references"]["2"] == "Amount__dup_2"


def test_csv_empty_and_malformed(tmp_path: Path) -> None:
    empty_file = tmp_path / "empty.csv"
    empty_file.write_bytes(b"")
    empty_doc = CSVReader().read(empty_file)
    assert empty_doc.metadata.extraction_status == ExtractionStatus.EMPTY

    # Malformed quoting triggers csv.Error in strict mode
    malformed_file = tmp_path / "malformed.csv"
    malformed_file.write_bytes(b'A,B\n1,"broken"quote,2\n')
    malformed_doc = CSVReader().read(malformed_file)
    assert any(w.code == "CSV_MALFORMED_ROW" for w in malformed_doc.warnings)


def test_csv_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(InputNotFoundError):
        CSVReader().read(tmp_path / "nope.csv")
