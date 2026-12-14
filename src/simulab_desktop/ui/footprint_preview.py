"""@brief Interactive top view of physical footprint geometry in millimeters."""

from __future__ import annotations

from dataclasses import replace
from math import floor, log10

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPalette, QPen, QTransform
from PySide6.QtWidgets import QWidget

from ..footprints import Footprint, Pad
from ..footprints.preview_style import FootprintPreviewColors
from .editor_grid import format_length_mm
from .editor_preferences import CanvasCrosshair, editor_preferences
from .footprint_canvas_tools import BODY_OUTLINE, EditableBounds, FootprintCanvasTools
from .schematic_grid import paint_schematic_grid


def _pad_geometry(pad: Pad) -> tuple[QPainterPath, QPainterPath]:
    shape = QPainterPath()
    rect = QRectF(-pad.width / 2, -pad.height / 2, pad.width, pad.height)
    if pad.shape == "rect":
        shape.addRect(rect)
    elif pad.shape in ("oval", "roundrect"):
        radius = min(pad.width, pad.height) * (0.5 if pad.shape == "oval" else pad.corner_ratio)
        shape.addRoundedRect(rect, radius, radius)
    else:
        shape.addEllipse(rect)

    hole = QPainterPath()
    if pad.drill:
        radius = pad.drill / 2
        hole.addEllipse(QPointF(), radius, radius)
    transform = QTransform().translate(pad.x, pad.y).rotate(-pad.rotation)
    return transform.map(shape), transform.map(hole)


def _grid_spacing(scale: float) -> float:
    target = 28 / scale
    base = 10 ** floor(log10(target))
    return next(base * step for step in (1, 2, 5, 10) if base * step >= target)


def footprint_pad_with_bounds(pad: Pad, box: EditableBounds) -> Pad:
    """@brief Apply an edited physical pad box while preserving pin assignments.
    @param pad Original geometry and pin mapping.
    @param box Updated position and size from the canvas.
    @return Pad with edited geometry.
    """
    dimensions = {"x": box.x, "y": box.y, "width": box.width, "height": box.height}
    if pad.kind == "mounting_hole" and (pad.width, pad.height) != (box.width, box.height):
        dimensions["drill"] = box.width
    return replace(pad, **dimensions)


