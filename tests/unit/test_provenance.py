"""Unit tests for deterministic provenance IDs and coordinate geometry."""

import hashlib
from pathlib import Path

import pytest

from due_diligence.extraction.coordinates import (
    bbox_area,
    from_pdfplumber_bbox,
    from_pymupdf_bbox,
    intersection_area,
    intersection_over_block_area,
    intersection_over_union,
    union_bbox_area_fraction,
    validate_bbox,
)
from due_diligence.extraction.provenance import (
    compute_file_sha256,
    make_asset_id,
    make_block_id,
    make_cell_id,
    make_source_id,
    make_table_id,
    short_id,
)
from due_diligence.extraction.schemas import BoundingBox, SourceLocation


def test_stable_source_id_across_filenames_and_dirs(tmp_path: Path) -> None:
    payload = b"Revenue,FY2025\nAcme Corp,1000.50\n"
    dir_a = tmp_path / "dir_a"
    dir_b = tmp_path / "dir_b"
    dir_a.mkdir()
    dir_b.mkdir()
    file_a = dir_a / "alpha.csv"
    file_b = dir_b / "renamed_beta.csv"
    file_a.write_bytes(payload)
    file_b.write_bytes(payload)

    hash_a = compute_file_sha256(file_a)
    hash_b = compute_file_sha256(file_b)
    expected = hashlib.sha256(payload).hexdigest()

    assert hash_a == expected
    assert hash_b == expected
    assert make_source_id(hash_a) == make_source_id(hash_b)


def test_deterministic_block_table_cell_and_asset_ids() -> None:
    source_id = "f" * 64
    loc_pdf = SourceLocation(page_number=2, page_width=612.0, page_height=792.0, page_rotation=0)
    blk_1 = make_block_id(source_id, "text", loc_pdf, 0)
    blk_2 = make_block_id(source_id, "text", loc_pdf, 0)
    blk_diff = make_block_id(source_id, "text", loc_pdf, 1)
    assert blk_1 == blk_2
    assert blk_1 != blk_diff
    assert blk_1.startswith("blk_")
    assert len(blk_1) == 4 + 64
    assert short_id(blk_1).startswith("blk_")

    loc_sheet = SourceLocation(sheet_name="IS", cell_range="IS!A1:C10")
    tbl_1 = make_table_id(source_id, loc_sheet, "excel_explicit_table", 0)
    tbl_2 = make_table_id(source_id, loc_sheet, "excel_explicit_table", 0)
    assert tbl_1 == tbl_2
    assert tbl_1.startswith("tbl_")

    loc_cell = SourceLocation(sheet_name="IS", cell_reference="IS!C4", row_number=4, column_index=2)
    cell_1 = make_cell_id(tbl_1, 2, 2, loc_cell)
    cell_2 = make_cell_id(tbl_1, 2, 2, loc_cell)
    assert cell_1 == cell_2
    assert cell_1.startswith("cell_")

    ast_1 = make_asset_id(source_id, loc_pdf, "img_0_xref_5")
    ast_2 = make_asset_id(source_id, loc_pdf, "img_0_xref_5")
    assert ast_1 == ast_2
    assert ast_1.startswith("ast_")


def test_coordinate_normal_and_zero_area_bbox() -> None:
    normal, is_zero = validate_bbox(BoundingBox(x0=100, y0=200, x1=50, y1=100))
    assert not is_zero
    assert (normal.x0, normal.y0, normal.x1, normal.y1) == (50.0, 100.0, 100.0, 200.0)
    assert bbox_area(normal) == pytest.approx(5000.0)

    zero, is_zero_flag = validate_bbox(BoundingBox(x0=10, y0=20, x1=10, y1=80))
    assert is_zero_flag
    assert bbox_area(zero) == 0.0

    with pytest.raises(ValueError):
        validate_bbox(BoundingBox(x0=float("nan"), y0=0, x1=10, y1=10))


def test_coordinate_overlap_cases() -> None:
    box_a = BoundingBox(x0=0, y0=0, x1=100, y1=100)
    non_overlap = BoundingBox(x0=120, y0=0, x1=200, y1=100)
    edge_touch = BoundingBox(x0=100, y0=0, x1=200, y1=100)
    partial = BoundingBox(x0=50, y0=50, x1=150, y1=150)
    contained = BoundingBox(x0=20, y0=20, x1=60, y1=60)

    assert intersection_area(box_a, non_overlap) == 0.0
    assert intersection_over_union(box_a, non_overlap) == 0.0
    assert intersection_area(box_a, edge_touch) == 0.0
    assert intersection_area(box_a, partial) == pytest.approx(2500.0)
    assert intersection_over_union(box_a, partial) == pytest.approx(2500.0 / 17500.0)
    assert intersection_over_block_area(contained, box_a) == pytest.approx(1.0)
    assert intersection_over_block_area(BoundingBox(x0=0, y0=0, x1=0, y1=10), box_a) == 0.0


def test_coordinate_adapters_and_cropbox_and_union_coverage() -> None:
    pymupdf_box = from_pymupdf_bbox((10, 20, 110, 120), cropbox_origin=(10, 20))
    assert (pymupdf_box.x0, pymupdf_box.y0, pymupdf_box.x1, pymupdf_box.y1) == (0.0, 0.0, 100.0, 100.0)

    plumber_box = from_pdfplumber_bbox((50, 60, 150, 160), cropbox_bbox=(10, 10, 612, 792))
    assert (plumber_box.x0, plumber_box.y0, plumber_box.x1, plumber_box.y1) == (40.0, 50.0, 140.0, 150.0)

    # Two overlapping tiles covering 50% of a 100x100 page without double counting
    tiles = [
        BoundingBox(x0=0, y0=0, x1=50, y1=100),
        BoundingBox(x0=25, y0=0, x1=50, y1=100),
    ]
    assert union_bbox_area_fraction(tiles, 100.0, 100.0) == pytest.approx(0.5)

    # Disjoint Y intervals in same X band + zero-area boxes + invalid adapter lengths
    disjoint_y = [
        BoundingBox(x0=0, y0=0, x1=50, y1=20),
        BoundingBox(x0=0, y0=40, x1=50, y1=60),
    ]
    assert union_bbox_area_fraction(disjoint_y, 100.0, 100.0) == pytest.approx(0.2)
    assert union_bbox_area_fraction([BoundingBox(x0=0, y0=0, x1=0, y1=10)], 100.0, 100.0) == 0.0
    assert intersection_area(BoundingBox(x0=0, y0=0, x1=0, y1=10), BoundingBox(x0=0, y0=0, x1=10, y1=10)) == 0.0
    assert intersection_over_union(BoundingBox(x0=0, y0=0, x1=0, y1=10), BoundingBox(x0=0, y0=0, x1=10, y1=10)) == 0.0
    with pytest.raises(ValueError):
        from_pymupdf_bbox((1, 2, 3))
    with pytest.raises(ValueError):
        from_pdfplumber_bbox((1, 2, 3))
