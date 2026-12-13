"""@brief Build canvas selection and resize geometry from native PCB inspection rows."""

from dataclasses import dataclass
from math import dist

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QFont, QFontMetricsF, QPainterPath, QTransform

from ..pcb.native_artwork import MAX_REFERENCE_IMAGE_MM
from ..pcb.native_clearance import arc_points


_SHAPES = {"line", "rect", "circle", "arc", "poly", "curve"}
_IMAGE_EDGES = (("x", -1.), ("x", 1.), ("y", -1.), ("y", 1.))
IMAGE_EDGE_HANDLE_START = 4


def _corners(rect):
    return rect.topLeft(), rect.topRight(), rect.bottomLeft(), rect.bottomRight()


def _path(points, *, close=False, curve=False):
    path = QPainterPath(QPointF(*points[0]))
    if curve and len(points) == 4:
        path.cubicTo(*(QPointF(*xy) for xy in points[1:]))
    else:
        for xy in points[1:]:
            path.lineTo(QPointF(*xy))
    if close:
        path.closeSubpath()
    return path


def _rectangle(rect):
    path = QPainterPath()
    path.addRect(rect)
    return path


def _shape(kind, points):
    if kind == "rect":
        return _rectangle(QRectF(*(QPointF(*xy) for xy in points)).normalized())
    if kind == "circle":
        path = QPainterPath()
        center, edge = points
        radius = dist(center, edge)
        path.addEllipse(QPointF(*center), radius, radius)
        return path
    if kind == "arc" and len(points) == 3:
        points = arc_points(*points)
    return _path(points, close=kind == "poly", curve=kind == "curve")


def _label(row):
    font = QFont("Segoe UI")
    font.setPixelSize(100)
    metrics = QFontMetricsF(font)
    advance = metrics.horizontalAdvance(row["text"])
    justify = row["justify"]
    origin = 0. if "left" in justify else -advance if "right" in justify else -advance / 2
    baseline = 100. if "top" in justify else 0. if "bottom" in justify else 35.
    text = QPainterPath()
    text.addText(QPointF(origin, baseline), font, row["text"])
    transform = QTransform()
    transform.translate(row["x"], row["y"])
    transform.rotate(-row["angle"])
    scale = max(.05, row["size"][1]) / 100.
    transform.scale(-scale if "mirror" in justify else scale, scale)
    return transform.map(text), tuple(transform.map(handle) for handle in _corners(text.boundingRect()))


def _image_transform(row):
    """@brief Map the image's local rectangle into rotated board coordinates."""
    transform = QTransform()
    transform.translate(*row["center"])
    transform.rotate(-row["angle"])
    return transform


def _image_edge_resize(row, edge, target):
    """@brief Stretch an image along one local axis with the opposite edge fixed.
    @param row Inspected image geometry in board millimetres.
    @param edge Index into the image's local edge handles.
    @param target Current pointer location in board coordinates.
    @return Image geometry for the resize request and its preview path on the board.
    """
    axis, direction = _IMAGE_EDGES[edge]
    transform = _image_transform(row)
    local_pointer = transform.inverted()[0].map(target)
    width, height = row["width"], row["height"]
    initial_size, cursor = (width, local_pointer.x()) if axis == "x" else (height, local_pointer.y())
    fixed_edge = -direction * initial_size / 2
    size = max(initial_size * .01, min(initial_size * 100., MAX_REFERENCE_IMAGE_MM, direction * (cursor - fixed_edge)))
    middle = fixed_edge + direction * size / 2
    local_center = QPointF(middle, 0.) if axis == "x" else QPointF(0., middle)
    dimensions = (size, height) if axis == "x" else (width, size)
    rect = QRectF(0., 0., *dimensions)
    rect.moveCenter(local_center)
    fields = {"image_axis": axis, "image_size": dimensions, "image_center": transform.map(local_center).toTuple()}
    return fields, transform.map(_rectangle(rect))


