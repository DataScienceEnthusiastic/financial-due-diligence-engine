"""Canonical PDF coordinate handling and bounding-box geometry calculations.

All coordinates are standardized to top-left origin, PDF points, 1-based page
indexing, and (x0, y0, x1, y1) format before any overlap calculations.
"""

import math
from typing import Iterable, Optional

from due_diligence.extraction.schemas import BoundingBox, CoordinateSystem

CANONICAL_COORDINATE_SYSTEM = CoordinateSystem(
    origin="top-left",
    units="points",
    page_indexing="1-based",
    bbox_format="x0,y0,x1,y1",
)


def validate_bbox(
    bbox: BoundingBox,
    page_width: Optional[float] = None,
    page_height: Optional[float] = None,
    clamp_to_page: bool = False,
) -> tuple[BoundingBox, bool]:
    """Validate and canonicalise a bounding box.

    Ensures finite coordinates and ordered corners (x0 <= x1, y0 <= y1).
    Returns (canonical_bbox, is_zero_area).
    """
    coords = (bbox.x0, bbox.y0, bbox.x1, bbox.y1)
    if any(math.isnan(v) or math.isinf(v) for v in coords):
        raise ValueError(f"BoundingBox contains non-finite coordinate: {coords}")

    x0 = min(bbox.x0, bbox.x1)
    x1 = max(bbox.x0, bbox.x1)
    y0 = min(bbox.y0, bbox.y1)
    y1 = max(bbox.y0, bbox.y1)

    if clamp_to_page:
        if page_width is not None and page_width >= 0:
            x0 = max(0.0, min(x0, page_width))
            x1 = max(0.0, min(x1, page_width))
        if page_height is not None and page_height >= 0:
            y0 = max(0.0, min(y0, page_height))
            y1 = max(0.0, min(y1, page_height))

    canonical = BoundingBox(x0=float(x0), y0=float(y0), x1=float(x1), y1=float(y1))
    is_zero_area = bbox_area(canonical) <= 0.0
    return canonical, is_zero_area


def bbox_area(bbox: BoundingBox) -> float:
    """Compute area of a canonical bounding box; zero if degenerate."""
    width = max(0.0, bbox.x1 - bbox.x0)
    height = max(0.0, bbox.y1 - bbox.y0)
    return width * height


def intersection_area(first: BoundingBox, second: BoundingBox) -> float:
    """Compute intersection area between two canonical bounding boxes."""
    canon_a, zero_a = validate_bbox(first)
    canon_b, zero_b = validate_bbox(second)
    if zero_a or zero_b:
        return 0.0

    ix0 = max(canon_a.x0, canon_b.x0)
    iy0 = max(canon_a.y0, canon_b.y0)
    ix1 = min(canon_a.x1, canon_b.x1)
    iy1 = min(canon_a.y1, canon_b.y1)

    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    return (ix1 - ix0) * (iy1 - iy0)


def intersection_over_block_area(block_bbox: BoundingBox, container_bbox: BoundingBox) -> float:
    """Return fraction of block_bbox covered by container_bbox in [0.0, 1.0]."""
    canon_block, zero_block = validate_bbox(block_bbox)
    if zero_block:
        return 0.0
    area = bbox_area(canon_block)
    if area <= 0.0:
        return 0.0
    return intersection_area(canon_block, container_bbox) / area


def intersection_over_union(first: BoundingBox, second: BoundingBox) -> float:
    """Return Intersection-over-Union (IoU) of two bounding boxes in [0.0, 1.0]."""
    canon_a, zero_a = validate_bbox(first)
    canon_b, zero_b = validate_bbox(second)
    if zero_a or zero_b:
        return 0.0

    inter = intersection_area(canon_a, canon_b)
    if inter <= 0.0:
        return 0.0
    union = bbox_area(canon_a) + bbox_area(canon_b) - inter
    if union <= 0.0:
        return 0.0
    return inter / union


def from_pymupdf_bbox(
    coords: Iterable[float],
    cropbox_origin: tuple[float, float] = (0.0, 0.0),
) -> BoundingBox:
    """Convert PyMuPDF top-left rect coordinates to canonical page-space BoundingBox.

    PyMuPDF already reports coordinates in top-left origin relative to the
    cropped page rect (page.rect), so cropbox_origin defaults to (0, 0) unless
    a non-zero offset correction is explicitly supplied.
    """
    values = list(coords)
    if len(values) != 4:
        raise ValueError(f"Expected 4 coordinates for PyMuPDF bbox, got {len(values)}")
    ox, oy = cropbox_origin
    raw = BoundingBox(
        x0=float(values[0]) - ox,
        y0=float(values[1]) - oy,
        x1=float(values[2]) - ox,
        y1=float(values[3]) - oy,
    )
    canonical, _ = validate_bbox(raw)
    return canonical


def from_pdfplumber_bbox(
    coords: Iterable[float],
    cropbox_bbox: Optional[tuple[float, float, float, float]] = None,
) -> BoundingBox:
    """Convert pdfplumber top-left (x0, top, x1, bottom) bbox to canonical BoundingBox.

    pdfplumber exposes top/bottom in top-left origin relative to the page cropbox
    (offset by cropbox x0/top when cropbox does not start at (0, 0)).
    """
    values = list(coords)
    if len(values) != 4:
        raise ValueError(f"Expected 4 coordinates for pdfplumber bbox, got {len(values)}")
    ox = float(cropbox_bbox[0]) if cropbox_bbox is not None else 0.0
    oy = float(cropbox_bbox[1]) if cropbox_bbox is not None else 0.0
    raw = BoundingBox(
        x0=float(values[0]) - ox,
        y0=float(values[1]) - oy,
        x1=float(values[2]) - ox,
        y1=float(values[3]) - oy,
    )
    canonical, _ = validate_bbox(raw)
    return canonical


def union_bbox_area_fraction(
    boxes: list[BoundingBox],
    page_width: float,
    page_height: float,
) -> float:
    """Compute the exact covered fraction of the page by a union of bounding boxes.

    Uses coordinate compression along X and Y so overlapping or tiled raster
    images are not double-counted.
    """
    page_area = page_width * page_height
    if page_area <= 0.0 or not boxes:
        return 0.0

    clipped: list[BoundingBox] = []
    for box in boxes:
        canon, is_zero = validate_bbox(
            box,
            page_width=page_width,
            page_height=page_height,
            clamp_to_page=True,
        )
        if not is_zero:
            clipped.append(canon)

    if not clipped:
        return 0.0

    xs = sorted({b.x0 for b in clipped} | {b.x1 for b in clipped})
    covered = 0.0
    for i in range(len(xs) - 1):
        x_start, x_end = xs[i], xs[i + 1]
        dx = x_end - x_start
        if dx <= 0.0:
            continue
        intervals = sorted(
            (b.y0, b.y1) for b in clipped if b.x0 <= x_start and b.x1 >= x_end
        )
        if not intervals:
            continue
        cur_start, cur_end = intervals[0]
        y_sum = 0.0
        for y_s, y_e in intervals[1:]:
            if y_s <= cur_end:
                cur_end = max(cur_end, y_e)
            else:
                y_sum += cur_end - cur_start
                cur_start, cur_end = y_s, y_e
        y_sum += cur_end - cur_start
        covered += dx * y_sum

    return min(1.0, covered / page_area)
