"""Unit tests for ExcelReader (.xlsx normal/streaming, preflight, and .xls)."""

import io
import struct
import zipfile
from datetime import date
from pathlib import Path
from xml.etree import ElementTree as ET

import openpyxl
from openpyxl.chart import BarChart, Reference
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Font
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.table import Table, TableStyleInfo
from PIL import Image as PILImage
import pytest

from due_diligence.config.settings import ExtractionSettings
from due_diligence.extraction.excel_reader import ExcelReader, run_xlsx_preflight
from due_diligence.extraction.exceptions import (
    CorruptDocumentError,
    InputNotFoundError,
    ResourceLimitExceededError,
)
from due_diligence.extraction.schemas import BlockType, ExtractionStatus


def build_minimal_biff2_xls(path: Path) -> None:
    """Create a valid legacy BIFF2 .xls binary file without external xlwt dependency."""
    def lbl(row: int, col: int, text: bytes) -> bytes:
        return struct.pack("<HHHH3sB", 0x0004, 8 + len(text), row, col, b"\x00\x00\x00", len(text)) + text

    def num(row: int, col: int, val: float) -> bytes:
        return struct.pack("<HHHH3sd", 0x0003, 15, row, col, b"\x00\x00\x00", val)

    payload = b"".join(
        [
            struct.pack("<HHHH", 0x0009, 4, 0, 0x0010),
            struct.pack("<HHHHHH", 0x0000, 8, 0, 3, 0, 2),
            lbl(0, 0, b"Account"),
            lbl(0, 1, b"FY2025"),
            lbl(1, 0, b"Cash"),
            num(1, 1, 1250.5),
            lbl(2, 0, b"Debt"),
            num(2, 1, 300.0),
            struct.pack("<HH", 0x000A, 0),
        ]
    )
    path.write_bytes(payload)


def test_xlsx_normal_mode_comprehensive_features(tmp_path: Path) -> None:
    wb = openpyxl.Workbook()
    ws_fin = wb.active
    ws_fin.title = "Financials"

    # Explicit Excel Table (A1:C3)
    ws_fin["A1"] = "Metric"
    ws_fin["B1"] = "FY2024"
    ws_fin["C1"] = "FY2025"
    ws_fin["A2"] = "Revenue"
    ws_fin["B2"] = 1000.0
    ws_fin["B2"].number_format = "$#,##0.00"
    ws_fin["C2"] = 1250.0
    ws_fin["C2"].number_format = "$#,##0.00"
    ws_fin["A3"] = "Margin"
    ws_fin["B3"] = 0.25
    ws_fin["B3"].number_format = "0.0%"
    ws_fin["C3"] = "=C2*0.28"  # Formula without cached value!
    ws_fin["C3"].number_format = "$#,##0.00"

    xl_table = Table(displayName="RevTable", ref="A1:C3")
    xl_table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium9")
    ws_fin.add_table(xl_table)

    # Named range (E1:F3)
    ws_fin["E1"] = "Date"
    ws_fin["F1"] = "Status"
    ws_fin["E2"] = date(2025, 12, 31)
    ws_fin["E2"].number_format = "yyyy-mm-dd"
    ws_fin["F2"] = "Audited"
    ws_fin["E3"] = None  # Empty cell preserved
    ws_fin["F3"] = "OK"
    wb.defined_names.add(DefinedName("AuditInfo", attr_text="Financials!$E$1:$F$3"))

    # Merged title + intentional blank row inside contiguous region (A6:B9, blank row 8)
    ws_fin.merge_cells("A6:B6")
    ws_fin["A6"] = "Segment Breakdown"
    ws_fin["A7"] = "Segment"
    ws_fin["B7"] = "Amount"
    ws_fin["A7"].font = Font(bold=True)
    ws_fin["B7"].font = Font(bold=True)
    # Row 8 intentionally blank inside region A7:B9 if numbers follow
    ws_fin["A9"] = "North"
    ws_fin["B9"] = 450.0

    # Embedded image
    img_buf = io.BytesIO()
    PILImage.new("RGB", (40, 30), color=(20, 90, 160)).save(img_buf, format="PNG")
    img_buf.seek(0)
    ws_fin.add_image(XLImage(img_buf), "H2")

    # Embedded chart metadata
    chart = BarChart()
    chart.title = "Revenue Trend"
    data_ref = Reference(ws_fin, min_col=2, min_row=1, max_col=3, max_row=2)
    chart.add_data(data_ref, titles_from_data=True)
    ws_fin.add_chart(chart, "H10")

    # Hidden worksheet with adjacent tables (no blank separator)
    ws_hidden = wb.create_sheet("HiddenNotes")
    ws_hidden.sheet_state = "hidden"
    ws_hidden["A1"] = "LeftItem"
    ws_hidden["B1"] = "LeftVal"
    ws_hidden["C1"] = "RightItem"
    ws_hidden["D1"] = "RightVal"
    for c in ("A1", "B1", "C1", "D1"):
        ws_hidden[c].font = Font(bold=True)
    ws_hidden["A2"] = "Cash"
    ws_hidden["B2"] = 100
    ws_hidden["C2"] = "Debt"
    ws_hidden["D2"] = 50
    ws_hidden["A3"] = "AR"
    ws_hidden["B3"] = 200
    ws_hidden["C3"] = "AP"
    ws_hidden["D3"] = 75

    xlsx_path = tmp_path / "financials.xlsx"
    wb.save(xlsx_path)

    asset_dir = tmp_path / "assets"
    doc = ExcelReader().read(xlsx_path, asset_dir=asset_dir)

    assert doc.metadata.sheet_count == 2
    assert doc.capabilities["mode"] == "xlsx_normal"
    assert any(s["sheet_state"] == "hidden" for s in doc.extraction_summary["sheets"])
    assert any(b.block_type == BlockType.CHART and b.content["title"] == "Revenue Trend" for b in doc.content_blocks)
    assert len(doc.assets) == 1
    assert (asset_dir / doc.assets[0].original_filename).is_file()

    strategies = [t.candidate_strategy for t in doc.tables]
    assert any(s.startswith("excel_explicit_table:RevTable") for s in strategies)
    assert any(s.startswith("excel_named_range:AuditInfo") for s in strategies)
    assert any(w.code == "XLSX_FORMULA_CACHE_MISSING" for w in doc.warnings)
    assert any(w.code == "XLSX_REGION_DETECTION_UNCERTAIN" for w in doc.warnings)

    rev_tbl = next(t for t in doc.tables if t.candidate_strategy == "excel_explicit_table:RevTable")
    formula_cell = next(c for c in rev_tbl.cells if c.source_location.cell_reference == "Financials!C3")
    assert formula_cell.formula == "=C2*0.28"
    assert formula_cell.cached_value is None
    assert formula_cell.cached_value_available is False
    assert formula_cell.number_format == "$#,##0.00"