class FootprintPreview(QWidget):
    """@brief Render and hit-test an injected footprint without file or catalog access."""

    pad_selected = Signal(int)
    geometry_changed = Signal(object)

    def __init__(self, parent=None, *, preferences=None):
        super().__init__(parent)
        self.setObjectName("footprintPreview")
        self.setAccessibleName("Footprint top view")
        self.setMinimumSize(280, 220)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setToolTip("Drag a pad to move it. Drag a selection box from empty space. "
                        "Drag handles to resize. Wheel zooms. Middle-drag pans.")
        self._pads: tuple[Pad, ...] = ()
        self._paths: list[tuple[QPainterPath, QPainterPath]] = []
        self._body = QRectF()
        self._body_line_width = Footprint("", "").body_line_width
        self._colors = FootprintPreviewColors()
        self._transform = QTransform()
        self._camera: tuple[QPointF, float] | None = None
        self._pan_position: QPointF | None = None
        self._pointer: QPointF | None = None
        self._grid_mm: float | None = None
        self._display_unit = "mm"
        self._snap: float | None = 0.0
        self._tools = FootprintCanvasTools(
            self, transform=lambda: self._transform, pick=self._pick,
            selection_changed=lambda key: self.pad_selected.emit(-1 if key is None else key),
            commit=self._commit, snap=self._snap_spacing,
        )
        self._editor_preferences = preferences if preferences is not None else editor_preferences()
        self._crosshair = CanvasCrosshair(self, self._editor_preferences)
        self._editor_preferences.schematic_grid_changed.connect(self._refresh_grid)
        self._editor_preferences.grid_resolution_changed.connect(self._refresh_grid)

    def set_footprint(self, footprint: Footprint, selection: int) -> None:
        """@brief Display the current physical geometry and selected pad.
        @param footprint Geometry in millimeters relative to the insertion origin.
        @param selection Zero-based pad row or -1.
        """
        if footprint.pads != self._pads:
            self._pads = footprint.pads
            self._paths = [_pad_geometry(pad) for pad in self._pads]
        width, height = footprint.body_width, footprint.body_height
        self._body = QRectF(-width / 2, -height / 2, width, height)
        self._body_line_width = footprint.body_line_width
        items = {}
        for row, pad in enumerate(self._pads):
            minimum = round(round(pad.drill, 6) + 0.000001, 6) if pad.kind == "through_hole" else 0.000001
            items[row] = EditableBounds(pad.x, pad.y, pad.width, pad.height, pad.rotation, pad.shape == "circle",
                                        minimum, minimum)
        if not self._body.isEmpty():
            items[BODY_OUTLINE] = EditableBounds(0, 0, width, height, minimum_width=0.000002,
                                                minimum_height=0.000002, fixed_center=True)
        self._tools.set_items(items, {row: shape for row, (shape, _hole) in enumerate(self._paths)},
                              None if selection < 0 else selection)
        self.update()

    def clear_selection(self) -> None:
        """@brief Clear the editing selection before replacing the current footprint."""
        self._tools.clear_selection()

    def set_colors(self, colors: FootprintPreviewColors) -> None:
        """@brief Change the preview colors without affecting the native geometry."""
        self._colors = colors
        self.update()

    def fit_view(self) -> None:
        """@brief Reset the top view to fit the body, origin, and every pad."""
        self._camera = None
        self._pan_position = None
        self._tools.cancel()
        self.update()

    def set_snap_spacing(self, spacing: float | None) -> None:
        """@brief Set the placement grid without rounding numeric inspector edits.
        @param spacing Positive interval in millimeters, zero for free placement, or None to follow the visible grid.
        """
        self._snap = spacing

    def set_grid_spacing(self, spacing_mm: float | None) -> None:
        """@brief Set the interval for the visible grid.
        @param spacing_mm Grid interval in millimeters, or None to size it automatically.
        """
        self._grid_mm = spacing_mm
        self.update()

    def set_display_unit(self, unit: str) -> None:
        """@brief Update dimension labels without affecting footprint geometry.
        @param unit Coordinate and grid display unit, mm or mil.
        """
        self._display_unit = unit
        self.update()

    def _fitted_transform(self, area: QRectF) -> QTransform:
        bounds = QRectF(-1, -1, 2, 2)
        if not self._body.isEmpty():
            bounds = bounds.united(self._body)
        for shape, hole in self._paths:
            bounds = bounds.united(shape.boundingRect()).united(hole.boundingRect())
        scale = min((area.width() - 52) / bounds.width(), (area.height() - 52) / bounds.height(), 85)
        center = bounds.center()
        return QTransform().translate(area.center().x(), area.center().y()).scale(scale, scale).translate(-center.x(), -center.y())

    def _view_transform(self, area: QRectF) -> QTransform:
        if self._camera is None:
            return self._fitted_transform(area)
        center, scale = self._camera
        return QTransform().translate(area.center().x(), area.center().y()).scale(scale, scale).translate(-center.x(), -center.y())

    def _view_area(self) -> QRectF:
        return QRectF(self.rect()).adjusted(1, 1, -1, -1)

    def _world_point(self, position: QPointF) -> QPointF:
        return self._transform.inverted()[0].map(position)

    def _refresh_grid(self, _settings):
        self.update()

    def _grid_spacing(self) -> float:
        if self._grid_mm:
            return self._grid_mm
        return _grid_spacing(self._transform.m11()) / self._editor_preferences.grid_resolution

    def _snap_spacing(self) -> float:
        return self._grid_spacing() if self._snap is None else self._snap

    def _draw_grid(self, painter: QPainter, area: QRectF, palette: QPalette) -> float:
        world, _ = self._transform.inverted()
        visible = world.mapRect(area)
        spacing = self._grid_spacing()
        grid = palette.color(QPalette.ColorRole.Text)
        grid.setAlpha(38)
        paint_schematic_grid(painter, visible, grid,
                             replace(self._editor_preferences.schematic_grid, spacing=spacing), minimum_pixels=12)
        axis = palette.color(QPalette.ColorRole.Highlight)
        axis.setAlpha(145)
        painter.setPen(QPen(axis, 0, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(0, visible.top()), QPointF(0, visible.bottom()))
        painter.drawLine(QPointF(visible.left(), 0), QPointF(visible.right(), 0))
        return spacing

    def _pick(self, point):
        position = self._world_point(point)
        for row in reversed(range(len(self._paths))):
            if self._paths[row][0].contains(position):
                return row
        if not self._body.isEmpty():
            tolerance = 5 / self._transform.m11() + self._body_line_width / 2
            outside = self._body.adjusted(-tolerance, -tolerance, tolerance, tolerance)
            inside = self._body.adjusted(tolerance, tolerance, -tolerance, -tolerance)
            if outside.contains(position) and not inside.contains(position):
                return BODY_OUTLINE
        return None

    def _commit(self, changed):
        area = self._view_area()
        self._camera = (self._world_point(area.center()), self._transform.m11())
        self.geometry_changed.emit(changed)

    def _draw_pad_numbers(self, painter, paths, body, area):
        bounds = [self._transform.mapRect(shape.boundingRect()) for shape, _hole in paths]
        occupied = QPainterPath()
        occupied.setFillRule(Qt.FillRule.WindingFill)
        for box in bounds:
            occupied.addRect(box)
        body = self._transform.mapRect(body)
        metrics = painter.fontMetrics()
        height = metrics.height()
        for row, (pad, box) in enumerate(zip(self._pads, bounds, strict=True)):
            if not pad.number or (box.width() < 15 and row not in self._tools.selected):
                continue
            width = metrics.horizontalAdvance(pad.number) + 4
            center = box.center()
            beneath = QRectF(center.x() - width / 2, box.bottom() + 2, width, height)
            left = QRectF(box.left() - width - 2, center.y() - height / 2, width, height)
            right = QRectF(box.right() + 2, left.y(), width, height)
            target = body.center().x() if not body.isEmpty() else area.center().x()
            inside, outside = (right, left) if center.x() < target else (left, right)
            on_side = not body.isEmpty() and abs(center.x() - target) > body.width() * .4
            options = (inside, beneath, outside) if on_side else (beneath, inside, outside)
            for label in options:
                if area.contains(label) and not occupied.intersects(label):
                    painter.drawText(label, Qt.AlignmentFlag.AlignCenter, pad.number)
                    occupied.addRect(label)
                    break

    def paintEvent(self, event):
        """@brief Fit the body, origin, and pads using the same scale on both axes."""
        area = self._view_area()
        palette = self.palette()
        background = palette.color(QPalette.ColorRole.Base)
        border = palette.color(QPalette.ColorRole.Text)
        border.setAlpha(70)
        self._transform = self._view_transform(area)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(border)
        painter.setBrush(background)
        painter.drawRect(area)
        painter.setClipRect(area.adjusted(1, 1, -1, -1))
        painter.setWorldTransform(self._transform)
        spacing = self._draw_grid(painter, area, palette)

        body = self._body
        if (box := self._tools.pending.get(BODY_OUTLINE)) is not None:
            body = QRectF(-box.width / 2, -box.height / 2, box.width, box.height)
        if not body.isEmpty():
            outline = QColor(self._colors.outline) if self._colors.outline else palette.color(QPalette.ColorRole.Text)
            if BODY_OUTLINE in self._tools.selected:
                outline = palette.color(QPalette.ColorRole.Highlight)
            painter.setPen(QPen(outline, self._body_line_width, Qt.PenStyle.SolidLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(body)
        paths = list(self._paths)
        for row, pad in enumerate(self._pads):
            if (box := self._tools.pending.get(row)) is not None:
                paths[row] = _pad_geometry(footprint_pad_with_bounds(pad, box))
            shape, hole = paths[row]
            selected = row in self._tools.selected
            ordinary = "#e6ad59" if pad.kind == "through_hole" else "#86c8f5"
            copper = QColor(self._colors.copper or ordinary)
            outline = QPen(palette.color(QPalette.ColorRole.Highlight) if selected else copper.darker(145))
            outline.setWidth(2 if selected else 1)
            outline.setCosmetic(True)
            painter.setPen(outline)
            painter.setBrush(background if pad.kind == "mounting_hole" else copper)
            painter.drawPath(shape)
            if not hole.isEmpty():
                painter.fillPath(hole, background)

        painter.resetTransform()
        painter.setPen(palette.color(QPalette.ColorRole.Text))
        self._draw_pad_numbers(painter, paths, body, area)
        unit = self._display_unit
        grid_label = format_length_mm(spacing, unit, decimals=3)
        painter.drawText(area.adjusted(10, 6, -10, -6), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight,
                         f"Grid {grid_label} {unit}")
        if self._pointer is not None:
            pointer = self._world_point(self._pointer)
            x = format_length_mm(pointer.x(), unit, decimals=3)
            y = format_length_mm(pointer.y(), unit, decimals=3)
            painter.drawText(
                area.adjusted(10, 6, -10, -6), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
                f"X {x}   Y {y} {unit}",
            )
        if not self._pads:
            painter.drawText(area.adjusted(10, 6, -10, -6), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter, "Add a pad to start the footprint")
        self._tools.paint(painter)

    def mousePressEvent(self, event):
        """@brief Start middle-button panning or pick the topmost pad for selection and movement."""
        if not self._tools.active and event.button() == Qt.MouseButton.MiddleButton:
            self._pan_position = event.position()
            event.accept()
            return
        if self._pan_position is None and event.button() == Qt.MouseButton.LeftButton:
            self._tools.press(event.position())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        """@brief Preview a pad coordinate or pan the viewport without changing the document."""
        self._pointer = event.position()
        if self._pan_position is not None:
            scale = self._transform.m11()
            area = self._view_area()
            center = self._world_point(area.center() - (self._pointer - self._pan_position))
            self._camera = (center, scale)
            self._transform = self._view_transform(area)
            self._pan_position = self._pointer
        else:
            self._tools.move(self._pointer)
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        """@brief Finish a pad drag as a single committed edit."""
        if self._pan_position is not None and event.button() == Qt.MouseButton.MiddleButton:
            self._pan_position = None
            event.accept()
            return
        if self._tools.active and event.button() == Qt.MouseButton.LeftButton:
            self._tools.release(event.position())
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        """@brief Zoom around the pointer while the wheel is over the editable view."""
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if not self._tools.active and self._pan_position is None and delta:
            anchor = event.position()
            old_scale = self._transform.m11()
            area = self._view_area()
            base = self._fitted_transform(area).m11()
            scale = max(base / 4, min(base * 32, old_scale * (1.2 ** (delta / 120))))
            self._camera = (self._world_point(anchor) - (anchor - area.center()) / scale, scale)
            self._transform = self._view_transform(area)
            self.update()
            event.accept()
        else:
            event.ignore()

    def leaveEvent(self, event):
        """@brief Clear pointer coordinates when the pointer leaves the viewport."""
        self._pointer = None
        if not self._tools.active:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event):
        """@brief Cancel an in-progress drag with Escape."""
        if self._tools.active and event.key() == Qt.Key.Key_Escape:
            self._tools.cancel()
            event.accept()
            return
        super().keyPressEvent(event)
