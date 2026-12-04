# Extraction Preview: synthetic_legacy_schedule.xls

## Document Metadata
- **Schema Version**: `1.0`
- **Engine Version**: `0.1.0`
- **Extraction Status**: `partial`
- **Source ID**: `5f4d0ecb7285ede228835537f68f4712139fc7cbf74f10071fa6710f83399ada`
- **File Type**: `xls` (`.xls`)
- **File Size (bytes)**: 131
- **SHA-256**: `5f4d0ecb7285ede228835537f68f4712139fc7cbf74f10071fa6710f83399ada`
- **MIME Type**: `application/vnd.ms-excel`
- **Timestamp (UTC)**: `2026-12-04T08:16:01.531272+00:00`
- **Sheet Count**: 1

## Content Blocks
_No content blocks extracted._

## Extracted Tables
### Table 1: `tbl_fa389a33742e` (Sheet 1!A1:B3)
- **Dimensions**: 2 data row(s) x 2 column(s)
- **Strategy / Method**: `xls_sheet_grid` / `xlrd`
- **Confidence**: `medium`

| Account | FY2025 |
| --- | --- |
| Cash | 1250.5 |
| Debt | 300.0 |

#### Representative Cell Provenance
- `cell_380dbe177cb7` row=0, col=0, val=`Cash`, formula=`None`, cached=`None`, fmt=`General`, loc=(Sheet 1!A2)
- `cell_8f20b3d0f5f3` row=0, col=1, val=`1250.5`, formula=`None`, cached=`None`, fmt=`General`, loc=(Sheet 1!B2)
- `cell_cb051e7db2cc` row=1, col=0, val=`Debt`, formula=`None`, cached=`None`, fmt=`General`, loc=(Sheet 1!A3)
- `cell_44298b20c48a` row=1, col=1, val=`300.0`, formula=`None`, cached=`None`, fmt=`General`, loc=(Sheet 1!B3)


## Extracted Assets
_No binary assets extracted._

## Extraction Warnings
- **[WARNING] `XLS_FEATURE_UNSUPPORTED`**: Legacy .xls format read via xlrd: raw formula strings, embedded images, and chart definitions are not supported; only cached/evaluated cell values are exposed.
