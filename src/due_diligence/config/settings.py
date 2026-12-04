"""Configurable extraction limits, thresholds, and version settings."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ExtractionSettings(BaseSettings):
    """Runtime settings for Component 01 multi-format document extraction."""

    model_config = SettingsConfigDict(
        env_prefix="DD_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    schema_version: str = "1.0"
    extraction_engine_version: str = "0.1.0"

    # PDF layout, overlap, and scan-detection thresholds
    pdf_table_overlap_threshold: float = Field(default=0.70, ge=0.0, le=1.0)
    pdf_table_candidate_iou_threshold: float = Field(default=0.80, ge=0.0, le=1.0)
    pdf_min_meaningful_text_chars: int = Field(default=20, ge=0)
    pdf_suspected_scan_combined_image_coverage: float = Field(default=0.80, ge=0.0, le=1.0)
    pdf_suspected_scan_largest_image_coverage: float = Field(default=0.65, ge=0.0, le=1.0)
    pdf_max_pages: int = Field(default=2000, ge=1)

    # Excel resource limits enforced before building occupancy grids
    xlsx_normal_mode_max_bytes: int = Field(default=50 * 1024 * 1024, ge=1)
    xlsx_normal_mode_max_cells: int = Field(default=500_000, ge=1)
    xlsx_hard_max_cells: int = Field(default=5_000_000, ge=1)
    xlsx_region_max_cells: int = Field(default=50_000, ge=1)
    xlsx_suspicious_compression_ratio: float = Field(default=100.0, gt=1.0)

    # CSV parsing limits
    csv_max_field_size: int = Field(default=10 * 1024 * 1024, ge=1)

    # Asset extraction limits
    asset_max_bytes: int = Field(default=100 * 1024 * 1024, ge=1)
