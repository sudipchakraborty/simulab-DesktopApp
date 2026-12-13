"""@brief Transient point-to-point measurements for a schematic viewport."""

from collections.abc import Iterable
from math import hypot

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen

from ..core.units import SYMBOL_UNITS_PER_MM
from .editor_grid import format_length_mm
from .theme import canvas_colors


MEASUREMENT_UNITS = {"mm": "Millimetres (mm)", "mil": "Mils (mil)"}
MEASUREMENT_UNIT_SETTING = "schematicMeasurementUnit"


def nearest_line_point(point: QPointF, lines: Iterable[QLineF], tolerance: float) -> tuple[QPointF, QLineF | None]:
    """@brief Resolve the nearest point on a set of visible, finite line segments.
    @param point Cursor position in scene coordinates.
    @param lines Visible line segments ordered by hit priority for equal distances.
    @param tolerance Maximum snap distance in scene units.
    @return The projected point and its line, or the original point and None outside tolerance.
    """
    nearest, hit = point, None
    distance_squared = tolerance * tolerance
    for line in lines:
        start = line.p1()
        vector = line.p2() - start
        length_squared = QPointF.dotProduct(vector, vector)
        if not length_squared:
            continue
        position = QPointF.dotProduct(point - start, vector) / length_squared
        projected = start + max(0, min(1, position)) * vector
        offset = point - projected
        candidate_distance_squared = QPointF.dotProduct(offset, offset)
        if candidate_distance_squared < distance_squared:
            nearest, hit = projected, line
            distance_squared = candidate_distance_squared
    return nearest, hit


class SchematicMeasurement:
    """@brief Keep a temporary measurement independent of the document and its undo history.
    @param unit Initial display unit, mm or mil.
    """

    def __init__(self, unit: str = "mm"):
        self.unit = unit
        self.start: QPointF | None = None
        self.end: QPointF | None = None
        self.complete = False

    @property
    def unit(self) -> str:
        """@return The measurement's display unit."""
        return self._unit

    @unit.setter
    def unit(self, unit: str) -> None:
        """@brief Apply a display unit, falling back to millimetres for invalid settings.
        @param unit Candidate display unit.
        """
        self._unit = unit if isinstance(unit, str) and unit in MEASUREMENT_UNITS else "mm"

    @property
    def label(self) -> str:
        """@return The straight-line distance and unit, or an empty label while waiting for a point."""
        if self.start is None or self.end is None:
            return ""
        distance_mm = hypot(self.end.x() - self.start.x(), self.end.y() - self.start.y()) / SYMBOL_UNITS_PER_MM
        decimals = 4 if self.unit == "mm" else 2
        return f"{format_length_mm(distance_mm, self.unit, decimals=decimals)} {self.unit}"

    def endpoint(self, point: QPointF, *, axis_locked: bool) -> QPointF:
        """@brief Project the second point onto the dominant axis when requested.
        @param point Free or pin-snapped scene position.
        @param axis_locked Constrain the next endpoint to horizontal or vertical.
        @return The scene point used for preview or placement.
        """
        if not axis_locked or self.start is None or self.complete:
            return point
        delta = point - self.start
        if abs(delta.x()) >= abs(delta.y()):
            return QPointF(point.x(), self.start.y())
        return QPointF(self.start.x(), point.y())

    def click(self, point: QPointF) -> None:
        """@brief Set the next endpoint or start a fresh measurement after a completed pair.
        @param point Chosen scene coordinate, snapped by the host when applicable.
        """
        if self.start is None or self.complete:
            self.start = QPointF(point)
            self.end = None
            self.complete = False
        else:
            self.end = QPointF(point)
            self.complete = True

    def preview(self, point: QPointF | None) -> None:
        """@brief Track the provisional endpoint while the first point is set.
        @param point Current scene coordinate, or None to hide the preview.
        """
        if self.start is not None and not self.complete:
            self.end = QPointF(point) if point is not None else None

    def clear(self) -> None:
        """@brief Discard the measurement endpoints and preview."""
        self.start = self.end = None
        self.complete = False

    def paint(self, painter: QPainter) -> None:
        """@brief Draw a screen-sized measurement overlay on a schematic view.
        @param painter Foreground painter with its world transform in scene coordinates.
        """
        if self.start is None:
            return
        transform = painter.worldTransform()
        start = transform.map(self.start)
        end = transform.map(self.end) if self.end is not None else None
        colors = canvas_colors()
        accent = QColor(colors["accent"])
        surface = QColor(colors["page"])
        painter.save()
        painter.resetTransform()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if end is not None:
            style = Qt.PenStyle.SolidLine if self.complete else Qt.PenStyle.DashLine
            painter.setPen(QPen(accent, 1.6, style))
            painter.drawLine(start, end)
        painter.setPen(QPen(accent, 1.5))
        painter.setBrush(surface)
        painter.drawEllipse(start, 3.5, 3.5)
        if end is not None:
            painter.drawEllipse(end, 3.5, 3.5)
            self._paint_label(painter, (start + end) / 2, colors["ink"])
        painter.restore()

    def _paint_label(self, painter: QPainter, midpoint: QPointF, ink: str) -> None:
        font = QFont(painter.font())
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        label = self.label
        metrics = painter.fontMetrics()
        width, height = metrics.horizontalAdvance(label) + 14, metrics.height() + 6
        logical, _ = painter.deviceTransform().inverted()
        viewport = logical.mapRect(QRectF(painter.viewport())).adjusted(4, 4, -4, -4)
        x = min(max(midpoint.x() - width / 2, viewport.left()), max(viewport.left(), viewport.right() - width))
        y = midpoint.y() - height - 8
        if y < viewport.top():
            y = midpoint.y() + 8
        y = min(max(y, viewport.top()), max(viewport.top(), viewport.bottom() - height))
        badge = QRectF(x, y, width, height)
        painter.drawRoundedRect(badge, 4, 4)
        painter.setPen(QColor(ink))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, label)
