# PDF Backend Decision

PyMuPDF is available under AGPLv3 or commercial licensing. This matters if the application is later used as proprietary software or deployed as a closed-source service.

Current decision for this implementation: DEVELOPMENT / PORTFOLIO MODE.

This implementation may use PyMuPDF during local development and portfolio experimentation, but PDF layout extraction must be isolated behind a replaceable backend interface so PyMuPDF can be replaced or commercially licensed later without rewriting the extraction engine.

If this project becomes proprietary software, the owner must either:
1. comply with AGPL obligations;
2. purchase the appropriate PyMuPDF commercial licence; or
3. replace the PyMuPDF backend with a suitably licensed alternative.

Do not treat this as a solved production licensing decision.

## Isolation Architecture

- `src/due_diligence/extraction/pdf_backend.py` defines the `PDFLayoutBackend` protocol and backend data models (`PDFPageGeometry`, `PDFTextBlock`, `PDFImageInfo`, `PDFDrawingInfo`, `PDFBackendPageResult`).
- `src/due_diligence/extraction/pymupdf_backend.py` is the only module permitted to import `fitz` / PyMuPDF.
- `src/due_diligence/extraction/pdf_reader.py` depends solely on `PDFLayoutBackend` and `pdfplumber`/`pypdf`.
