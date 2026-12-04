"""Replaceable PDF layout backend protocol and data transfer models."""

from pathlib import Path
from typing import Any, Optional, Protocol

from pydantic import BaseModel, Field

from due_diligence.extraction.schemas import BoundingBox


class PDFPageGeometry(BaseModel):
    """Canonical page geometry metadata for a single PDF page."""

    page_number: int
    width: float
    height: float
    rotation: int
    mediabox: tuple[float, float, float, float]
    cropbox: tuple[float, float, float, float]


class PDFTextBlock(BaseModel):
    """Raw text block extracted from a PDF page with canonical bounding box."""

    text: str
    bounding_box: Optional[BoundingBox] = None
    block_index: int
    is_zero_area: bool = False
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


class PDFImageInfo(BaseModel):
    """Raster image metadata and optional saved asset path."""

    xref: Optional[int] = None
    image_index: int
    bounding_box: Optional[BoundingBox] = None
    pixel_width: Optional[int] = None
    pixel_height: Optional[int] = None
    colorspace: Optional[str] = None
    bits_per_component: Optional[int] = None
    image_ext: Optional[str] = None
    saved_filename: Optional[str] = None
    saved_relative_path: Optional[str] = None
    file_hash: Optional[str] = None
    size_bytes: Optional[int] = None
    skipped_reason: Optional[str] = None


class PDFDrawingInfo(BaseModel):
    """Vector drawing summary exposed by the layout backend."""

    drawing_index: int
    bounding_box: Optional[BoundingBox] = None
    item_count: int = 0
    stroke_color: Optional[str] = None
    fill_color: Optional[str] = None


class PDFBackendPageResult(BaseModel):
    """Combined page output returned by a PDFLayoutBackend."""

    geometry: PDFPageGeometry
    text_blocks: list[PDFTextBlock] = Field(default_factory=list)
    images: list[PDFImageInfo] = Field(default_factory=list)
    drawings: list[PDFDrawingInfo] = Field(default_factory=list)


class PDFLayoutBackend(Protocol):
    """Abstract protocol isolating PDF layout/raster libraries from PDFReader."""

    def open(self, path: Path) -> None: ...

    def close(self) -> None: ...

    def page_count(self) -> int: ...

    def is_encrypted(self) -> bool: ...

    def get_page_geometry(self, page_index_zero_based: int) -> PDFPageGeometry: ...

    def extract_text_blocks(self, page_index_zero_based: int) -> list[PDFTextBlock]: ...

    def extract_images(
        self,
        page_index_zero_based: int,
        asset_dir: Optional[Path],
    ) -> list[PDFImageInfo]: ...

    def extract_drawings(self, page_index_zero_based: int) -> list[PDFDrawingInfo]: ...
