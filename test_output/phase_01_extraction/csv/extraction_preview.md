# Extraction Preview: synthetic_trial_balance.csv

## Document Metadata
- **Schema Version**: `1.0`
- **Engine Version**: `0.1.0`
- **Extraction Status**: `success`
- **Source ID**: `0bc3a1b766c9bdf930f80dc0b351b1baadc9955726c692754cbc2a7a5f420e56`
- **File Type**: `csv` (`.csv`)
- **File Size (bytes)**: 124
- **SHA-256**: `0bc3a1b766c9bdf930f80dc0b351b1baadc9955726c692754cbc2a7a5f420e56`
- **MIME Type**: `application/vnd.ms-excel`
- **Timestamp (UTC)**: `2026-12-04T08:16:01.481363+00:00`
- **Row Count**: 3

## Source Representation
- **Encoding**: `utf-8` (confidence=1.0)
- **BOM Present**: False (`None`)
- **Newline Styles**: ['LF']
- **Decoded Text SHA-256**: `0bc3a1b766c9bdf930f80dc0b351b1baadc9955726c692754cbc2a7a5f420e56`
- **Parser Dialect**: `{"delimiter": ",", "quotechar": "\"", "doublequote": false, "escapechar": null, "detection_strategy": "sniffer", "byte_for_byte_reconstructable": false}`

## Content Blocks
_No content blocks extracted._

## Extracted Tables
### Table 1: `tbl_68568deeba02` (Table)
- **Dimensions**: 2 data row(s) x 5 column(s)
- **Strategy / Method**: `sniffer` / `csv_reader_v1`
- **Confidence**: `high`

| AccountCode | AccountName | Debit | Credit | Currency |
| --- | --- | --- | --- | --- |
| 001010 | Cash Operating | 4250000.00 |  | USD |
| 002040 | Senior Term Loan |  | 1100000.00 | USD |

#### Representative Cell Provenance
- `cell_b0b83328feaa` row=0, col=0, val=`001010`, formula=`None`, cached=`None`, fmt=`None`, loc=(r.2 c.0)
- `cell_4032a16b4117` row=0, col=1, val=`Cash Operating`, formula=`None`, cached=`None`, fmt=`None`, loc=(r.2 c.1)
- `cell_a2fcc0837122` row=0, col=2, val=`4250000.00`, formula=`None`, cached=`None`, fmt=`None`, loc=(r.2 c.2)
- `cell_3c79f1990cec` row=0, col=3, val=``, formula=`None`, cached=`None`, fmt=`None`, loc=(r.2 c.3)
- `cell_79639183fc8f` row=0, col=4, val=`USD`, formula=`None`, cached=`None`, fmt=`None`, loc=(r.2 c.4)


## Extracted Assets
_No binary assets extracted._

## Extraction Warnings
_No warnings recorded._