@dataclass(frozen=True)
class CanvasObject:
    """@brief Selectable PCB geometry with optional board-space resize handles."""

    key: str
    kind: str
    row: dict
    path: QPainterPath
    filled: bool = False
    handles: tuple = ()

    @property
    def locked(self):
        return self.row.get("locked") or self.row.get("group_locked")

    def resize(self, handle, target):
        """@brief Return native request fields and tentative display geometry for a handle drag.
        @param handle Index of the dragged handle.
        @param target Pointer location in board coordinates.
        """
        if self.kind == "image" and handle >= IMAGE_EDGE_HANDLE_START:
            return _image_edge_resize(self.row, handle - IMAGE_EDGE_HANDLE_START, target)
        if self.kind in {"text", "image"}:
            center = QPointF(*self.row["center"]) if self.kind == "image" else QPointF(self.row["x"], self.row["y"])
            vector, next_vector = self.handles[handle] - center, target - center
            length = QPointF.dotProduct(vector, vector)
            factor = max(.01, min(100., QPointF.dotProduct(vector, next_vector) / length)) if length else 1.
            transform = QTransform()
            transform.translate(center.x(), center.y())
            transform.scale(factor, factor)
            transform.translate(-center.x(), -center.y())
            return {"scale": factor}, transform.map(self.path)
        if self.kind == "rect":
            opposite = self.handles[3 - handle]
            rect = QRectF(opposite, target).normalized()
            points = (rect.topLeft().toTuple(), rect.bottomRight().toTuple())
        elif self.kind == "circle":
            center = self.row["points"][0]
            radius = max(.01, dist(center, target.toTuple()))
            points = (center, (center[0] + radius, center[1]))
        else:
            points = list(self.row["points"])
            points[handle] = target.toTuple()
        return {"points": tuple(points)}, _shape(self.kind, points)


def canvas_objects(info, design, layers):
    """@brief Yield paths for visible artwork, labels, components and copper."""
    visible = set(layers)
    for row in design.get("texts", ()):
        if (key := row.get("selection_key")) and row.get("layer") in visible and row.get("text"):
            path, handles = _label(row)
            if not path.isEmpty():
                yield CanvasObject(key, "text", row, path, True, handles)
    for row in design.get("graphics", ()):
        key, kind, points = row.get("selection_key"), row["kind"], row["points"]
        if not key or kind not in _SHAPES or row.get("layer") not in visible:
            continue
        path = _shape(kind, points)
        if kind == "rect":
            handles = _corners(path.boundingRect())
        elif kind == "circle":
            x, y = points[0]
            radius = dist(*points)
            handles = (QPointF(x + radius, y), QPointF(x - radius, y), QPointF(x, y + radius), QPointF(x, y - radius))
        else:
            handles = tuple(QPointF(*xy) for xy in points)
        yield CanvasObject(key, kind, row, path, row.get("fill", False), handles)
    for row in design.get("images", ()):
        if not row.get("uuid") or row["layer"] not in visible:
            continue
        width, height = row["width"], row["height"]
        rect = QRectF(-width / 2, -height / 2, width, height)
        transform = _image_transform(row)
        edges = tuple(QPointF(direction * width / 2, 0.) if axis == "x" else QPointF(0., direction * height / 2)
                      for axis, direction in _IMAGE_EDGES)
        handles = tuple(transform.map(handle) for handle in (*_corners(rect), *edges))
        yield CanvasObject(row["uuid"], "image", row, transform.map(_rectangle(rect)), True, handles)
    for row in info.get("footprint_locations", ()):
        placement_layer = row.get("layer") or ("B.Cu" if row.get("side") == "back" else "F.Cu")
        if row.get("uuid") and row.get("bounds") and any(layer.startswith(placement_layer[:2]) for layer in visible):
            x1, y1, x2, y2 = row["bounds"]
            rect = QRectF(x1, y1, x2 - x1, y2 - y1)
            yield CanvasObject(row["uuid"], "footprint", row, _rectangle(rect), True)
    for collection, kind in (("tracks", "track"), ("arcs", "track-arc"), ("vias", "via")):
        for row in design.get(collection, ()):
            if not row.get("uuid") or not visible.intersection(row.get("layers") or (row.get("layer"),)):
                continue
            if kind == "via":
                radius = row["size"] / 2
                path = QPainterPath()
                path.addEllipse(QPointF(row["x"], row["y"]), radius, radius)
            elif kind == "track-arc":
                path = _shape("arc", (row["start"], row["mid"], row["end"]))
            else:
                path = _path((row["start"], row["end"]))
            yield CanvasObject(row["uuid"], kind, row, path, kind == "via")
