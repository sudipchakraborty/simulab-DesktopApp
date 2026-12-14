"""@brief Interactive canvas using the same geometry as the placed schematic symbol."""

from dataclasses import asdict, dataclass

from PySide6.QtCore import QEvent, QLineF, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainterPath, QPainterPathStroker, QPen, QTransform
from PySide6.QtWidgets import QApplication, QGraphicsSimpleTextItem

from ..components import SYMBOL_UNITS_PER_MM, SymbolPrimitive
from ..components.artwork import (DEFAULT_SYMBOL_BODY_BOUNDS, SYMBOL_ARTWORK_COORDINATE_MAX,
                                  SYMBOL_ARTWORK_COORDINATE_MIN, SYMBOL_BOX_KINDS, SYMBOL_PATH_MAX_POINTS,
                                  move_symbol_control_point, symbol_control_points, translate_symbol_primitive)
from ..components.design import (PIN_APPEARANCE_KEY, PIN_CAPTION_OFFSET_LIMIT, PIN_POSITION_MAX,
                                  PIN_POSITION_MIN, PIN_TEXT_DEFAULT_SIZE)
from ..components.symbol_defaults import NEW_ARTWORK_STROKE, NEW_ARTWORK_STROKE_WIDTH, NEW_PIN_LEAD_LENGTH
from ..core.schematic_geometry import LEAD_LENGTH_MAX, symbol_body_height
from .component_symbol_view import ComponentSymbolView
from .editor_grid import format_length_mm
from .schematic_grid import SchematicGridSettings, paint_themed_schematic_grid
from .schematic_measurement import SchematicMeasurement, nearest_line_point
from .schematic_resize import RESIZE_CURSORS
from .symbol_artwork import paint_symbol_artwork, symbol_artwork_path
from .theme import canvas_colors


_GRID_DIVISIONS = 20
_PATH_TOOLS = ("polyline", "polygon")
_PATH_MINIMUM = {"polyline": 2, "polygon": 3}
_DRAWING_TOOLS = ("line", "rectangle", "ellipse", "triangle", "text", *_PATH_TOOLS)
_BOX_HANDLE_ROLES = ("nw", "ne", "se", "sw", "n", "e", "s", "w")
_HANDLE_RADIUS = 3.5
_ARTWORK_LIMITS = (SYMBOL_ARTWORK_COORDINATE_MIN, SYMBOL_ARTWORK_COORDINATE_MAX)
_BODY_LIMITS = (0.0, 1.0)
_NUDGE_DIRECTIONS = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                     Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}


def _new_primitive(kind, points):
    if kind == "text":
        return SymbolPrimitive(kind, points, text="Text")
    return SymbolPrimitive(kind, points, stroke=NEW_ARTWORK_STROKE, width=NEW_ARTWORK_STROKE_WIDTH)


