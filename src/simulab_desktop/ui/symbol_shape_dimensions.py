"""@brief Numeric sizing for symbol artwork encoded in normalized coordinates."""

from dataclasses import asdict, replace
from math import hypot

from PySide6.QtCore import QRectF

from .symbol_artwork import symbol_artwork_path


def rebase_shape(shape, scale):
    """@brief Express fixed scene geometry in an expanded normalized drawing frame.
    @param shape The stored artwork primitive.
    @param scale Ratio of old to new frame size for each axis.
    @return The same shape expressed relative to the expanded frame.
    """
    scale_x, scale_y = scale
    return replace(shape, points=tuple((x * scale_x, y * scale_y) for x, y in shape.points))


def _geometry(shape, width, height):
    points = tuple((x * width, y * height) for x, y in shape.points)
    xs, ys = zip(*points, strict=True)
    return points, min(xs), min(ys), max(xs), max(ys)


def shape_dimensions(shape, width, height, *, coordinate_limits=(0.0, 1.0)):
    """@brief Return editable dimensions as value and maximum pairs in scene units.
    @param shape Artwork to measure.
    @param width Width of the coordinate frame in scene units.
    @param height Height of the coordinate frame in scene units.
    @param coordinate_limits Minimum and maximum normalized coordinates for this object.
    """
    points, left, top, right, bottom = _geometry(shape, width, height)
    span_x, span_y = right - left, bottom - top
    minimum, maximum = coordinate_limits
    if shape.kind == "line":
        anchor_x, anchor_y = points[0]
        limit_x = maximum * width - anchor_x if points[1][0] >= anchor_x else anchor_x - minimum * width
        limit_y = maximum * height - anchor_y if points[1][1] >= anchor_y else anchor_y - minimum * height
    else:
        limit_x, limit_y = maximum * width - left, maximum * height - top
    factor = min(limit_x / span_x if span_x else float("inf"), limit_y / span_y if span_y else float("inf"))
    result = {}
    if shape.kind in ("line", "polyline", "polygon") and (span_x or span_y):
        path = points + (points[0],) if shape.kind == "polygon" else points
        length = sum(hypot(x2 - x1, y2 - y1) for (x1, y1), (x2, y2) in zip(path, path[1:]))
        result["length"] = (length, length * factor)
    if shape.kind == "text":
        glyph_height = symbol_artwork_path(QRectF(0, 0, width, height), asdict(shape)).boundingRect().height()
        if glyph_height:
            result["text_size"] = (glyph_height, glyph_height * factor)
    elif shape.kind != "line":
        if span_x:
            result["width"] = (span_x, limit_x)
        if span_y:
            result["height"] = (span_y, limit_y)
    return result


def resize_shape_dimension(shape, width, height, key, value, *, coordinate_limits=(0.0, 1.0)):
    """@brief Resize an artwork dimension while retaining the current direction or proportions."""
    dimension = shape_dimensions(shape, width, height, coordinate_limits=coordinate_limits).get(key)
    if not dimension or value <= 0:
        return shape
    original, limit = dimension
    scale = min(value, limit) / original
    _, left, top, _, _ = _geometry(shape, width, height)
    x0, y0 = shape.points[0] if shape.kind == "line" else (left / width, top / height)
    sx = 1 if key == "height" else scale
    sy = 1 if key == "width" else scale
    minimum, maximum = coordinate_limits
    points = tuple((min(maximum, max(minimum, x0 + (x - x0) * sx)),
                    min(maximum, max(minimum, y0 + (y - y0) * sy)))
                   for x, y in shape.points)
    return replace(shape, points=points)
