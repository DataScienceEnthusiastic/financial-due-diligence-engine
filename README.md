# Autonomous Financial Due Diligence Engine — Component 01: Multi-Format Document Extraction Engine

## Project Purpose

Component 01 implements a deterministic, provenance-preserving **Multi-Format Document Extraction Engine** for financial due diligence documents before any downstream normalisation, chunking, or vector/database indexing.

Supported formats:
- **PDF** (`.pdf`)
- **Plain Text** (`.txt`)
- **Delimited Text / CSV** (`.csv`)
- **Excel Modern** (`.xlsx`, both normal and streaming modes)
- **Excel Legacy** (`.xls`)

## Scope & Excluded Downstream Features

This repository currently implements **Component 01 ONLY**. The following downstream components are intentionally **excluded**:
- OCR (scanned pages are flagged as `suspected_scanned` / `requires_ocr`, never OCR'd)
- Text normalisation or financial number rewriting (not a normalisation engine)
- Tokenisation or semantic chunking
- Embedding generation
- ChromaDB vector storage
- PostgreSQL / SQLAlchemy persistence
- LangChain / LangGraph / Ragas / OpenAI APIs / FastAPI / Streamlit UI

No API keys are required.

## Setup Instructions

Requires **Python 3.11+**.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Configuration defaults live in `src/due_diligence/config/settings.py` and can be overridden via environment variables prefixed with `DD_` (see `.env.example`).

## CLI Usage

```powershell
.\.venv\Scripts\python.exe -m due_diligence.cli.extract --input <file_path> --output-dir <output_dir>
```

Optional flags:
- `--pdf-backend pymupdf`
- `--fail-on-warning`
- `--max-xlsx-cells <int>`
- `--max-pdf-pages <int>`
- `--no-assets`
- `--quiet`

Generated outputs in `--output-dir`:
- `extracted_document.json` — full `ExtractedDocument` schema output (`schema_version="1.0"`, `extraction_engine_version="0.1.0"`)
- `extraction_preview.md` — human-readable summary of metadata, blocks, tables, cell provenance, assets, and warnings
- `extraction_report.json` — structured counts, status, capabilities, unsupported features, and duration
- `assets/` — extracted raster images (when present and `--no-assets` is not set)

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests/unit -v
.\.venv\Scripts\python.exe -m pytest tests/integration -v
.\.venv\Scripts\python.exe -m pytest --cov=due_diligence --cov-report=term-missing
```

## Licensing & Operational Notices

- **PyMuPDF Licensing**: PyMuPDF is dual-licensed under AGPLv3 or a commercial license. It is isolated behind `PDFLayoutBackend` (`src/due_diligence/extraction/pdf_backend.py`) and imported exclusively in `src/due_diligence/extraction/pymupdf_backend.py`. See [docs/pdf_backend_decision.md](docs/pdf_backend_decision.md).
- **No OCR**: Scanned PDF pages are classified as `suspected_scanned` (`requires_ocr` at document level when all meaningful pages are scanned) without running OCR.
- **Not a Normalisation Engine**: Extracted strings, currency symbols, signs, leading-zero identifiers, and raw Excel formulas are preserved verbatim without normalisation or formula evaluation.
