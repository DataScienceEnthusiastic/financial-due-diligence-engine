"""Integration test running TXT, CSV, XLSX, and XLS extraction and persisting phase_01 outputs."""

import json
from pathlib import Path

import openpyxl

from due_diligence.cli.extract import run_cli
from due_diligence.extraction.schemas import ExtractedDocument
from tests.unit.test_excel_reader import build_minimal_biff2_xls

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"
OUTPUT_BASE = REPO_ROOT / "test_output" / "phase_01_extraction"


def _ensure_synthetic_fixtures() -> dict[str, Path]:
    txt_dir = FIXTURES_DIR / "txt"
    csv_dir = FIXTURES_DIR / "csv"
    excel_dir = FIXTURES_DIR / "excel"
    txt_dir.mkdir(parents=True, exist_ok=True)
    csv_dir.mkdir(parents=True, exist_ok=True)
    excel_dir.mkdir(parents=True, exist_ok=True)

    txt_file = txt_dir / "synthetic_financial_memo.txt"
    if not txt_file.exists():
        txt_file.write_text(
            "# ACME HOLDINGS MEMO\n\n"
            "Reported cash and cash equivalents totaled $4,250,000.00 as of period end.\n\n"
            "Long-term debt obligations remained at (1,100,000.00).\n",
            encoding="utf-8",
        )

    csv_file = csv_dir / "synthetic_trial_balance.csv"
    if not csv_file.exists():
        csv_file.write_text(
            "AccountCode,AccountName,Debit,Credit,Currency\n"
            "001010,Cash Operating,4250000.00,,USD\n"
            "002040,Senior Term Loan,,1100000.00,USD\n",
            encoding="utf-8",
            newline="",
        )

    xlsx_file = excel_dir / "synthetic_financial_model.xlsx"
    if not xlsx_file.exists():
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "IncomeStatement"
        ws.append(["LineItem", "FY2024", "FY2025"])
        ws.append(["Revenue", 1000000.0, 1250000.0])
        ws.append(["EBITDA", 240000.0, "=C2*0.25"])
        ws["B2"].number_format = "$#,##0.00"
        ws["C2"].number_format = "$#,##0.00"
        wb.save(xlsx_file)

    xls_file = excel_dir / "synthetic_legacy_schedule.xls"
    if not xls_file.exists():
        build_minimal_biff2_xls(xls_file)

    return {
        "txt": txt_file,
        "csv": csv_file,
        "xlsx": xlsx_file,
        "xls": xls_file,
    }


def test_all_non_pdf_formats_end_to_end() -> None:
    fixtures = _ensure_synthetic_fixtures()

    txt_out = OUTPUT_BASE / "txt"
    csv_out = OUTPUT_BASE / "csv"
    xlsx_out = OUTPUT_BASE / "excel"
    xls_out = OUTPUT_BASE / "excel_xls"

    run_cli(["--input", str(fixtures["txt"]), "--output-dir", str(txt_out), "--quiet"])
    run_cli(["--input", str(fixtures["csv"]), "--output-dir", str(csv_out), "--quiet"])
    run_cli(["--input", str(fixtures["xlsx"]), "--output-dir", str(xlsx_out), "--quiet"])
    run_cli(["--input", str(fixtures["xls"]), "--output-dir", str(xls_out), "--quiet"])

    for out_dir in (txt_out, csv_out, xlsx_out, xls_out):
        doc_json = out_dir / "extracted_document.json"
        preview_md = out_dir / "extraction_preview.md"
        report_json = out_dir / "extraction_report.json"

        assert doc_json.is_file(), f"Missing {doc_json}"
        assert preview_md.is_file(), f"Missing {preview_md}"
        assert report_json.is_file(), f"Missing {report_json}"

        reloaded = ExtractedDocument.model_validate_json(doc_json.read_text(encoding="utf-8"))
        assert reloaded.schema_version == "1.0"
        assert reloaded.extraction_engine_version == "0.1.0"

        report = json.loads(report_json.read_text(encoding="utf-8"))
        assert report["file_hash"] == reloaded.metadata.file_hash

    # Verify CSV string preservation and cell-level provenance
    csv_doc = ExtractedDocument.model_validate_json(
        (csv_out / "extracted_document.json").read_text(encoding="utf-8")
    )
    assert len(csv_doc.tables) == 1
    assert csv_doc.tables[0].cells[0].value == "001010"
    assert isinstance(csv_doc.tables[0].cells[0].value, str)

    # Verify Excel cell-level provenance and un-evaluated formula preservation
    xlsx_doc = ExtractedDocument.model_validate_json(
        (xlsx_out / "extracted_document.json").read_text(encoding="utf-8")
    )
    assert len(xlsx_doc.tables) == 1
    formula_cells = [c for c in xlsx_doc.tables[0].cells if c.formula is not None]
    assert len(formula_cells) == 1
    assert formula_cells[0].source_location.cell_reference == "IncomeStatement!C3"
    assert formula_cells[0].formula == "=C2*0.25"
