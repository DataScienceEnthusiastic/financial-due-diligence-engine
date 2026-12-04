# Component 01 — Multi-Format Document Extraction Engine: Completion Report

## 1. Final Project Directory Tree

```text
financial-due-diligence-engine/
├── data/
│   └── raw/
│       ├── pdf/
│       │   └── test_pdfs/
│       ├── txt/
│       ├── csv/
│       └── excel/
├── src/
│   └── due_diligence/
│       ├── __init__.py
│       ├── config/
│       │   ├── __init__.py
│       │   └── settings.py
│       ├── extraction/
│       │   ├── __init__.py
│       │   ├── schemas.py
│       │   ├── exceptions.py
│       │   ├── provenance.py
│       │   ├── coordinates.py
│       │   ├── pdf_backend.py
│       │   ├── pymupdf_backend.py
│       │   ├── pdf_reader.py
│       │   ├── txt_reader.py
│       │   ├── csv_reader.py
│       │   ├── excel_reader.py
│       │   └── extraction_service.py
│       └── cli/
│           ├── __init__.py
│           └── extract.py
├── tests/
│   ├── fixtures/
│   │   ├── pdf/
│   │   ├── txt/
│   │   │   └── synthetic_financial_memo.txt
│   │   ├── csv/
│   │   │   └── synthetic_trial_balance.csv
│   │   └── excel/
│   │       ├── synthetic_financial_model.xlsx
│   │       └── synthetic_legacy_schedule.xls
│   ├── unit/
│   │   ├── test_pdf_reader.py
│   │   ├── test_txt_reader.py
│   │   ├── test_csv_reader.py
│   │   ├── test_excel_reader.py
│   │   ├── test_schemas.py
│   │   └── test_provenance.py
│   └── integration/
│       ├── test_five_real_pdfs.py
│       ├── test_all_formats.py
│       └── test_extraction_service.py
├── test_output/
│   └── phase_01_extraction/
│       ├── txt/
│       │   ├── extracted_document.json
│       │   ├── extraction_preview.md
│       │   └── extraction_report.json
│       ├── csv/
│       │   ├── extracted_document.json
│       │   ├── extraction_preview.md
│       │   └── extraction_report.json
│       ├── excel/
│       │   ├── extracted_document.json
│       │   ├── extraction_preview.md
│       │   └── extraction_report.json
│       ├── excel_xls/
│       │   ├── extracted_document.json
│       │   ├── extraction_preview.md
│       │   └── extraction_report.json
│       └── completion_report.md
├── docs/
│   ├── extraction_schema.md
│   ├── warning_codes.md
│   ├── format_capabilities.md
│   └── pdf_backend_decision.md
├── .env.example
├── .gitignore
├── pyproject.toml
└── README.md
```

## 2. Responsibilities of Every Reader

- **`PDFReader`** (`src/due_diligence/extraction/pdf_reader.py`): Coordinates page-by-page PDF extraction via the replaceable `PDFLayoutBackend` interface (text blocks, page geometry, raster images, vector drawings) and `pdfplumber` (multi-strategy line-based and text-alignment table detection with IoU deduplication and conflict warnings), plus `pypdf` metadata/encryption prechecks. Performs page status classification (`text_extracted`, `suspected_scanned`, `low_text_with_images`, `graphics_only`, `empty`, `extraction_failed`) without running OCR.
- **`TXTReader`** (`src/due_diligence/extraction/txt_reader.py`): Detects BOMs and encodings (`charset-normalizer` fallback), preserves raw `decoded_text`, newline styles, 1-based line numbers, and 0-based character offsets, and segments headings, paragraphs, and raw space/tab-aligned text blocks without normalising text or inventing tables.
- **`CSVReader`** (`src/due_diligence/extraction/csv_reader.py`): Uses Python's built-in `csv` module in strict parsing mode with delimiter/dialect detection (`,`, `;`, `\t`, `|`), preserves original headers (including duplicates via internal metadata references), retains every cell value as an unmodified string with physical line and column provenance, records ragged/malformed rows, and explicitly marks `byte_for_byte_reconstructable: false`.
- **`ExcelReader`** (`src/due_diligence/extraction/excel_reader.py`): Executes ZIP/XML preflight checks before workbook allocation (compression ratio, `<dimension>` vs `<c>` tag validation, `xlsx_hard_max_cells` enforcement, normal vs streaming routing). In normal `.xlsx` mode, loads both `data_only=False` and `data_only=True` to preserve raw formulas separately from cached values (never evaluating formulas), explicit tables, named ranges, merged cells, number formats, hidden sheets, embedded images, and chart metadata. In streaming `.xlsx` mode, iterates rows with explicit degradation warnings. In legacy `.xls` mode (`xlrd`), extracts evaluated cell values, sheet metadata, and number formats/merged cells where exposed, while emitting `XLS_FEATURE_UNSUPPORTED`.
- **`ExtractionService`** (`src/due_diligence/extraction/extraction_service.py`): Validates input existence, resolves format by extension/MIME, checks the PDF licensing gate document, dispatches to the independent reader, and validates the output against `ExtractedDocument`.

