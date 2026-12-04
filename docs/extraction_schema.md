# Extraction Schema Reference

- **Schema Version**: `1.0`
- **Extraction Engine Version**: `0.1.0`
- **Defined in**: `src/due_diligence/extraction/schemas.py`

## Core Coordinate System Definition (PDF)

PDF layout extraction uses a single canonical coordinate system (`CoordinateSystem`):
- `origin`: `"top-left"`
- `units`: `"points"` (1/72 inch)
- `page_indexing`: `"1-based"`
- `bbox_format`: `"x0,y0,x1,y1"` (`x0 <= x1`, `y0 <= y1`, vertical top-to-bottom, horizontal left-to-right)
- `page_width`, `page_height`, and `page_rotation` are stored explicitly on `SourceLocation`.

## Schema Models

### `ExtractedDocument`
Top-level container returned by every reader and `ExtractionService`:
- `schema_version: str` (`"1.0"`)
- `extraction_engine_version: str` (`"0.1.0"`)
- `metadata: DocumentMetadata`
- `source_representation: Optional[SourceRepresentation]`
- `content_blocks: list[ContentBlock]`
- `tables: list[ExtractedTable]`
- `assets: list[ExtractedAsset]`
- `capabilities: dict[str, Any]`
- `extraction_summary: dict[str, Any]`
- `warnings: list[ExtractionWarning]`

### `DocumentMetadata`
`source_id` (SHA-256 of original file bytes), `file_name`, `file_type`, `file_extension`, `file_size_bytes`, `file_hash`, `mime_type`, `extraction_status` (`success`, `partial`, `requires_ocr`, `failed`, `empty`), `extraction_timestamp`, `page_count`, `sheet_count`, `row_count`, `company`, `document_type`, `fiscal_period`, `publication_date`. Business metadata fields remain `null` unless explicitly provided; they are never guessed.

### `SourceLocation`
Unified optional provenance coordinates covering:
- **PDF**: `page_number`, `bounding_box`, `coordinate_system`, `page_width`, `page_height`, `page_rotation`
- **TXT**: `start_line`, `end_line`, `character_start`, `character_end`
- **CSV**: `row_number`, `column_index`, `column_name`, `original_column_name`
- **Excel**: `sheet_name`, `cell_reference`, `cell_range`, `start_row`, `end_row`, `start_column`, `end_column`

### `ContentBlock`
`block_id`, `block_type` (`heading`, `paragraph`, `text`, `table`, `image`, `figure`, `chart`, `cell_range`, `other`), `content`, `source_location`, `extraction_method`, `confidence` (`high`, `medium`, `low`, `unknown`), `warnings`, `overlaps_table_ids`.

### `ExtractedTable` & `ExtractedCell`
- `ExtractedTable`: `table_id`, `headers` (nullable `list[Any]`), `rows`, `cells`, `row_count`, `column_count`, `source_location`, `extraction_method`, `confidence`, `candidate_strategy`, `overlapping_block_ids`, `extraction_warnings`.
- `ExtractedCell`: `cell_id`, `table_id`, `row_index`, `column_index`, `value`, `source_location`, `bounding_box` (set only when exposed by extraction library, never interpolated), `formula`, `cached_value`, `cached_value_available`, `number_format`, `data_type`, `extraction_method`, `confidence`, `warnings`.

### `ExtractedAsset`
`asset_id`, `asset_type`, `original_filename`, `relative_file_path`, `mime_type`, `source_location`, `extraction_method`, `metadata`, `file_hash`, `size_bytes`.

### `SourceRepresentation`
Used by `TXTReader` and `CSVReader` to separate original file bytes from decoded text and parsed rows:
`encoding`, `encoding_confidence`, `bom_present`, `bom_type`, `newline_styles`, `decoded_text`, `decoded_text_sha256`, `parser_dialect`, `decoding_warnings`.

### `ExtractionWarning`
`code`, `severity` (`info`, `warning`, `error`), `message`, `source_location`, `affected_item_id`, `recoverable`, `recommended_action`.

## Format-Specific Examples

### PDF Cell Evidence Example
```json
{
  "cell_id": "cell_9f86d081...",
  "table_id": "tbl_2c26b46b...",
  "row_index": 0,
  "column_index": 1,
  "value": "(1,250.00)",
  "source_location": {
    "page_number": 3,
    "bounding_box": {"x0": 210.0, "y0": 144.0, "x1": 310.0, "y1": 162.0},
    "coordinate_system": {
      "origin": "top-left",
      "units": "points",
      "page_indexing": "1-based",
      "bbox_format": "x0,y0,x1,y1"
    },
    "page_width": 612.0,
    "page_height": 792.0,
    "page_rotation": 0,
    "row_number": 1,
    "column_index": 1
  },
  "bounding_box": {"x0": 210.0, "y0": 144.0, "x1": 310.0, "y1": 162.0},
  "data_type": "string",
  "extraction_method": "pdfplumber_lines",
  "confidence": "high"
}
```

### TXT Block Example
```json
{
  "block_id": "blk_4a44dc15...",
  "block_type": "paragraph",
  "content": "Cash and cash equivalents totaled $42.5M.\r\n",
  "source_location": {
    "start_line": 4,
    "end_line": 4,
    "character_start": 45,
    "character_end": 87
  },
  "extraction_method": "txt_reader_v1",
  "confidence": "high"
}
```

### CSV Cell Evidence Example
```json
{
  "cell_id": "cell_7e52c81a...",
  "table_id": "tbl_89e6c98d...",
  "row_index": 0,
  "column_index": 0,
  "value": "00142",
  "source_location": {
    "row_number": 2,
    "column_index": 0,
    "column_name": "Account",
    "original_column_name": "Account"
  },
  "data_type": "string",
  "extraction_method": "csv_reader_v1",
  "confidence": "high"
}
```

### Excel Cell Evidence Example
```json
{
  "cell_id": "cell_03ac6742...",
  "table_id": "tbl_5b71a12e...",
  "row_index": 1,
  "column_index": 3,
  "value": 125000,
  "source_location": {
    "sheet_name": "Financials",
    "cell_reference": "Financials!D18",
    "row_number": 18,
    "column_index": 3
  },
  "formula": "=SUM(D14:D17)",
  "cached_value": 125000,
  "cached_value_available": true,
  "number_format": "$#,##0",
  "data_type": "f",
  "extraction_method": "openpyxl_normal",
  "confidence": "high"
}
```
