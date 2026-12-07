"""@brief Interactive canvas using the same geometry as the placed schematic symbol."""

from dataclasses import asdict, replace

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainterPath, QPainterPathStroker, QPen, QTransform

from ..components import SYMBOL_UNITS_PER_MM, SymbolPrimitive
from ..components.artwork import (DEFAULT_SYMBOL_BODY_BOUNDS, SYMBOL_BOX_KINDS, SYMBOL_PATH_MAX_POINTS,
                                  move_symbol_control_point, symbol_control_points)
from ..core.schematic_geometry import LEAD_LENGTH_MAX
from .component_symbol_view import ComponentSymbolView
from .editor_grid import format_length_mm
from .symbol_artwork import paint_symbol_artwork, symbol_artwork_path
from .theme import canvas_colors


_GRID_DIVISIONS = 20
_PATH_TOOLS = ("polyline", "polygon")
_PATH_MINIMUM = {"polyline": 2, "polygon": 3}
_NUDGE_DIRECTIONS = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                     Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}


class SymbolDrawingView(ComponentSymbolView):
    """@brief Draw and edit symbol artwork with independent view and draft state.

    @param component Detached preview instance with real model pin IDs.
    @param definition Host-supplied component and symbol definition.
    @param parent Optional Qt parent.
    """

    selected = Signal(int)
    placed = Signal(object)
    moved = Signal(int, object)
    selection_boxed = Signal(tuple)
    group_moved = Signal(object)
    pin_selected = Signal(str)
    pin_resized = Signal(str, float)
    pin_position_moved = Signal(str, object)
    point_selected = Signal(int)
    coordinates_changed = Signal(str)
    gesture_changed = Signal()
    cancel_requested = Signal()

    def __init__(self, component, definition, parent=None, *, preferences=None):
        super().__init__(parent, preview_grid=False, preferences=preferences)
        self.setObjectName("symbolDrawingView")
        self.setAccessibleName("Symbol drawing canvas")
        self.setToolTip("Wheel zooms at the pointer. Right- or middle-drag pans. Drag empty space to select objects.")
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        self.viewport().setMouseTracking(True)
        self._component = component
        self._definition = definition
        self._artwork = ()
        self._objects = ()
        self._body_style = definition.get("symbol", {}).get("shape")
        self._active = self._handle = -1
        self._group = ()
        self._pending_group = {}
        self._box_origin = None
        self._box_click = -1
        self._pin_id = ""
        self._pin_dragging = False
        self._pin_moving = False
        self._pin_pending = None
        self._pin_destination = None
        self._inspected_point = -1
        self._tool = "select"
        self._press = self._pending = self._pan = self._hover = None
        self._pan_button = Qt.MouseButton.NoButton
        self._panning = False
        self._path = []
        self._grid = True
        self._snap = True
        self._spacing_mm = None
        self._display_unit = "mm"

    def set_artwork(self, artwork, selected, *, body_bounds=None, pin_lengths=None, pin_positions=None):
        """@brief Replace detached drawing and pin geometry before rendering.
        @param artwork Ordered normalized drawing primitives.
        @param selected Index of the selected shape or -1.
        @param body_bounds Optional normalized corners of the generated body.
        @param pin_lengths Optional full map of explicit lead lengths in scene units by pin ID.
        @param pin_positions Optional full map of normalized wiring endpoints by pin ID.
        """
        self.cancel_gesture()
        self._artwork = artwork
        self._objects = artwork
        self._active = selected
        symbol = {**self._definition.get("symbol", {}), "artwork": [asdict(shape) for shape in artwork]}
        symbol.pop("bodyBounds", None)
        if body_bounds is not None:
            symbol["bodyBounds"] = body_bounds
        if self.has_body:
            left, top, right, bottom = body_bounds or DEFAULT_SYMBOL_BODY_BOUNDS
            body = SymbolPrimitive("rectangle", ((left, top), (right, bottom)),
                                   stroke=symbol.get("outlineColor") or "#425a6b",
                                   fill=symbol.get("bodyColor") or "#1d2c3a", width=symbol.get("outlineWidth", 1.2))
            self._objects = (*artwork, body)
        pins = []
        for definition in self._definition.get("pins", ()):
            pin = dict(definition)
            if pin_lengths is not None:
                pin.pop("drawnLeadLength", None)
                if pin["id"] in pin_lengths:
                    pin["drawnLeadLength"] = pin_lengths[pin["id"]]
            if pin_positions is not None:
                pin.pop("drawnPinPosition", None)
                if pin["id"] in pin_positions:
                    pin["drawnPinPosition"] = pin_positions[pin["id"]]
            pins.append(pin)
        center = self.mapToScene(self.viewport().rect().center())
        self.set_component(self._component, {**self._definition, "symbol": symbol, "pins": pins})
        if not self._auto_fit:
            self._ensure_pan_space()
            self.centerOn(center)

    @property
    def has_body(self):
        """@brief Whether the model exposes an editable built-in body rectangle."""
        return self._body_style in ("rectangle", "rounded")

    def object_at(self, index):
        """@brief Return the drawing object at a list row, including the body if present."""
        return self._objects[index] if 0 <= index < len(self._objects) else None

    def select_shape(self, index):
        """@brief Highlight the indexed primitive and its control handles."""
        if index != self._active or self._group or self._pin_id:
            self.cancel_gesture()
        self._active = index
        self._group = ()
        self._pin_id = ""
        self.viewport().update()

    def select_group(self, indices):
        """@brief Highlight a boxed set of drawing objects for a shared move."""
        self.cancel_gesture()
        self._active = -1
        self._group = tuple(indices)
        self._pin_id = ""
        self.viewport().update()

    def select_pin(self, pin_id):
        """@brief Select a real terminal and show its draggable inner lead end."""
        self.cancel_gesture()
        self._active = -1
        self._group = ()
        self._pin_id = pin_id
        self.viewport().update()

    def pin_length(self, pin_id):
        """@brief Read the currently displayed lead length in schematic units."""
        lead = self._symbol.editable_pin_lead(pin_id) if self._symbol is not None else None
        return QLineF(*lead[:2]).length() if lead is not None else 0.0

    def set_tool(self, tool):
        """@brief Switch drawing mode and discard a transient gesture."""
        self.cancel_gesture()
        self._tool = tool
        self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        self.viewport().update()

    def inspect_point(self, index):
        """@brief Highlight the control point displayed in the numerical inspector."""
        self._inspected_point = index
        self.viewport().update()

    def set_grid_visible(self, visible):
        """@brief Show or hide the drawing grid without changing the snap setting."""
        self._grid = visible
        self.viewport().update()

    def set_snap(self, enabled):
        """@brief Toggle snapping for newly authored points and drag offsets."""
        self._snap = enabled

    def set_grid_spacing_mm(self, spacing_mm):
        """@brief Apply a physical grid pitch to drawing, dragging, and keyboard placement.
        @param spacing_mm Grid pitch in millimeters, or None for the relative grid.
        """
        self._spacing_mm = spacing_mm
        self.viewport().update()

    def set_display_unit(self, unit):
        """@brief Select the unit used by the cursor coordinate readout.
        @param unit Display unit, either mm or mil.
        """
        self._display_unit = unit

    def path_vertex_count(self):
        """@brief Return the number of committed vertices in the in-progress path."""
        return len(self._path)

    def cancel_gesture(self):
        """@brief Discard transient drawing or drag state and return whether one was active."""
        active = self._press is not None or self._box_origin is not None or bool(self._path)
        self._press = self._pending = None
        self._pending_group = {}
        self._box_origin = self._pin_pending = None
        self._box_click = -1
        self._pin_dragging = self._pin_moving = False
        self._pin_destination = None
        self._handle = -1
        self._path.clear()
        self._hover = None
        if active:
            self.gesture_changed.emit()
            self.viewport().update()
        return active

    def fit_symbol(self):
        """@brief Frame the symbol and pin leads within the available canvas."""
        self._auto_fit = True
        bounds = self.scene().itemsBoundingRect().adjusted(-16, -16, 16, 16)
        if self._symbol is None or bounds.isEmpty():
            return
        size = self.viewport().size()
        zoom = min(5.0, (size.width() - 48) / bounds.width(), (size.height() - 48) / bounds.height())
        if zoom > 0:
            self.setTransform(QTransform.fromScale(zoom, zoom))
            self._ensure_pan_space()
            self.centerOn(bounds.center())
            self.zoom_changed.emit(zoom)

    def _ensure_pan_space(self):
        viewport = self.viewport().size()
        zoom = self.transform().m11()
        padx, pady = viewport.width() / zoom, viewport.height() / zoom
        self.setSceneRect(self.scene().itemsBoundingRect().adjusted(-padx, -pady, padx, pady))

    def zoom_by(self, factor, *, anchor=None):
        """@brief Magnify about the canvas center by a toolbar-supplied factor."""
        center = self.viewport().rect().center()
        anchor = center if anchor is None else anchor
        focus = self.mapToScene(anchor)
        original_center = self.mapToScene(center)
        zoom = min(8.0, max(0.1, self.transform().m11() * factor))
        self._auto_fit = False
        self.setTransform(QTransform.fromScale(zoom, zoom))
        self._ensure_pan_space()
        self.centerOn(original_center)
        self.centerOn(self.mapToScene(center) + focus - self.mapToScene(anchor))
        self.zoom_changed.emit(zoom)

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120 or event.pixelDelta().y() / 80
        if not steps:
            super().wheelEvent(event)
            return
        self.zoom_by(1.2 ** max(-12, min(12, steps)), anchor=event.position().toPoint())
        event.accept()

    def _bounds(self):
        size = self.symbol_size()
        return QRectF(0, 0, size.width(), size.height())

    def _normalized(self, point, *, snap=False):
        size = self.symbol_size()
        if snap:
            point = self._snapped(point)
        return tuple(round(max(0.0, min(1.0, ratio)), 6)
                     for ratio in (point.x() / size.width(), point.y() / size.height()))

    def _grid_step(self):
        if self._spacing_mm is None:
            size = self.symbol_size()
            return size.width() / _GRID_DIVISIONS, size.height() / _GRID_DIVISIONS
        step = self._spacing_mm * SYMBOL_UNITS_PER_MM
        return step, step

    def _snapped(self, point):
        if not self._snap:
            return point
        x_step, y_step = self._grid_step()
        return QPointF(round(point.x() / x_step) * x_step, round(point.y() / y_step) * y_step)

    def _scene_point(self, point):
        size = self.symbol_size()
        return QPointF(point[0] * size.width(), point[1] * size.height())

    def _hit_handle(self, position):
        current = self.object_at(self._active)
        if current is None:
            return -1
        points = symbol_control_points(current)
        distances = ((self.mapFromScene(self._scene_point(point)) - position).manhattanLength()
                     for point in points)
        index, distance = min(enumerate(distances), key=lambda item: item[1])
        return index if distance <= 10 else -1

    def _object_path(self, index, shape):
        if index == len(self._artwork) and self._body_style == "rounded":
            corners = QRectF(self._scene_point(shape.points[0]), self._scene_point(shape.points[1])).normalized()
            outline = QPainterPath()
            outline.addRoundedRect(corners, 10, 10)
            return outline
        return symbol_artwork_path(self._bounds(), asdict(shape))

    def _hit_shape(self, point, *, body_interior=True):
        stroker = QPainterPathStroker()
        accuracy = 12 / self.transform().m11()
        interior = -1
        for index in reversed(range(len(self._artwork))):
            shape = self._artwork[index]
            if shape.kind == "text":
                text_box = QRectF(self._scene_point(shape.points[0]), self._scene_point(shape.points[1])).normalized()
                if text_box.contains(point):
                    return index
                continue
            path = self._object_path(index, shape)
            stroker.setWidth(max(accuracy, shape.width))
            inside = path.contains(point)
            solid = shape.fill or (shape.kind == "polygon" and shape.channel == "LED")
            if stroker.createStroke(path).contains(point) or (solid and inside):
                return index
            if interior < 0 and shape.kind == "rectangle" and inside:
                interior = index
        if interior >= 0:
            return interior
        index = len(self._artwork)
        if self.has_body:
            path = self._object_path(index, self._objects[index])
            stroker.setWidth(accuracy)
            if stroker.createStroke(path).contains(point) or (body_interior and path.contains(point)):
                return index
        return -1

    def _hit_pin(self, point, *, endpoint_only=False):
        best_distance = 9 / self.transform().m11()
        best_pin = ""
        for pin_id in self._symbol.pins:
            geometry = self._symbol.editable_pin_lead(pin_id)
            if geometry is None:
                continue
            start, end, inward = geometry
            length = QLineF(start, end).length()
            along = 0 if endpoint_only else max(0, min(length, QPointF.dotProduct(point - end, inward)))
            distance = QLineF(point, end + along * inward).length()
            if distance < best_distance:
                best_pin, best_distance = pin_id, distance
        return best_pin

    def _hit_pin_handle(self, position):
        geometry = self._symbol.editable_pin_lead(self._pin_id)
        if geometry is None:
            return False
        start, end, _ = geometry
        inner_distance = (self.mapFromScene(start) - position).manhattanLength()
        outer_distance = (self.mapFromScene(end) - position).manhattanLength()
        return inner_distance <= 10 and inner_distance < outer_distance

    def _dragged_pin_position(self, point):
        _, endpoint, _ = self._symbol.editable_pin_lead(self._pin_id)
        return self._scene_point(self._normalized(endpoint + point - self._press, snap=True))

    def _pin_position_available(self, destination):
        for pin_id in self._symbol.pins:
            if pin_id == self._pin_id:
                continue
            lead = self._symbol.editable_pin_lead(pin_id)
            if lead is not None and (lead[1] - destination).manhattanLength() < 1e-6:
                return False
        return True

    def _dragged_pin_length(self, point):
        _, end, inward = self._symbol.editable_pin_lead(self._pin_id)
        length = QPointF.dotProduct(point - end, inward)
        if self._snap:
            x_step, y_step = self._grid_step()
            step = x_step if abs(inward.x()) >= abs(inward.y()) else y_step
            length = round(length / step) * step
        return round(min(LEAD_LENGTH_MAX, max(0, length)), 6)

    def _selection_cursor(self, position, point):
        if self._pin_id and self._hit_pin_handle(position):
            inward = self._symbol.editable_pin_lead(self._pin_id)[2]
            if abs(inward.x()) < .01:
                return Qt.CursorShape.SizeVerCursor
            if abs(inward.y()) < .01:
                return Qt.CursorShape.SizeHorCursor
            return Qt.CursorShape.SizeFDiagCursor if inward.x() * inward.y() > 0 else Qt.CursorShape.SizeBDiagCursor
        if self._hit_pin(point, endpoint_only=True):
            return Qt.CursorShape.SizeAllCursor
        handle = self._hit_handle(position)
        if handle >= 0:
            shape = self._objects[self._active]
            if shape.kind in SYMBOL_BOX_KINDS:
                if handle >= 4:
                    return Qt.CursorShape.SizeVerCursor if handle % 2 == 0 else Qt.CursorShape.SizeHorCursor
                return Qt.CursorShape.SizeFDiagCursor if handle % 2 == 0 else Qt.CursorShape.SizeBDiagCursor
            return Qt.CursorShape.CrossCursor if handle < len(shape.points) else Qt.CursorShape.SizeAllCursor
        if self._hit_pin(point):
            return Qt.CursorShape.PointingHandCursor
        if not self._can_start_box(self._hit_shape(point, body_interior=False)):
            return Qt.CursorShape.SizeAllCursor
        return Qt.CursorShape.ArrowCursor

    def _can_start_box(self, index):
        return index < 0 or (index == len(self._artwork) and index != self._active and index not in self._group)

    def _boxed_indices(self, target):
        enclosed = tuple(index for index, shape in enumerate(self._objects)
                         if all(target.contains(self._scene_point(point)) for point in shape.points))
        if len(enclosed) > 1 and enclosed[-1] == len(self._artwork) and self._objects[-1].points == ((0, 0), (1, 1)):
            # The full-size body cannot move inside its own frame; it remains selectable on its own.
            return enclosed[:-1]
        return enclosed

    def _move_group(self, dx, dy):
        members = tuple(self._objects[index] for index in self._group)
        xs, ys = zip(*(point for shape in members for point in shape.points), strict=True)
        dx = min(1 - max(xs), max(-min(xs), dx))
        dy = min(1 - max(ys), max(-min(ys), dy))
        return {index: self._translated_shape(shape, dx, dy) for index, shape in zip(self._group, members, strict=True)}

    def _dragged_shape(self, point):
        if point == self._press:
            return None
        if self._tool == "select":
            shape = self._objects[self._active]
            if self._handle >= 0:
                return move_symbol_control_point(shape, self._handle, self._normalized(point, snap=True))
            size = self.symbol_size()
            offset = self._snapped(point - self._press)
            return self._translated_shape(shape, offset.x() / size.width(), offset.y() / size.height())
        start, end = (self._normalized(at, snap=True) for at in (self._press, point))
        if start == end or (self._tool != "line" and (start[0] == end[0] or start[1] == end[1])):
            return None
        if self._tool == "triangle":
            return SymbolPrimitive("polygon", (start, (end[0], start[1]), ((start[0] + end[0]) / 2, end[1])))
        return SymbolPrimitive(self._tool, (start, end), text="Text" if self._tool == "text" else "")

    @staticmethod
    def _translated_shape(shape, dx, dy):
        xs, ys = zip(*shape.points, strict=True)
        dx = min(1 - max(xs), max(-min(xs), dx))
        dy = min(1 - max(ys), max(-min(ys), dy))
        return replace(shape, points=tuple((round(x + dx, 6), round(y + dy, 6)) for x, y in shape.points))

    def _append_vertex(self, point):
        vertex = self._normalized(point, snap=True)
        if self._path and vertex == self._path[-1]:
            return
        self._path.append(vertex)
        if len(self._path) == SYMBOL_PATH_MAX_POINTS:
            self.finish_path()
        else:
            self.gesture_changed.emit()
            self.viewport().update()

    def finish_path(self):
        """@brief Commit a multi-point path when it contains enough vertices."""
        if self._tool not in _PATH_TOOLS or len(self._path) < _PATH_MINIMUM[self._tool]:
            return False
        shape = SymbolPrimitive(self._tool, tuple(self._path))
        self.cancel_gesture()
        self.placed.emit(shape)
        return True

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_requested.emit()
            event.accept()
        elif self._path and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.finish_path()
            event.accept()
        elif self._path and event.key() == Qt.Key.Key_Backspace:
            self._path.pop()
            self.gesture_changed.emit()
            self.viewport().update()
            event.accept()
        elif self._tool == "select" and (self._active >= 0 or self._group) and event.key() in _NUDGE_DIRECTIONS:
            x, y = _NUDGE_DIRECTIONS[event.key()]
            size = self.symbol_size()
            x_step, y_step = self._grid_step() if self._snap else (1, 1)
            dx, dy = x * x_step / size.width(), y * y_step / size.height()
            if self._group:
                self.group_moved.emit(self._move_group(dx, dy))
            else:
                self.moved.emit(self._active, self._translated_shape(self._objects[self._active], dx, dy))
            event.accept()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        button = event.button()
        position = event.position().toPoint()
        if self._pan is None and button in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
            self._pan = position
            self._pan_button = button
            event.accept()
            return
        if button != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        point = self.mapToScene(position)
        if self._tool == "select":
            handle = self._hit_handle(position)
            if self._pin_id and self._hit_pin_handle(position):
                self._pin_dragging = True
            elif pin_id := self._hit_pin(point, endpoint_only=True):
                self.pin_selected.emit(pin_id)
                self._pin_moving = True
            elif handle >= 0:
                self._handle = handle
                self.point_selected.emit(handle)
            elif pin_id := self._hit_pin(point):
                self.pin_selected.emit(pin_id)
                event.accept()
                return
            else:
                index = self._hit_shape(point, body_interior=False)
                if self._can_start_box(index):
                    self._box_origin = self._hover = point
                    self._box_click = self._hit_shape(point)
                    event.accept()
                    return
                if index not in self._group:
                    self.selected.emit(index)
        elif not self._bounds().contains(point):
            event.accept()
            return
        elif self._tool in _PATH_TOOLS:
            self._append_vertex(point)
            event.accept()
            return
        self._press = point
        event.accept()

    def _pan_to(self, position):
        delta = position - self._pan
        if not self._panning and delta.manhattanLength() < 4:
            return
        self._panning = True
        self._auto_fit = False
        self._pan = position
        self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        for bar, distance in ((self.horizontalScrollBar(), delta.x()), (self.verticalScrollBar(), delta.y())):
            bar.setValue(bar.value() - distance)

    def mouseMoveEvent(self, event):
        position = event.position().toPoint()
        if self._pan is not None:
            self._pan_to(position)
            event.accept()
            return
        point = self.mapToScene(position)
        unit = self._display_unit
        x, y = (format_length_mm(value / SYMBOL_UNITS_PER_MM, unit, decimals=3) for value in (point.x(), point.y()))
        self.coordinates_changed.emit(f"X {x}    Y {y} {unit}")
        self._hover = point
        if self._pin_moving:
            destination = self._dragged_pin_position(point)
            allowed = self._pin_position_available(destination)
            self._pin_destination = destination if allowed else None
            self.viewport().setCursor(Qt.CursorShape.SizeAllCursor if allowed else Qt.CursorShape.ForbiddenCursor)
        elif self._pin_dragging:
            self._pin_pending = self._dragged_pin_length(point)
        elif self._press is not None:
            if self._group:
                size = self.symbol_size()
                offset = self._snapped(point - self._press)
                self._pending_group = self._move_group(offset.x() / size.width(), offset.y() / size.height())
            else:
                self._pending = self._dragged_shape(point)
        elif self._tool == "select" and self._box_origin is None:
            self.viewport().setCursor(self._selection_cursor(position, point))
        if self._press is not None or self._path or self._box_origin is not None:
            self.viewport().update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._pan is not None and event.button() == self._pan_button:
            self._pan_to(event.position().toPoint())
            if self._pan_button == Qt.MouseButton.RightButton and not self._panning and self._path:
                self.finish_path()
            self._pan = None
            self._pan_button = Qt.MouseButton.NoButton
            self._panning = False
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        point = self.mapToScene(event.position().toPoint())
        if self._box_origin is not None and event.button() == Qt.MouseButton.LeftButton:
            origin, click = self._box_origin, self._box_click
            self._box_origin = None
            if (self.mapFromScene(origin) - event.position().toPoint()).manhattanLength() >= 4:
                self.selection_boxed.emit(self._boxed_indices(QRectF(origin, point).normalized()))
            else:
                self.selected.emit(click)
            self.viewport().update()
            event.accept()
            return
        if self._press is None or event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        if self._pin_moving:
            destination = self._dragged_pin_position(point) if point != self._press else None
            self._press = self._pin_destination = None
            self._pin_moving = False
            self.viewport().setCursor(Qt.CursorShape.SizeAllCursor)
            if destination is not None and self._pin_position_available(destination):
                self.pin_position_moved.emit(self._pin_id, (destination.x(), destination.y()))
            self.viewport().update()
            event.accept()
            return
        if self._pin_dragging:
            length = self._dragged_pin_length(point) if point != self._press else None
            self._press = self._pin_pending = None
            self._pin_dragging = False
            if length is not None:
                self.pin_resized.emit(self._pin_id, length)
            self.viewport().update()
            event.accept()
            return
        if self._group:
            size = self.symbol_size()
            offset = self._snapped(point - self._press)
            moved = self._move_group(offset.x() / size.width(), offset.y() / size.height())
            self._press = None
            self._pending_group = {}
            self.group_moved.emit(moved)
            self.viewport().update()
            event.accept()
            return
        shape = self._dragged_shape(point)
        self._press = self._pending = None
        if shape is not None:
            if self._tool == "select":
                self.moved.emit(self._active, shape)
            else:
                self.placed.emit(shape)
        self._handle = -1
        self.viewport().update()
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if self._tool in _PATH_TOOLS and event.button() == Qt.MouseButton.LeftButton:
            point = self.mapToScene(event.position().toPoint())
            if self._bounds().contains(point):
                self._append_vertex(point)
                self.finish_path()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def leaveEvent(self, event):
        self.coordinates_changed.emit("")
        if self._press is None:
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        super().leaveEvent(event)

    def _draw_selection(self, painter, colors):
        active = self._objects[self._active]
        shape = self._pending or active
        selection = QPen(QColor(colors["accent"]), 1.5, Qt.PenStyle.DashLine)
        selection.setCosmetic(True)
        painter.setPen(selection)
        self._draw_outline(painter, self._active, shape)
        if self._tool == "select":
            selection.setStyle(Qt.PenStyle.SolidLine)
            painter.setPen(selection)
            radius = 3.5 / self.transform().m11()
            for index, vertex in enumerate(symbol_control_points(shape)):
                painter.setBrush(QColor(colors["accent"] if index == self._inspected_point else colors["outside"]))
                point = self._scene_point(vertex)
                vertex_count = 4 if shape.kind in SYMBOL_BOX_KINDS else len(shape.points)
                if index < vertex_count:
                    painter.drawRect(QRectF(point.x() - radius, point.y() - radius, 2 * radius, 2 * radius))
                else:
                    painter.drawEllipse(point, radius, radius)

    def _draw_outline(self, painter, index, shape):
        if shape.kind == "text":
            painter.drawRect(QRectF(self._scene_point(shape.points[0]), self._scene_point(shape.points[1])).normalized())
        else:
            painter.drawPath(self._object_path(index, shape))

    def _draw_pin_selection(self, painter, colors):
        geometry = self._symbol.editable_pin_lead(self._pin_id)
        if geometry is None:
            return
        start, end, inward = geometry
        if self._pin_destination is not None:
            start = start + self._pin_destination - end
            end = self._pin_destination
        elif self._pin_pending is not None:
            start = end + self._pin_pending * inward
        accent = QPen(QColor(colors["accent"]), 2)
        accent.setCosmetic(True)
        painter.setPen(accent)
        painter.drawLine(start, end)
        radius = 4 / self.transform().m11()
        painter.setBrush(QColor(colors["outside"]))
        painter.drawEllipse(end, radius, radius)
        if start != end:
            painter.drawRect(QRectF(start.x() - radius, start.y() - radius, 2 * radius, 2 * radius))

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        if self._symbol is None:
            return
        bounds = self._bounds()
        colors = canvas_colors()
        if self._grid:
            self.paint_symbol_grid(painter, rect, self._grid_step())
        painter.save()
        if self.object_at(self._active) is not None:
            self._draw_selection(painter, colors)
        if self._group or self._box_origin is not None:
            accent = QColor(colors["accent"])
            dashed = QPen(accent, 1.5, Qt.PenStyle.DashLine)
            dashed.setCosmetic(True)
            painter.setPen(dashed)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for index in self._group:
                self._draw_outline(painter, index, self._pending_group.get(index, self._objects[index]))
            if self._box_origin is not None and self._hover is not None:
                accent.setAlpha(28)
                painter.setBrush(accent)
                painter.drawRect(QRectF(self._box_origin, self._hover).normalized())
        if self._pin_id:
            self._draw_pin_selection(painter, colors)
        if self._pending is not None and self._tool != "select":
            painter.setOpacity(0.8)
            paint_symbol_artwork(painter, bounds, (asdict(self._pending),), QColor(colors["accent"]))
        if self._path:
            path = QPainterPath(self._scene_point(self._path[0]))
            for point in self._path[1:]:
                path.lineTo(self._scene_point(point))
            if self._hover is not None:
                path.lineTo(self._scene_point(self._normalized(self._hover, snap=True)))
            path_pen = QPen(QColor(colors["accent"]), 2)
            path_pen.setCosmetic(True)
            painter.setPen(path_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        painter.restore()