## 3. PDF Backend and Licensing Decision

- Recorded in `docs/pdf_backend_decision.md`: **DEVELOPMENT / PORTFOLIO MODE**.
- PyMuPDF (`pymupdf 2.2`) is dual-licensed (AGPLv3 / commercial) and is isolated strictly behind `PDFLayoutBackend` (`src/due_diligence/extraction/pdf_backend.py`).
- Verified by `test_pymupdf_import_isolation`: `src/due_diligence/extraction/pymupdf_backend.py` is the only module importing `pymupdf`/`fitz`. `pdf_reader.py` does not import PyMuPDF.

## 4. Extraction Libraries Used and Why

- **PyMuPDF (`pymupdf`)** (via `PyMuPDFBackend`): High-fidelity page geometry (`mediabox`, `cropbox`, `rotation`), text block bounding boxes, raster image extraction with `get_image_rects()`, and vector drawing detection.
- **`pdfplumber`**: Line-based and text-alignment table detection plus per-cell bounding boxes where exposed.
- **`pypdf`**: Encryption precheck and PDF document dictionary metadata inspection.
- **`openpyxl`**: `.xlsx` normal (`data_only=False` + `data_only=True`) and streaming (`read_only=True`) extraction.
- **`xlrd`**: Legacy BIFF `.xls` workbook extraction.
- **`charset-normalizer`**: Non-UTF-8 encoding detection with confidence scores for TXT and CSV.
- **Standard library `csv`, `zipfile`, `xml.etree.ElementTree`, `hashlib`, `mimetypes`**: Zero-pandas CSV parsing, preflight ZIP/XML inspection, streaming SHA-256 hashing, and MIME detection.

## 5. Dependencies Installed (`.venv`, Python 3.11.9)

