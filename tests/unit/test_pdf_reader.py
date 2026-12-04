"""Unit tests for PDFReader and PyMuPDFBackend isolation."""

import io
from pathlib import Path

from PIL import Image as PILImage
from pypdf import PdfReader as PyPdfReader
from pypdf import PdfWriter
import pytest
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle

from due_diligence.config.settings import ExtractionSettings
from due_diligence.extraction.exceptions import (
    CorruptDocumentError,
    EncryptedDocumentError,
    InputNotFoundError,
    ResourceLimitExceededError,
)
from due_diligence.extraction.pdf_backend import PDFImageInfo, PDFPageGeometry, PDFTextBlock
from due_diligence.extraction.pdf_reader import PDFReader, _cell_matrix_similarity, _is_meaningful_header_row
from due_diligence.extraction.schemas import BoundingBox, ExtractionStatus, PageStatus


def _pil_image_reader(width: int, height: int, color: tuple[int, int, int]) -> ImageReader:
    buf = io.BytesIO()
    PILImage.new("RGB", (width, height), color=color).save(buf, format="PNG")
    buf.seek(0)
    return ImageReader(buf)


def _create_single_page_pdf(path: Path) -> None:
    c = canvas.Canvas(str(path), pagesize=letter)
    c.setFont("Helvetica", 11)
    c.drawString(72, 720, "Consolidated Balance Sheet")
    c.drawString(72, 700, "Cash and equivalents: $1,250.00")
    c.showPage()
    c.save()


def _create_bordered_and_borderless_table_pdf(path: Path) -> None:
    c = canvas.Canvas(str(path), pagesize=letter)
    c.drawString(72, 750, "Financial Summary")

    # Line-bordered table with an empty cell
    data = [
        ["Account", "FY2024", "FY2025"],
        ["Revenue", "$100.00", "$120.00"],
        ["Notes", "", "Audited"],
    ]
    tbl = Table(data, colWidths=[140, 100, 100], rowHeights=[22, 22, 22])
    tbl.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 1, colors.black),
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
            ]
        )
    )
    tbl.wrapOn(c, 400, 400)
    tbl.drawOn(c, 72, 620)

    # Borderless / text-aligned table lower on the same page
    c.setFont("Courier", 10)
    c.drawString(72, 520, "Region      Units     Amount")
    c.drawString(72, 502, "North       120       $4,500")
    c.drawString(72, 484, "South       95        $3,200")
    c.showPage()
    c.save()


def _create_scanned_pdf(path: Path, tiled: bool = False, with_ocr_layer: bool = False) -> None:
    c = canvas.Canvas(str(path), pagesize=letter)
    w, h = letter
    if with_ocr_layer:
        # Invisible/behind-image OCR text layer over full-page raster scan
        c.setFont("Helvetica", 12)
        c.drawString(72, 700, "Embedded OCR layer financial statement revenue $50,000")
    if tiled:
        tile = _pil_image_reader(600, 400, (220, 220, 220))
        c.drawImage(tile, 0, h / 2, width=w, height=h / 2)
        c.drawImage(tile, 0, 0, width=w, height=h / 2)
    else:
        full_img = _pil_image_reader(800, 1000, (230, 230, 230))
        c.drawImage(full_img, 0, 0, width=w, height=h)
    c.showPage()
    c.save()


def test_pymupdf_import_isolation() -> None:
    src_dir = Path(__file__).resolve().parents[2] / "src"
    for py_file in src_dir.rglob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        if py_file.name == "pymupdf_backend.py":
            continue
        assert "import fitz" not in text
        assert "import pymupdf" not in text
        assert "from fitz" not in text


def test_pdf_single_and_multipage_text_and_hash(tmp_path: Path) -> None:
    pdf_a = tmp_path / "single.pdf"
    _create_single_page_pdf(pdf_a)
    pdf_copy = tmp_path / "single_copy.pdf"
    pdf_copy.write_bytes(pdf_a.read_bytes())

    doc_a = PDFReader().read(pdf_a)
    doc_b = PDFReader().read(pdf_copy)
    assert doc_a.metadata.source_id == doc_b.metadata.source_id
    assert doc_a.metadata.page_count == 1
    assert doc_a.metadata.extraction_status == ExtractionStatus.SUCCESS
    assert doc_a.capabilities["ocr_performed"] is False
    assert any("Consolidated Balance Sheet" in b.content for b in doc_a.content_blocks)
    assert doc_a.content_blocks[0].source_location.coordinate_system.origin == "top-left"


