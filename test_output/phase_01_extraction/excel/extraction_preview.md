# Extraction Preview: synthetic_financial_model.xlsx

## Document Metadata
- **Schema Version**: `1.0`
- **Engine Version**: `0.1.0`
- **Extraction Status**: `partial`
- **Source ID**: `37bda583c96cd8e30d10834e37c106727077762bcf9e2814cdec7df9e5b4d6e2`
- **File Type**: `xlsx` (`.xlsx`)
- **File Size (bytes)**: 4974
- **SHA-256**: `37bda583c96cd8e30d10834e37c106727077762bcf9e2814cdec7df9e5b4d6e2`
- **MIME Type**: `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`
- **Timestamp (UTC)**: `2026-12-04T08:16:01.508449+00:00`
- **Sheet Count**: 1

## Content Blocks
_No content blocks extracted._

## Extracted Tables
### Table 1: `tbl_a4097d4d53d7` (IncomeStatement!A1:C3)
- **Dimensions**: 2 data row(s) x 3 column(s)
- **Strategy / Method**: `contiguous_region` / `openpyxl_normal`
- **Confidence**: `medium`

| LineItem | FY2024 | FY2025 |
| --- | --- | --- |
| Revenue | 1000000 | 1250000 |
| EBITDA | 240000 | =C2*0.25 |

#### Representative Cell Provenance
- `cell_5e97fe6a1688` row=0, col=0, val=`Revenue`, formula=`None`, cached=`None`, fmt=`General`, loc=(IncomeStatement!A2)
- `cell_9114eac8a10d` row=0, col=1, val=`1000000`, formula=`None`, cached=`None`, fmt=`$#,##0.00`, loc=(IncomeStatement!B2)
- `cell_02c22e7c6fd0` row=0, col=2, val=`1250000`, formula=`None`, cached=`None`, fmt=`$#,##0.00`, loc=(IncomeStatement!C2)
- `cell_31ea2aebafe6` row=1, col=0, val=`EBITDA`, formula=`None`, cached=`None`, fmt=`General`, loc=(IncomeStatement!A3)
- `cell_2c385c693c15` row=1, col=1, val=`240000`, formula=`None`, cached=`None`, fmt=`General`, loc=(IncomeStatement!B3)


## Extracted Assets
_No binary assets extracted._

## Extraction Warnings
- **[WARNING] `XLSX_FORMULA_CACHE_MISSING`**: Formula at IncomeStatement!C3 has no cached value in workbook; formula is not evaluated.
