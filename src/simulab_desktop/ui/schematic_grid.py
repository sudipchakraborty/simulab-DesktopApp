"""@brief Schematic grid rendering and placement snapping in scene coordinates."""

from dataclasses import dataclass, replace
from math import ceil, floor, hypot

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen

from ..core.grid_geometry import snap_grid_coordinate, visible_grid_step
from ..core.schematic_geometry import Point, wire_points
from .theme import DARK_WHITE_CANVAS, DARK_WHITE_PAGE, canvas_colors, current_canvas_theme


GRID_STYLES = {"dots": "Dots", "lines": "Lines"}
GRID_SPACINGS = (5, 10, 20, 40, 80, 160)
GRID_STYLE_SETTING = "schematicGridStyle"
GRID_SPACING_SETTING = "schematicGridSpacing"


@dataclass(frozen=True)
class SchematicGridSettings:
    """@brief Describe the grid style and base spacing in schematic units."""

    style: str = "dots"
    spacing: float = 20
    resolution: int = 1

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

    def with_resolution(self, resolution: int) -> "SchematicGridSettings":
        """@brief Derive a canvas grid with the requested subdivision of the base interval.
        @param resolution Positive number of snap intervals per base grid step.
        @return Grid with the same style and effective snap spacing.
        """
        if resolution == self.resolution:
            return self
        return replace(self, spacing=self.base_spacing / resolution, resolution=resolution)

    @property
    def base_spacing(self) -> float:
        """@return Spacing before applying the shared subdivision."""
        return self.spacing * self.resolution

    @property
    def refined_spacing(self) -> float:
        """@return Explicit fine-grid step, or zero for gestures that default to continuous movement."""
        return self.spacing if self.resolution > 1 else 0

    def snap_point(self, position: Point) -> Point:
        """@brief Snap a free placement to the same lattice used by the page grid.
        @param position Candidate in schematic scene units.
        @return Bounded coordinates at the nearest grid intersection.
        """
        return (snap_grid_coordinate(position[0], self.spacing, 100_000),
                snap_grid_coordinate(position[1], self.spacing, 100_000))

    def wire_bias(self, start: Point, end: Point, style: str) -> float:
        """@brief Align automatically generated bends while retaining their route style.
        @param start Exact starting endpoint.
        @param end Exact ending endpoint.
        @param style Wire routing style used for the segment.
        @return Fraction along the available lead for the first bend, or the usual midpoint.
        """
        route = wire_points(start, end, style)
        if len(route) == 2 or route[1] == start:
            return .5
        bend = route[1]
        axis = 0 if bend[0] != start[0] else 1
        # Both bend styles split the available lead evenly before snapping.
        lead = 2 * (bend[axis] - start[axis])
        bias = (self.snap_point(bend)[axis] - start[axis]) / lead
        return bias if 0 <= bias <= 1 else .5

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
                         settings: SchematicGridSettings = SchematicGridSettings(), *,
                         minimum_pixels: float = 5) -> None:
    """@brief Draw a page-aligned grid using a readable interval at the current zoom.
    @param painter Painter in schematic scene coordinates.
    @param area Exposed canvas region, also used to clip the grid.
    @param color Grid ink supplied by the host.
    @param settings Appearance of this page's grid in scene coordinates.
    @param minimum_pixels Positive minimum screen spacing between visible grid marks.
    """
    transform = painter.transform()
    scale = min(hypot(transform.m11(), transform.m12()), hypot(transform.m21(), transform.m22()))
    if area.isEmpty() or scale <= 0:
        return
    step = visible_grid_step(settings.spacing, scale, minimum_pixels=minimum_pixels)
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


def paint_themed_schematic_grid(painter: QPainter, area: QRectF, settings: SchematicGridSettings) -> None:
    """@brief Draw a schematic grid using the active theme's color and density.
    @param painter Painter in schematic scene coordinates.
    @param area Visible area of the grid.
    @param settings Shared schematic grid style and resolution.
    """
    minimum_pixels = 5
    if current_canvas_theme() in (DARK_WHITE_CANVAS, DARK_WHITE_PAGE):
        minimum_pixels = 16 if settings.style == "lines" else 12
    paint_schematic_grid(painter, area, QColor(canvas_colors()["grid"]), settings, minimum_pixels=minimum_pixels)
