"""Integration tests for ExtractionService dispatch and CLI exit codes."""

from pathlib import Path

import openpyxl
import pytest
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from due_diligence.cli.extract import (
    EXIT_CONFIG_OR_GATE,
    EXIT_FAILED,
    EXIT_NOT_FOUND,
    EXIT_PARTIAL_OR_WARNING,
    EXIT_RESOURCE_LIMIT,
    EXIT_SUCCESS,
    EXIT_UNSUPPORTED,
    run_cli,
)
from due_diligence.extraction.exceptions import UnsupportedFormatError
from due_diligence.extraction.extraction_service import ExtractionService
from due_diligence.extraction.schemas import ExtractedDocument
from tests.unit.test_excel_reader import build_minimal_biff2_xls


def _make_sample_files(base_dir: Path) -> dict[str, Path]:
    txt_path = base_dir / "sample.txt"
    txt_path.write_text("FINANCIAL NOTES\nRevenue was $1,000,000.\n", encoding="utf-8")

    csv_path = base_dir / "sample.csv"
    csv_path.write_text("Account,Amount\n00100,2500.00\n", encoding="utf-8")

    xlsx_path = base_dir / "sample.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append(["LineItem", "FY2025"])
    ws.append(["Cash", 5000])
    wb.save(xlsx_path)

    xls_path = base_dir / "sample.xls"
    build_minimal_biff2_xls(xls_path)

    pdf_path = base_dir / "sample.pdf"
    c = canvas.Canvas(str(pdf_path), pagesize=letter)
    c.drawString(72, 720, "Due Diligence Sample PDF Document")
    c.showPage()
    c.save()

    return {
        "txt": txt_path,
        "csv": csv_path,
        "xlsx": xlsx_path,
        "xls": xls_path,
        "pdf": pdf_path,
    }


def test_extraction_service_dispatches_all_supported_formats(tmp_path: Path) -> None:
    files = _make_sample_files(tmp_path)
    service = ExtractionService()

    for fmt, path in files.items():
        doc = service.extract(path, asset_dir=tmp_path / f"assets_{fmt}")
        validated = ExtractedDocument.model_validate(doc.model_dump())
        assert validated.metadata.file_type == fmt
        assert validated.schema_version == "1.0"
        assert validated.extraction_engine_version == "0.1.0"


def test_extraction_service_rejects_unsupported_extension(tmp_path: Path) -> None:
    bad_file = tmp_path / "archive.parquet"
    bad_file.write_bytes(b"PAR1")
    with pytest.raises(UnsupportedFormatError):
        ExtractionService().extract(bad_file)


def test_cli_exit_codes(tmp_path: Path) -> None:
    files = _make_sample_files(tmp_path)
    out_dir = tmp_path / "cli_out"

    assert run_cli(["--input", str(files["csv"]), "--output-dir", str(out_dir / "csv"), "--quiet"]) == EXIT_SUCCESS
    assert run_cli(["--input", str(files["xls"]), "--output-dir", str(out_dir / "xls"), "--quiet"]) == EXIT_PARTIAL_OR_WARNING
    assert run_cli(["--input", str(tmp_path / "missing.pdf"), "--output-dir", str(out_dir), "--quiet"]) == EXIT_NOT_FOUND

    unsupported = tmp_path / "notes.docx"
    unsupported.write_bytes(b"PK")
    assert run_cli(["--input", str(unsupported), "--output-dir", str(out_dir), "--quiet"]) == EXIT_UNSUPPORTED

    corrupt_pdf = tmp_path / "broken.pdf"
    corrupt_pdf.write_bytes(b"%PDF-1.4\nbroken")
    assert run_cli(["--input", str(corrupt_pdf), "--output-dir", str(out_dir), "--quiet"]) == EXIT_FAILED

    assert (
        run_cli(
            [
                "--input",
                str(files["xlsx"]),
                "--output-dir",
                str(out_dir / "limit"),
                "--max-xlsx-cells",
                "1",
                "--quiet",
            ]
        )
        == EXIT_RESOURCE_LIMIT
    )
    assert (
        run_cli(
            [
                "--input",
                str(files["pdf"]),
                "--output-dir",
                str(out_dir / "gate"),
                "--pdf-backend",
                "unknown_backend",
                "--quiet",
            ]
        )
        == EXIT_CONFIG_OR_GATE
    )
