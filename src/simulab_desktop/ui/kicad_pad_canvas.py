"""@brief Interactive millimetre coordinates for editing standard KiCad pads."""

from dataclasses import replace
from math import atan2, degrees, hypot

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPalette, QPen, QTransform
from PySide6.QtWidgets import QWidget

from ..footprints.preview_style import FootprintPreviewColors
from .editor_preferences import CanvasCrosshair, editor_preferences
from .footprint_canvas_tools import EditableBounds, FootprintCanvasTools
from .schematic_grid import paint_schematic_grid


def _paths(pad):
    rect = QRectF(-pad.width / 2, -pad.height / 2, pad.width, pad.height)
    body, drill = QPainterPath(), QPainterPath()
    if pad.shape == "rect":
        body.addRect(rect)
    elif pad.shape in ("oval", "roundrect"):
        ratio = 0.5 if pad.shape == "oval" else pad.corner_ratio or 0.25
        radius = min(pad.width, pad.height) * ratio
        body.addRoundedRect(rect, radius, radius)
    else:
        body.addEllipse(rect)
    if pad.drill_width and pad.drill_height:
        drill_rect = QRectF(-pad.drill_width / 2, -pad.drill_height / 2, pad.drill_width, pad.drill_height)
        radius = min(pad.drill_width, pad.drill_height) / 2
        drill.addRoundedRect(drill_rect, radius, radius)
    position = QTransform().translate(pad.x, pad.y).rotate(-pad.rotation)
    return position.map(body), position.map(drill)


def kicad_pad_with_bounds(pad, box):
    """@brief Apply displayed bounds to the original standard KiCad pad record.
    @param pad Original pad record supplied by the KiCad geometry adapter.
    @param box Updated position and size from the canvas.
    @return Pad with edited geometry and the same source identity.
    """
    dimensions = {"x": box.x, "y": box.y, "width": box.width, "height": box.height}
    if pad.kind == "mounting_hole" and (pad.width, pad.height) != (box.width, box.height):
        dimensions.update(drill_width=box.width, drill_height=box.height)
    return replace(pad, **dimensions)


def _outline_path(outline):
    points = [QPointF(*point) for point in outline.points]
    path = QPainterPath()
    if not points:
        return path
    if outline.shape == "rect":
        path.addRect(QRectF(*points).normalized())
    elif outline.shape == "circle":
        offset = points[1] - points[0]
        radius = hypot(offset.x(), offset.y())
        path.addEllipse(points[0], radius, radius)
    elif outline.shape == "arc":
        center, *curve = points
        vectors = [point - center for point in curve]
        start, middle, end = [degrees(atan2(-vector.y(), vector.x())) for vector in vectors]
        radius = hypot(vectors[0].x(), vectors[0].y())
        positive = (end - start) % 360
        sweep = positive if (middle - start) % 360 <= positive else positive - 360
        rect = QRectF(center.x() - radius, center.y() - radius, radius * 2, radius * 2)
        path.arcMoveTo(rect, start)
        path.arcTo(rect, start, sweep)
    else:
        path.moveTo(points[0])
        if outline.shape == "bezier":
            path.cubicTo(*points[1:])
        else:
            for point in points[1:]:
                path.lineTo(point)
            if outline.shape == "polygon":
                path.closeSubpath()
    return path