Key runtime and development packages installed:
- `PyMuPDF==2.2` (`pymupdf`), `pdfplumber==0.11.11`, `pdfminer.six==20260107`, `pypdf==7.2.0`, `pypdfium2==5.15.2`
- `pydantic==2.14.4`, `pydantic-core==2.50.5`, `pydantic-settings==2.16.4`
- `openpyxl==3.1.5`, `xlrd==2.0.2`, `et-xmlfile==2.0.0`
- `charset-normalizer==3.5.3`, `cryptography==50.0.2`
- `pytest==9.2.0`, `pytest-cov==7.1.0`, `coverage==7.18.0`, `reportlab==5.1.3`, `pillow==13.0.0`
(Note: `cryptography==50.0.2` was pinned in `.venv` because `cryptography==51.0.1`'s `_rust.pyd` was blocked by Windows Application Control policy.)

## 6. Unit Test Results

Command: `.\.venv\Scripts\python.exe -m pytest tests/unit -v`
- **Result**: **34 passed, 0 failed** (`UNIT_EXIT=0`, 1.72s).
- Covered suites: `test_csv_reader.py` (7), `test_excel_reader.py` (5), `test_pdf_reader.py` (7), `test_provenance.py` (5), `test_schemas.py` (5), `test_txt_reader.py` (5).

## 7. Integration Test Results

Command: `.\.venv\Scripts\python.exe -m pytest tests/integration -v`
- **Result**: **4 passed, 1 failed** (`INTEG_EXIT=1`, 1.28s):
  - `test_all_non_pdf_formats_end_to_end`: **PASSED** (TXT, CSV, XLSX, XLS)
  - `test_extraction_service_dispatches_all_supported_formats`: **PASSED** (PDF, TXT, CSV, XLSX, XLS)
  - `test_extraction_service_rejects_unsupported_extension`: **PASSED**
  - `test_cli_exit_codes`: **PASSED** (exit codes 0, 1, 2, 3, 4, 5, 6)
  - `test_five_real_pdfs_integration`: **FAILED (expected stop)** — `U:\Projects_\financial-due-diligence-engine\data\raw\pdf\test_pdfs` contained **0** PDF files (`[]`). Per rule 0 and Section 15.2, synthetic PDFs were not substituted and results were not fabricated.

## 8. Five Real PDF Inventory and Result

- **Directory inspected**: `data/raw/pdf/test_pdfs/`
- **PDF files found**: **0** (`[]`)
- **Status**: **Stopped / Not Run** — awaiting user-supplied five real financial PDFs.
- **Summary by status for real PDFs**:
  - Successfully extracted: `0`
  - Partially extracted: `0`
  - Suspected scanned: `0`
  - Requires OCR: `0`
  - Failed extraction: `0`

## 9. Test Coverage

Command: `.\.venv\Scripts\python.exe -m pytest tests/unit tests/integration/test_extraction_service.py tests/integration/test_all_formats.py --cov=due_diligence --cov-report=term-missing`
- **Overall**: **90%** (2,028 statements, 194 missed — target >= 85%)
- **`schemas.py`**: **100%** (160/160 — target >= 95%)
- **`provenance.py`**: **95%** (39/41 — target >= 95%)
- **`coordinates.py`**: **96%** (102/106 — target >= 95%)
- **`pdf_reader.py`**: **89%** (278/311 — target >= 85%)
- **`excel_reader.py`**: **87%** (522/599 — target >= 85%)
- Additional module coverage: `csv_reader.py` 95%, `pymupdf_backend.py` 94%, `txt_reader.py` 93%, `extraction_service.py` 90%, `cli/extract.py` 80%, `settings.py` 100%, `exceptions.py` 100%, `pdf_backend.py` 100%.

## 10. Paths of All Generated Output Files & Minimum Output-File Count

Generated outputs from synthetic non-PDF CLI/integration runs (12 report/document files + this completion report = 13 files):
- `test_output/phase_01_extraction/txt/extracted_document.json`
- `test_output/phase_01_extraction/txt/extraction_preview.md`
- `test_output/phase_01_extraction/txt/extraction_report.json`
- `test_output/phase_01_extraction/csv/extracted_document.json`
- `test_output/phase_01_extraction/csv/extraction_preview.md`
- `test_output/phase_01_extraction/csv/extraction_report.json`
- `test_output/phase_01_extraction/excel/extracted_document.json`
- `test_output/phase_01_extraction/excel/extraction_preview.md`
- `test_output/phase_01_extraction/excel/extraction_report.json`
- `test_output/phase_01_extraction/excel_xls/extracted_document.json`
- `test_output/phase_01_extraction/excel_xls/extraction_preview.md`
- `test_output/phase_01_extraction/excel_xls/extraction_report.json`
- `test_output/phase_01_extraction/completion_report.md`

**Minimum output-file count check**: The 25-file minimum (`(5 PDFs × 3) + (TXT/CSV/Excel × 3) + 1 summary = 25`) is **not met** (`12` format output files generated; the 16 five-PDF artifacts were not generated because 0 real PDFs exist in `data/raw/pdf/test_pdfs/`).

## 11. Extraction Limitations, Scan/OCR Classification, Complex Tables, and Excel Support

- **No OCR**: Scanned PDF pages are classified as `suspected_scanned` (and documents as `requires_ocr` when all non-empty pages are scanned) without performing OCR.
- **PDF Complex Tables**: Borderless or multi-strategy conflicting tables record `PDF_TABLE_CANDIDATE_CONFLICT`; when `pdfplumber` does not expose per-cell boxes, `bounding_box` remains `None` and `PDF_CELL_BBOX_UNAVAILABLE` is emitted rather than interpolating coordinates.
- **Excel Limitations**:
  - `.xlsx` formulas are never evaluated; formulas lacking cached values emit `XLSX_FORMULA_CACHE_MISSING` (`synthetic_financial_model.xlsx` cell `IncomeStatement!C3` triggered this in manual inspection, yielding `status=partial` and CLI exit code `1`).
  - `.xlsx` streaming mode degrades images, charts, styles, merged cells, and region analysis (`XLSX_STREAMING_MODE_LIMITATION`).
  - Legacy `.xls` via `xlrd` does not support raw formula strings, embedded images, or chart definitions (`XLS_FEATURE_UNSUPPORTED`, yielding `status=partial`).

## 12. Manual Inspection Findings

Inspected generated `extracted_document.json`, `extraction_preview.md`, and `extraction_report.json` outputs and independently verified SHA-256 hashes via PowerShell `Get-FileHash`:
- `synthetic_financial_memo.txt`: SHA-256 `671253dd2801fc7d43abcc01c40ea56ba175349bdcff08bd57ecd62fcd62ac75` matched `source_id` and `file_hash`; status `success`; 3 blocks (1 heading, 2 paragraphs), CRLF preserved.
- `synthetic_trial_balance.csv`: SHA-256 `0bc3a1b766c9bdf930f80dc0b351b1baadc9955726c692754cbc2a7a5f420e56` matched; status `success`; 1 table (2 data rows × 5 columns, 10 cells); leading-zero IDs `"001010"` and `"002040"` preserved as strings; `byte_for_byte_reconstructable: false`.
- `synthetic_financial_model.xlsx`: SHA-256 `37bda583c96cd8e30d10834e37c106727077762bcf9e2814cdec7df9e5b4d6e2` matched; status `partial`; 1 table (`IncomeStatement!A1:C3`, 2 data rows × 3 columns); cell `IncomeStatement!B2` preserved `$#,##0.00`; cell `IncomeStatement!C3` preserved `formula="=C2*0.25"` with `cached_value=null` and `XLSX_FORMULA_CACHE_MISSING`.
- `synthetic_legacy_schedule.xls`: SHA-256 `5f4d0ecb7285ede228835537f68f4712139fc7cbf74f10071fa6710f83399ada` matched; status `partial`; 1 table (`Sheet 1!A1:B3`, 2 data rows × 2 columns, 4 cells) with `XLS_FEATURE_UNSUPPORTED`.
- Confirmed no input files were modified and no downstream components (normalisation, chunking, embeddings, ChromaDB, PostgreSQL, SQLAlchemy, LangChain, LangGraph, Ragas, OpenAI APIs, FastAPI, Streamlit, OCR) were implemented.
