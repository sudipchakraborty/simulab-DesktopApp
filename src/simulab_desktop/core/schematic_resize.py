"""@brief Grid-aware bounding-box resize geometry for schematic artwork."""

from collections.abc import Sequence
from math import ceil, floor

from .schematic_drawings import DRAWING_COORDINATE_LIMIT
from .schematic_geometry import Point


RESIZABLE_SCHEMATIC_KINDS = frozenset({"rectangle", "circle", "polygon"})
_HANDLE_DIRECTIONS = {
    "nw": (-1, -1), "n": (0, -1), "ne": (1, -1), "e": (1, 0),
    "se": (1, 1), "s": (0, 1), "sw": (-1, 1), "w": (-1, 0),
}


def _bounds(points):
    x, y = zip(*points)
    return (min(x), max(x)), (min(y), max(y))


def _axis_position(bounds, direction):
    first, last = bounds
    if direction == 0:
        return first + (last - first) / 2
    return first if direction < 0 else last


def schematic_resize_handles(points: Sequence[Sequence[float]]) -> dict[str, Point]:
    """@brief Locate the four corners and four side midpoints of a drawing.
    @param points Nonempty sequence of validated drawing coordinates.
    @return Handle keys clockwise from the top-left corner and their scene coordinates.
    """
    horizontal, vertical = _bounds(points)
    return {
        handle: (_axis_position(horizontal, dx), _axis_position(vertical, dy))
        for handle, (dx, dy) in _HANDLE_DIRECTIONS.items()
    }


def _snap_boundary(target, anchor, direction, minimum_span, maximum_span, spacing):
    """@brief Snap the dragged edge in directed space while keeping the anchor fixed."""
    start = direction * anchor
    lower, upper = start + minimum_span, min(start + maximum_span, DRAWING_COORDINATE_LIMIT)
    target *= direction
    if spacing:
        first, last = ceil(lower / spacing), floor(upper / spacing)
        if first <= last:
            target = min(last, max(first, round(target / spacing))) * spacing
    # A shape at the coordinate limit can have less than one grid step left.
    return direction * min(upper, max(lower, target))


def _resized_axis(bounds, direction, target, spacing):
    first, last = bounds
    if direction == 0 or first == last or target == _axis_position(bounds, direction):
        return bounds
    anchor = _axis_position(bounds, -direction)
    edge = _snap_boundary(target, anchor, direction, min(last - first, 1.0),
                          DRAWING_COORDINATE_LIMIT - direction * anchor, spacing)
    return (edge, anchor) if direction < 0 else (anchor, edge)


def _circle_axes(bounds, directions, pointer, spacing):
    active = [axis for axis, direction in enumerate(directions) if direction]
    anchor = tuple(_axis_position(extent, -direction) for extent, direction in zip(bounds, directions))
    maximum = min(
        DRAWING_COORDINATE_LIMIT - direction * coordinate if direction
        else 2 * (DRAWING_COORDINATE_LIMIT - abs(coordinate))
        for coordinate, direction in zip(anchor, directions)
    )
    if maximum <= 0:
        return bounds
    minimum = min(1.0, maximum, *(last - first for first, last in bounds))

    # Project a corner drag onto its diagonal. For a side drag, use its normal axis.
    size = sum((pointer[axis] - anchor[axis]) * directions[axis] for axis in active) / len(active)
    axis = max(active, key=lambda index: abs(pointer[index] - _axis_position(bounds[index], directions[index])))
    direction = directions[axis]
    edge = _snap_boundary(anchor[axis] + direction * size, anchor[axis], direction, minimum, maximum, spacing)
    size = abs(edge - anchor[axis])

    result = []
    for coordinate, direction in zip(anchor, directions):
        if direction:
            edge = coordinate + direction * size
            first, last = sorted((coordinate, edge))
        else:
            first, last = coordinate - size / 2, coordinate + size / 2
        first, last = max(-DRAWING_COORDINATE_LIMIT, first), min(DRAWING_COORDINATE_LIMIT, last)
        if first == last:
            return bounds
        result.append((first, last))
    return tuple(result)


def _scale_coordinate(value, previous, resized):
    if previous == resized:
        return value
    first, last = previous
    if value == first:
        return resized[0]
    if value == last:
        return resized[1]
    fraction = (value - first) / (last - first)
    return resized[0] + fraction * (resized[1] - resized[0])


def resize_schematic_points(kind: str, points: Sequence[Sequence[float]], handle: str,
                            pointer: Point, *, spacing: float) -> list[list[float]]:
    """@brief Resize a rectangle, circle, or polygon from one of its eight handles.
    @param kind Validated drawing kind.
    @param points Original drawing points in their stored order.
    @param handle Corner or midpoint key returned by schematic_resize_handles.
    @param pointer Desired scene coordinates of the dragged handle.
    @param spacing Schematic grid interval in scene units, or zero for no snapping.
    @return Resized points with fixed opposite bounds and a true circle where applicable.
    """
    if kind not in RESIZABLE_SCHEMATIC_KINDS:
        raise ValueError(f"Drawing cannot be resized: {kind}")
    bounds = _bounds(points)
    directions = _HANDLE_DIRECTIONS[handle]
    if all(not direction or target == _axis_position(extent, direction)
           for extent, direction, target in zip(bounds, directions, pointer)):
        return [list(point) for point in points]
    if kind == "circle":
        resized = _circle_axes(bounds, directions, pointer, spacing)
    else:
        resized = tuple(_resized_axis(extent, direction, target, spacing)
                        for extent, direction, target in zip(bounds, directions, pointer))
    return [[_scale_coordinate(value, previous, current) for value, previous, current in zip(point, bounds, resized)]
            for point in points]
