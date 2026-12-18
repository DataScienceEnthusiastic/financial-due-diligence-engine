# Financial Due Diligence Engine — Provenance-Preserving Document Extraction

[![CI](https://github.com/DataScienceEnthusiastic/financial-due-diligence-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/DataScienceEnthusiastic/financial-due-diligence-engine/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**The problem.** Financial due diligence starts with a pile of heterogeneous documents — PDFs, spreadsheets, CSVs, plain text. Before any analysis, normalisation, or AI indexing can be trusted, every extracted number needs to be traceable back to exactly where it came from. Most extraction pipelines destroy that traceability: they rewrite currency symbols, evaluate formulas, drop cell coordinates, or silently OCR scanned pages.

**What this engine does.** It is a deterministic, provenance-preserving extraction layer: it reads PDF, TXT, CSV, XLSX (normal and streaming), and legacy XLS files, and emits a typed JSON schema in which blocks, tables, and individual cells keep their source provenance. Raw strings, signs, leading-zero identifiers, and Excel formulas are preserved verbatim — nothing is normalised, rewritten, or guessed. Scanned PDF pages are flagged as `suspected_scanned` / `requires_ocr` rather than silently processed.

**Why provenance first.** Downstream components (normalisation, chunking, embedding, retrieval) are only as trustworthy as their inputs. By making extraction deterministic, schema-versioned (`schema_version="1.0"`), and fully auditable — with a human-readable preview and a structured extraction report alongside the JSON — every later stage can cite its evidence.

**Honest scope.** This repository implements Component 01 (extraction) only, deliberately. OCR, normalisation, embeddings, vector storage, persistence, and UI are excluded by design and listed explicitly below, so the boundary of what is proven here is clear. No API keys are required, and the engine is covered by unit and integration tests that run in CI on Python 3.11 and 3.12.

---

## Component 01 detail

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

Linux / macOS (bash):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

Configuration defaults live in `src/due_diligence/config/settings.py` and can be overridden via environment variables prefixed with `DD_` (see `.env.example`).

## CLI Usage

Linux / macOS (bash, with the virtual environment activated):

```bash
python -m due_diligence.cli.extract --input <file_path> --output-dir <output_dir>
# or, via the installed console script:
dd-extract --input <file_path> --output-dir <output_dir>
```

Windows (PowerShell):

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

Linux / macOS (bash, with the virtual environment activated):

```bash
pytest tests/unit -v
pytest tests/integration -v
pytest --cov=due_diligence --cov-report=term-missing
```

Windows (PowerShell):

```powershell
.\.venv\Scripts\python.exe -m pytest tests/unit -v
.\.venv\Scripts\python.exe -m pytest tests/integration -v
.\.venv\Scripts\python.exe -m pytest --cov=due_diligence --cov-report=term-missing
```

## Licensing & Operational Notices

- **PyMuPDF Licensing**: PyMuPDF is dual-licensed under AGPLv3 or a commercial license. It is isolated behind `PDFLayoutBackend` (`src/due_diligence/extraction/pdf_backend.py`) and imported exclusively in `src/due_diligence/extraction/pymupdf_backend.py`. See [docs/pdf_backend_decision.md](docs/pdf_backend_decision.md).
- **No OCR**: Scanned PDF pages are classified as `suspected_scanned` (`requires_ocr` at document level when all meaningful pages are scanned) without running OCR.
- **Not a Normalisation Engine**: Extracted strings, currency symbols, signs, leading-zero identifiers, and raw Excel formulas are preserved verbatim without normalisation or formula evaluation.

## License

This project is licensed under the [MIT License](LICENSE). Note the PyMuPDF licensing caveat above: PyMuPDF itself is dual-licensed under AGPLv3 or a commercial license, and is isolated behind a backend interface for that reason.

## Author

**Uday Vijay Diware** — [GitHub](https://github.com/DataScienceEnthusiastic) · [LinkedIn](https://www.linkedin.com/in/uday-diware) · udaydiware@gmail.com
