"""@brief Schematic grid rendering and drag snapping in scene coordinates."""

from dataclasses import dataclass
from math import ceil, floor, hypot

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen

from .editor_grid import snap_grid_coordinate, visible_grid_step


GRID_STYLES = {"dots": "Dots", "lines": "Lines"}
GRID_SPACINGS = (5, 10, 20, 40, 80, 160)
GRID_STYLE_SETTING = "schematicGridStyle"
GRID_SPACING_SETTING = "schematicGridSpacing"


@dataclass(frozen=True)
class SchematicGridSettings:
    """@brief Describe the grid style and base spacing in schematic units."""

    style: str = "dots"
    spacing: int = 20

    @classmethod
    def from_profile(cls, settings) -> "SchematicGridSettings":
        """@brief Restore supported grid choices with compatible defaults.
        @param settings Local user profile mapping.
        """
        defaults = cls()
        style = settings.get(GRID_STYLE_SETTING)
        spacing = settings.get(GRID_SPACING_SETTING)
        return cls(style if isinstance(style, str) and style in GRID_STYLES else defaults.style,
                   spacing if type(spacing) is int and spacing in GRID_SPACINGS else defaults.spacing)

    def snap_drag_offset(self, anchor: QPointF, offset: QPointF, bounds: QRectF, *,
                         coordinate_limit: float = 100_000) -> QPointF:
        """@brief Snap an anchor while translating a group by a shared offset.
        @param anchor Original position of the component used as the snap point.
        @param offset Raw pointer displacement in schematic scene units.
        @param bounds Extents of the moving items' original positions.
        @param coordinate_limit Maximum absolute position allowed by the document.
        @return Grid-aligned displacement that keeps the group inside the coordinate range.
        """
        if offset.isNull():
            return QPointF()
        spacing = self.spacing

        def snap_axis(start, delta, first, last):
            minimum = ceil((start - coordinate_limit - first) / spacing) * spacing
            maximum = floor((start + coordinate_limit - last) / spacing) * spacing
            if minimum > maximum:
                return 0.0
            target = snap_grid_coordinate(start + delta, spacing, coordinate_limit)
            return min(maximum, max(minimum, target)) - start

        return QPointF(snap_axis(anchor.x(), offset.x(), bounds.left(), bounds.right()),
                       snap_axis(anchor.y(), offset.y(), bounds.top(), bounds.bottom()))


def paint_schematic_grid(painter: QPainter, area: QRectF, color: QColor,
                         settings: SchematicGridSettings = SchematicGridSettings()) -> None:
    """@brief Draw a page-aligned grid using a readable interval at the current zoom.
    @param painter Painter in schematic scene coordinates.
    @param area Exposed part of the schematic page, also used to clip the grid.
    @param color Grid ink supplied by the host.
    @param settings Appearance of this page's grid in scene coordinates.
    """
    transform = painter.transform()
    scale = min(hypot(transform.m11(), transform.m12()), hypot(transform.m21(), transform.m22()))
    if area.isEmpty() or scale <= 0:
        return
    step = visible_grid_step(settings.spacing, scale, minimum_pixels=5)
    columns = range(ceil(area.left() / step), ceil(area.right() / step))
    rows = range(ceil(area.top() / step), ceil(area.bottom() / step))
    pen = QPen(color, 1)
    pen.setCosmetic(True)
    painter.save()
    try:
        painter.setClipRect(area, Qt.ClipOperation.IntersectClip)
        painter.setPen(pen)
        if settings.style == "lines":
            painter.drawLines([QLineF(x * step, area.top(), x * step, area.bottom()) for x in columns])
            painter.drawLines([QLineF(area.left(), y * step, area.right(), y * step) for y in rows])
        else:
            for y in rows:
                painter.drawPoints([QPointF(x * step, y * step) for x in columns])
    finally:
        painter.restore()
