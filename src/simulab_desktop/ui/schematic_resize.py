"""@brief Screen-sized resize handles and transient geometry for schematic drawings."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen

from ..core.schematic_resize import resize_schematic_points, schematic_resize_handles
from .theme import canvas_colors, schematic_selection_color


RESIZE_CURSORS = {
    "nw": Qt.CursorShape.SizeFDiagCursor, "n": Qt.CursorShape.SizeVerCursor,
    "ne": Qt.CursorShape.SizeBDiagCursor, "e": Qt.CursorShape.SizeHorCursor,
    "se": Qt.CursorShape.SizeFDiagCursor, "s": Qt.CursorShape.SizeVerCursor,
    "sw": Qt.CursorShape.SizeBDiagCursor, "w": Qt.CursorShape.SizeHorCursor,
}
_HANDLE_SIZE = 7
_HIT_RADIUS = 6
_MIN_HALF_SIDE = 10


def _viewport_handles(item, transform):
    nodes = schematic_resize_handles(item.points_at(item.pos()))
    bounds = QRectF(transform.map(QPointF(*nodes["nw"])), transform.map(QPointF(*nodes["se"]))).normalized()
    center = bounds.center()
    # Keep all eight grips distinguishable even when a tiny shape is zoomed out.
    half_width = max(bounds.width() / 2, _MIN_HALF_SIDE)
    half_height = max(bounds.height() / 2, _MIN_HALF_SIDE)
    return schematic_resize_handles(((center.x() - half_width, center.y() - half_height),
                                     (center.x() + half_width, center.y() + half_height)))


def resize_handle_at(item, transform, pointer) -> str | None:
    """@brief Pick the nearest visible handle within its screen-space hit area.
    @param item Selected schematic drawing.
    @param transform Scene-to-viewport transformation.
    @param pointer Pointer in viewport coordinates.
    @return Handle role or None.
    """
    hits = []
    for handle, (x, y) in _viewport_handles(item, transform).items():
        dx, dy = abs(x - pointer.x()), abs(y - pointer.y())
        if max(dx, dy) <= _HIT_RADIUS:
            hits.append((dx * dx + dy * dy, handle))
    return min(hits)[1] if hits else None


def paint_resize_handles(painter: QPainter, item) -> None:
    """@brief Paint editor-only resize grips at a constant screen size.
    @param painter Foreground painter with a scene-space transform.
    @param item Selected schematic drawing whose bounds carry the handles.
    """
    positions = _viewport_handles(item, painter.worldTransform())
    painter.save()
    painter.resetTransform()
    painter.setPen(QPen(QColor(schematic_selection_color()), 1.4))
    painter.setBrush(QColor(canvas_colors()["page"]))
    half = _HANDLE_SIZE / 2
    for x, y in positions.values():
        painter.drawRect(QRectF(x - half, y - half, _HANDLE_SIZE, _HANDLE_SIZE))
    painter.restore()


class SchematicResizeGesture:
    """@brief Resize a drawing using its geometry at mouse press as the baseline.
    @param item Live drawing whose preview will be updated.
    @param handle Pressed handle role.
    @param pointer Initial pointer in scene coordinates.
    """

    def __init__(self, item, handle: str, pointer: QPointF):
        self.item = item
        self.handle = handle
        self.original = item.drawing
        self._origin = pointer
        self._anchor = QPointF(*schematic_resize_handles(self.original["points"])[handle])

    def preview(self, pointer: QPointF, *, spacing: float) -> None:
        """@brief Render the latest resize without changing the workspace.
        @param pointer Current pointer in scene coordinates.
        @param spacing Active snap-grid spacing.
        """
        delta = pointer - self._origin
        points = self.original["points"]
        if not delta.isNull():
            target = self._anchor + delta
            points = resize_schematic_points(self.original["kind"], points, self.handle,
                                             (target.x(), target.y()), spacing=spacing)
        self.item.set_drawing({**self.original, "points": points})
