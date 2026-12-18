"""Strict five-real-PDF integration test operating on data/raw/pdf/test_pdfs/."""

import json
import time
from pathlib import Path

import pytest

from due_diligence.cli.extract import write_extraction_outputs
from due_diligence.extraction.extraction_service import ExtractionService
from due_diligence.extraction.provenance import compute_file_sha256
from due_diligence.extraction.schemas import ExtractedDocument

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_PDF_DIR = REPO_ROOT / "data" / "raw" / "pdf" / "test_pdfs"
OUTPUT_BASE = REPO_ROOT / "test_output" / "phase_01_extraction"


def test_five_real_pdfs_integration() -> None:
    if not REAL_PDF_DIR.exists():
        pytest.skip(
            "Real-PDF integration inputs are not in the repository "
            f"(expected 5 PDFs in {REAL_PDF_DIR}); skipping. "
            "Do not fabricate or substitute synthetic PDFs."
        )

    pdf_files = sorted(
        p for p in REAL_PDF_DIR.iterdir() if p.is_file() and p.suffix.lower() == ".pdf"
    )
    if len(pdf_files) == 0:
        pytest.skip(
            "No real PDFs present in "
            f"{REAL_PDF_DIR}; skipping integration test. "
            "Do not fabricate or substitute synthetic PDFs."
        )
    if len(pdf_files) != 5:
        pytest.fail(
            f"Five-real-PDF integration requires exactly 5 PDF files in {REAL_PDF_DIR}. "
            f"Exact count found: {len(pdf_files)}; files: {[p.name for p in pdf_files]}. "
            "Do not fabricate or substitute synthetic PDFs."
        )

    service = ExtractionService()
    summary_records: list[dict] = []

    for idx, pdf_path in enumerate(pdf_files, start=1):
        pdf_out_dir = OUTPUT_BASE / f"pdf_{idx:02d}"
        asset_dir = pdf_out_dir / "assets"
        file_hash = compute_file_sha256(pdf_path)
        start = time.perf_counter()

        try:
            doc = service.extract(pdf_path, asset_dir=asset_dir)
            duration = time.perf_counter() - start
            write_extraction_outputs(doc, pdf_out_dir, duration_seconds=duration)

            reloaded = ExtractedDocument.model_validate_json(
                (pdf_out_dir / "extracted_document.json").read_text(encoding="utf-8")
            )
            summary = reloaded.extraction_summary or {}
            summary_records.append(
                {
                    "slot": f"pdf_{idx:02d}",
                    "original_filename": pdf_path.name,
                    "sha256": file_hash,
                    "page_count": reloaded.metadata.page_count,
                    "extracted_text_block_count": len(reloaded.content_blocks),
                    "extracted_table_count": len(reloaded.tables),
                    "extracted_cell_count": sum(len(t.cells) for t in reloaded.tables),
                    "extracted_image_figure_count": len(reloaded.assets),
                    "suspected_scanned_pages": summary.get("suspected_scanned_pages", []),
                    "ocr_required_pages": summary.get("requires_ocr_pages", []),
                    "warnings": [w.model_dump(mode="json") for w in reloaded.warnings],
                    "extraction_status": reloaded.metadata.extraction_status.value,
                }
            )
        except Exception as exc:
            pdf_out_dir.mkdir(parents=True, exist_ok=True)
            err_report = {
                "original_filename": pdf_path.name,
                "sha256": file_hash,
                "processing_status": "failed",
                "error": str(exc),
            }
            (pdf_out_dir / "extraction_report.json").write_text(
                json.dumps(err_report, indent=2), encoding="utf-8"
            )
            summary_records.append(
                {
                    "slot": f"pdf_{idx:02d}",
                    "original_filename": pdf_path.name,
                    "sha256": file_hash,
                    "page_count": None,
                    "extracted_text_block_count": 0,
                    "extracted_table_count": 0,
                    "extracted_cell_count": 0,
                    "extracted_image_figure_count": 0,
                    "suspected_scanned_pages": [],
                    "ocr_required_pages": [],
                    "warnings": [],
                    "extraction_status": "failed",
                    "error": str(exc),
                }
            )

    summary_path = OUTPUT_BASE / "five_pdf_extraction_summary.json"
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(summary_records, indent=2), encoding="utf-8")

    assert len(summary_records) == 5
    for idx in range(1, 6):
        slot_dir = OUTPUT_BASE / f"pdf_{idx:02d}"
        assert (slot_dir / "extraction_report.json").is_file()
