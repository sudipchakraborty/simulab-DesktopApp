"""@brief Vector artwork and pointer gestures for schematic annotations."""

from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainterPath, QPainterPathStroker, QPen, QPolygonF
from PySide6.QtWidgets import QGraphicsItem

from ..core.schematic_drawings import DRAWING_COORDINATE_LIMIT, MAX_DRAWING_POINTS
from ..core.schematic_geometry import Point
from .theme import schematic_selection_color


_PEN_STYLES = {"solid": Qt.PenStyle.SolidLine, "dashed": Qt.PenStyle.DashLine, "dotted": Qt.PenStyle.DotLine}
_CLOSED_SHAPES = {"rectangle", "circle", "polygon"}


def _circle_corner(start: Point, target: Point) -> Point:
    """@brief Inscribe a true circle in a square with grid-snapped corners."""
    dx, dy = target[0] - start[0], target[1] - start[1]
    signs = [1 if delta > 0 or (delta == 0 and anchor < DRAWING_COORDINATE_LIMIT) else -1
             for delta, anchor in zip((dx, dy), start)]
    size = min(max(abs(dx), abs(dy)), *(DRAWING_COORDINATE_LIMIT - sign * anchor for sign, anchor in zip(signs, start)))
    return start[0] + signs[0] * size, start[1] + signs[1] * size


@dataclass
class SchematicDrawingGesture:
    """@brief Capture grid-aligned points and produce detached preview and commit records."""

    kind: str
    style: dict
    text: str
    points: list[Point] = field(default_factory=list, init=False)

    def _drawing(self, points):
        drawing = {"kind": self.kind, "style": dict(self.style), "points": [list(point) for point in points]}
        if self.kind == "text":
            drawing["text"] = self.text
        return drawing

    def press(self, point: Point) -> None:
        """@brief Anchor a drag or the first click of a two-point drawing."""
        if self.kind not in {"polygon", "text"} and not self.points:
            self.points.append(point)

    def _follow(self, point: Point) -> list[Point]:
        if self.kind == "text":
            return [point] if self.text.strip() else []
        if self.kind == "polygon":
            return self.points if point in self.points or len(self.points) == MAX_DRAWING_POINTS else [*self.points, point]
        if not self.points:
            return []
        start = self.points[0]
        if self.kind == "circle":
            point = _circle_corner(start, point)
        if start == point or (self.kind != "line" and (start[0] == point[0] or start[1] == point[1])):
            return []
        return [start, point]

    def preview(self, point: Point) -> dict | None:
        """@brief Return transient pointer geometry when there is visible artwork."""
        points = self._follow(point)
        minimum = 1 if self.kind == "text" else 2
        return self._drawing(points) if len(points) >= minimum else None

    def release(self, point: Point) -> dict | None:
        """@brief Commit a drag, second click, or text anchor, or add a polygon vertex."""
        if self.kind == "polygon":
            self.points = self._follow(point)
            return None
        return self.preview(point)

    def finish_polygon(self, point: Point | None = None) -> dict | None:
        """@brief Close the polygon once it has at least three distinct vertices."""
        if self.kind != "polygon":
            return None
        if point is not None:
            self.release(point)
        return self._drawing(self.points) if len(self.points) >= 3 else None


class SchematicDrawingItem(QGraphicsItem):
    """@brief A movable drawing rendered beneath electrical symbols and wires.
    @param drawing Validated drawing record or transient draft.
    @param commit_movement Callback after a drag release, omitted for preview items.
    """

    def __init__(self, drawing: dict, commit_movement=None):
        super().__init__()
        self.drawing = {}
        self._commit_movement = commit_movement
        if commit_movement is None:
            self.setOpacity(.68)
            self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        else:
            self.setFlags(self.GraphicsItemFlag.ItemIsSelectable | self.GraphicsItemFlag.ItemIsMovable)
            self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.set_drawing(drawing)

    def set_drawing(self, drawing: dict) -> None:
        """@brief Refresh the style and geometry and restore the authored position."""
        anchor = QPointF(*drawing["points"][0])
        if drawing != self.drawing:
            self.prepareGeometryChange()
            self.drawing = drawing
            self._relative_points = [QPointF(*point) - anchor for point in drawing["points"]]
            self._style = drawing["style"]
            self._kind = drawing["kind"]
            if self._kind == "text":
                self._create_text(drawing["text"])
            else:
                self._create_shape()
            self.setZValue(11 if self._commit_movement is None else (-1.4 if self._kind == "text" else -1.5))
        self.setPos(anchor)
        self.update()

    def _create_text(self, text):
        self._font = QFont("Segoe UI")
        self._font.setPixelSize(round(self._style["fontSize"]))
        metrics = QFontMetricsF(self._font)
        self._lines = [line.expandtabs(4) for line in text.split("\n")]
        self._line_spacing = metrics.lineSpacing()
        self._ascent = metrics.ascent()
        self._hit = QPainterPath()
        for index, line in enumerate(self._lines):
            if line:
                baseline = QPointF(0, self._ascent + index * self._line_spacing)
                ink = metrics.boundingRect(line).translated(baseline)
                box = QRectF(0, index * self._line_spacing, metrics.horizontalAdvance(line), metrics.height())
                self._hit.addRect(box.united(ink))

    def _create_shape(self):
        self._path = QPainterPath()
        if self._kind in {"rectangle", "circle"}:
            bounds = QRectF(*self._relative_points).normalized()
            if self._kind == "rectangle":
                self._path.addRect(bounds)
            else:
                self._path.addEllipse(bounds)
        else:
            self._path.addPolygon(QPolygonF(self._relative_points))
            if self._kind == "polygon" and len(self._relative_points) >= 3:
                self._path.closeSubpath()
        self._filled = self._style["filled"] and self._kind in _CLOSED_SHAPES and self._path.elementCount() > 2
        hit_stroke = QPainterPathStroker()
        hit_stroke.setWidth(max(8, self._style["lineWidth"] + 4))
        hit_stroke.setCapStyle(Qt.PenCapStyle.RoundCap)
        hit_stroke.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        self._hit = hit_stroke.createStroke(self._path)
        if self._filled:
            self._hit = self._hit.united(self._path)

    def points_at(self, position: QPointF) -> list[list[float]]:
        """@brief Translate the stored geometry to the supplied scene anchor."""
        x, y = self.drawing["points"][0]
        dx, dy = position.x() - x, position.y() - y
        return [[px + dx, py + dy] for px, py in self.drawing["points"]]

    def boundingRect(self) -> QRectF:
        return self._hit.boundingRect()

    def shape(self) -> QPainterPath:
        return self._hit

    def paint(self, painter, _option, _widget=None):
        color = QColor(schematic_selection_color() if self.isSelected() else self._style["strokeColor"])
        if self._kind == "text":
            painter.setFont(self._font)
            painter.setPen(color)
            for index, line in enumerate(self._lines):
                painter.drawText(QPointF(0, self._ascent + index * self._line_spacing), line)
            return
        pen = QPen(color, self._style["lineWidth"], _PEN_STYLES[self._style["lineStyle"]],
                   Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(QColor(self._style["fillColor"]) if self._filled else Qt.BrushStyle.NoBrush)
        painter.drawPath(self._path)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if self._commit_movement is not None:
            self._commit_movement()