@dataclass
class _PinCaptionDrag:
    """@brief Starting placement of one pin caption during a mouse gesture."""

    pin_id: str
    role: str
    item: QGraphicsSimpleTextItem
    press_position: QPoint
    press_point: QPointF
    item_position: QPointF
    offset: QPointF
    started: bool = False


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
    ## @brief Report the drawing indices and electrical terminal IDs in a mixed selection.
    mixed_selection_boxed = Signal(tuple, tuple)
    ## @brief Commit moved artwork and wiring endpoints together in local scene units.
    mixed_group_moved = Signal(object, dict)
    pin_selected = Signal(str)
    pin_selection_boxed = Signal(tuple)
    pin_resized = Signal(str, float)
    pin_position_moved = Signal(str, object)
    ## @brief Request a new terminal at the supplied snapped wiring endpoint.
    new_pin_placed = Signal(QPointF)
    ## @brief Report the terminal ID, name or number role, and new XY offset in symbol units.
    pin_caption_moved = Signal(str, str, object)
    ## @brief Request a pin menu for an electrical terminal at the supplied screen position.
    pin_context_requested = Signal(str, QPoint)
    ## @brief Request the group menu at the supplied screen position.
    selection_context_requested = Signal(QPoint)
    ## @brief Request the canvas menu at the screen position and snapped wiring point.
    canvas_context_requested = Signal(QPoint, QPointF)
    pins_moved = Signal(dict)
    point_selected = Signal(int)
    coordinates_changed = Signal(str)
    origin_changed = Signal(QPointF)
    gesture_changed = Signal()
    cancel_requested = Signal()

    def __init__(self, component, definition, parent=None, *, preferences=None):
        super().__init__(parent, preview_grid=False, preferences=preferences, show_authoring_heading=False,
                         split_pin_captions=True)
        self.setObjectName("symbolDrawingView")
        self.setAccessibleName("Symbol drawing canvas")
        self.setToolTip("")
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
        self._pin_group = ()
        self._pending_pins_delta = None
        self._pin_group_drop_valid = False
        self._pin_drag_mode = ""
        self._pin_pending = None
        self._pin_destination = None
        self._caption_drag = None
        self._inspected_point = -1
        self._tool = "select"
        self.measurement = SchematicMeasurement()
        self._segment_measurement = SchematicMeasurement()
        self._measurement_pointer = None
        self._measurement_geometry = None
        self._press = self._pending = self._pan = self._hover = None
        self._pan_button = Qt.MouseButton.NoButton
        self._panning = False
        self._path = []
        self._grid = True
        self._snap = True
        self._spacing_mm = None
        self._schematic_grid = None
        self._display_unit = "mm"
        self._origin = QPointF()
        self._editor_preferences.center_guides_changed.connect(self._refresh_viewport)
        self._editor_preferences.grid_resolution_changed.connect(self._refresh_viewport)

    def set_artwork(self, artwork, selected, *, body_bounds=None, body_style=None, pin_lengths=None,
                    pin_positions=None, pin_appearance=None, pin_labels=None, frame_size=None, pin_definitions=None):
        """@brief Replace detached drawing and terminal presentation before rendering.
        @param artwork Ordered normalized drawing primitives.
        @param selected Index of the selected shape or -1.
        @param body_bounds Optional normalized corners of the generated body.
        @param body_style Optional generated body colors and stroke width using registry keys.
        @param pin_lengths Optional full map of explicit lead lengths in scene units by pin ID.
        @param pin_positions Optional full map of normalized wiring endpoints by pin ID.
        @param pin_appearance Optional full map of PinAppearance overrides by pin ID.
        @param pin_labels Optional full map of display labels by pin ID.
        @param frame_size Optional (width, height) of the expanded coordinate frame in scene units.
        @param pin_definitions Optional current terminal definitions, including authored terminals.
        """
        self.cancel_gesture()
        self._artwork = artwork
        self._objects = artwork
        self._active = selected
        definitions = self._definition.get("pins", ()) if pin_definitions is None else tuple(pin_definitions)
        symbol = {**self._definition.get("symbol", {}), "artwork": [asdict(shape) for shape in artwork]}
        if body_style is not None:
            symbol.update(body_style)
        self._body_style = symbol.get("shape")
        if frame_size is not None:
            width, height = frame_size
            symbol["width"] = width
            rows = max(sum(pin.get("side") == side and not pin.get("schematicOnly") for pin in definitions)
                       for side in ("left", "right"))
            if symbol.get("height") or height != symbol_body_height(0, rows):
                symbol["height"] = height
        symbol.pop("bodyBounds", None)
        if body_bounds is not None:
            symbol["bodyBounds"] = body_bounds
        if self.has_body:
            left, top, right, bottom = body_bounds or DEFAULT_SYMBOL_BODY_BOUNDS
            body = SymbolPrimitive("rectangle", ((left, top), (right, bottom)),
                                   stroke=symbol.get("bodyOutlineColor") or symbol.get("outlineColor") or "#425a6b",
                                   fill=symbol.get("bodyColor") or "#1d2c3a", width=symbol.get("outlineWidth", 1.2))
            self._objects = (*artwork, body)
        pins = []
        for definition in definitions:
            pin = dict(definition)
            pin_id = pin["id"]
            if pin_lengths is not None:
                pin.pop("drawnLeadLength", None)
                if pin_id in pin_lengths:
                    pin["drawnLeadLength"] = pin_lengths[pin_id]
            if pin_positions is not None:
                pin.pop("drawnPinPosition", None)
                if pin_id in pin_positions:
                    pin["drawnPinPosition"] = pin_positions[pin_id]
            if pin_appearance is not None:
                pin.pop(PIN_APPEARANCE_KEY, None)
                if pin_id in pin_appearance:
                    pin[PIN_APPEARANCE_KEY] = pin_appearance[pin_id].overrides()
            if pin_labels is not None and pin_id in pin_labels:
                pin["displayLabel"] = pin_labels[pin_id]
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
        if index != self._active or self._group or self._pin_id or self._pin_group:
            self.cancel_gesture()
        self._active = index
        self._group = ()
        self._pin_id = ""
        self._pin_group = ()
        if self._tool == "pin":
            self.viewport().setCursor(self._tool_cursor())
        self.viewport().update()

    def select_group(self, indices):
        """@brief Highlight a boxed set of drawing objects for a shared move."""
        self.cancel_gesture()
        self._active = -1
        self._group = tuple(indices)
        self._pin_id = ""
        self._pin_group = ()
        self.viewport().update()

    def select_pin(self, pin_id):
        """@brief Highlight a terminal's captions and any editable lead handles."""
        self.cancel_gesture()
        self._active = -1
        self._group = ()
        self._pin_id = pin_id
        self._pin_group = ()
        if self._tool == "pin":
            self.viewport().setCursor(self._tool_cursor())
        self.viewport().update()

    def select_pins(self, pin_ids):
        """@brief Highlight a group of electrical terminals for a shared move.
        @param pin_ids Stable terminal IDs enclosed by the selection box.
        """
        self.cancel_gesture()
        self._active = -1
        self._group = ()
        self._pin_id = ""
        self._pin_group = tuple(pin_ids)
        self.viewport().update()

    def select_mixed_group(self, indices, pin_ids):
        """@brief Highlight drawing objects and electrical terminals as one movable selection.
        @param indices Drawing object indices, including any generated body.
        @param pin_ids Stable IDs of the selected electrical terminals.
        """
        self.cancel_gesture()
        self._active = -1
        self._group = tuple(indices)
        self._pin_id = ""
        self._pin_group = tuple(pin_ids)
        self.viewport().update()

    def pin_length(self, pin_id):
        """@brief Read the currently displayed lead length in schematic units."""
        lead = self._symbol.editable_pin_lead(pin_id) if self._symbol is not None else None
        return QLineF(*lead[:2]).length() if lead is not None else 0.0

    def pin_placement_length(self, pin_id: str) -> float:
        """@brief Resolve the lead length to preview and commit with Place Pin.
        @param pin_id Stable electrical terminal ID.
        @return Lead length in scene units, keeping any saved or imported geometry.
        """
        if not pin_id:
            return NEW_PIN_LEAD_LENGTH
        pin = self._symbol.pins.get(pin_id) if self._symbol is not None else None
        if pin is not None and not pin.definition.get("electricalType", "").startswith("virtual"):
            if "drawnLeadLength" not in pin.definition and pin.definition.get("pinPoint") is None:
                return NEW_PIN_LEAD_LENGTH
        return self.pin_length(pin_id)

    def pin_direction(self, pin_id: str) -> QPointF | None:
        """@brief Read the current inward direction of an editable pin lead.
        @param pin_id Stable electrical terminal ID.
        @return Local vector pointing from the wiring endpoint toward the lead's inner end, or None.
        """
        lead = self._symbol.editable_pin_lead(pin_id) if self._symbol is not None else None
        return lead[2] if lead is not None else None

    def pin_baseline_direction(self, pin_id: str) -> QPointF | None:
        """@brief Read the inward lead direction before an orientation override.
        @param pin_id Stable electrical terminal ID.
        @return Local direction the component definition supplies, or None.
        """
        return self._symbol.pin_baseline_direction(pin_id) if self._symbol is not None else None

    def pin_caption_body_shift(self, pin_id: str, body_bounds) -> float:
        """@brief Report the horizontal effect of a body edit on an automatic pin caption.
        @param pin_id Stable electrical terminal ID.
        @param body_bounds Destination body bounds in normalized drawing coordinates.
        @return Signed horizontal displacement in symbol units.
        """
        return self._symbol.pin_caption_body_shift(pin_id, body_bounds) if self._symbol is not None else 0.0

    def pin_ids(self) -> tuple[str, ...]:
        """@brief Return the displayed terminal IDs in model order, including virtual pins."""
        return tuple(self._symbol.pins) if self._symbol is not None else ()

    def placed_pin_ids(self) -> tuple[str, ...]:
        """@brief Return the visible, editable electrical terminals in model order."""
        return tuple(pin_id for pin_id, _ in self._placed_pin_leads())

    def _placed_pin_leads(self):
        if self._symbol is None:
            return
        for pin_id in self._symbol.pins:
            if self._symbol.is_pin_placed(pin_id) and (lead := self._symbol.editable_pin_lead(pin_id)) is not None:
                yield pin_id, lead

    def pin_endpoint(self, pin_id):
        """@brief Return the displayed electrical or virtual terminal position in local scene units."""
        pin = self._symbol.pins.get(pin_id) if self._symbol is not None else None
        return pin.pos().toTuple() if pin is not None else (0.0, 0.0)

    def pin_font_sizes(self, pin_id) -> dict[str, float]:
        """@brief Return the effective pin name and number font sizes in points."""
        pin = self._symbol.pins.get(pin_id) if self._symbol is not None else None
        style = pin.definition.get(PIN_APPEARANCE_KEY, {}) if pin is not None else {}
        return {key: style.get(key, PIN_TEXT_DEFAULT_SIZE) for key in ("label_size", "number_size")}

    def pin_position_available(self, point):
        """@brief Check that an edited endpoint does not overlap a different terminal."""
        return self._pin_position_available(QPointF(*point))

    def new_pin_position_available(self, point: QPointF) -> bool:
        """@brief Validate a proposed new wiring endpoint inside the drawing limits.
        @param point Snapped local scene coordinate, including on a paste from the canvas menu.
        @return True if no existing terminal occupies the coordinate.
        """
        return (self._symbol is not None and self._pin_position_limits().contains(point)
                and not any(self._same_pin_position(pin.pos(), point) for pin in self._symbol.pins.values()))

    def pin_positions_available(self, points: dict[str, tuple[float, float]]) -> bool:
        """@brief Validate an atomic batch of wiring endpoints against the drawing and other pins.
        @param points Proposed local scene X and Y coordinates keyed by stable terminal ID.
        @return True when the batch can be placed without overlaps.
        """
        if self._symbol is None or points.keys() - self._symbol.pins.keys():
            return False
        occupied = [pin.pos() for pin_id, pin in self._symbol.pins.items() if pin_id not in points]
        limits = self._pin_position_limits()
        for coordinates in points.values():
            destination = QPointF(*coordinates)
            if not limits.contains(destination) or any(self._same_pin_position(other, destination) for other in occupied):
                return False
            occupied.append(destination)
        return True

    def selection_paste_delta(self) -> tuple[float, float]:
        """@brief Return a one-step paste offset in local scene units."""
        return self._grid_step()

    def set_tool(self, tool):
        """@brief Switch drawing mode and discard a transient gesture.
        @param tool Identifier for selection, datum, measurement, or a drawing tool.
        """
        self.cancel_gesture()
        self._tool = tool
        self.viewport().setCursor(self._tool_cursor())
        self.viewport().update()

    def _tool_cursor(self):
        drawing = self._tool in _DRAWING_TOOLS or (self._tool == "pin" and not self._pin_id)
        return Qt.CursorShape.CrossCursor if drawing else Qt.CursorShape.ArrowCursor

    def _return_to_select(self):
        self.set_tool("select")
        self.cancel_requested.emit()

    @property
    def origin(self) -> QPointF:
        """@brief Expose the current drawing datum for coordinate fields.
        @return A copy of the 0,0 position in absolute scene units.
        """
        return QPointF(self._origin)

    def set_origin(self, point: QPointF) -> None:
        """@brief Set the datum independently of the artwork and its grid lattice.
        @param point Absolute scene coordinates, before display-unit conversion.
        """
        if point != self._origin:
            self._origin = QPointF(point)
            self.origin_changed.emit(self.origin)
            if self._hover is not None:
                self._show_coordinates(self._hover)
            self.viewport().update()

    def set_measurement_unit(self, unit: str) -> None:
        """@brief Apply the shared schematic ruler unit to both readouts.
        @param unit Measurement display unit, mm or mil.
        """
        self.measurement.unit = self._segment_measurement.unit = unit
        if self._tool == "measure":
            self.gesture_changed.emit()
            self.viewport().update()

    @property
    def measurement_label(self) -> str:
        """@return The displayed point-to-point or single-segment distance."""
        return self._visible_measurement.label

    @property
    def _visible_measurement(self):
        return self._segment_measurement if self._segment_measurement.complete else self.measurement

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
        @param spacing_mm Base grid pitch in millimeters, or None for the relative grid.
        """
        self._schematic_grid = None
        self._spacing_mm = spacing_mm
        self.viewport().update()

    def set_schematic_grid(self, settings: SchematicGridSettings) -> None:
        """@brief Use the schematic canvas style and snap resolution in the detached symbol drawing.
        @param settings Shared schematic grid appearance and spacing in scene units.
        """
        self._schematic_grid = settings
        self.viewport().update()

    def set_display_unit(self, unit):
        """@brief Select the unit used by the cursor coordinate readout.
        @param unit Display unit, either mm or mil.
        """
        self._display_unit = unit
        if self._hover is not None:
            self._show_coordinates(self._hover)

    def _show_coordinates(self, point):
        offset = point - self._origin
        unit = self._display_unit
        x, y = (format_length_mm(value / SYMBOL_UNITS_PER_MM, unit, decimals=3)
                for value in (offset.x(), offset.y()))
        self.coordinates_changed.emit(f"X {x}    Y {y} {unit}")

    def path_vertex_count(self):
        """@brief Return the number of committed vertices in the in-progress path."""
        return len(self._path)

    def cancel_gesture(self):
        """@brief Discard transient drawing or drag state and return whether one was active."""
        active = (self._press is not None or self._pan is not None or self._box_origin is not None or bool(self._path)
                  or self.measurement.start is not None or self._caption_drag is not None)
        self._reset_pin_caption_drag()
        if self._symbol is not None:
            self._symbol.set_symbol_drawing_preview()
        self.measurement.clear()
        self._segment_measurement.clear()
        self._measurement_pointer = None
        self._measurement_geometry = None
        self._press = self._pending = None
        self._pending_group = {}
        self._box_origin = self._pin_pending = None
        self._box_click = -1
        self._pin_drag_mode = ""
        self._pin_destination = None
        self._pending_pins_delta = None
        self._pin_group_drop_valid = False
        self._pan = None
        self._pan_button = Qt.MouseButton.NoButton
        self._panning = False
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
        """@brief Magnify around the cursor or the center of the drawing viewport."""
        anchor = self.viewport().rect().center() if anchor is None else anchor
        focus = self.mapToScene(anchor)
        zoom = min(8.0, max(0.1, self.transform().m11() * factor))
        self._auto_fit = False
        self.setTransform(QTransform.fromScale(zoom, zoom))
        self._ensure_pan_space()
        shift = self.viewportTransform().map(focus) - QPointF(anchor)
        for scrollbar, delta in ((self.horizontalScrollBar(), shift.x()), (self.verticalScrollBar(), shift.y())):
            scrollbar.setValue(scrollbar.value() + round(delta))
        self.zoom_changed.emit(zoom)

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120 or event.pixelDelta().y() / 80
        if not steps:
            super().wheelEvent(event)
            return
        self.zoom_by(1.2 ** max(-12, min(12, steps)), anchor=event.position().toPoint())
        event.accept()

    def viewportEvent(self, event):
        """@brief Suppress canvas hover messages from artwork and terminal preview items."""
        if event.type() == QEvent.Type.ToolTip:
            event.accept()
            return True
        return super().viewportEvent(event)

    def _bounds(self):
        size = self.symbol_size()
        return QRectF(0, 0, size.width(), size.height())

    def _normalized(self, point, *, snap=False, limits=_ARTWORK_LIMITS):
        size = self.symbol_size()
        if snap:
            point = self._snapped(point)
        minimum, maximum = limits
        return tuple(round(max(minimum, min(maximum, ratio)), 6)
                     for ratio in (point.x() / size.width(), point.y() / size.height()))

    def _grid_step(self):
        resolution = self._editor_preferences.grid_resolution
        if self._schematic_grid is not None:
            spacing = self._schematic_grid.spacing / resolution
            return spacing, spacing
        if self._spacing_mm is None:
            size = self.symbol_size()
            divisions = _GRID_DIVISIONS * resolution
            return size.width() / divisions, size.height() / divisions
        step = self._spacing_mm * SYMBOL_UNITS_PER_MM / resolution
        return step, step

    def _snapped(self, point):
        if not self._snap:
            return point
        x_step, y_step = self._grid_step()
        return QPointF(round(point.x() / x_step) * x_step, round(point.y() / y_step) * y_step)

    def _origin_candidate(self, point):
        if self._snap and self._symbol is not None and (pin_id := self._hit_pin(point, endpoint_only=True)):
            point = self._symbol.pins[pin_id].scenePos()
        else:
            point = self._snapped(point)
        return point if self._pin_position_limits().contains(point) else None

    def _scene_point(self, point):
        size = self.symbol_size()
        return QPointF(point[0] * size.width(), point[1] * size.height())

    def _hit_handle(self, position, *, visible_only=False):
        current = self.object_at(self._active)
        if current is None:
            return -1
        points = symbol_control_points(current)
        offsets = (self.mapFromScene(self._scene_point(point)) - position for point in points)
        distances = (max(abs(offset.x()), abs(offset.y())) if visible_only else offset.manhattanLength()
                     for offset in offsets)
        index, distance = min(enumerate(distances), key=lambda item: item[1])
        radius = _HANDLE_RADIUS + 1 if visible_only else 10
        return index if distance <= radius else -1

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
        point = self._symbol.mapFromScene(point)
        best_distance = (9 if endpoint_only else 5) / self.transform().m11()
        best_pin = ""
        for pin_id, (start, end, inward) in self._placed_pin_leads():
            along = 0
            if not endpoint_only:
                along = max(0, min(QLineF(start, end).length(), QPointF.dotProduct(point - end, inward)))
            distance = QLineF(point, end + along * inward).length()
            if distance < best_distance:
                best_pin, best_distance = pin_id, distance
        return best_pin

    def _hit_pin_caption(self, point):
        best = (float("inf"), float("inf"))
        picked = None
        for pin_id, role, caption in self._symbol.editable_pin_caption_parts():
            local = caption.mapFromScene(point)
            bounds = caption.boundingRect()
            if bounds.contains(local):
                offset = local - bounds.center()
                distance = (abs(offset.y()), abs(offset.x()))
                if distance < best:
                    best, picked = distance, (pin_id, role, caption)
        return picked

    def _start_pin_caption_drag(self, target, position, point):
        pin_id, role, item = target
        self.pin_selected.emit(pin_id)
        style = self._symbol.pins[pin_id].definition.get(PIN_APPEARANCE_KEY, {})
        offset = QPointF(*(style.get(f"{role}_offset") or (0, 0)))
        self._caption_drag = _PinCaptionDrag(pin_id, role, item, position, self._symbol.mapFromScene(point),
                                             item.pos(), offset)
        self.viewport().setCursor(Qt.CursorShape.SizeAllCursor)

    def _pin_caption_offset_at(self, position, point):
        drag = self._caption_drag
        if not drag.started:
            drag.started = (position - drag.press_position).manhattanLength() >= QApplication.startDragDistance()
            if not drag.started:
                return drag.offset
        offset = drag.offset + self._symbol.mapFromScene(point) - drag.press_point
        limit = PIN_CAPTION_OFFSET_LIMIT
        return QPointF(max(-limit, min(limit, offset.x())), max(-limit, min(limit, offset.y())))

    def _reset_pin_caption_drag(self):
        if self._caption_drag is not None:
            self._caption_drag.item.setPos(self._caption_drag.item_position)
            self._caption_drag = None

    def _finish_pin_caption_drag(self, position, point):
        drag = self._caption_drag
        offset = self._pin_caption_offset_at(position, point)
        self._reset_pin_caption_drag()
        if offset != drag.offset:
            self.pin_caption_moved.emit(drag.pin_id, drag.role, offset.toTuple())
        self.viewport().setCursor(self._selection_cursor(position, self.mapToScene(position)))
        self.viewport().update()

    def _hit_pin_handle(self, position):
        if not self._symbol.is_pin_placed(self._pin_id):
            return False
        geometry = self._symbol.editable_pin_lead(self._pin_id)
        if geometry is None:
            return False
        start, end, _ = geometry
        inner_offset = self.mapFromScene(self._symbol.mapToScene(start)) - position
        outer_distance = (self.mapFromScene(self._symbol.mapToScene(end)) - position).manhattanLength()
        return max(abs(inner_offset.x()), abs(inner_offset.y())) <= 5 and inner_offset.manhattanLength() < outer_distance

    def _pin_target(self, position, point):
        if self._symbol is None:
            return "", ""
        if self._pin_id and self._hit_pin_handle(position):
            return self._pin_id, "inner"
        if caption := self._hit_pin_caption(point):
            return caption, "caption"
        if pin_id := self._hit_pin(point, endpoint_only=True) or self._hit_pin(point):
            return pin_id, "move"
        return "", ""

    def _selection_target(self, position, point):
        # The visible grip belongs to the selected shape, even when a lead crosses it.
        handle = self._hit_handle(position, visible_only=True)
        if handle >= 0:
            return handle, "shape_handle"
        target, action = self._pin_target(position, point)
        if action:
            return target, action
        handle = self._hit_handle(position)
        return (handle, "shape_handle") if handle >= 0 else (None, "")

    def _ruler_geometry(self):
        if self._measurement_geometry is not None:
            return self._measurement_geometry
        terminals = []
        for pin_id, lead in self._placed_pin_leads():
            pin = self._symbol.pins[pin_id]
            terminals.append(QLineF(self._symbol.mapToScene(lead[0]), pin.scenePos()))
        lines = list(terminals)
        transform = self._symbol.sceneTransform()
        for index in reversed(range(len(self._objects))):
            shape = self._objects[index]
            if shape.kind == "text":
                continue
            path = transform.map(self._object_path(index, shape))
            previous = QPointF()
            for offset in range(path.elementCount()):
                element = path.elementAt(offset)
                current = QPointF(element.x, element.y)
                if element.isLineTo():
                    lines.append(QLineF(previous, current))
                previous = current
        self._measurement_geometry = terminals, lines
        return self._measurement_geometry

    def _measurement_hit(self, point):
        if self._symbol is None:
            return point, None
        terminals, lines = self._ruler_geometry()
        nearest_pin = min(terminals, key=lambda line: QLineF(point, line.p2()).length(), default=None)
        scale = self.transform().m11()
        tolerance = 9 / scale
        pin_distance = QLineF(point, nearest_pin.p2()).length() if nearest_pin is not None else float("inf")
        if QLineF(point, self._origin).length() < min(tolerance, pin_distance):
            _, segment = nearest_line_point(self._origin, lines, 1e-4)
            return self.origin, segment
        if nearest_pin is not None and pin_distance < tolerance:
            return nearest_pin.p2(), nearest_pin
        return nearest_line_point(point, lines, 7 / scale)

    def _measure_at(self, position, *, axis_locked):
        point, segment = self._measurement_hit(self.mapToScene(position))
        starting = self.measurement.start is None or self.measurement.complete
        self._segment_measurement.clear()
        self.measurement.click(self.measurement.endpoint(point, axis_locked=axis_locked))
        if starting and segment is not None:
            self._segment_measurement.click(segment.p1())
            self._segment_measurement.click(segment.p2())
        self._measurement_pointer = position
        self.gesture_changed.emit()
        self.viewport().update()

    def _preview_measurement(self, *, axis_locked):
        if self._measurement_pointer is None or self.measurement.start is None or self.measurement.complete:
            return
        point, _ = self._measurement_hit(self.mapToScene(self._measurement_pointer))
        self.measurement.preview(self.measurement.endpoint(point, axis_locked=axis_locked))
        self.viewport().update()

    def _pin_drag_action(self, point):
        if self._pin_drag_mode == "inner":
            offset = point - self._press
            if offset.manhattanLength() * self.transform().m11() < 4:
                return ""
            _, _, inward = self._symbol.editable_pin_lead(self._pin_id)
            along = abs(QPointF.dotProduct(offset, inward))
            across = abs(QPointF.dotProduct(offset, QPointF(-inward.y(), inward.x())))
            self._pin_drag_mode = "move" if across > along else "resize"
        return self._pin_drag_mode

    def _dragged_pin_position(self, point):
        _, endpoint, _ = self._symbol.editable_pin_lead(self._pin_id)
        destination = self._snapped(endpoint + point - self._press)
        size = self.symbol_size()
        position = tuple(round(max(PIN_POSITION_MIN, min(PIN_POSITION_MAX, ratio)), 6)
                         for ratio in (destination.x() / size.width(), destination.y() / size.height()))
        return self._scene_point(position)

    def _same_pin_position(self, first, second):
        size = self.symbol_size()
        # A snapped endpoint rounds each normalized coordinate to six decimals.
        tolerance = (size.width() + size.height()) * .5e-6 + 1e-6
        return (first - second).manhattanLength() <= tolerance

    def _pin_position_available(self, destination):
        for pin_id in self._symbol.pins:
            if pin_id == self._pin_id:
                continue
            lead = self._symbol.editable_pin_lead(pin_id)
            if lead is not None and self._same_pin_position(lead[1], destination):
                return False
        return True

    def _pin_position_limits(self):
        size = self.symbol_size()
        return QRectF(QPointF(size.width() * PIN_POSITION_MIN, size.height() * PIN_POSITION_MIN),
                      QPointF(size.width() * PIN_POSITION_MAX, size.height() * PIN_POSITION_MAX))

    def _pin_group_destinations(self, delta):
        points = {pin_id: (self._symbol.pins[pin_id].pos() + delta).toTuple() for pin_id in self._pin_group}
        return points if self.pin_positions_available(points) else None

    def _pin_placement_point(self, point):
        if self._symbol is None or (self._pin_id and self._symbol.editable_pin_lead(self._pin_id) is None):
            return None
        destination = self._snapped(point)
        return destination if self._pin_position_limits().contains(destination) else None

    def _pin_placement_available(self, destination):
        if destination is None:
            return False
        return (self._pin_position_available(destination) if self._pin_id
                else self.new_pin_position_available(destination))

    def _place_pin(self, point):
        destination = self._pin_placement_point(point)
        if not self._pin_placement_available(destination):
            return
        if not self._pin_id:
            self.new_pin_placed.emit(destination)
            return
        _, previous, _ = self._symbol.editable_pin_lead(self._pin_id)
        if not self._symbol.is_pin_placed(self._pin_id) or not self._same_pin_position(destination, previous):
            self.pin_position_moved.emit(self._pin_id, (destination.x(), destination.y()))

    def _dragged_pin_length(self, point):
        _, end, inward = self._symbol.editable_pin_lead(self._pin_id)
        length = QPointF.dotProduct(point - end, inward)
        if self._snap:
            x_step, y_step = self._grid_step()
            step = x_step if abs(inward.x()) >= abs(inward.y()) else y_step
            length = round(length / step) * step
        return round(min(LEAD_LENGTH_MAX, max(0, length)), 6)

    def _finish_pin_drag(self, point):
        action = self._pin_drag_action(point) if point != self._press else ""
        destination = self._dragged_pin_position(point) if action == "move" else None
        length = self._dragged_pin_length(point) if action == "resize" else None
        self._press = self._pin_pending = self._pin_destination = None
        self._pin_drag_mode = ""
        if destination is not None:
            _, previous, _ = self._symbol.editable_pin_lead(self._pin_id)
            if not self._same_pin_position(destination, previous) and self._pin_position_available(destination):
                self.pin_position_moved.emit(self._pin_id, (destination.x(), destination.y()))
        elif length is not None and abs(length - self.pin_length(self._pin_id)) > 1e-6:
            self.pin_resized.emit(self._pin_id, length)

    def _pin_resize_cursor(self, pin_id):
        inward = self._symbol.editable_pin_lead(pin_id)[2]
        if abs(inward.x()) < .01:
            return RESIZE_CURSORS["n"]
        if abs(inward.y()) < .01:
            return RESIZE_CURSORS["e"]
        return RESIZE_CURSORS["nw" if inward.x() * inward.y() > 0 else "ne"]

    def _shape_handle_cursor(self, handle, point=None):
        shape = self.object_at(self._active)
        if handle < 0 or shape is None or shape.kind not in SYMBOL_BOX_KINDS:
            return Qt.CursorShape.SizeAllCursor
        if point is not None and handle < 4:
            opposite = symbol_control_points(shape)[(handle + 2) % 4]
            x, y = self._normalized(point, snap=True)
            # A corner can cross its anchor and resize along the other diagonal.
            diagonal = (x - opposite[0]) * (y - opposite[1])
            if diagonal:
                return RESIZE_CURSORS["nw" if diagonal > 0 else "ne"]
        return RESIZE_CURSORS[_BOX_HANDLE_ROLES[handle]]

    def _selection_cursor(self, position, point):
        target, action = self._selection_target(position, point)
        if action == "inner":
            return self._pin_resize_cursor(target)
        if action in ("caption", "move"):
            return Qt.CursorShape.SizeAllCursor
        if action == "shape_handle":
            return self._shape_handle_cursor(target)
        if not self._can_start_box(self._hit_shape(point, body_interior=False)):
            return Qt.CursorShape.SizeAllCursor
        return Qt.CursorShape.ArrowCursor

    def _can_start_box(self, index):
        return index < 0 or (index == len(self._artwork) and index != self._active and index not in self._group)

    def _boxed_indices(self, target):
        return tuple(index for index, shape in enumerate(self._objects)
                     if all(target.contains(self._scene_point(point)) for point in shape.points))

    def _boxed_pins(self, target):
        corners = (target.topLeft(), target.topRight(), target.bottomRight(), target.bottomLeft())
        edges = tuple(QLineF(start, end) for start, end in zip(corners, (*corners[1:], corners[0]), strict=True))
        captions = {pin_id for pin_id, _role, caption in self._symbol.editable_pin_caption_parts()
                    if target.contains(caption.sceneBoundingRect())}
        selected = []
        for pin_id, (inner, outer, _) in self._placed_pin_leads():
            start, end = self._symbol.mapToScene(inner), self._symbol.mapToScene(outer)
            lead = QLineF(start, end)
            if pin_id in captions or target.contains(start) or target.contains(end) or any(
                lead.intersects(edge)[0] == QLineF.IntersectionType.BoundedIntersection for edge in edges
            ):
                selected.append(pin_id)
        return tuple(selected)

    def _apply_box_selection(self, target):
        self._emit_selection(self._boxed_indices(target), self._boxed_pins(target))

    def _emit_selection(self, shapes, pins):
        if shapes and pins:
            self.mixed_selection_boxed.emit(shapes, pins)
        elif len(pins) > 1:
            self.pin_selection_boxed.emit(pins)
        elif pins:
            self.pin_selected.emit(pins[0])
        else:
            self.selection_boxed.emit(shapes)

    def _toggle_selection_at(self, position, point):
        if self._symbol is None:
            return
        index, pin_id = -1, ""
        if self._hit_handle(position, visible_only=True) >= 0:
            index = self._active
        else:
            target, action = self._pin_target(position, point)
            pin_id = target[0] if action == "caption" else target
            if pin_id:
                if self._symbol.editable_pin_lead(pin_id) is None:
                    return
            else:
                index = self._hit_shape(point)
        if not pin_id and index < 0:
            return

        shapes = list(self._group or ((self._active,) if self._active >= 0 else ()))
        pins = list(self._pin_group)
        if self._pin_id and self._symbol.is_pin_placed(self._pin_id):
            if self._symbol.editable_pin_lead(self._pin_id) is not None:
                pins.append(self._pin_id)
        selection, item = (pins, pin_id) if pin_id else (shapes, index)
        if item in selection:
            selection.remove(item)
        else:
            selection.append(item)
        self._emit_selection(tuple(shapes), tuple(pins))

    def _object_limits(self, index, *, free_body=False):
        if not free_body and self.has_body and index == len(self._artwork):
            if all(0 <= value <= 1 for point in self._objects[index].points for value in point):
                return _BODY_LIMITS
        return _ARTWORK_LIMITS

    def _translate_object(self, index, delta, *, free_body=False):
        minimum, maximum = self._object_limits(index, free_body=free_body)
        return translate_symbol_primitive(self._objects[index], delta, minimum=minimum, maximum=maximum)

    def _constrain_group_delta(self, dx, dy):
        lower_x = lower_y = float("-inf")
        upper_x = upper_y = float("inf")
        minimum, maximum = _ARTWORK_LIMITS
        for index in self._group:
            xs, ys = zip(*self._objects[index].points, strict=True)
            lower_x, upper_x = max(lower_x, minimum - min(xs)), min(upper_x, maximum - max(xs))
            lower_y, upper_y = max(lower_y, minimum - min(ys)), min(upper_y, maximum - max(ys))
        return min(upper_x, max(lower_x, dx)), min(upper_y, max(lower_y, dy))

    def _move_group(self, dx, dy):
        delta = self._constrain_group_delta(dx, dy)
        return {index: self._translate_object(index, delta, free_body=True) for index in self._group}

    def _group_move_with_pins(self, offset):
        destinations = self._pin_group_destinations(offset)
        if destinations is None:
            return None
        size = self.symbol_size()
        delta = offset.x() / size.width(), offset.y() / size.height()
        if self._constrain_group_delta(*delta) != delta:
            return None
        changes = {index: self._translate_object(index, delta, free_body=True) for index in self._group}
        return changes, destinations

    def carry_virtual_pin_positions(self, destinations):
        """@brief Include virtual terminals in a valid whole-symbol translation.
        @param destinations Nonempty map of physical terminal IDs to destination coordinates.
        @return The destination map extended with any virtual terminals that can move with it.
        """
        pin_id, destination = next(iter(destinations.items()))
        delta = QPointF(*destination) - self._symbol.pins[pin_id].pos()
        extra = {pin_id: (pin.pos() + delta).toTuple() for pin_id, pin in self._symbol.pins.items()
                 if self._symbol.editable_pin_lead(pin_id) is None}
        moved = {**destinations, **extra}
        return moved if self.pin_positions_available(moved) else destinations

    def _preview_selection_drag(self, pin_positions):
        changes = self._pending_group
        if self._pending is not None and self._active >= 0:
            changes = {self._active: self._pending}
        artwork = {index: asdict(shape) for index, shape in changes.items()
                   if index < len(self._artwork) and shape != self._artwork[index]}
        body = changes.get(len(self._artwork))
        body_rect = None
        if body is not None and body != self._objects[len(self._artwork)]:
            first, second = (self._scene_point(point) for point in body.points)
            body_rect = QRectF(first, second).normalized()

        offsets = {}
        if self._pin_destination is not None:
            _, endpoint, _ = self._symbol.editable_pin_lead(self._pin_id)
            offsets[self._pin_id] = self._pin_destination - endpoint
        elif pin_positions and self._pending_pins_delta:
            delta = self._pending_pins_delta
            offsets = dict.fromkeys(self._pin_group, delta)
            if len(changes) == len(self._objects) and set(self._pin_group) == set(self.placed_pin_ids()):
                offsets = {pin_id: QPointF(*point) - self._symbol.pins[pin_id].pos()
                           for pin_id, point in self.carry_virtual_pin_positions(pin_positions).items()}
        self._symbol.set_symbol_drawing_preview(artwork, body_rect=body_rect, pin_offsets=offsets)

    def _commit_group_move_with_pins(self, offset):
        if offset.isNull() or (move := self._group_move_with_pins(offset)) is None:
            return
        changes, destinations = move
        if changes:
            self.mixed_group_moved.emit(changes, destinations)
        else:
            self.pins_moved.emit(destinations)

    def _dragged_shape(self, point):
        if point == self._press:
            return None
        if self._tool == "select":
            shape = self._objects[self._active]
            if self._handle >= 0:
                minimum, maximum = self._object_limits(self._active)
                return move_symbol_control_point(shape, self._handle, self._normalized(point, snap=True),
                                                 minimum=minimum, maximum=maximum)
            size = self.symbol_size()
            offset = self._snapped(point - self._press)
            return self._translate_object(self._active, (offset.x() / size.width(), offset.y() / size.height()))
        start, end = (self._normalized(at, snap=True) for at in (self._press, point))
        if start == end or (self._tool != "line" and (start[0] == end[0] or start[1] == end[1])):
            return None
        if self._tool == "triangle":
            return _new_primitive("polygon", (start, (end[0], start[1]), ((start[0] + end[0]) / 2, end[1])))
        return _new_primitive(self._tool, (start, end))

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
        shape = _new_primitive(self._tool, tuple(self._path))
        self.cancel_gesture()
        self._auto_fit = False
        self.placed.emit(shape)
        return True

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._return_to_select()
            event.accept()
        elif self._tool == "measure" and event.key() == Qt.Key.Key_Shift:
            self._preview_measurement(axis_locked=True)
            event.accept()
        elif self._path and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.finish_path()
            event.accept()
        elif self._path and event.key() == Qt.Key.Key_Backspace:
            self._path.pop()
            self.gesture_changed.emit()
            self.viewport().update()
            event.accept()
        elif (self._tool == "select" and (self._active >= 0 or self._group or self._pin_group)
              and event.key() in _NUDGE_DIRECTIONS):
            x, y = _NUDGE_DIRECTIONS[event.key()]
            size = self.symbol_size()
            x_step, y_step = self._grid_step() if self._snap else (1, 1)
            dx, dy = x * x_step / size.width(), y * y_step / size.height()
            if self._pin_group:
                self._commit_group_move_with_pins(QPointF(x * x_step, y * y_step))
            elif self._group:
                self.group_moved.emit(self._move_group(dx, dy))
            else:
                self.moved.emit(self._active, self._translate_object(self._active, (dx, dy)))
            event.accept()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if self._tool == "measure" and event.key() == Qt.Key.Key_Shift:
            self._preview_measurement(axis_locked=False)
            event.accept()
        else:
            super().keyReleaseEvent(event)

    def mousePressEvent(self, event):
        button = event.button()
        position = event.position().toPoint()
        if self._tool == "origin" and button == Qt.MouseButton.LeftButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self._press = self.mapToScene(position)
            event.accept()
            return
        if self._tool == "measure" and button in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            event.accept()
            return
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
        if self._tool == "pin":
            self._press = point
            event.accept()
            return
        if self._tool == "select":
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self._toggle_selection_at(position, point)
                event.accept()
                return
            target, action = self._selection_target(position, point)
            pin_target = target[0] if action == "caption" else target
            if action in ("move", "caption") and pin_target in self._pin_group:
                self.viewport().setCursor(Qt.CursorShape.SizeAllCursor)
            elif action == "inner":
                self._pin_drag_mode = "inner"
                self.viewport().setCursor(self._pin_resize_cursor(target))
            elif action == "caption":
                self._start_pin_caption_drag(target, position, point)
                event.accept()
                return
            elif action == "move":
                self.pin_selected.emit(target)
                self._pin_drag_mode = "move"
            elif action == "shape_handle":
                self._handle = target
                self.point_selected.emit(target)
                self.viewport().setCursor(self._shape_handle_cursor(target))
            else:
                index = self._hit_shape(point, body_interior=False)
                if self._can_start_box(index):
                    self._box_origin = self._hover = point
                    self._box_click = self._hit_shape(point)
                    event.accept()
                    return
                if index not in self._group:
                    self.selected.emit(index)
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
        self._show_coordinates(point)
        if self._caption_drag is not None:
            drag = self._caption_drag
            offset = self._pin_caption_offset_at(position, point)
            drag.item.setPos(drag.item_position + offset - drag.offset)
            self.viewport().update()
            event.accept()
            return
        if self._tool == "origin":
            self._hover = point
            can_place = self._origin_candidate(point) is not None
            cursor = Qt.CursorShape.CrossCursor if can_place else Qt.CursorShape.ForbiddenCursor
            self.viewport().setCursor(cursor)
            self.viewport().update()
            event.accept()
            return
        if self._tool == "measure":
            segment_was_visible = self._segment_measurement.complete
            threshold = 4 if segment_was_visible else 1
            if self._measurement_pointer is None or (self._measurement_pointer - position).manhattanLength() >= threshold:
                self._measurement_pointer = position
                self._segment_measurement.clear()
                self._preview_measurement(axis_locked=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
                if segment_was_visible:
                    self.gesture_changed.emit()
            event.accept()
            return
        self._hover = point
        if self._tool == "pin":
            destination = self._pin_placement_point(point)
            self.viewport().setCursor(self._tool_cursor() if self._pin_placement_available(destination)
                                      else Qt.CursorShape.ForbiddenCursor)
            self.viewport().update()
            event.accept()
            return
        pin_positions = {}
        pin_action = self._pin_drag_action(point)
        if pin_action == "move":
            destination = self._dragged_pin_position(point)
            allowed = self._pin_position_available(destination)
            self._pin_destination = destination if allowed else None
            self.viewport().setCursor(Qt.CursorShape.SizeAllCursor if allowed else Qt.CursorShape.ForbiddenCursor)
        elif pin_action == "resize":
            self._pin_pending = self._dragged_pin_length(point)
            self.viewport().setCursor(self._pin_resize_cursor(self._pin_id))
        elif self._tool == "select" and self._pin_group and self._press is not None:
            self._pending_pins_delta = self._snapped(point - self._press)
            move = self._group_move_with_pins(self._pending_pins_delta)
            self._pin_group_drop_valid = move is not None
            self._pending_group, pin_positions = move if move is not None else ({}, {})
            cursor = Qt.CursorShape.SizeAllCursor if self._pin_group_drop_valid else Qt.CursorShape.ForbiddenCursor
            self.viewport().setCursor(cursor)
        elif self._press is not None and not self._pin_drag_mode:
            if self._group:
                size = self.symbol_size()
                offset = self._snapped(point - self._press)
                self._pending_group = self._move_group(offset.x() / size.width(), offset.y() / size.height())
            else:
                self._pending = self._dragged_shape(point)
            if self._tool == "select":
                self.viewport().setCursor(self._shape_handle_cursor(self._handle, point))
        elif self._tool == "select" and self._box_origin is None:
            self.viewport().setCursor(self._selection_cursor(position, point))
        if self._tool == "select" and self._press is not None:
            self._preview_selection_drag(pin_positions)
        if self._press is not None or self._path or self._box_origin is not None:
            self.viewport().update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._pan is not None and event.button() == self._pan_button:
            position = event.position().toPoint()
            self._pan_to(position)
            right_click = self._pan_button == Qt.MouseButton.RightButton and not self._panning
            self._pan = None
            self._pan_button = Qt.MouseButton.NoButton
            self._panning = False
            event.accept()
            if right_click and self._tool != "select":
                self.finish_path()
                self._return_to_select()
            else:
                self.viewport().setCursor(self._tool_cursor())
                if right_click:
                    point = self.mapToScene(position)
                    target, action = self._pin_target(position, point)
                    pin_id = target[0] if action == "caption" else target
                    screen_position = event.globalPosition().toPoint()
                    if pin_id in self._pin_group or (not pin_id and self._group
                                                    and self._hit_shape(point, body_interior=False) in self._group):
                        self.selection_context_requested.emit(screen_position)
                    elif pin_id and self._symbol.editable_pin_lead(pin_id) is not None:
                        self.pin_context_requested.emit(pin_id, screen_position)
                    else:
                        self.canvas_context_requested.emit(screen_position, self._snapped(point))
            return
        if self._tool == "origin" and event.button() == Qt.MouseButton.LeftButton:
            position = event.position().toPoint()
            started_here = self._press is not None
            self._press = None
            if started_here and self.viewport().rect().contains(position):
                point = self._origin_candidate(self.mapToScene(position))
                if point is not None:
                    if point == self._origin:
                        self._return_to_select()
                    else:
                        self.set_origin(point)
                    self._show_coordinates(point)
            event.accept()
            return
        if self._tool == "measure":
            if event.button() == Qt.MouseButton.RightButton:
                self._return_to_select()
            elif event.button() == Qt.MouseButton.LeftButton:
                axis_locked = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                self._measure_at(event.position().toPoint(), axis_locked=axis_locked)
            event.accept()
            return
        position = event.position().toPoint()
        point = self.mapToScene(position)
        if self._caption_drag is not None and event.button() == Qt.MouseButton.LeftButton:
            self._finish_pin_caption_drag(position, point)
            event.accept()
            return
        if self._tool == "pin" and event.button() == Qt.MouseButton.LeftButton:
            started_here = self._press is not None
            self._press = None
            if started_here and self.viewport().rect().contains(event.position().toPoint()):
                self._place_pin(point)
            event.accept()
            return
        if self._box_origin is not None and event.button() == Qt.MouseButton.LeftButton:
            origin, click = self._box_origin, self._box_click
            self._box_origin = None
            if (self.mapFromScene(origin) - event.position().toPoint()).manhattanLength() >= 4:
                self._apply_box_selection(QRectF(origin, point).normalized())
            else:
                self.selected.emit(click)
            self.viewport().update()
            event.accept()
            return
        if self._press is None or event.button() != Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            return
        if self._tool == "select":
            self._symbol.set_symbol_drawing_preview()
        if self._pin_drag_mode:
            self._finish_pin_drag(point)
            position = event.position().toPoint()
            self.viewport().setCursor(self._selection_cursor(position, self.mapToScene(position)))
            self.viewport().update()
            event.accept()
            return
        if self._tool == "select" and self._pin_group:
            delta = self._snapped(point - self._press)
            self._press = self._pending_pins_delta = None
            self._pin_group_drop_valid = False
            self._pending_group = {}
            self._commit_group_move_with_pins(delta)
            position = event.position().toPoint()
            self.viewport().setCursor(self._selection_cursor(position, self.mapToScene(position)))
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
            self._auto_fit = False
            if self._tool == "select":
                self.moved.emit(self._active, shape)
            else:
                self.placed.emit(shape)
        self._handle = -1
        if self._tool == "select":
            position = event.position().toPoint()
            self.viewport().setCursor(self._selection_cursor(position, self.mapToScene(position)))
        self.viewport().update()
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if (self._tool == "select" and event.button() == Qt.MouseButton.LeftButton
                and event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self.mousePressEvent(event)
            return
        if self._tool in ("measure", "origin") and event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            return
        if self._tool in _PATH_TOOLS and event.button() == Qt.MouseButton.LeftButton:
            point = self.mapToScene(event.position().toPoint())
            self._append_vertex(point)
            self.finish_path()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def leaveEvent(self, event):
        self.coordinates_changed.emit("")
        if self._tool == "measure":
            self._measurement_pointer = None
            self.measurement.preview(None)
            self.viewport().update()
        if self._tool == "origin":
            self._hover = None
            self.viewport().update()
        elif self._tool == "pin":
            self._hover = None
            self.viewport().update()
        if self._press is None and self._caption_drag is None:
            self.viewport().setCursor(self._tool_cursor())
        super().leaveEvent(event)

    def _draw_selection(self, painter, colors):
        active = self._objects[self._active]
        shape = self._pending or active
        selection = QPen(QColor(colors["accent"]), 1.5, Qt.PenStyle.DashLine)
        selection.setCosmetic(True)
        painter.setPen(selection)
        if shape.kind == "text":
            self._draw_outline(painter, self._active, shape)
        if self._tool == "select":
            selection.setStyle(Qt.PenStyle.SolidLine)
            painter.setPen(selection)
            radius = _HANDLE_RADIUS / self.transform().m11()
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
            self._draw_selected_pin_captions(painter, colors["accent"])
            return
        start, end, inward = geometry
        placement = None
        if self._tool == "pin" and self._hover is not None and self._pan is None:
            placement = self._pin_placement_point(self._hover)
        if placement is None and not self._symbol.is_pin_placed(self._pin_id):
            return
        destination = placement if placement is not None else self._pin_destination
        if destination is not None:
            if placement is not None:
                start = destination + self.pin_placement_length(self._pin_id) * inward
            else:
                start += destination - end
            end = destination
        elif self._pin_pending is not None:
            start = end + self._pin_pending * inward
        blocked = placement is not None and not self._pin_position_available(placement)
        accent = QPen(QColor(colors["frame" if blocked else "accent"]), 2)
        accent.setCosmetic(True)
        if placement is not None:
            accent.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(accent)
        if placement is not None or self._pin_pending is not None:
            painter.drawLine(start, end)
        elif destination is None:
            self._draw_selected_pin_captions(painter, colors["accent"])
            painter.setPen(accent)
        radius = 4 / self.transform().m11()
        painter.setBrush(QColor(colors["outside"]))
        painter.drawEllipse(end, radius, radius)
        if start != end:
            painter.drawRect(QRectF(start.x() - radius, start.y() - radius, 2 * radius, 2 * radius))

    def _draw_selected_pin_captions(self, painter, color):
        accent = QPen(QColor(color), 1)
        accent.setCosmetic(True)
        painter.setPen(accent)
        for pin_id, _role, caption in self._symbol.editable_pin_caption_parts():
            if pin_id == self._pin_id:
                bounds = caption.sceneBoundingRect()
                painter.drawLine(bounds.bottomLeft(), bounds.bottomRight())

    def _draw_new_pin(self, painter, colors):
        if self._hover is None or self._pan is not None:
            return
        end = self._pin_placement_point(self._hover)
        if end is None:
            return
        allowed = self.new_pin_position_available(end)
        pen = QPen(QColor(colors["accent" if allowed else "frame"]), 2, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        painter.setPen(pen)
        start = end + QPointF(self.pin_placement_length(""), 0)
        painter.drawLine(start, end)
        pen.setStyle(Qt.PenStyle.SolidLine)
        painter.setPen(pen)
        painter.setBrush(QColor(colors["outside"]))
        radius = 4 / self.transform().m11()
        painter.drawEllipse(end, radius, radius)

    def drawBackground(self, painter, rect):
        """@brief Draw the editing grid below the symbol, including outside the body bounds."""
        super().drawBackground(painter, rect)
        if not self._grid or self._symbol is None:
            return
        if self._schematic_grid is None:
            self.paint_symbol_grid(painter, rect, self._grid_step())
        else:
            resolved = self._schematic_grid.with_resolution(self._editor_preferences.grid_resolution)
            paint_themed_schematic_grid(painter, rect, resolved)

    def _draw_pin_group(self, painter, colors):
        delta = self._pending_pins_delta or QPointF()
        preview = not delta.isNull()
        color = QColor(colors["frame" if preview and not self._pin_group_drop_valid else "accent"])
        grip = QPen(color, 2)
        grip.setCosmetic(True)
        ghost = QPen(grip)
        ghost.setStyle(Qt.PenStyle.DashLine)
        radius = 4 / self.transform().m11()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for pin_id in self._pin_group:
            start, end, _ = self._symbol.editable_pin_lead(pin_id)
            if preview and not self._pin_group_drop_valid:
                painter.setPen(ghost)
                painter.drawLine(start + delta, end + delta)
            painter.setPen(grip)
            painter.drawEllipse(end + delta, radius, radius)

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        if self._symbol is None:
            return
        bounds = self._bounds()
        colors = canvas_colors()
        painter.save()
        guide_center = None
        if self._editor_preferences.center_guides.visible:
            guide_center = bounds.center()
            self._draw_center_guides(painter, bounds, colors)
        self._draw_origin_datum(painter, guide_center, colors)
        if self.object_at(self._active) is not None:
            self._draw_selection(painter, colors)
        if self._group or self._box_origin is not None:
            blocked = self._pending_pins_delta and not self._pin_group_drop_valid
            accent = QColor(colors["frame" if blocked else "accent"])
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
        if self._pin_group:
            self._draw_pin_group(painter, colors)
        elif self._pin_id:
            self._draw_pin_selection(painter, colors)
        elif self._tool == "pin":
            self._draw_new_pin(painter, colors)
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
        if self._tool == "measure":
            self._visible_measurement.paint(painter)

    def _draw_center_guides(self, painter, bounds, colors):
        painter.setPen(self._editor_preferences.center_guides.pen(colors["ink"]))
        center = bounds.center()
        painter.drawLine(QLineF(bounds.left(), center.y(), bounds.right(), center.y()))
        painter.drawLine(QLineF(center.x(), bounds.top(), center.x(), bounds.bottom()))

    def _draw_origin_datum(self, painter, guide_center, colors):
        painter.save()
        visible = self.mapToScene(self.viewport().rect()).boundingRect()
        x, y = self._origin.x(), self._origin.y()
        accent = QColor(colors["accent"])
        guide_color = QColor(accent)
        guide_color.setAlpha(100)
        guides = QPen(guide_color, 1, Qt.PenStyle.DashDotLine)
        guides.setCosmetic(True)
        painter.setPen(guides)
        overlap = .5 / self.transform().m11()
        if guide_center is None or abs(y - guide_center.y()) > overlap:
            painter.drawLine(QLineF(visible.left(), y, visible.right(), y))
        if guide_center is None or abs(x - guide_center.x()) > overlap:
            painter.drawLine(QLineF(x, visible.top(), x, visible.bottom()))
        if self._tool == "origin" and self._hover is not None and self._pan is None:
            candidate = self._origin_candidate(self._hover)
            if candidate is not None and candidate != self._origin:
                painter.setPen(guides)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                radius = 6 / self.transform().m11()
                painter.drawEllipse(candidate, radius, radius)
        painter.translate(self._origin)
        ratio = 1 / self.transform().m11()
        painter.scale(ratio, ratio)
        painter.setPen(QPen(accent, 1.25))
        painter.setBrush(QColor(colors["page"]))
        painter.drawEllipse(QPointF(), 4, 4)
        font = QFont(painter.font())
        font.setPixelSize(11)
        painter.setFont(font)
        painter.setPen(QColor(colors["ink"]))
        painter.drawText(QPointF(8, -5), "0,0")
        painter.restore()
