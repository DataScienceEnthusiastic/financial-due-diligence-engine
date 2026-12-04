"""Pydantic schemas for Component 01 extracted document representation."""

from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

SCHEMA_VERSION = "1.0"
EXTRACTION_ENGINE_VERSION = "0.1.0"


class ExtractionStatus(str, Enum):
    """Overall extraction outcome for a document."""

    SUCCESS = "success"
    PARTIAL = "partial"
    REQUIRES_OCR = "requires_ocr"
    FAILED = "failed"
    EMPTY = "empty"


class PageStatus(str, Enum):
    """Per-page classification for PDF documents."""

    TEXT_EXTRACTED = "text_extracted"
    SUSPECTED_SCANNED = "suspected_scanned"
    LOW_TEXT_WITH_IMAGES = "low_text_with_images"
    GRAPHICS_ONLY = "graphics_only"
    EMPTY = "empty"
    EXTRACTION_FAILED = "extraction_failed"


class BlockType(str, Enum):
    """Logical type of an extracted content block."""

    HEADING = "heading"
    PARAGRAPH = "paragraph"
    TEXT = "text"
    TABLE = "table"
    IMAGE = "image"
    FIGURE = "figure"
    CHART = "chart"
    CELL_RANGE = "cell_range"
    OTHER = "other"


class Confidence(str, Enum):
    """Qualitative confidence rating for extracted items."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNKNOWN = "unknown"


class BoundingBox(BaseModel):
    """Canonical bounding box in top-left PDF points: (x0, y0, x1, y1)."""

    x0: float
    y0: float
    x1: float
    y1: float


class CoordinateSystem(BaseModel):
    """Explicit definition of the PDF coordinate space."""

    origin: str = "top-left"
    units: str = "points"
    page_indexing: str = "1-based"
    bbox_format: str = "x0,y0,x1,y1"


class SourceLocation(BaseModel):
    """Unified source location across PDF, TXT, CSV, and Excel formats."""

    # PDF fields
    page_number: Optional[int] = None
    bounding_box: Optional[BoundingBox] = None
    coordinate_system: Optional[CoordinateSystem] = None
    page_width: Optional[float] = None
    page_height: Optional[float] = None
    page_rotation: Optional[int] = None

    # TXT fields
    start_line: Optional[int] = None
    end_line: Optional[int] = None
    character_start: Optional[int] = None
    character_end: Optional[int] = None

    # CSV fields
    row_number: Optional[int] = None
    column_index: Optional[int] = None
    column_name: Optional[str] = None
    original_column_name: Optional[str] = None

    # Excel fields
    sheet_name: Optional[str] = None
    cell_reference: Optional[str] = None
    cell_range: Optional[str] = None
    start_row: Optional[int] = None
    end_row: Optional[int] = None
    start_column: Optional[int] = None
    end_column: Optional[int] = None


class ExtractionWarning(BaseModel):
    """Structured warning recorded whenever extraction is partial or uncertain."""

    code: str
    severity: Literal["info", "warning", "error"]
    message: str
    source_location: Optional[SourceLocation] = None
    affected_item_id: Optional[str] = None
    recoverable: bool = True
    recommended_action: Optional[str] = None


class DocumentMetadata(BaseModel):
    """Source file metadata and extraction outcome without inferred business metadata."""

    source_id: str
    file_name: str
    file_type: str
    file_extension: str
    file_size_bytes: int
    file_hash: str
    mime_type: Optional[str] = None
    extraction_status: ExtractionStatus
    extraction_timestamp: str
    page_count: Optional[int] = None
    sheet_count: Optional[int] = None
    row_count: Optional[int] = None
    company: Optional[str] = None
    document_type: Optional[str] = None
    fiscal_period: Optional[str] = None
    publication_date: Optional[str] = None


class ContentBlock(BaseModel):
    """Extracted non-tabular or structural content block with provenance."""

    block_id: str
    block_type: BlockType
    content: Any
    source_location: SourceLocation
    extraction_method: str
    confidence: Confidence = Confidence.UNKNOWN
    warnings: list[ExtractionWarning] = Field(default_factory=list)
    overlaps_table_ids: list[str] = Field(default_factory=list)


class ExtractedCell(BaseModel):
    """Cell-level evidence for tabular structures across PDF, CSV, and Excel."""

    cell_id: str
    table_id: str
    row_index: int
    column_index: int
    value: Any
    source_location: SourceLocation
    bounding_box: Optional[BoundingBox] = None
    formula: Optional[str] = None
    cached_value: Any = None
    cached_value_available: Optional[bool] = None
    number_format: Optional[str] = None
    data_type: Optional[str] = None
    extraction_method: str
    confidence: Confidence = Confidence.UNKNOWN
    warnings: list[ExtractionWarning] = Field(default_factory=list)


class ExtractedTable(BaseModel):
    """Structured table preserving headers, raw row matrix, and cell-level provenance."""

    table_id: str
    headers: Optional[list[Any]] = None
    rows: list[list[Any]] = Field(default_factory=list)
    cells: list[ExtractedCell] = Field(default_factory=list)
    row_count: int
    column_count: int
    source_location: SourceLocation
    extraction_method: str
    confidence: Confidence = Confidence.UNKNOWN
    candidate_strategy: Optional[str] = None
    overlapping_block_ids: list[str] = Field(default_factory=list)
    extraction_warnings: list[ExtractionWarning] = Field(default_factory=list)


class ExtractedAsset(BaseModel):
    """Metadata and file reference for an extracted embedded image or figure."""

    asset_id: str
    asset_type: str
    original_filename: Optional[str] = None
    relative_file_path: Optional[str] = None
    mime_type: Optional[str] = None
    source_location: SourceLocation
    extraction_method: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    file_hash: Optional[str] = None
    size_bytes: Optional[int] = None


class SourceRepresentation(BaseModel):
    """Distinguishes original source bytes from decoded text and parsed representations."""

    encoding: Optional[str] = None
    encoding_confidence: Optional[float] = None
    bom_present: bool = False
    bom_type: Optional[str] = None
    newline_styles: list[str] = Field(default_factory=list)
    decoded_text: Optional[str] = None
    decoded_text_sha256: Optional[str] = None
    parser_dialect: Optional[dict[str, Any]] = None
    decoding_warnings: list[ExtractionWarning] = Field(default_factory=list)


class ExtractedDocument(BaseModel):
    """Top-level common output schema produced by all extraction readers."""

    schema_version: str = SCHEMA_VERSION
    extraction_engine_version: str = EXTRACTION_ENGINE_VERSION
    metadata: DocumentMetadata
    source_representation: Optional[SourceRepresentation] = None
    content_blocks: list[ContentBlock] = Field(default_factory=list)
    tables: list[ExtractedTable] = Field(default_factory=list)
    assets: list[ExtractedAsset] = Field(default_factory=list)
    capabilities: dict[str, Any] = Field(default_factory=dict)
    extraction_summary: dict[str, Any] = Field(default_factory=dict)
    warnings: list[ExtractionWarning] = Field(default_factory=list)