class KiCadPadCanvas(QWidget):
    """@brief Display injected pad geometry and emit selections or move requests.

    @param parent Optional owning editor.
    @param outlines Read-only KiCad footprint artwork for positioning context.
    @param colors Optional existing preview colors for this component.
    @param preferences Optional injected editor display defaults.
    """

    pad_selected = Signal(object)
    geometry_changed = Signal(object)
    coordinate_changed = Signal(QPointF)
    remove_requested = Signal()

    def __init__(self, parent=None, *, outlines=(), colors=None, preferences=None):
        super().__init__(parent)
        self.setObjectName("modelKiCadPadCanvas")
        self.setAccessibleName("Editable KiCad pads")
        self.setMinimumSize(250, 200)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setToolTip("Drag a pad to move it. Drag a selection box from empty space. "
                        "Drag handles to resize. Wheel zooms. Middle-drag pans.")
        self.setMouseTracking(True)
        self._pads = {}
        self._pad_paths = {}
        self._outlines = tuple((_outline_path(outline), outline.group, outline.stroke) for outline in outlines)
        self._colors = colors if colors is not None else FootprintPreviewColors()
        self._bounds = self._combined_bounds()
        self._center = QPointF()
        self._scale = None
        self._pan = None
        self.snap_mm = 0.0
        self.grid_mm = 0.1
        self._tools = FootprintCanvasTools(self, transform=self._transform, pick=self._pick,
                                           selection_changed=self.pad_selected.emit,
                                           commit=self.geometry_changed.emit, snap=lambda: self.snap_mm)
        self._editor_preferences = preferences if preferences is not None else editor_preferences()
        self._crosshair = CanvasCrosshair(self, self._editor_preferences)
        self._editor_preferences.schematic_grid_changed.connect(self._refresh_grid)

    def set_pads(self, pads, selection):
        """@brief Update displayed geometry while retaining a user-positioned view.
        @param pads Mapping of pad indices to immutable geometry records.
        @param selection Selected pad index or None.
        """
        self._pads = dict(pads)
        self._pad_paths = {index: _paths(pad) for index, pad in self._pads.items()}
        self._bounds = self._combined_bounds()
        items = {}
        for index, pad in self._pads.items():
            drill_width, drill_height = 0.000001, 0.000001
            if pad.kind == "through_hole":
                drill_width = max(drill_width, pad.drill_width or 0)
                drill_height = max(drill_height, pad.drill_height or 0)
            items[index] = EditableBounds(pad.x, pad.y, pad.width, pad.height, pad.rotation, pad.shape == "circle",
                                          drill_width, drill_height)
        self._tools.set_items(items, {index: body for index, (body, _drill) in self._pad_paths.items()}, selection)
        self.update()

    def fit(self):
        """@brief Centre the footprint and return to automatic fit."""
        self._scale = None
        self._tools.cancel()
        self.update()

    def zoom(self, factor, anchor=None):
        """@brief Change magnification while retaining the location at the zoom anchor.
        @param factor Positive ratio relative to the current scale.
        @param anchor Optional widget coordinate fixed during zoom.
        """
        transform = self._transform()
        anchor = QPointF(self.rect().center()) if anchor is None else anchor
        world = transform.inverted()[0].map(anchor)
        self._scale = max(0.05, min(800.0, transform.m11() * factor))
        self._center = world - (anchor - QRectF(self.rect()).center()) / self._scale
        self.update()

    def world_to_canvas(self, point):
        """@brief Map a location in millimetres into widget pixels.
        @param point Footprint coordinate in millimetres.
        @return The matching widget coordinate.
        """
        return self._transform().map(point)

    def _transform(self):
        area = QRectF(self.rect())
        if self._scale is None:
            bounds = self._bounds
            center = bounds.center()
            scale = max(0.05, min(115, (area.width() - 54) / bounds.width(), (area.height() - 54) / bounds.height()))
        else:
            center, scale = self._center, self._scale
        return QTransform().translate(area.center().x(), area.center().y()).scale(scale, scale).translate(-center.x(), -center.y())

    def _combined_bounds(self):
        bounds = QRectF(-1, -1, 2, 2)
        for path, _drill in self._pad_paths.values():
            bounds = bounds.united(path.boundingRect())
        for path, _group, stroke in self._outlines:
            half = max(stroke / 2, 0.000001)
            bounds = bounds.united(path.boundingRect().adjusted(-half, -half, half, half))
        return bounds

    def _freeze_view(self):
        transform = self._transform()
        self._center = transform.inverted()[0].map(QRectF(self.rect()).center())
        self._scale = transform.m11()

    def _world_position(self, point):
        return self._transform().inverted()[0].map(point)

    def _refresh_grid(self, _settings):
        self.update()

    def _grid(self, painter, bounds):
        palette = self.palette()
        ink = palette.color(QPalette.ColorRole.Text)
        ink.setAlpha(65)
        paint_schematic_grid(painter, bounds, ink,
                             replace(self._editor_preferences.schematic_grid, spacing=self.grid_mm), minimum_pixels=18)
        axis = palette.color(QPalette.ColorRole.Highlight)
        axis.setAlpha(110)
        painter.setPen(QPen(axis, 0, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(bounds.left(), 0), QPointF(bounds.right(), 0))
        painter.drawLine(QPointF(0, bounds.top()), QPointF(0, bounds.bottom()))

    def paintEvent(self, event):
        """@brief Paint actual pad sizes, hole shapes, and the origin on a shared axis."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        background = self.palette().color(QPalette.ColorRole.Base)
        painter.fillRect(self.rect(), background)
        transform = self._transform()
        painter.setTransform(transform)
        self._grid(painter, transform.inverted()[0].mapRect(QRectF(self.rect())))
        self._draw_outlines(painter)
        accent = self.palette().color(QPalette.ColorRole.Highlight)
        pads = sorted(self._pads.values(), key=lambda pad: pad.index in self._tools.selected)
        labels = []
        for pad in pads:
            if (box := self._tools.pending.get(pad.index)) is not None:
                pad = kicad_pad_with_bounds(pad, box)
                body, drill = _paths(pad)
            else:
                body, drill = self._pad_paths[pad.index]
            mechanical = pad.kind == "mounting_hole"
            fill = QColor(self._colors.copper or
                          ("#b899da" if pad.kind and pad.kind.endswith("_bottom") else "#d4a365"))
            selected = pad.index in self._tools.selected
            stroke = accent if selected else fill
            pen = QPen(stroke, 2 if selected else 1)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush if mechanical else fill)
            if not mechanical and not drill.isEmpty():
                body = QPainterPath(body)
                body.setFillRule(Qt.FillRule.OddEvenFill)
                body.addPath(drill)
            painter.drawPath(body)
            if transform.mapRect(body.boundingRect()).width() > 14:
                labels.append((transform.map(QPointF(pad.x, body.boundingRect().bottom())), pad.number or "Hole"))
        painter.resetTransform()
        painter.setPen(self.palette().color(QPalette.ColorRole.Text))
        for point, label in labels:
            painter.drawText(QRectF(point.x() - 40, point.y() + 2, 80, 17), Qt.AlignmentFlag.AlignCenter, label)
        self._tools.paint(painter)
        painter.end()

    def _draw_outlines(self, painter):
        roles = {"silkscreen": 185, "fabrication": 105, "courtyard": 85, "cutout": 210}
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for path, group, stroke in self._outlines:
            color = QColor(self._colors.outline) if self._colors.outline else self.palette().color(QPalette.ColorRole.Text)
            color.setAlpha(roles[group])
            pen = QPen(color, stroke)
            if group == "courtyard":
                pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawPath(path)

    def _pick(self, point):
        world = self._world_position(point)
        order = sorted(self._pads, key=lambda key: key in self._tools.selected)
        return next((key for key in reversed(order) if self._pad_paths[key][0].contains(world)), None)

    def mousePressEvent(self, event):
        if not self._tools.active and event.button() == Qt.MouseButton.MiddleButton:
            self._freeze_view()
            self._pan = self._center, event.position()
            event.accept()
            return
        if self._pan is None and event.button() == Qt.MouseButton.LeftButton:
            self._freeze_view()
            self._tools.press(event.position())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._pan is not None:
            center, start = self._pan
            self._center = center - (event.position() - start) / self._scale
            self.update()
        else:
            self._tools.move(event.position())
        self.coordinate_changed.emit(self._world_position(event.position()))
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._tools.active and event.button() == Qt.MouseButton.LeftButton:
            self._tools.release(event.position())
            event.accept()
            return
        if self._pan is not None and event.button() == Qt.MouseButton.MiddleButton:
            self._pan = None
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if not self._tools.active and self._pan is None and delta:
            self.zoom(1.22 ** (delta / 120), event.position())
            event.accept()
        else:
            super().wheelEvent(event)

    def leaveEvent(self, event):
        if not self._tools.active:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        super().leaveEvent(event)

    def keyPressEvent(self, event):
        if self._tools.active and event.key() == Qt.Key.Key_Escape:
            self._tools.cancel()
            event.accept()
        elif event.key() == Qt.Key.Key_Delete:
            self.remove_requested.emit()
            event.accept()
        else:
            super().keyPressEvent(event)