def test_xlsx_streaming_mode_and_hard_limit(tmp_path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in range(1, 25):
        ws.append([f"Item_{r}", r * 10, r * 20])
    xlsx_path = tmp_path / "large.xlsx"
    wb.save(xlsx_path)

    # Trigger streaming mode via lowered normal_mode_max_cells
    stream_settings = ExtractionSettings(xlsx_normal_mode_max_cells=20, xlsx_hard_max_cells=5000)
    doc = ExcelReader(settings=stream_settings).read(xlsx_path)
    assert doc.capabilities["mode"] == "xlsx_streaming"
    assert any(w.code == "XLSX_STREAMING_MODE_LIMITATION" for w in doc.warnings)
    assert doc.metadata.extraction_status == ExtractionStatus.PARTIAL
    assert len(doc.tables) == 1
    assert doc.tables[0].row_count == 24

    # Trigger hard cell limit in preflight before workbook allocation
    hard_settings = ExtractionSettings(xlsx_hard_max_cells=10)
    with pytest.raises(ResourceLimitExceededError):
        ExcelReader(settings=hard_settings).read(xlsx_path)


def test_xlsx_unreliable_dimensions_warning(tmp_path: Path) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "Header"
    ws["A2"] = 123
    xlsx_path = tmp_path / "bad_dim.xlsx"
    wb.save(xlsx_path)

    # Rewrite sheet1.xml dimension ref to A1:Z10000 while keeping only 2 populated cells
    tampered_path = tmp_path / "bad_dim_tampered.xlsx"
    with zipfile.ZipFile(xlsx_path, "r") as zin, zipfile.ZipFile(tampered_path, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                root = ET.fromstring(data)
                for elem in root.iter():
                    if elem.tag.endswith("dimension"):
                        elem.attrib["ref"] = "A1:Z10000"
                data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
            zout.writestr(item, data)

    preflight = run_xlsx_preflight(tampered_path, ExtractionSettings())
    assert preflight.sheets[0].dimension_unreliable is True
    doc = ExcelReader().read(tampered_path)
    assert any(w.code == "XLSX_DIMENSIONS_UNRELIABLE" for w in doc.warnings)


def test_xlsx_corrupt_and_missing(tmp_path: Path) -> None:
    corrupt = tmp_path / "corrupt.xlsx"
    corrupt.write_bytes(b"not a zip archive")
    with pytest.raises(CorruptDocumentError):
        ExcelReader().read(corrupt)

    with pytest.raises(InputNotFoundError):
        ExcelReader().read(tmp_path / "does_not_exist.xlsx")


def test_legacy_xls_extraction(tmp_path: Path) -> None:
    xls_path = tmp_path / "legacy.xls"
    build_minimal_biff2_xls(xls_path)

    doc = ExcelReader().read(xls_path)
    assert doc.metadata.file_type == "xls"
    assert doc.metadata.extraction_status == ExtractionStatus.PARTIAL
    assert any(w.code == "XLS_FEATURE_UNSUPPORTED" for w in doc.warnings)
    assert len(doc.tables) == 1
    assert doc.tables[0].headers == ["Account", "FY2025"]
    assert doc.tables[0].rows == [["Cash", 1250.5], ["Debt", 300.0]]
    assert doc.tables[0].cells[1].source_location.cell_reference == "Sheet 1!B2"
