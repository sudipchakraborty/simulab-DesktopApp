"""Verify shape-specific resizing without the native canvas."""

import pytest

from simulab_desktop.core.schematic_drawings import normalize_schematic_drawing
from simulab_desktop.core.schematic_resize import resize_schematic_points, schematic_resize_handles


def test_resize_handles_cover_every_corner_and_edge_midpoint():
    assert schematic_resize_handles([[140, 160], [40, 80]]) == {
        "nw": (40, 80), "n": (90, 80), "ne": (140, 80), "e": (140, 120),
        "se": (140, 160), "s": (90, 160), "sw": (40, 160), "w": (40, 120),
    }


@pytest.mark.parametrize(("handle", "pointer", "expected"), [
    ("nw", (18, 24), [[140, 160], [20, 20]]),
    ("n", (117, 24), [[140, 160], [40, 20]]),
    ("ne", (183, 24), [[180, 160], [40, 20]]),
    ("e", (183, 53), [[180, 160], [40, 80]]),
    ("se", (183, 201), [[180, 200], [40, 80]]),
    ("s", (117, 201), [[140, 200], [40, 80]]),
    ("sw", (18, 201), [[140, 200], [20, 80]]),
    ("w", (18, 11), [[140, 160], [20, 80]]),
])
def test_rectangle_handles_snap_only_the_dragged_bounds(handle, pointer, expected):
    points = [[140, 160], [40, 80]]
    assert resize_schematic_points("rectangle", points, handle, pointer, spacing=20) == expected
    assert points == [[140, 160], [40, 80]]


@pytest.mark.parametrize(("handle", "pointer", "expected"), [
    ("nw", (-36, -44), [[-40, -40], [100, 100]]),
    ("n", (89, -43), [[-20, -40], [120, 100]]),
    ("ne", (144, -36), [[0, -40], [140, 100]]),
    ("e", (144, 89), [[0, -20], [140, 120]]),
    ("se", (144, 136), [[0, 0], [140, 140]]),
    ("s", (89, 144), [[-20, 0], [120, 140]]),
    ("sw", (-44, 136), [[-40, 0], [100, 140]]),
    ("w", (-44, 89), [[-40, -20], [100, 120]]),
])
def test_circle_handles_keep_the_opposite_corner_or_midpoint_fixed(handle, pointer, expected):
    result = resize_schematic_points("circle", [[0, 0], [100, 100]], handle, pointer, spacing=20)
    assert result == expected


def test_polygon_resize_scales_every_vertex_without_reordering():
    points = [[20, 20], [120, 20], [90, 60], [120, 100], [20, 100]]
    result = resize_schematic_points("polygon", points, "se", (224, 141), spacing=20)
    assert result == [[20, 20], [220, 20], [160, 80], [220, 140], [20, 140]]


def test_resize_preserves_off_grid_anchors_and_prevents_a_boundary_from_collapsing():
    points = [[101, 7], [129, 34]]
    assert resize_schematic_points("rectangle", points, "e", (100, 20), spacing=20) == [[101, 7], [120, 34]]
    assert resize_schematic_points("rectangle", points, "e", (129, 70), spacing=20) == points
    flat = [[9, 20], [9, 50], [9, 80]]
    assert resize_schematic_points("polygon", flat, "se", (129, 120), spacing=20) == [[9, 20], [9, 70], [9, 120]]


def test_resized_circle_stays_valid_when_the_centered_dimension_hits_workspace_bounds():
    result = resize_schematic_points("circle", [[99_500, 99_900], [99_580, 99_980]], "e", (100_100, 0), spacing=20)
    assert result == [[99_500, 99_880], [99_620, 100_000]]
    parsed = normalize_schematic_drawing({"id": "circle", "kind": "circle", "points": result})
    assert parsed["points"] == result