def test_pdf_tables_bordered_borderless_empty_cells_and_overlap(tmp_path: Path) -> None:
    pdf_path = tmp_path / "tables.pdf"
    _create_bordered_and_borderless_table_pdf(pdf_path)

    doc = PDFReader().read(pdf_path)
    assert len(doc.tables) >= 1
    bordered = doc.tables[0]
    assert bordered.headers == ["Account", "FY2024", "FY2025"]
    # Empty cell preserved in second data row
    assert any("" in row for row in bordered.rows)
    # Cell-level bounding boxes exposed by pdfplumber line strategy
    assert any(cell.bounding_box is not None for cell in bordered.cells)
    # Overlapping text blocks retained with provenance links
    assert any(b.overlaps_table_ids for b in doc.content_blocks)
    assert any(w.code == "PDF_TEXT_TABLE_OVERLAP" for w in doc.warnings)


def test_pdf_scanned_tiled_watermark_ocr_layer_graphics_empty_and_mixed(tmp_path: Path) -> None:
    scan_pdf = tmp_path / "scan.pdf"
    _create_scanned_pdf(scan_pdf, tiled=False, with_ocr_layer=False)
    scan_assets = tmp_path / "scan_assets"
    scan_doc = PDFReader().read(scan_pdf, asset_dir=scan_assets)
    assert scan_doc.metadata.extraction_status == ExtractionStatus.REQUIRES_OCR
    assert scan_doc.extraction_summary["suspected_scanned_pages"] == [1]
    assert any(w.code == "PDF_SUSPECTED_SCANNED_PAGE" for w in scan_doc.warnings)
    assert len(scan_doc.assets) == 1
    assert (scan_assets / scan_doc.assets[0].original_filename).is_file()

    tiled_pdf = tmp_path / "tiled.pdf"
    _create_scanned_pdf(tiled_pdf, tiled=True, with_ocr_layer=False)
    tiled_doc = PDFReader().read(tiled_pdf)
    assert tiled_doc.metadata.extraction_status == ExtractionStatus.REQUIRES_OCR
    assert tiled_doc.extraction_summary["pages"][0]["combined_image_coverage"] >= 0.80

    ocr_layer_pdf = tmp_path / "ocr_layer.pdf"
    _create_scanned_pdf(ocr_layer_pdf, tiled=False, with_ocr_layer=True)
    ocr_doc = PDFReader().read(ocr_layer_pdf)
    assert ocr_doc.extraction_summary["pages"][0]["status"] == PageStatus.TEXT_EXTRACTED.value

    # Mixed multi-page PDF: text + watermarked text + graphics-only + empty + scan
    mixed_pdf = tmp_path / "mixed.pdf"
    c = canvas.Canvas(str(mixed_pdf), pagesize=letter)
    w, h = letter
    # Page 1: Watermark image + valid real text -> must be text_extracted, not suspected_scanned
    wm = _pil_image_reader(400, 400, (245, 245, 245))
    c.drawImage(wm, 50, 150, width=500, height=500)
    c.drawString(72, 700, "Valid financial text over a large background watermark image.")
    c.showPage()
    # Page 2: Vector graphics only (no text, no raster)
    c.rect(72, 400, 200, 120, stroke=1, fill=0)
    c.line(72, 400, 272, 520)
    c.showPage()
    # Page 3: Completely empty page
    c.showPage()
    # Page 4: Scanned page
    c.drawImage(_pil_image_reader(700, 900, (210, 210, 210)), 0, 0, width=w, height=h)
    c.showPage()
    c.save()

    mixed_doc = PDFReader().read(mixed_pdf)
    pages = mixed_doc.extraction_summary["pages"]
    assert pages[0]["status"] == PageStatus.TEXT_EXTRACTED.value
    assert pages[1]["status"] == PageStatus.GRAPHICS_ONLY.value
    assert pages[2]["status"] == PageStatus.EMPTY.value
    assert pages[3]["status"] == PageStatus.SUSPECTED_SCANNED.value
    assert mixed_doc.metadata.extraction_status == ExtractionStatus.PARTIAL


def test_pdf_rotated_cropbox_encrypted_corrupt_missing_and_limits(tmp_path: Path) -> None:
    base_pdf = tmp_path / "base.pdf"
    _create_single_page_pdf(base_pdf)

    # Rotate 90 deg and set custom cropbox via pypdf
    reader = PyPdfReader(str(base_pdf))
    writer = PdfWriter()
    page = reader.pages[0]
    page.rotate(90)
    page.cropbox.lower_left = (20, 30)
    page.cropbox.upper_right = (580, 760)
    writer.add_page(page)
    rot_pdf = tmp_path / "rotated_cropped.pdf"
    with rot_pdf.open("wb") as handle:
        writer.write(handle)

    rot_doc = PDFReader().read(rot_pdf)
    assert rot_doc.extraction_summary["pages"][0]["rotation"] == 90
    assert rot_doc.content_blocks[0].source_location.page_rotation == 90

    # Encrypted PDF
    enc_writer = PdfWriter()
    enc_writer.add_page(PyPdfReader(str(base_pdf)).pages[0])
    enc_writer.encrypt("secret")
    enc_pdf = tmp_path / "encrypted.pdf"
    with enc_pdf.open("wb") as handle:
        enc_writer.write(handle)
    with pytest.raises(EncryptedDocumentError):
        PDFReader().read(enc_pdf)

    # Corrupt PDF
    corrupt_pdf = tmp_path / "corrupt.pdf"
    corrupt_pdf.write_bytes(b"%PDF-1.4\nnot-a-valid-xref")
    with pytest.raises(CorruptDocumentError):
        PDFReader().read(corrupt_pdf)

    # Missing PDF
    with pytest.raises(InputNotFoundError):
        PDFReader().read(tmp_path / "missing.pdf")

    # Max pages limit
    two_page = tmp_path / "two.pdf"
    c = canvas.Canvas(str(two_page), pagesize=letter)
    c.drawString(72, 700, "Page 1")
    c.showPage()
    c.drawString(72, 700, "Page 2")
    c.showPage()
    c.save()
    with pytest.raises(ResourceLimitExceededError):
        PDFReader(settings=ExtractionSettings(pdf_max_pages=1)).read(two_page)


