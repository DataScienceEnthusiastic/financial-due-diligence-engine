# Format Capabilities Matrix

| Feature | PDF | TXT | CSV | XLSX normal | XLSX streaming | XLS |
| --- | --- | --- | --- | --- | --- | --- |
| Text extraction | Yes (page & block level) | Yes (line & char offsets) | Raw `decoded_text` preserved | Yes (cell strings) | Yes (cell strings) | Yes (cell strings) |
| Table extraction | Yes (`pdfplumber` lines + text) | No (aligned text preserved as `text`) | Yes (single table, built-in `csv`) | Yes (explicit tables, named ranges, region heuristics) | Yes (row-wise sheet table) | Yes (sheet grid) |
| Cell provenance | Yes (`row_index`, `column_index`, `page_number`) | No | Yes (`row_number`, `column_index`, `original_column_name`) | Yes (`Sheet!A1`, `row_number`, `column_index`) | Yes (`Sheet!A1`, `row_number`, `column_index`) | Yes (`Sheet!A1`, `row_number`, `column_index`) |
| Coordinates | Yes (canonical top-left points, 1-based page) | Line/char offsets only | Row/column indexes only | Sheet/cell grid coordinates | Sheet/cell grid coordinates | Sheet/cell grid coordinates |
| Formulas | No | No | No | Yes (raw formula preserved, never evaluated) | Yes (raw formula preserved) | No (`xlrd` limitation) |
| Cached values | No | No | No | Yes (via `data_only=True` load) | No | Yes (evaluated values exposed by `xlrd`) |
| Images | Yes (extracted via backend to `assets/`) | No | No | Yes (via `openpyxl._images` to `assets/`) | No | No |
| Charts | Vector drawings detected only; no semantic values | No | No | Metadata only (type, title, anchor) | No | No |
| Number formats | No (raw text preserved) | No | No (all values kept as strings) | Yes | No | Yes (when `formatting_info=True` succeeds) |
| Merged cells | No | No | No | Yes | No | Yes (when `formatting_info=True` succeeds) |
| Hidden sheets | N/A | N/A | N/A | Yes (`sheet_state` preserved) | Yes (`sheet_state` preserved) | Yes (`sheet_state` preserved) |
| Encoding metadata | N/A | Yes (BOM, encoding, confidence, newline styles) | Yes (BOM, encoding, dialect, non-byte-reconstructable) | UTF-8 XML container | UTF-8 XML container | BIFF codepage |
| Key limitations | No OCR; cell bbox `None` if unexposed; complex multi-column tables may warn | Aligned text is never guessed into tables | Does not claim byte-for-byte reconstruction from parsed rows | Region heuristics warn when adjacent tables touch | Images, charts, styles, merged cells degraded | Raw formulas, images, and charts unsupported |
