"""Deterministic provenance and SHA-256 identity helpers."""

import hashlib
import json
from pathlib import Path
from typing import Any, Optional

from due_diligence.extraction.schemas import SourceLocation


def compute_file_sha256(file_path: Path, chunk_size: int = 65536) -> str:
    """Compute hex SHA-256 of a file by streaming raw bytes in chunks."""
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def compute_bytes_sha256(data: bytes) -> str:
    """Compute hex SHA-256 of an in-memory byte buffer."""
    return hashlib.sha256(data).hexdigest()


def compute_text_sha256(text: str) -> str:
    """Compute hex SHA-256 of a UTF-8 encoded text string."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def make_source_id(file_hash: str) -> str:
    """Return the stable source identifier derived solely from file content hash."""
    return file_hash


def canonicalize_location(location: Optional[SourceLocation]) -> dict[str, Any]:
    """Convert a SourceLocation into a canonical dict excluding unset None fields."""
    if location is None:
        return {}
    return location.model_dump(mode="json", exclude_none=True)


def make_stable_id(prefix: str, *parts: object) -> str:
    """Build a deterministic SHA-256 identifier with a semantic prefix."""
    canonical = json.dumps(parts, sort_keys=True, default=str, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"{prefix}_{digest}"


def short_id(full_id: str, length: int = 12) -> str:
    """Return a shortened display form while preserving the prefix if present."""
    if "_" in full_id:
        prefix, remainder = full_id.split("_", 1)
        return f"{prefix}_{remainder[:length]}"
    return full_id[:length]


def make_block_id(
    source_id: str,
    block_type: str,
    location: Optional[SourceLocation],
    sequence: int,
) -> str:
    """Create a deterministic ID for a content block."""
    return make_stable_id("blk", source_id, block_type, canonicalize_location(location), sequence)


def make_table_id(
    source_id: str,
    location: Optional[SourceLocation],
    strategy: str,
    sequence: int,
) -> str:
    """Create a deterministic ID for an extracted table."""
    return make_stable_id("tbl", source_id, canonicalize_location(location), strategy, sequence)


def make_cell_id(
    table_id: str,
    row_index: int,
    column_index: int,
    location: Optional[SourceLocation],
) -> str:
    """Create a deterministic ID for an extracted cell."""
    return make_stable_id("cell", table_id, row_index, column_index, canonicalize_location(location))


def make_asset_id(
    source_id: str,
    location: Optional[SourceLocation],
    asset_reference: str,
) -> str:
    """Create a deterministic ID for an extracted binary asset."""
    return make_stable_id("ast", source_id, canonicalize_location(location), asset_reference)