def test_pdf_zero_area_bbox_warning_with_mock_backend(tmp_path: Path) -> None:
    pdf_path = tmp_path / "dummy.pdf"
    _create_single_page_pdf(pdf_path)

    class ZeroAreaBackend:
        backend_name = "mock_zero"

        def open(self, path: Path) -> None:
            pass

        def close(self) -> None:
            pass

        def page_count(self) -> int:
            return 1

        def is_encrypted(self) -> bool:
            return False

        def get_page_geometry(self, page_index_zero_based: int) -> PDFPageGeometry:
            return PDFPageGeometry(
                page_number=1,
                width=612.0,
                height=792.0,
                rotation=0,
                mediabox=(0.0, 0.0, 612.0, 792.0),
                cropbox=(0.0, 0.0, 612.0, 792.0),
            )

        def extract_text_blocks(self, page_index_zero_based: int) -> list[PDFTextBlock]:
            return [
                PDFTextBlock(
                    text="Zero-area glyph block",
                    bounding_box=BoundingBox(x0=10.0, y0=10.0, x1=10.0, y1=20.0),
                    block_index=0,
                    is_zero_area=True,
                )
            ]

        def extract_images(self, page_index_zero_based: int, asset_dir: Path | None) -> list[PDFImageInfo]:
            return []

        def extract_drawings(self, page_index_zero_based: int) -> list:
            return []

    doc = PDFReader(backend=ZeroAreaBackend()).read(pdf_path)
    assert any(w.code == "PDF_ZERO_AREA_BBOX" for w in doc.warnings)


def test_pdf_empty_doc_low_text_with_images_and_table_conflict_helpers(tmp_path: Path) -> None:
    # Empty PDF page
    empty_pdf = tmp_path / "empty.pdf"
    c = canvas.Canvas(str(empty_pdf), pagesize=letter)
    c.showPage()
    c.save()
    empty_doc = PDFReader().read(empty_pdf)
    assert empty_doc.metadata.extraction_status == ExtractionStatus.EMPTY

    # Low text with small image (below suspected_scanned coverage threshold)
    low_pdf = tmp_path / "low_text_img.pdf"
    c2 = canvas.Canvas(str(low_pdf), pagesize=letter)
    c2.drawString(72, 720, "Logo")
    c2.drawImage(_pil_image_reader(300, 300, (120, 150, 180)), 72, 500, width=100, height=100)
    c2.showPage()
    c2.save()
    low_doc = PDFReader().read(low_pdf)
    assert low_doc.extraction_summary["pages"][0]["status"] == PageStatus.LOW_TEXT_WITH_IMAGES.value
    assert any(w.code == "PDF_LOW_TEXT_WITH_IMAGES" for w in low_doc.warnings)

    # Borderless text-aligned table PDF without surrounding text lines
    borderless_pdf = tmp_path / "borderless.pdf"
    c3 = canvas.Canvas(str(borderless_pdf), pagesize=letter)
    c3.setFont("Courier", 10)
    c3.drawString(72, 650, "Category     FY2024     FY2025")
    c3.drawString(72, 632, "Revenue      $1,000     $1,200")
    c3.drawString(72, 614, "Expenses     $700       $800")
    c3.showPage()
    c3.save()
    borderless_doc = PDFReader().read(borderless_pdf)
    assert len(borderless_doc.tables) >= 1
    assert borderless_doc.tables[0].candidate_strategy == "pdfplumber_text"

    # Matrix similarity and header helper edge cases
    assert _cell_matrix_similarity([], []) == 1.0
    assert _cell_matrix_similarity([["A"]], []) == 0.0
    assert _cell_matrix_similarity([["A", "1"]], [["A", "2"]]) == pytest.approx(0.5)
    assert _is_meaningful_header_row([]) is False
    assert _is_meaningful_header_row(["", None]) is False
    assert _is_meaningful_header_row(["Account", "FY2025"]) is True
