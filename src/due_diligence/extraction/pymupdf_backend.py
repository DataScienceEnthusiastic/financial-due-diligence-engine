"""PyMuPDF implementation of PDFLayoutBackend.

This is the ONLY module in the codebase permitted to import PyMuPDF (fitz).
See docs/pdf_backend_decision.md for licensing details.
"""

from pathlib import Path
from typing import Optional

import pymupdf as fitz

from due_diligence.extraction.coordinates import from_pymupdf_bbox, validate_bbox
from due_diligence.extraction.exceptions import CorruptDocumentError, EncryptedDocumentError
from due_diligence.extraction.pdf_backend import (
    PDFDrawingInfo,
    PDFImageInfo,
    PDFPageGeometry,
    PDFTextBlock,
)
from due_diligence.extraction.provenance import compute_bytes_sha256


class PyMuPDFBackend:
    """Layout backend backed by PyMuPDF (fitz)."""

    backend_name = "pymupdf"

    def __init__(self, asset_max_bytes: int = 100 * 1024 * 1024) -> None:
        self._doc: Optional[fitz.Document] = None
        self._path: Optional[Path] = None
        self._asset_max_bytes = asset_max_bytes
        self._cumulative_asset_bytes = 0

    def open(self, path: Path) -> None:
        self._path = path
        self._cumulative_asset_bytes = 0
        try:
            self._doc = fitz.open(str(path))
        except Exception as exc:
            raise CorruptDocumentError(f"Failed to open PDF with PyMuPDF: {exc}") from exc

    def close(self) -> None:
        if self._doc is not None:
            self._doc.close()
            self._doc = None

    def _require_doc(self) -> fitz.Document:
        if self._doc is None:
            raise RuntimeError("PyMuPDFBackend must be opened before accessing pages.")
        return self._doc

    def page_count(self) -> int:
        doc = self._require_doc()
        return int(doc.page_count)

    def is_encrypted(self) -> bool:
        doc = self._require_doc()
        return bool(doc.needs_pass)

    def get_page_geometry(self, page_index_zero_based: int) -> PDFPageGeometry:
        doc = self._require_doc()
        if doc.needs_pass:
            raise EncryptedDocumentError("PDF is encrypted and requires a password.")
        page = doc.load_page(page_index_zero_based)
        rect = page.rect
        mediabox = page.mediabox
        cropbox = page.cropbox
        return PDFPageGeometry(
            page_number=page_index_zero_based + 1,
            width=float(rect.width),
            height=float(rect.height),
            rotation=int(page.rotation),
            mediabox=(float(mediabox.x0), float(mediabox.y0), float(mediabox.x1), float(mediabox.y1)),
            cropbox=(float(cropbox.x0), float(cropbox.y0), float(cropbox.x1), float(cropbox.y1)),
        )

    def extract_text_blocks(self, page_index_zero_based: int) -> list[PDFTextBlock]:
        doc = self._require_doc()
        page = doc.load_page(page_index_zero_based)
        page_rect = page.rect
        text_dict = page.get_text("dict", sort=False)
        blocks: list[PDFTextBlock] = []

        for idx, raw_block in enumerate(text_dict.get("blocks", [])):
            if raw_block.get("type", 0) != 0:
                continue

            lines_text: list[str] = []
            for line in raw_block.get("lines", []):
                spans = line.get("spans", [])
                line_text = "".join(span.get("text", "") for span in spans)
                lines_text.append(line_text)
            block_text = "\n".join(lines_text)
            if not block_text:
                continue

            raw_bbox = raw_block.get("bbox")
            bbox = None
            is_zero_area = False
            if raw_bbox and len(raw_bbox) == 4:
                candidate = from_pymupdf_bbox(raw_bbox)
                bbox, is_zero_area = validate_bbox(
                    candidate,
                    page_width=float(page_rect.width),
                    page_height=float(page_rect.height),
                    clamp_to_page=False,
                )

            blocks.append(
                PDFTextBlock(
                    text=block_text,
                    bounding_box=bbox,
                    block_index=idx,
                    is_zero_area=is_zero_area,
                    raw_metadata={"line_count": len(lines_text)},
                )
            )
        return blocks

    def extract_images(
        self,
        page_index_zero_based: int,
        asset_dir: Optional[Path],
    ) -> list[PDFImageInfo]:
        doc = self._require_doc()
        page = doc.load_page(page_index_zero_based)
        page_rect = page.rect
        page_number = page_index_zero_based + 1
        images_meta = page.get_images(full=True)
        extracted: list[PDFImageInfo] = []

        seen_rects: dict[int, list[fitz.Rect]] = {}
        rect_cursor: dict[int, int] = {}
        placement_index = 0
        for img_idx, img_tuple in enumerate(images_meta):
            xref = int(img_tuple[0])
            if xref not in seen_rects:
                seen_rects[xref] = list(page.get_image_rects(xref))
                rect_cursor[xref] = 0
            rects = seen_rects[xref]

            pixel_width = int(img_tuple[2]) if len(img_tuple) > 2 else None
            pixel_height = int(img_tuple[3]) if len(img_tuple) > 3 else None
            bpc = int(img_tuple[4]) if len(img_tuple) > 4 else None
            colorspace = str(img_tuple[5]) if len(img_tuple) > 5 and img_tuple[5] else None

            raw_image = None
            decode_err: Optional[str] = None
            try:
                raw_image = doc.extract_image(xref)
            except Exception as exc:
                decode_err = f"Failed to decode image xref={xref}: {exc}"

            saved_filename: Optional[str] = None
            saved_relative_path: Optional[str] = None
            file_hash: Optional[str] = None
            size_bytes: Optional[int] = None
            image_ext: Optional[str] = None
            skipped_reason: Optional[str] = decode_err

            if raw_image and raw_image.get("image"):
                image_bytes: bytes = raw_image["image"]
                ext = raw_image.get("ext", "bin")
                image_ext = ext
                size_bytes = len(image_bytes)
                file_hash = compute_bytes_sha256(image_bytes)
                pixel_width = raw_image.get("width", pixel_width)
                pixel_height = raw_image.get("height", pixel_height)

                if asset_dir is not None:
                    if self._cumulative_asset_bytes + len(image_bytes) > self._asset_max_bytes:
                        skipped_reason = "asset_max_bytes limit exceeded"
                    else:
                        asset_dir.mkdir(parents=True, exist_ok=True)
                        filename = f"page_{page_number:04d}_img_{img_idx:03d}_xref_{xref}.{ext}"
                        target_path = asset_dir / filename
                        target_path.write_bytes(image_bytes)
                        self._cumulative_asset_bytes += len(image_bytes)
                        saved_filename = filename
                        saved_relative_path = f"assets/{filename}"

            # If the same xref is tiled multiple times on a page, emit every placement bbox
            # when get_images() lists the xref only once.
            if rects:
                remaining = rects[rect_cursor[xref] :]
                # If get_images() has multiple entries for this xref, consume one rect per entry;
                # otherwise expand all remaining placements for this single entry.
                xref_entries = sum(1 for item in images_meta if int(item[0]) == xref)
                if xref_entries > 1:
                    rects_for_entry: list[Optional[fitz.Rect]] = [rects[rect_cursor[xref]]] if rect_cursor[xref] < len(rects) else [None]
                    rect_cursor[xref] += 1
                else:
                    rects_for_entry = list(remaining) if remaining else [None]
                    rect_cursor[xref] = len(rects)
            else:
                rects_for_entry = [None]

            for rect in rects_for_entry:
                bbox = None
                if rect is not None:
                    candidate = from_pymupdf_bbox((rect.x0, rect.y0, rect.x1, rect.y1))
                    bbox, _ = validate_bbox(
                        candidate,
                        page_width=float(page_rect.width),
                        page_height=float(page_rect.height),
                        clamp_to_page=True,
                    )
                extracted.append(
                    PDFImageInfo(
                        xref=xref,
                        image_index=placement_index,
                        bounding_box=bbox,
                        pixel_width=pixel_width,
                        pixel_height=pixel_height,
                        colorspace=colorspace,
                        bits_per_component=bpc,
                        image_ext=image_ext,
                        saved_filename=saved_filename,
                        saved_relative_path=saved_relative_path,
                        file_hash=file_hash,
                        size_bytes=size_bytes,
                        skipped_reason=skipped_reason,
                    )
                )
                placement_index += 1

        return extracted

    def extract_drawings(self, page_index_zero_based: int) -> list[PDFDrawingInfo]:
        doc = self._require_doc()
        page = doc.load_page(page_index_zero_based)
        page_rect = page.rect
        raw_drawings = page.get_drawings()
        drawings: list[PDFDrawingInfo] = []

        for idx, drawing in enumerate(raw_drawings):
            rect = drawing.get("rect")
            bbox = None
            if rect is not None:
                candidate = from_pymupdf_bbox((rect.x0, rect.y0, rect.x1, rect.y1))
                bbox, _ = validate_bbox(
                    candidate,
                    page_width=float(page_rect.width),
                    page_height=float(page_rect.height),
                    clamp_to_page=True,
                )
            drawings.append(
                PDFDrawingInfo(
                    drawing_index=idx,
                    bounding_box=bbox,
                    item_count=len(drawing.get("items", [])),
                    stroke_color=str(drawing.get("color")) if drawing.get("color") is not None else None,
                    fill_color=str(drawing.get("fill")) if drawing.get("fill") is not None else None,
                )
            )
        return drawings
