"""@brief Native scene graph with explicit pin wiring and incremental live state.
@details Coordinates affect artwork only. Electrical connections always use pin IDs.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass
import math

from PySide6.QtCore import QEvent, QLineF, QPoint, QPointF, QRectF, Qt, Signal, Slot
from PySide6.QtGui import QColor, QContextMenuEvent, QFont, QFontMetrics, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QApplication, QDialog, QGraphicsEllipseItem, QGraphicsItem, QGraphicsLineItem, QGraphicsPathItem, QGraphicsRectItem, QGraphicsScene, QGraphicsSimpleTextItem, QGraphicsView, QMenu

from ..components.artwork import DEFAULT_SYMBOL_BODY_BOUNDS, normalize_symbol_body
from ..components.design import (DEFAULT_PIN_FONT_FAMILY, DEFAULT_SYMBOL_OUTLINE, PIN_APPEARANCE_KEY, PIN_TEXT_DEFAULT_SIZE,
                                 SYMBOL_DIMENSION_MAX, SYMBOL_DIMENSION_MIN)
from ..core import editing
from ..core.component_captions import caption_defaults, component_captions
from ..core.inline_tools import VOLTAGE_PROBE_KIND, format_probe_voltage
from ..core.native_parts import KEYPAD_KEYS, PIEZO_PICKUP_KIND, RESISTOR_PRESETS
from ..core.netlist import endpoint_key
from ..core.no_connect import NO_CONNECT_PINS
from ..core.ports import (GROUND_PORT_KINDS, LABELED_PORT_KINDS, NET_FLAG_KINDS, NET_FLAG_MAX_WIDTH,
                          NET_FLAG_MIN_WIDTH, NET_FLAG_WIDTH, PORT_KINDS, PORT_PIN, PORT_SCALE_PROPERTIES,
                          PORT_TEXT_SCALE, port_display_scale, port_net_name, port_sheet_links, port_stroke_width)
from ..core.schematic_drawings import normalize_drawing_style
from ..core.schematic_geometry import (DEFAULT_WIRE_ROUTING, DEFAULT_WIRE_WIDTH, Point, common_wire_offset,
                                       compact_wire_route, lead_length,
                                       move_wire_segment, nearest_wire_point, orthogonal_motion_bias, reroute_moved_wire,
                                       routed_wire_points,
                                       symbol_body_height, symbol_pin_body_start,
                                       set_wire_color, symbol_pin_origin, validate_wire_color, validate_wire_routing,
                                       validate_wire_width, wire_points, wire_uses_profile_color)
from ..core.schematic_resize import RESIZABLE_SCHEMATIC_KINDS
from ..core.schematic_style import ENLARGED_SYMBOL_SCALE, SCHEMATIC_STROKE_WIDTH
from ..core.sheets import component_sheet_id, project_sheets
from .component_symbols import (ENLARGED_TOOL_KINDS, LATCHING_SWITCHES, enlarge_inline_artwork, paint_schematic,
                                schematic_layout, switch_closed, test_point_bounds)
from .editor_preferences import editor_preferences
from .native_part_symbols import keypad_key_at, paint_native_symbol, paint_passive_led_matrix
from .net_flag_controls import NetFlagNameEditor, NetFlagResizeHandle
from .pin_caption_item import PinCaptionItem
from .led_symbol_artwork import (LED_HALO_SCALE, LED_LENS_DEFAULT, LED_LENS_RADIUS, LED_LENS_WIDTH,
                                 LED_OFF_FILL, LED_OFF_STROKE, paint_addressable_pixels)
from .port_symbols import (POWER_PORT_HEIGHT, net_flag_font, net_flag_resize_point, net_flag_text_rect,
                           paint_port, port_layout, port_symbol_bounds, port_symbol_scale, supply_bar)
from .schematic_images import SchematicImageItem
from .schematic_colors import readable_schematic_color, schematic_symbol_role
from .schematic_drawings import SchematicDrawingGesture, SchematicDrawingItem
from .schematic_grid import SchematicGridSettings, paint_themed_schematic_grid
from .schematic_measurement import SchematicMeasurement
from .schematic_resize import RESIZE_CURSORS, SchematicResizeGesture, paint_resize_handles, resize_handle_at
from .sheet_title_block import paint_sheet_frame
from .symbol_artwork import paint_symbol_artwork, symbol_artwork_extent
from .theme import (DARK_WHITE_CANVAS, canvas_colors, canvas_stroke, current_canvas_theme,
                    no_connect_color, schematic_selection_color)
from .wire_appearance import WireAppearanceDialog

BOARDS = {"uno", "nano", "mega2560", "yd-esp32-s3"}
_PIN_SIDES = ("left", "right", "top", "bottom")
_PIN_CAPTION_SPACING = 4
_JUNCTION_RADIUS = DEFAULT_WIRE_WIDTH * .85
_JUNCTION_SELECTION_WIDTH = .9 * ENLARGED_SYMBOL_SCALE
_NO_CONNECT_ARM = 4 * ENLARGED_SYMBOL_SCALE
_WIRE_DIRECTION_THRESHOLD_PIXELS = 5
_PIN_ALIGNMENT_THRESHOLD_PIXELS = 3


def _pin_caption(definition: dict) -> str:
    return definition.get("displayLabel", definition.get("label", definition["id"]))


def _pin_caption_parts(definition: dict) -> list[tuple[str, str, float]]:
    """@brief Resolve caption roles, text and font sizes for visible terminal labels."""
    style = definition.get(PIN_APPEARANCE_KEY, {})
    name = _pin_caption(definition) if style.get("show_name", definition.get("showPinName", True)) else ""
    number = ""
    if style.get("show_number", "number" in style or definition.get("showPinNumber", False)):
        pads = definition.get("padNumbers", (definition.get("symbolPinNumber", definition.get("padNumber", definition["id"])),))
        number = style.get("number", ", ".join(pads))
    name_size = style.get("label_size", PIN_TEXT_DEFAULT_SIZE)
    number_size = style.get("number_size", PIN_TEXT_DEFAULT_SIZE)
    return [part for part in (("number", number, number_size), ("name", name, name_size)) if part[1]]


def _schematic_ink(role: str, background: QColor | str | None = None) -> QColor:
    return editor_preferences().schematic_colors.color(role, background or canvas_colors()["page"])


def visible_scene_bounds(items: Iterable[QGraphicsItem]) -> QRectF:
    """@brief Bound the visible scene artwork, excluding hidden annotation items.
    @param items Graphics items that may contribute their transformed bounds.
    @return Combined scene rectangle, or an empty rectangle when nothing is visible.
    """
    bounds = QRectF()
    for item in items:
        if item.isVisible():
            bounds = bounds.united(item.sceneBoundingRect())
    return bounds


def _route_path(route) -> QPainterPath:
    path = QPainterPath(QPointF(*route[0]))
    for point in route[1:]:
        path.lineTo(QPointF(*point))
    return path


def _point(point: QPointF) -> tuple[float, float]:
    return point.x(), point.y()


def _symbol_style(definition: dict) -> dict | None:
    style = definition.get("symbol")
    if not isinstance(style, dict):
        return None
    width, shape = style.get("width"), style.get("shape")
    if (type(width) is int and width >= SYMBOL_DIMENSION_MIN and shape in ("rounded", "rectangle", "none")
            and (shape == "none" or _style_color(style, "bodyColor") is not None)
            and all(pin.get("side") in _PIN_SIDES for pin in definition.get("pins", ()))):
        return style
    return None


def _style_color(style: dict, key: str) -> QColor | None:
    value = style.get(key)
    if isinstance(value, str) and (color := QColor(value)).isValid():
        return color
    return None


def _style_width(style: dict, key: str, default: float) -> float:
    value = style.get(key)
    return value if type(value) in (int, float) and 0.5 <= value <= 8 else default


class PinItem(QGraphicsEllipseItem):
    """@brief Give a terminal a stable hit area and paint its visible connection cue.
    @param component Placed component that owns the electrical endpoint.
    @param definition Terminal definition with its stable pin ID.
    @param parent Component graphics item.
    @param wireable Enable mouse hover and wiring on an interactive canvas.
    @param compact Give small connector glyphs a larger hit target.
    @param junction Use a more prominent node for an explicit wire junction.
    Idle preview dots apply to physical terminals. Virtual terminals can show active connection cues.
    """

    def __init__(self, component: dict, definition: dict, parent: QGraphicsItem, *,
                 wireable: bool, compact: bool = False, junction: bool = False):
        radius = _JUNCTION_RADIUS if junction else (7 if compact else 5)
        super().__init__(-radius, -radius, radius * 2, radius * 2, parent)
        self.endpoint = {"componentId": component["id"], "pinId": definition["id"]}
        self.definition = definition
        self._wireable = wireable
        self._junction = junction
        self._wire_ends = 0
        self._no_connect = False
        self._connection_cue = False
        self.setPen(QPen(QColor("#8ca4b6"), 1.4))
        self.setZValue(6)
        if wireable:
            self.setCursor(Qt.CursorShape.CrossCursor)
            self.setAcceptHoverEvents(True)
        self._last_level = None
        caption = _pin_caption(definition)
        number = ", ".join(definition.get("padNumbers", (definition.get("symbolPinNumber", definition["id"]),)))
        if "displayLabel" in definition and caption != number:
            caption = f"{caption} ({number})"
        pin_type = "Schematic-only pin" if definition.get("schematicOnly") is True else definition.get("electricalType", "passive")
        self._tooltip = f"{component['label']} · {caption}\n{pin_type}\nClick or drag to another pin or wire. Escape cancels."
        self.setToolTip(self._tooltip)
        self.set_no_connect(definition["id"] in component.get(NO_CONNECT_PINS, ()))

    def boundingRect(self):
        """@brief Include the visible wiring markers in the paint bounds."""
        bounds = super().boundingRect()
        if self._no_connect:
            radius = _NO_CONNECT_ARM + DEFAULT_WIRE_WIDTH / 2
        elif self._junction or self._wire_ends >= 3:
            radius = _JUNCTION_RADIUS + _JUNCTION_SELECTION_WIDTH / 2
        else:
            return bounds
        return bounds.united(QRectF(-radius, -radius, 2 * radius, 2 * radius))

    def paint(self, painter, _option, _widget=None):
        branch = self._wire_ends >= 3
        selected = self.parentItem().isSelected()
        junction_anchor = self._junction and (self._wire_ends == 0 or selected)
        virtual = self.definition.get("electricalType", "").startswith("virtual")
        show_idle_marker = not self._wireable and not virtual
        if not (show_idle_marker or branch or junction_anchor or self._connection_cue or self._no_connect):
            return
        colors = canvas_colors()
        painter.save()
        if self._no_connect:
            painter.setPen(QPen(no_connect_color(), DEFAULT_WIRE_WIDTH, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap))
            arm = _NO_CONNECT_ARM
            painter.drawLine(QLineF(-arm, -arm, arm, arm))
            painter.drawLine(QLineF(-arm, arm, arm, -arm))
        elif branch:
            painter.setPen(QPen(schematic_selection_color(), _JUNCTION_SELECTION_WIDTH) if selected else Qt.PenStyle.NoPen)
            painter.setBrush(_schematic_ink("junctions"))
            painter.drawEllipse(QPointF(), _JUNCTION_RADIUS, _JUNCTION_RADIUS)
        else:
            if self._junction and selected:
                color = schematic_selection_color()
            elif self._connection_cue:
                color = colors["accent"]
            elif self._last_level in (1, "high", "HIGH"):
                color = colors["on"]
            elif self._last_level in (0, "low", "LOW"):
                color = "#607383"
            else:
                color = colors["on"] if self._junction else self.pen().color()
            radius = _JUNCTION_RADIUS if self._junction else (2.6 * ENLARGED_SYMBOL_SCALE if self._connection_cue else 1.8)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(canvas_stroke(color))
            painter.drawEllipse(QPointF(), radius, radius)
        painter.restore()

    def set_wire_ends(self, count: int) -> None:
        """@brief Update the drawn marker from this endpoint's connection count.
        @param count Number of wire ends attached to the terminal.
        """
        if self._wire_ends != count:
            if (self._wire_ends >= 3) != (count >= 3):
                self.prepareGeometryChange()
            self._wire_ends = count
            self.update()

    def can_show_connection_cue(self) -> bool:
        """@return Whether the terminal can show a temporary wire targeting cue."""
        return self.isVisible() and (self._wire_ends == 0 or (self._junction and self._wire_ends < 3))

    def set_connection_cue(self, visible: bool) -> None:
        """@brief Change the targeting artwork without changing the terminal's hit area.
        @param visible Whether this terminal is the current connection target.
        """
        if visible != self._connection_cue:
            self._connection_cue = visible
            self.update()

    def set_no_connect(self, marked: bool) -> None:
        """@brief Display the persisted annotation without changing the pin's wiring hit target."""
        if self._no_connect == marked:
            return
        self.prepareGeometryChange()
        self._no_connect = marked
        suffix = "\nNo Connect. Drawing a wire clears this marker." if marked else ""
        self.setToolTip(self._tooltip + suffix)
        self.update()

    def mousePressEvent(self, event):
        connect_pin = getattr(self.scene(), "pin_clicked", None)
        if event.button() == Qt.MouseButton.LeftButton and callable(connect_pin):
            connect_pin(self.endpoint, event.scenePos())
            event.accept()
        else:
            super().mousePressEvent(event)

    def set_level(self, level):
        if level == self._last_level:
            return
        self._last_level = level
        self.update()


class _MomentaryActuator(QGraphicsRectItem):
    """@brief Capture a press on the push-button cap independently of component dragging."""

    def __init__(self, rect: QRectF, part: ComponentItem):
        super().__init__(rect, part)
        self._part = part
        self._held = False
        self.setPen(QPen(Qt.PenStyle.NoPen))
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Press and hold to close the switch. Release to open.")

    def _release(self):
        if self._held:
            self._held = False
            self._part.toggle_contact(False)

    def mousePressEvent(self, event):
        self._held = True
        self._part.toggle_contact(True)
        event.accept()

    def mouseReleaseEvent(self, event):
        self._release()
        event.accept()

    def sceneEvent(self, event):
        if event.type() == QEvent.Type.UngrabMouse:
            self._release()
        return super().sceneEvent(event)


class _ComponentCaption(QGraphicsSimpleTextItem):
    """@brief Keep one movable text item upright while its owning component is transformed."""

    def __init__(self, field, part, *, legend):
        super().__init__(part)
        self.field = field
        self._part = part
        self._anchor = QPointF()
        self._offset = QPointF()
        self._press = None
        weight = QFont.Weight.DemiBold if legend else QFont.Weight.Normal
        self.setFont(QFont("Segoe UI", 9, weight))
        self.setZValue(3)
        if part.host_scene is not None:
            self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def shape(self):
        path = QPainterPath()
        path.addRect(self.boundingRect())
        return path

    def display(self, text, color, *, anchor, offset, above):
        self.setText(text)
        self.setBrush(color)
        role = "Reference / legend" if self.field == "legendOffset" else "Component value"
        tip = f"{role}: {text}"
        if self._part.host_scene is not None:
            tip += "\nDrag to reposition this caption."
        self.setToolTip(tip)
        transform = self._part.sceneTransform()
        inverse, _ = QTransform(transform.m11(), transform.m12(), transform.m21(), transform.m22(), 0, 0).inverted()
        self.setTransform(inverse)
        bounds = self.boundingRect()
        top_left = anchor - QPointF(bounds.width() / 2, bounds.height() if above else 0)
        self._anchor = self._part.mapFromScene(top_left)
        self._offset = offset
        self._position(offset)

    def _position(self, offset):
        self.setPos(self._part.mapFromScene(self._part.mapToScene(self._anchor) + offset))

    def _drag_offset(self, position):
        delta = self._offset + position - self._press
        grid = self._part.host_scene.schematic_grid
        if grid.refined_spacing and position != self._press:
            return QPointF(*grid.snap_point(_point(delta)))
        return QPointF(*(min(100000.0, max(-100000.0, value)) for value in delta.toTuple()))

    def cancel_drag(self):
        if self._press is not None:
            self._press = None
            self._position(self._offset)

    def mousePressEvent(self, event):
        self._press = event.scenePos()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._press is not None:
            self._position(self._drag_offset(event.scenePos()))
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._press is not None:
            offset = self._drag_offset(event.scenePos())
            self._press = None
            self._position(offset)
            if offset != self._offset:
                self._offset = offset
                self._part.host_scene.caption_moved.emit(self._part.component["id"], self.field,
                                                        {"x": offset.x(), "y": offset.y()})
        event.accept()

    def sceneEvent(self, event):
        if event.type() == QEvent.Type.UngrabMouse:
            self.cancel_drag()
        return super().sceneEvent(event)


class ComponentItem(QGraphicsItem):
    """@brief Parameterized native part renderer with replaceable catalogue data.
    @param component Instance data with pin IDs, position, properties and rotation.
    @param definition Catalogue symbol and model data.
    @param scene Interactive circuit host, or None for a detached view.
    @param schematic_presentation Use transparent bodies and schematic annotation settings.
        Authoring views show the model's own drawing and terminal labels.
    @param show_authoring_heading Show the generated name inside a preview body.
    @param split_pin_captions Render the name and number separately for editing.
    """

    def __init__(self, component: dict, definition: dict, scene: "CircuitScene | None", *,
                 schematic_presentation: bool = True, show_authoring_heading: bool = True,
                 split_pin_captions: bool = False):
        super().__init__()
        self.component = deepcopy(component)
        self.definition = definition
        self.render_kind = definition.get("engineKind", component["kind"])
        self._symbol_role = schematic_symbol_role(component["kind"], definition)
        self.port_kind = component["kind"] if component["kind"] in PORT_KINDS else None
        self._is_net_flag = self.port_kind in NET_FLAG_KINDS
        self.flag_resize_handle = None
        self._flag_editor = None
        self.host_scene = scene
        self._schematic_presentation = schematic_presentation
        self._show_authoring_heading = show_authoring_heading
        self._split_pin_captions = split_pin_captions
        self.state: dict = {}
        self.lit = False
        self.pins: dict[str, PinItem] = {}
        self._pin_origins: dict[str, QPointF] = {}
        self._imported_lead_starts: dict[str, QPointF] = {}
        self._leads: dict[str, QGraphicsLineItem] = {}
        self._outside_labels: list[QGraphicsSimpleTextItem] = []
        self._pin_labels: dict[QGraphicsSimpleTextItem, str] = {}
        self._pin_caption_roles: dict[QGraphicsSimpleTextItem, str] = {}
        self._lead_captions: dict[str, list[QGraphicsSimpleTextItem]] = {}
        self._pin_label_colors: dict[QGraphicsSimpleTextItem, QColor] = {}
        self.captions: dict[str, _ComponentCaption] = {}
        pins = definition.get("pins", [])
        count = len(pins)
        self.width = 240 if self.render_kind in BOARDS else 174
        self.height = max(128, 70 + math.ceil(count / 2) * 22)
        self._symbol = _symbol_style(definition)
        self.schematic = None if self._symbol else schematic_layout(component["kind"], {pin["id"] for pin in pins})
        self.actuator = None
        self._body_color = QColor("#143d42" if self.render_kind in BOARDS else "#1d2c3a")
        self._ink = QColor("#f0f7fb")
        self._pin_ink = QColor("#b8cddd")
        style = self._symbol or {}
        # Authored library definitions always supply a body color, including bodyless drawings.
        self._enlarged_tool = (schematic_presentation and component["kind"] in ENLARGED_TOOL_KINDS
                               and "bodyColor" not in style)
        self._compact_test_point = self._enlarged_tool and component["kind"] == "test-pin" and self.schematic is not None
        self._bodyless = style.get("shape") == "none"
        self._freeform_pin_layout = self._bodyless and not style.get("bodyPinLayout")
        artwork = style.get("artwork", ())
        self._artwork = artwork if isinstance(artwork, (list, tuple)) else ()
        if self._enlarged_tool and self._artwork:
            self._artwork = enlarge_inline_artwork(component["kind"], self._artwork)
        self._preview_artwork: tuple[Mapping, ...] | None = None
        self._preview_body: QRectF | None = None
        self._preview_bounds = QRectF()
        self._preview_cache_mode: QGraphicsItem.CacheMode | None = None
        self._preview_pin_offsets: dict[str, QPointF] = {}
        self._preview_pin_transforms: dict[QGraphicsItem, QTransform] = {}
        authored_height = style.get("height")
        self._explicit_height = type(authored_height) is int and SYMBOL_DIMENSION_MIN <= authored_height <= SYMBOL_DIMENSION_MAX
        self._lead_color = _style_color(style, "leadColor")
        self._artwork_outline = _style_color(style, "outlineColor")
        self._body_outline = _style_color(style, "bodyOutlineColor") or self._artwork_outline
        self._text_color = _style_color(style, "textColor")
        self._outline_width = _style_width(style, "outlineWidth", 1.2)
        self._lead_width = _style_width(style, "leadWidth", SCHEMATIC_STROKE_WIDTH if self._enlarged_tool else 1.8)
        if self._symbol:
            self.width = self._symbol["width"]
            row_count = max(sum(pin["side"] == side and pin.get("schematicOnly") is not True for pin in pins)
                            for side in ("left", "right"))
            self.height = symbol_body_height(authored_height if self._explicit_height else 0, row_count)
            self._body_color = _style_color(style, "bodyColor") or self._body_color
            if self._body_color.lightnessF() > 0.58:
                self._ink = self._pin_ink = QColor("#142532")
            if self._text_color is not None:
                self._ink = self._pin_ink = self._text_color
        if self.render_kind == "junction":
            self.width, self.height = 48, 48
        if self.port_kind:
            self.width, self.height, *_ = port_layout(self.port_kind)
        if self._is_net_flag:
            self.width = self._fitted_flag_width(self._saved_flag_width(), port_net_name(self.component))
        if self.schematic is not None:
            self.width, self.height = self.schematic.width, self.schematic.height
            if scene is not None and self.schematic.actuator:
                self.actuator = _MomentaryActuator(QRectF(*self.schematic.actuator), self)
        body_bounds = normalize_symbol_body(style.get("bodyBounds")) if not self._freeform_pin_layout else None
        left, top, right, bottom = body_bounds or DEFAULT_SYMBOL_BODY_BOUNDS
        self._body_rect = QRectF(left * self.width, top * self.height,
                                 (right - left) * self.width, (bottom - top) * self.height)
        if self._symbol is None and self.schematic is None and self.port_kind is None and self.render_kind != "junction":
            if any(not pin["electricalType"].startswith("virtual") for pin in pins):
                # Reserve straight leads on fallback bodies without moving their terminal anchors.
                self._body_rect.adjust(10, 0, -10, 0)
        self._inset_body = self._body_rect != QRectF(0, 0, self.width, self.height)
        frame = QRectF(0, 0, self.width, self.height)
        tool_stroke = SCHEMATIC_STROKE_WIDTH if self._enlarged_tool else None
        self._drawing_bounds = symbol_artwork_extent(frame, self._artwork, stroke_width=tool_stroke)
        if self._enlarged_tool and self.schematic is not None:
            pin_label_bottom = max(y for _, y in self.schematic.pins.values()) + 4 + 18 * ENLARGED_SYMBOL_SCALE
            self._drawing_bounds = self._drawing_bounds.united(QRectF(0, 0, self.width, pin_label_bottom))
        if self.render_kind == VOLTAGE_PROBE_KIND:
            self._probe_reading_rect = QRectF(0, 0, self.width, 22)
            if self._enlarged_tool:
                width, height = self.width * ENLARGED_SYMBOL_SCALE, 22 * ENLARGED_SYMBOL_SCALE
                self._probe_reading_rect = QRectF((self.width - width) / 2, -height - SCHEMATIC_STROKE_WIDTH / 2, width, height)
                self._drawing_bounds = self._drawing_bounds.united(self._probe_reading_rect)
        if not self._bodyless and not self.port_kind:
            margin = self._outline_width / 2
            self._drawing_bounds = self._drawing_bounds.united(self._body_rect.adjusted(-margin, -margin, margin, margin))
        if scene is not None:
            self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
                          | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        # Render outlying geometry directly to avoid a pixmap covering the intervening empty area.
        if self._drawing_bounds.isEmpty() or frame.adjusted(-8, -8, 8, 8).contains(self._drawing_bounds):
            self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        # Retain the compact flag pivot so resizing rotated flags leaves their wire anchors in place.
        pivot_width = NET_FLAG_MIN_WIDTH if self._is_net_flag else self.width
        # Keep the attachment point of existing rotated and flipped ground symbols.
        pivot_height = POWER_PORT_HEIGHT if self.port_kind in GROUND_PORT_KINDS else self.height
        self.setTransformOriginPoint(pivot_width / 2, pivot_height / 2)
        if self.render_kind == "junction":
            self.setTransformOriginPoint(0, 0)
        tip = definition.get("description", "")
        if component["kind"] in LATCHING_SWITCHES:
            tip = f"{tip}\nDouble-click to toggle."
        elif self.render_kind == PIEZO_PICKUP_KIND:
            tip = f"{tip}\nDouble-click to tap."
        elif self.actuator is not None:
            tip = f"{tip}\nPress and hold the cap to close the switch."
        self.setToolTip(tip)
        self._create_pins()
        self._refresh_pin_palette()
        if self._is_net_flag and scene is not None:
            self.flag_resize_handle = NetFlagResizeHandle(self, lambda: self.width, self._preview_flag_width,
                                                         self._commit_flag_width, self._start_flag_name_edit,
                                                         scale=lambda: port_symbol_scale(self.component),
                                                         spacing=lambda: scene.schematic_grid.refined_spacing)
            self._set_flag_width(self.width)
        self._move_leads()
        self.setPos(component["position"]["x"], component["position"]["y"])
        self._orient()
        if self._schematic_presentation and self.render_kind != "junction":
            self.captions = {"legendOffset": _ComponentCaption("legendOffset", self, legend=True),
                             "valueOffset": _ComponentCaption("valueOffset", self, legend=False)}
            self._refresh_captions()
        self._refresh_pin_labels()

    def _orient(self):
        properties = self.component["properties"]
        center = self.transformOriginPoint()
        horizontal = -1 if properties.get("flipHorizontal") is True else 1
        vertical = -1 if properties.get("flipVertical") is True else 1
        rotation = self.component.get("rotation", 0)
        # Qt applies the base transform after the item rotation. Express local flips in the rotated axes.
        self.setTransform(QTransform().translate(center.x(), center.y()).rotate(rotation)
                          .scale(horizontal, vertical).rotate(-rotation)
                          .translate(-center.x(), -center.y()))
        self.setRotation(rotation)

    def _refresh_captions(self):
        if not self.captions:
            return
        bounds = self.boundingRect()
        for pin_id, pin in self.pins.items():
            if self.is_pin_placed(pin_id):
                bounds = bounds.united(pin.mapRectToParent(pin.boundingRect()))
        frame = self.mapRectToScene(bounds)
        legend, value = component_captions(self.component, self.definition)
        properties = self.component["properties"]
        visibility = {**caption_defaults(self.component["kind"]), **properties}
        show_value = visibility["showValue"]
        show_reference = visibility["showReference"] and not (show_value and legend == value)
        reference_above, value_above = True, False
        reference_anchor = QPointF(frame.center().x(), frame.top() - 2)
        value_anchor = QPointF(frame.center().x(), frame.bottom() + 2)
        bar = supply_bar(self.component["kind"], scale=port_symbol_scale(self.component))
        if bar is not None:
            first, last = self.mapToScene(bar.p1()), self.mapToScene(bar.p2())
            bar_center = (first + last) / 2
            # Put the voltage clear of the stem, even when the rail is inverted.
            value_above = self.pins[PORT_PIN].scenePos().y() >= bar_center.y() - 1e-6
            gap = max(2, port_stroke_width(self.component) / 2 + 1)
            bar_y = min(first.y(), last.y()) - gap if value_above else max(first.y(), last.y()) + gap
            value_anchor = QPointF(bar_center.x(), bar_y)
            if value_above:
                reference_anchor.setY(frame.bottom() + 2)
                reference_above = False
        ink = self._caption_ink()
        for field, text, above, anchor, visible in (
            ("legendOffset", legend, reference_above, reference_anchor, show_reference),
            ("valueOffset", value, value_above, value_anchor, show_value and not self._is_net_flag),
        ):
            offset = QPointF(properties.get(f"{field}X", 0), properties.get(f"{field}Y", 0))
            caption = self.captions[field]
            if self.port_kind or self._enlarged_tool:
                scale = port_display_scale(self.component, PORT_TEXT_SCALE) if self.port_kind else ENLARGED_SYMBOL_SCALE
                font = caption.font()
                font.setPointSizeF(9 * scale)
                caption.setFont(font)
            caption.display(text, ink, anchor=anchor, offset=offset, above=above)
            caption.setVisible(visible and bool(text))

    def _show_pin_labels(self):
        return not self._schematic_presentation or self.component["properties"].get("showPinLabels", False)

    def _refresh_pin_labels(self):
        visible = self._show_pin_labels()
        for label in self._pin_labels:
            label.setVisible(visible)

    def editable_pin_captions(self) -> Iterable[tuple[str, QGraphicsSimpleTextItem]]:
        """@brief Expose the live geometry used to display editable terminal captions.
        @return Visible caption items paired with their physical or virtual terminal IDs.
        """
        for label, pin_id in self._pin_labels.items():
            if label.isVisible() and label.text():
                yield pin_id, label

    def editable_pin_caption_parts(self) -> Iterable[tuple[str, str, QGraphicsSimpleTextItem]]:
        """@brief Identify the individual number and name items rendered for terminal editing.
        @return Triples of terminal ID, caption role (number or name), and visible text item.
        """
        for pin_id, label in self.editable_pin_captions():
            if role := self._pin_caption_roles.get(label):
                yield pin_id, role, label

    def _refresh_pin_palette(self):
        selection = self._selection_ink()
        background = self._body_background()
        if selection is not None:
            inner, outer = readable_schematic_color(selection, background), selection
        elif self._schematic_presentation:
            inner = outer = (readable_schematic_color(self._text_color, background) if self._text_color
                             else _schematic_ink("labels", background))
        else:
            inner = self._pin_ink
            outer = self._text_color or QColor(canvas_colors()["ink"])
        for label in self._pin_labels:
            label.setBrush(inner)
        for label in self._outside_labels:
            label.setBrush(outer)
        if selection is None:
            for label, color in self._pin_label_colors.items():
                label.setBrush(color)

    def _uses_individual_pin_captions(self, style):
        return self._split_pin_captions or any(style.get(field) for field in (
            "number_offset", "name_offset", "number_font_family", "name_font_family",
        ))

    def _create_pin_labels(self, definition, available):
        style = definition.get(PIN_APPEARANCE_KEY, {})
        color = _style_color(style, "text_color")
        parts = _pin_caption_parts(definition)
        split = self._uses_individual_pin_captions(style)
        compact = False
        if len(parts) == 2:
            (_, number, number_size), (_, name, name_size) = parts
            custom_spacing = "lead_gap" in style or "name_gap" in style
            compact = number_size == name_size and not custom_spacing
            if not split and number == name:
                parts = [("name", name, style.get("label_size", number_size))]
            elif not split and compact:
                parts = [("", f"{number} {name}", name_size)]
        labels = []
        for role, text, size in parts:
            family = style.get(f"{role}_font_family")
            font = QFont(family or DEFAULT_PIN_FONT_FAMILY)
            font.setPointSizeF(size * ENLARGED_SYMBOL_SCALE if self._enlarged_tool else size)
            if available is not None and not (self._enlarged_tool or family or "label_size" in style or "number_size" in style):
                text = QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, available)
            label = PinCaptionItem(text, font, self)
            if role:
                self._pin_caption_roles[label] = role
            if color is not None:
                self._pin_label_colors[label] = color
            labels.append(label)
        self._pin_labels.update((label, definition["id"]) for label in labels)
        spacing = style.get("name_gap", _PIN_CAPTION_SPACING)
        if compact and split:
            spacing = QFontMetricsF(labels[0].font()).horizontalAdvance(" ")
        return labels, spacing

    def _pin_caption_offset(self, style, label):
        role = self._pin_caption_roles.get(label)
        return QPointF(*(style.get(f"{role}_offset") or (0, 0))) if role else QPointF()

    def _place_horizontal_pin_captions(self, labels, style, position, height, spacing):
        for label in labels:
            bounds = label.boundingRect()
            label.setPos(position + QPointF(0, (height - bounds.height()) / 2)
                         + self._pin_caption_offset(style, label))
            position.setX(position.x() + bounds.width() + spacing)

    def _create_pins(self):
        pins = self.definition.get("pins", [])
        midpoint = math.ceil(len(pins) / 2)
        sides = [pin["side"] for pin in pins] if self._symbol else ["left"] * midpoint + ["right"] * (len(pins) - midpoint)
        counts = {side: sum(side == assigned and pin.get("schematicOnly") is not True for pin, assigned in zip(pins, sides))
                  for side in _PIN_SIDES}
        rows = dict.fromkeys(_PIN_SIDES, 0)
        freeform = self._freeform_pin_layout
        for definition, side in zip(pins, sides):
            style = definition.get(PIN_APPEARANCE_KEY, {})
            placed = style.get("placed") is not False
            pin = PinItem(self.component, definition, self, wireable=self.host_scene is not None,
                          compact=self.port_kind in LABELED_PORT_KINDS, junction=self.render_kind == "junction")
            pin.setVisible(placed)
            color = _style_color(style, "stroke") or self._lead_color
            width = style.get("width", self._lead_width)
            if color is not None or width != 1.8:
                pin.setPen(QPen(color or pin.pen().color(), width))
            self.pins[definition["id"]] = pin
            if self.schematic is not None:
                self._pin_origins[definition["id"]] = QPointF(*self.schematic.pins[definition["id"]])
                continue
            if self.port_kind:
                origin = QPointF(*port_layout(self.port_kind)[2:])
                self._pin_origins[definition["id"]] = origin
                if not placed:
                    continue
                if self._uses_individual_pin_captions(style):
                    labels, spacing = self._create_pin_labels(definition, None)
                    height = max((label.boundingRect().height() for label in labels), default=0)
                    position = origin + QPointF(8, -height)
                    self._place_horizontal_pin_captions(labels, style, position, height, spacing)
                    self._outside_labels.extend(labels)
                else:
                    label = PinCaptionItem(_pin_caption(definition), QFont(DEFAULT_PIN_FONT_FAMILY, 8), self)
                    label.setPos(origin.x() + 8, origin.y() - label.boundingRect().height())
                    self._pin_labels[label] = definition["id"]
                    self._outside_labels.append(label)
                continue
            if self.render_kind == "junction":
                self._pin_origins[definition["id"]] = QPointF()
                continue
            schematic_only = definition.get("schematicOnly") is True
            row, side_count = (0, 1) if schematic_only else (rows[side], counts[side])
            if not schematic_only:
                rows[side] += 1
            vertical_lead = side in ("top", "bottom")
            pin_id = definition["id"]
            point = definition.get("pinPoint") if self._symbol else None
            if point is not None:
                inner = definition["pinInnerPoint"]
                origin = QPointF(point[0] * self.width, point[1] * self.height)
                self._imported_lead_starts[pin_id] = QPointF(inner[0] * self.width, inner[1] * self.height)
            else:
                origin = QPointF(*symbol_pin_origin(
                    side, row, side_count, self.width, self.height,
                    evenly_spaced=freeform or self._explicit_height,
                    edge_position=definition.get("edgePosition") if self._symbol else None,
                ))
            self._pin_origins[pin_id] = origin
            if not placed:
                continue
            virtual = definition.get("electricalType", "").startswith("virtual")
            direction = style.get("direction")
            redirected = not virtual and direction is not None and QPointF(*direction) != self.pin_baseline_direction(pin_id)
            available = None
            if self._symbol and not redirected and not schematic_only:
                available = (max(12, int(self.width / (side_count + 1)) - 7) if vertical_lead
                             else max(24, self.width // 2 - 42))
            labels, spacing = self._create_pin_labels(definition, available)
            if not labels:
                continue
            if not virtual and (schematic_only or "lead_gap" in style or redirected):
                self._lead_captions[pin_id] = labels
                if point is not None or freeform or vertical_lead or redirected or schematic_only:
                    self._outside_labels.extend(labels)
                continue
            label_width = sum(label.boundingRect().width() for label in labels) + spacing * (len(labels) - 1)
            label_height = max(label.boundingRect().height() for label in labels)
            position = QPointF()
            if point is not None:
                self._outside_labels.extend(labels)
                inner, outer = self._imported_lead_starts[pin_id], origin
                if not virtual and ("drawnLeadLength" in definition or "drawnPinPosition" in definition):
                    inner, outer, _ = self._pin_lead_geometry(pin_id, origin, lead_length(self.component, self.definition))
                if vertical_lead:
                    position = QPointF(inner.x() + 4, (inner.y() + outer.y() - label_height) / 2)
                else:
                    position = QPointF((inner.x() + outer.x() - label_width) / 2, inner.y() - label_height - 2)
            elif freeform or vertical_lead:
                self._outside_labels.extend(labels)
                if vertical_lead:
                    y = origin.y() - label_height - 2 if side == "top" else origin.y() + 2
                    position = QPointF(origin.x() + 7, y)
                else:
                    x = origin.x() - label_width - 7 if side == "left" else origin.x() + 7
                    position = QPointF(x, origin.y() - label_height - 2)
            else:
                edge = self._pin_caption_body_edge(origin.y(), side, self._body_rect)
                x = edge + 12 if side == "left" else edge - label_width - 12
                offset = label_height / 2 if "label_size" in style or "number_size" in style else 8
                position = QPointF(x, origin.y() - offset)
            translated = self._drawn_pin_endpoint(definition)
            if virtual and translated is not None:
                position += translated - origin
            elif point is None and translated is not None:
                natural_end = origin + lead_length(self.component, self.definition) * self._pin_lead_direction(pin_id, origin)
                position += translated - natural_end
            self._place_horizontal_pin_captions(labels, style, position, label_height, spacing)

    def _pin_caption_body_edge(self, y, side, bounds):
        if bounds.top() <= y <= bounds.bottom():
            return bounds.left() if side == "left" else bounds.right()
        return 0.0 if side == "left" else self.width

    def pin_caption_body_shift(self, pin_id: str, body_bounds) -> float:
        """@brief Measure the horizontal effect of moving only the generated body on a terminal caption.
        @param pin_id Stable registry pin ID.
        @param body_bounds Destination body bounds in normalized drawing coordinates, or None for the frame.
        @return Signed change of the automatic caption anchor in symbol units.
        """
        pin = self.pins.get(pin_id)
        if (pin is None or pin.definition.get("schematicOnly") is True
                or self._symbol is None or self.port_kind or self._freeform_pin_layout
                or pin_id in self._imported_lead_starts):
            return 0.0
        side = pin.definition["side"]
        if side not in ("left", "right"):
            return 0.0
        if not pin.definition.get("electricalType", "").startswith("virtual"):
            style = pin.definition.get(PIN_APPEARANCE_KEY, {})
            direction = style.get("direction")
            if "lead_gap" in style or (direction is not None and QPointF(*direction) != self.pin_baseline_direction(pin_id)):
                return 0.0
        left, top, right, bottom = body_bounds or DEFAULT_SYMBOL_BODY_BOUNDS
        bounds = QRectF(left * self.width, top * self.height, (right - left) * self.width, (bottom - top) * self.height)
        y = self._pin_origins[pin_id].y()
        return self._pin_caption_body_edge(y, side, bounds) - self._pin_caption_body_edge(y, side, self._body_rect)

    def _lead_direction(self, origin: QPointF) -> QPointF:
        if self.render_kind == "junction":
            return QPointF(1, 0)
        if origin.x() in (0, self.width):
            return QPointF(-1 if origin.x() == 0 else 1, 0)
        return QPointF(0, -1 if origin.y() == 0 else 1)

    def _pin_lead_direction(self, pin_id, origin):
        if pin_id in self._imported_lead_starts:
            side = self.pins[pin_id].definition["side"]
            return QPointF(*{"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}[side])
        return self._lead_direction(origin)

    def _drawn_pin_endpoint(self, definition):
        position = definition.get("drawnPinPosition")
        return QPointF(position[0] * self.width, position[1] * self.height) if position is not None else None

    def _move_leads(self):
        length = lead_length(self.component, self.definition)
        for pin_id, origin in self._pin_origins.items():
            pin = self.pins[pin_id]
            if pin.definition.get("electricalType", "").startswith("virtual"):
                translated = self._drawn_pin_endpoint(pin.definition)
                pin.setPos(origin if translated is None else translated)
                continue
            start, end, inward = self._pin_lead_geometry(pin_id, origin, length)
            pin.setPos(end)
            if not self.is_pin_placed(pin_id):
                continue
            if labels := self._lead_captions.get(pin_id):
                self._place_lead_captions(pin.definition.get(PIN_APPEARANCE_KEY, {}), labels, start, inward)
            lead = self._leads.get(pin_id)
            visible = start != end
            if visible and lead is None:
                lead = self._leads[pin_id] = QGraphicsLineItem(self)
                lead.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                lead.setPen(self._lead_pen(pin.definition))
            if lead is not None:
                authored = ("drawnLeadLength" in pin.definition or "drawnPinPosition" in pin.definition
                            or "direction" in pin.definition.get(PIN_APPEARANCE_KEY, {}))
                lead.setFlag(QGraphicsItem.GraphicsItemFlag.ItemStacksBehindParent, not authored)
                lead.setLine(QLineF(start, end))
                lead.setVisible(visible)

    def _place_lead_captions(self, style, labels, start, inward):
        offset = style.get("lead_gap", 12)
        spacing = style.get("name_gap", _PIN_CAPTION_SPACING)
        for label in labels:
            bounds = label.boundingRect()
            # Measure the width of the text bounds projected along the direction of the lead.
            extent = abs(inward.x()) * bounds.width() + abs(inward.y()) * bounds.height()
            center = start + inward * (offset + extent / 2)
            label.setPos(center - bounds.center() + self._pin_caption_offset(style, label))
            offset += extent + spacing

    def _pin_lead_geometry(self, pin_id, origin, length, *, use_baseline=False):
        definition = self.pins[pin_id].definition
        direction = self._pin_lead_direction(pin_id, origin)
        if pin_id in self._imported_lead_starts:
            start = self._imported_lead_starts[pin_id]
        elif self._inset_body:
            body = self._body_rect
            bounds = (body.left(), body.top(), body.right(), body.bottom())
            start = QPointF(*symbol_pin_body_start(origin.toTuple(), direction.toTuple(), bounds, lead_length=length))
        else:
            start = origin
        end = origin + length * direction
        vector = start - end
        distance = math.hypot(vector.x(), vector.y())
        inward = vector / distance if distance else -direction
        if not use_baseline:
            chosen = definition.get(PIN_APPEARANCE_KEY, {}).get("direction")
            if chosen is not None and (new_direction := QPointF(*chosen)) != inward:
                inward = new_direction
                start = end + distance * inward
        if "drawnLeadLength" in definition:
            start = end + definition["drawnLeadLength"] * inward
        translated = self._drawn_pin_endpoint(definition)
        if translated is not None:
            start = start + translated - end
            end = translated
        return start, end, inward

    def is_pin_placed(self, pin_id: str) -> bool:
        """@brief Check whether an electrical terminal has a visible symbol placement.
        @param pin_id Stable registry pin ID.
        @return True for a placed terminal.
        """
        pin = self.pins.get(pin_id)
        return pin is not None and pin.definition.get(PIN_APPEARANCE_KEY, {}).get("placed") is not False

    def pin_baseline_direction(self, pin_id: str) -> QPointF | None:
        """@brief Return a terminal's original inward direction for clearing an authored orientation.
        @param pin_id Stable registry pin ID.
        @return Unit vector in local scene coordinates, or None for a virtual or unknown terminal.
        """
        geometry = self.editable_pin_lead(pin_id, use_baseline=True)
        return geometry[2] if geometry is not None else None

    def editable_pin_lead(self, pin_id, *, use_baseline=False):
        """@brief Return the local inner end, fixed wiring end, and inward direction of a lead.
        Retains the endpoint and geometry of a terminal with no visible placement.
        @param pin_id Stable registry pin ID.
        @param use_baseline Ignore any authored change to the direction.
        @return Geometry tuple, or None for a virtual or unknown pin.
        """
        pin = self.pins.get(pin_id)
        if pin is None or pin.definition.get("electricalType", "").startswith("virtual"):
            return None
        return self._pin_lead_geometry(pin_id, self._pin_origins[pin_id],
                                       lead_length(self.component, self.definition), use_baseline=use_baseline)

    def set_component(self, component: dict):
        """@brief Apply an updated instance including decorative captions and orientation."""
        old_length = lead_length(self.component, self.definition)
        if self.port_kind and any(port_display_scale(self.component, name) != port_display_scale(component, name)
                                  for name in PORT_SCALE_PROPERTIES):
            self.prepareGeometryChange()
        if self._compact_test_point and self._show_pin_labels() != component["properties"].get("showPinLabels", False):
            self.prepareGeometryChange()
        self.component = deepcopy(component)
        if self._is_net_flag:
            self._refresh_flag_name_width(self._flag_editor.widget().text() if self._flag_editor is not None
                                          else port_net_name(component))
        if lead_length(self.component, self.definition) != old_length:
            self._move_leads()
        self._orient()
        self._refresh_captions()
        self._refresh_pin_labels()
        no_connect = set(component.get(NO_CONNECT_PINS, ()))
        for pin_id, pin in self.pins.items():
            pin.set_no_connect(pin_id in no_connect)
        self.update()

    def _symbol_ink(self) -> QColor:
        if self._schematic_presentation:
            return _schematic_ink(self._symbol_role)
        return QColor(canvas_colors()["ink"])

    def _selection_ink(self) -> QColor | None:
        return schematic_selection_color() if self.isSelected() else None

    def _caption_ink(self) -> QColor:
        return self._selection_ink() or (canvas_stroke(self._text_color) if self._text_color
                                         else _schematic_ink("labels"))

    def _body_background(self) -> QColor:
        return QColor(canvas_colors()["page"]) if self._schematic_presentation else self._body_color

    def _lead_pen(self, definition: dict) -> QPen:
        style = definition.get(PIN_APPEARANCE_KEY, {})
        color = self._selection_ink() or _style_color(style, "stroke") or self._lead_color or self._symbol_ink()
        return QPen(color, style.get("width", self._lead_width))

    def refresh_theme(self):
        """@brief Repaint the symbol and its extended leads using the current palette."""
        for pin_id, lead in self._leads.items():
            lead.setPen(self._lead_pen(self.pins[pin_id].definition))
        for pin in self.pins.values():
            pin.update()
        self._refresh_pin_palette()
        ink = self._caption_ink()
        for caption in self.captions.values():
            caption.setBrush(ink)
        if self._flag_editor is not None:
            self._flag_editor.refresh_theme(_schematic_ink("labels"))
        self.update()

    def boundingRect(self):
        if self.render_kind == "junction" and not self.port_kind:
            return QRectF(-10, -10, 20, 20)
        if self.port_kind:
            bounds = port_symbol_bounds(self.component, self.width, self.height, include_label=not self.captions)
            return bounds.adjusted(-8, -8, 8, 8)
        if self._compact_test_point:
            bounds = test_point_bounds(self.schematic, scale=ENLARGED_SYMBOL_SCALE, show_pin_labels=self._show_pin_labels())
            return bounds.adjusted(-8, -8, 8, 8)
        frame = QRectF(-8, -8, self.width + 16, self.height + 16)
        return frame.united(self._drawing_bounds).united(self._preview_bounds)

    def set_symbol_drawing_preview(self, artwork: Mapping[int, Mapping] | None = None, *,
                                   body_rect: QRectF | None = None,
                                   pin_offsets: Mapping[str, QPointF] | None = None) -> None:
        """@brief Paint a transient symbol edit using the current renderer and layer order.

        Calling with no arguments restores the committed preview. Electrical pin positions
        and definitions remain available while their graphics are translated.

        @param artwork Replacement geometry by original artwork index.
        @param body_rect Temporary generated body bounds in local scene units.
        @param pin_offsets Temporary translations by terminal ID in local scene units.
        """
        edited_artwork = tuple(artwork.get(index, shape) for index, shape in enumerate(self._artwork)) if artwork else None
        edited_body = body_rect.normalized() if body_rect is not None else None
        if edited_artwork != self._preview_artwork or edited_body != self._preview_body:
            frame = QRectF(0, 0, self.width, self.height)
            bounds = symbol_artwork_extent(frame, artwork.values()) if artwork else QRectF()
            if edited_body is not None:
                margin = self._outline_width / 2
                bounds = bounds.united(edited_body.adjusted(-margin, -margin, margin, margin))
            if bounds != self._preview_bounds:
                self.prepareGeometryChange()
            self._preview_artwork, self._preview_body, self._preview_bounds = edited_artwork, edited_body, bounds
            if artwork or edited_body is not None:
                if self._preview_cache_mode is None:
                    self._preview_cache_mode = self.cacheMode()
                    self.setCacheMode(QGraphicsItem.CacheMode.NoCache)
            elif self._preview_cache_mode is not None:
                self.setCacheMode(self._preview_cache_mode)
                self._preview_cache_mode = None
            self.update()
        self._preview_translated_pins(pin_offsets or {})

    def _preview_translated_pins(self, offsets: Mapping[str, QPointF]) -> None:
        if offsets == self._preview_pin_offsets:
            return
        items = {item: offset for item, pin_id in self._pin_labels.items() if (offset := offsets.get(pin_id)) is not None}
        items.update((self.pins[pin_id], offset) for pin_id, offset in offsets.items() if pin_id in self.pins)
        items.update((self._leads[pin_id], offset) for pin_id, offset in offsets.items() if pin_id in self._leads)
        for item in self._preview_pin_transforms.keys() - items.keys():
            item.setTransform(self._preview_pin_transforms.pop(item))
        for item, offset in items.items():
            if item not in self._preview_pin_transforms:
                self._preview_pin_transforms[item] = item.transform()
            translation = QTransform.fromTranslate(offset.x(), offset.y())
            item.setTransform(self._preview_pin_transforms[item] * translation)
        self._preview_pin_offsets = dict(offsets)

    def paint(self, painter, _option, _widget=None):
        kind = self.render_kind
        selection = self._selection_ink()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.schematic is not None:
            paint_schematic(painter, self.schematic, self.component, self.state, lit=self.lit,
                            selected=selection is not None,
                            show_captions=not self.captions, show_pin_labels=self._show_pin_labels(),
                            symbol_ink=self._symbol_ink(), transparent_body=self._schematic_presentation,
                            enlarged_tool=self._enlarged_tool)
            return
        outline = selection or self._body_outline or (
            self._symbol_ink() if self._schematic_presentation else QColor(DEFAULT_SYMBOL_OUTLINE)
        )
        painter.setPen(QPen(outline, self._outline_width))
        painter.setBrush(Qt.BrushStyle.NoBrush if self._schematic_presentation else self._body_color)
        if self.port_kind:
            self._paint_port(painter)
            return
        if kind == "junction":
            return
        drawing = QRectF(0, 0, self.width, self.height)
        if not self._bodyless:
            body = self._body_rect if self._preview_body is None else self._preview_body
            if self._symbol and self._symbol["shape"] == "rectangle":
                painter.drawRect(body)
            else:
                painter.drawRoundedRect(body, 10, 10)
            painter.save()
            if body != drawing:
                painter.setClipRect(body, Qt.ClipOperation.IntersectClip)
                painter.translate(body.topLeft())
            self._paint_body_contents(painter, kind, body.width(), body.height())
            painter.restore()
        artwork = self._artwork if self._preview_artwork is None else self._preview_artwork
        if artwork:
            outline = self._artwork_outline or self._symbol_ink()
            paint_symbol_artwork(painter, drawing, artwork, outline, values=self.state.get("values"),
                                 led_lit=self._single_led_is_lit(), selection_ink=selection,
                                 transparent_body=self._schematic_presentation,
                                 stroke_width=SCHEMATIC_STROKE_WIDTH if self._enlarged_tool else None)
        if kind == "led-matrix-8x8" and not (self._symbol or {}).get("replaceModelGlyph"):
            paint_passive_led_matrix(painter, drawing, self.state.get("values", {}),
                                     transparent_body=self._schematic_presentation)
        if kind == VOLTAGE_PROBE_KIND:
            reading = format_probe_voltage(self.state.get("values", {}).get("voltageV"))
            font = QFont("Consolas", 10, QFont.Weight.DemiBold)
            if self._enlarged_tool:
                font.setPointSizeF(10 * ENLARGED_SYMBOL_SCALE)
            painter.setFont(font)
            painter.setPen(selection or QColor(canvas_colors()["ink"]))
            painter.drawText(self._probe_reading_rect, Qt.AlignmentFlag.AlignCenter, reading)

    def _paint_body_contents(self, painter, kind, width, height):
        selection = self._selection_ink()
        background = self._body_background()
        if self._schematic_presentation:
            preferred_ink = selection or self._text_color
            label_ink = (readable_schematic_color(preferred_ink, background) if preferred_ink is not None
                         else _schematic_ink("labels", background))
        else:
            label_ink = self._ink if selection is None else readable_schematic_color(selection, background)
        painter.setPen(label_ink)
        painter.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        if not self.captions and self._show_authoring_heading:
            label = self.component.get("label", self.definition.get("name", kind))
            if self._symbol:
                label = painter.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, max(0, width - 24))
            elif len(label) > (28 if kind in BOARDS else 19):
                label = label[:25 if kind in BOARDS else 17] + "…"
            painter.drawText(QRectF(12, 11, max(0, width - 24), 25), Qt.AlignmentFlag.AlignLeft, label)
            if height > 44 and width >= 24:
                painter.setPen(QPen(QColor("#35505f"), 1))
                painter.drawLine(QPointF(12, 42), QPointF(width - 12, 42))
        if width >= 120 and height >= 128:
            self._paint_symbol(painter, kind, width / 2, max(85, height / 2 + 12))
        elif height >= 64:
            painter.save()
            painter.translate(width / 2, (height + 42) / 2)
            scale = min(width / 130, (height - 52) / 100)
            painter.scale(scale, scale)
            self._paint_symbol(painter, kind, 0, 0)
            painter.restore()
        values = self.state.get("values", {})
        if values and height > 135:
            text = " · ".join(f"{k}: {v:.3g}" if isinstance(v, float) else f"{k}: {v}" for k, v in list(values.items())[:2])
            painter.setFont(QFont("Consolas", 8))
            painter.setPen(label_ink if self._schematic_presentation else QColor("#7ee2cb"))
            painter.drawText(QRectF(10, height - 23, max(0, width - 20), 18), Qt.AlignmentFlag.AlignCenter, text[:36])

    def _paint_port(self, painter):
        show_name = not self.captions
        if self._is_net_flag:
            show_name = self._flag_editor is None and (not self._schematic_presentation
                         or self.component["properties"].get("showValue", True))
        paint_port(painter, self.component, selected=self.isSelected(), show_caption=show_name,
                   flag_width=self.width if self._is_net_flag else None,
                   symbol_ink=self._symbol_ink() if self._schematic_presentation else None,
                   label_ink=_schematic_ink("labels") if self._schematic_presentation else None)

    def _saved_flag_width(self) -> int:
        return self.component["properties"].get(NET_FLAG_WIDTH, NET_FLAG_MIN_WIDTH)

    def _fitted_flag_width(self, requested: int, name: str) -> int:
        font = net_flag_font(port_display_scale(self.component, PORT_TEXT_SCALE))
        text_width = QFontMetricsF(font).horizontalAdvance(name) / port_symbol_scale(self.component)
        compact_text_width = net_flag_text_rect(self.port_kind, NET_FLAG_MIN_WIDTH).width()
        fitted = NET_FLAG_MIN_WIDTH + math.ceil(text_width - compact_text_width + 2)
        return min(NET_FLAG_MAX_WIDTH, max(NET_FLAG_MIN_WIDTH, requested, fitted))

    def _set_flag_width(self, width: int) -> None:
        if self.width != width:
            self.prepareGeometryChange()
            self.width = width
            self._refresh_captions()
            self.update()
        scale = port_symbol_scale(self.component)
        if self.flag_resize_handle is not None:
            self.flag_resize_handle.setPos(net_flag_resize_point(self.port_kind, width, scale=scale))
        if self._flag_editor is not None:
            self._flag_editor.widget().setFont(net_flag_font(port_display_scale(self.component, PORT_TEXT_SCALE)))
            self._flag_editor.setGeometry(net_flag_text_rect(self.port_kind, width, scale=scale))

    def _preview_flag_width(self, width: int) -> None:
        self._set_flag_width(self._fitted_flag_width(width, port_net_name(self.component)))

    def _refresh_flag_name_width(self, name: str) -> None:
        self._set_flag_width(self._fitted_flag_width(self._saved_flag_width(), name.strip()))

    def _commit_flag_width(self, width: int) -> None:
        self.host_scene.update_net_flag(self.component["id"], width=width)
        if not port_net_name(self.component):
            self._start_flag_name_edit()

    def _start_flag_name_edit(self) -> None:
        if self._flag_editor is None:
            # A double-click grabs the symbol or its resize node before the editor receives focus.
            grabbed = self.scene().mouseGrabberItem()
            if grabbed is not None and grabbed in (self, self.flag_resize_handle):
                grabbed.ungrabMouse()
            self.setSelected(True)
            editor = self._flag_editor = NetFlagNameEditor(self, port_net_name(self.component), _schematic_ink("labels"))
            editor.accepted.connect(self._finish_flag_name_edit)
            editor.canceled.connect(self._finish_flag_name_edit)
            editor.name_changed.connect(self._refresh_flag_name_width)
            self._set_flag_width(self.width)
            self.flag_resize_handle.hide()
            self.update()
            editor.start()

    def _finish_flag_name_edit(self, name: str | None = None) -> None:
        editor = self._flag_editor
        if editor is None:
            return
        self._flag_editor = None
        editor.hide()
        editor.deleteLater()
        if name is not None:
            self.host_scene.update_net_flag(self.component["id"], name=name.strip())
        self._refresh_flag_name_width(port_net_name(self.component))
        self.flag_resize_handle.setVisible(self.isSelected())
        self.update()

    def _single_led_is_lit(self):
        if self.render_kind == "ir-emitter":
            return self.state.get("values", {}).get("emitting") is True
        return self.render_kind == "led" and self.lit is True

    def _paint_symbol(self, painter, kind, x, y):
        if (self._symbol or {}).get("replaceModelGlyph"):
            return
        if paint_native_symbol(painter, kind, x, y, self.state.get("values", {}), self.component["properties"],
                               transparent_body=self._schematic_presentation):
            return
        ink = self._selection_ink() or (self._symbol_ink() if self._schematic_presentation else QColor("#7caab6"))
        painter.setPen(QPen(ink, 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if kind in BOARDS:
            if not self._schematic_presentation:
                painter.setBrush(QColor("#10282e"))
            painter.drawRoundedRect(QRectF(x - 30, y - 38, 60, 70), 4, 4)
            for offset in range(-25, 30, 10):
                painter.drawLine(QPointF(x - 38, y + offset), QPointF(x - 30, y + offset))
                painter.drawLine(QPointF(x + 30, y + offset), QPointF(x + 38, y + offset))
            painter.setPen(_schematic_ink("labels") if self._schematic_presentation else QColor("#88c7c8"))
            painter.setFont(QFont("Consolas", 8))
            chip = "XTENSA\nESP32-S3" if kind == "yd-esp32-s3" else "AVR\n2560" if kind == "mega2560" else "AVR\n328P"
            painter.drawText(QRectF(x - 30, y - 32, 60, 60), Qt.AlignmentFlag.AlignCenter, chip)
            painter.setPen(QPen(QColor(LED_OFF_STROKE), 1))
            painter.setBrush(QColor("#44d7b6" if self.lit is True else LED_OFF_FILL))
            painter.drawEllipse(QPointF(x, y + 49), 4, 4)
        elif kind in {"led", "ir-emitter"}:
            color = QColor(self.component.get("properties", {}).get("color", LED_LENS_DEFAULT))
            if not color.isValid():
                color = QColor(LED_LENS_DEFAULT)
            lit = self._single_led_is_lit()
            painter.setPen(QPen(color if lit else QColor(LED_OFF_STROKE), LED_LENS_WIDTH))
            painter.setBrush(color if lit else QColor(LED_OFF_FILL))
            painter.drawEllipse(QPointF(x, y), LED_LENS_RADIUS, LED_LENS_RADIUS)
            if lit:
                painter.setPen(QPen(color.lighter(), LED_LENS_WIDTH / 2, Qt.PenStyle.DotLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                radius = LED_LENS_RADIUS * LED_HALO_SCALE
                painter.drawEllipse(QPointF(x, y), radius, radius)
        elif kind == "ws2812":
            paint_addressable_pixels(painter, QPointF(x, y), self.state.get("values", {}))
        elif kind == "resistor" or kind in RESISTOR_PRESETS:
            path = QPainterPath(QPointF(x - 35, y))
            for index, dy in enumerate([0, -10, 10, -10, 10, -10, 10, 0]):
                path.lineTo(x - 35 + index * 10, y + dy)
            painter.drawPath(path)
            if not self.captions:
                _, value = component_captions(self.component, self.definition)
                painter.setFont(QFont("Consolas", 9))
                painter.drawText(QRectF(x - 55, y + 15, 110, 22), Qt.AlignmentFlag.AlignCenter, value)
        elif kind in {"switch", "tactile-switch", "electromagnetic-switch", "relay"}:
            pressed = switch_closed(self.component, self.state) or self.state.get("values", {}).get("energized", False)
            painter.drawEllipse(QPointF(x - 25, y), 4, 4)
            painter.drawEllipse(QPointF(x + 25, y), 4, 4)
            painter.drawLine(QPointF(x - 21, y), QPointF(x + 21, y if pressed else y - 20))
            if pressed:
                painter.setPen(QPen(QColor("#44d7b6"), 2))
                painter.drawEllipse(QPointF(x, y), 30, 30)
        elif "arm" in kind or kind == "dobot-magician":
            painter.setPen(QPen(QColor("#e7b66b"), 7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            angle = float(self.state.get("values", {}).get("joint1Deg", 20) or 20) * math.pi / 180
            end = QPointF(x + math.cos(angle) * 27, y - 25 - math.sin(angle) * 18)
            painter.drawLine(QPointF(x - 28, y + 20), QPointF(x - 14, y - 20))
            painter.drawLine(QPointF(x - 14, y - 20), end)
            painter.setPen(QPen(QColor("#9aafc0"), 2))
            painter.drawLine(end, end + QPointF(12, 12))
            painter.drawLine(QPointF(x - 43, y + 24), QPointF(x - 10, y + 24))
        elif kind in {"voltmeter", "ammeter", "serial-monitor", "debugger"}:
            if not self._schematic_presentation:
                painter.setBrush(QColor("#111e29"))
            painter.drawRoundedRect(QRectF(x - 48, y - 25, 96, 46), 4, 4)
            painter.setPen(_schematic_ink("labels") if self._schematic_presentation else QColor("#63e5bf"))
            painter.setFont(QFont("Consolas", 14))
            text = "V" if kind == "voltmeter" else "A" if kind == "ammeter" else ">_" if kind == "serial-monitor" else "CPU"
            painter.drawText(QRectF(x - 45, y - 25, 90, 46), Qt.AlignmentFlag.AlignCenter, text)
        else:
            if not self._schematic_presentation:
                painter.setBrush(QColor("#263d4b"))
            painter.drawRoundedRect(QRectF(x - 26, y - 24, 52, 45), 6, 6)
            painter.setPen(_schematic_ink("labels") if self._schematic_presentation else QColor("#adc9d6"))
            painter.setFont(QFont("Consolas", 9))
            painter.drawText(QRectF(x - 40, y - 22, 80, 42), Qt.AlignmentFlag.AlignCenter, kind.upper().replace("-", "\n")[:18])

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged and self.scene() and self.host_scene is not None and not self.host_scene._sync:
            self.host_scene.update_wires()
        if change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            if self.flag_resize_handle is not None:
                if not value:
                    self._finish_flag_name_edit()
                self.flag_resize_handle.setVisible(value and self._flag_editor is None)
            self.refresh_theme()
        return super().itemChange(change, value)

    def mousePressEvent(self, event):
        if self.render_kind == "keypad-4x4" and self.host_scene and event.button() == Qt.MouseButton.LeftButton:
            key = keypad_key_at(event.pos(), self.width / 2, max(85, self.height / 2 + 12))
            if key is not None:
                self.host_scene.keypad_toggled.emit(self.component["id"], key)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if self.host_scene is not None:
            self.host_scene.commit_positions()

    def mouseDoubleClickEvent(self, event):
        if self.host_scene is None:
            super().mouseDoubleClickEvent(event)
        elif self._is_net_flag and event.button() == Qt.MouseButton.LeftButton:
            self._start_flag_name_edit()
            event.accept()
        elif self.render_kind == PIEZO_PICKUP_KIND and event.button() == Qt.MouseButton.LeftButton:
            self.host_scene.piezo_knocked.emit(self.component["id"])
            event.accept()
        elif self.component["kind"] in LATCHING_SWITCHES or (self.actuator is None and self.render_kind in {"switch", "tactile-switch"}):
            self.toggle_contact(not switch_closed(self.component, self.state))
            event.accept()
        elif self.render_kind in {"serial-monitor", "debugger"}:
            self.host_scene.instrument_requested.emit(self.component["id"])
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def toggle_contact(self, closed: bool):
        """@brief Route the switch gesture to the host that owns simulation and saved state."""
        if self.host_scene is not None:
            self.host_scene.device_toggled.emit(self.component["id"], closed)


class WireItem(QGraphicsPathItem):
    """@brief A selectable wire links exactly two explicit terminals."""

    def __init__(self, wire: dict, scene: "CircuitScene"):
        super().__init__()
        self.wire = deepcopy(wire)
        self.host_scene = scene
        self._route = ()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setZValue(-1)
        self.refresh_theme()
        self.setToolTip(f"{wire.get('label') or 'Wire'}\n{wire['from']['componentId']}.{wire['from']['pinId']} → {wire['to']['componentId']}.{wire['to']['pinId']}\nDrag a segment to move it. Drop on another wire or pin to branch. Double-click to add a junction.")

    def update_path(self):
        geometry = self._movement_geometry()
        if geometry is None:
            return
        self._route = self._route_after_move(geometry)
        self.setPath(_route_path(self._route))

    def _movement_geometry(self, positions=None):
        endpoints = []
        for side in ("from", "to"):
            endpoint = self.wire[side]
            pin = self.host_scene.pin_position(endpoint)
            if pin is None:
                return None
            identifier = endpoint["componentId"]
            part = self.host_scene.parts[identifier]
            saved = part.component["position"]
            target = positions.get(identifier) if positions is not None else None
            x, y = (target["x"], target["y"]) if target is not None else (part.x(), part.y())
            terminal = pin.x() + (x - part.x()), pin.y() + (y - part.y())
            endpoints.append((terminal, (x - saved["x"], y - saved["y"])))
        return endpoints

    def _route_after_move(self, geometry):
        (start, first_offset), (end, second_offset) = geometry
        return reroute_moved_wire(start, end, self.wire, first_offset=first_offset, second_offset=second_offset,
                                  grid_spacing=self.host_scene.schematic_grid.base_spacing)

    def route_change(self, positions):
        """@brief Return cleaned bends to save, computed at the committed component positions.
        @param positions Exact grid-snapped positions from the drag gesture.
        @return Replacement route or None when the original settings already produce it.
        """
        geometry = self._movement_geometry(positions)
        if geometry is None:
            return None
        (start, first_offset), (end, second_offset) = geometry
        ordinary = routed_wire_points(start, end, self.wire, offset=common_wire_offset(first_offset, second_offset))
        route = self._route_after_move(geometry)
        return route if route != ordinary else None

    def refresh_theme(self):
        """@brief Update the stroke contrast and selection highlight."""
        selected = self.isSelected()
        if selected:
            color = schematic_selection_color()
        elif wire_uses_profile_color(self.wire):
            color = _schematic_ink("wires")
        else:
            color = canvas_stroke(self.wire["color"])
        width = self.wire.get("strokeWidth", DEFAULT_WIRE_WIDTH)
        self.setPen(QPen(color, width))

    def paint(self, painter, _option, _widget=None):
        # Draw the route directly so the highlight follows the wire, including at bends.
        painter.setPen(self.pen())
        painter.setBrush(self.brush())
        painter.drawPath(self.path())

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            self.refresh_theme()
        return super().itemChange(change, value)

    def attachment_at(self, position: QPointF) -> editing.WirePoint:
        """@brief Snap an explicit attachment to this item's displayed wire route."""
        point = nearest_wire_point(_point(position), self._route)
        return editing.WirePoint(self.wire["id"], point, self._route)

    def mouseDoubleClickEvent(self, event):
        self.host_scene.insert_junction(self.attachment_at(event.scenePos()))
        event.accept()


@dataclass
class _GridDrag:
    """@brief Press-time item positions and the latest snapped drag offset."""

    grabber: QGraphicsItem
    anchor: QPointF
    positions: dict[QGraphicsItem, QPointF]
    bounds: QRectF
    terminal_offsets: tuple[Point, ...] = ()
    offset: QPointF | None = None


class CircuitScene(QGraphicsScene):
    """@brief Reusable circuit scene with immutable domain edits emitted to its host.
    @param registry Component definitions for schematic and runtime data.
    @param parent Optional Qt owner of the scene.
    @param image_loader Optional callable resolving a local asset reference to a QPixmap.
    @param show_grid Whether to paint the editor grid behind the schematic.
    """

    project_edited = Signal(dict)
    caption_moved = Signal(str, str, object)
    selection_changed = Signal(list, list)
    request_place = Signal(str, float, float)
    matching_ports_requested = Signal(str, list)
    command_requested = Signal(str)
    device_toggled = Signal(str, bool)
    keypad_toggled = Signal(str, str)
    piezo_knocked = Signal(str)
    firmware_requested = Signal(str)
    reference_firmware_requested = Signal(str)
    instrument_requested = Signal(str)
    notice = Signal(str)

    def __init__(self, registry, parent=None, *, image_loader=None, show_grid: bool = True):
        super().__init__(parent)
        self.registry = registry
        self._image_loader = image_loader if image_loader is not None else lambda _asset: QPixmap()
        self._show_grid = show_grid
        self._grid_drag: _GridDrag | None = None
        self.images: dict[str, SchematicImageItem] = {}
        self.drawings: dict[str, SchematicDrawingItem] = {}
        self.project = {"schemaVersion": "1.4.0", "name": "Untitled circuit", "components": [], "wires": []}
        sheet = project_sheets(self.project)[0]
        self._sheet = sheet
        self._sheet_order = (1, 1)
        self._sheet_id = sheet["id"]
        self._sheet_bounds = QRectF(0, 0, sheet["width"], sheet["height"])
        self._projection: dict | None = None
        self._port_links: dict[str, dict[str, list[str]]] = {}
        self.parts: dict[str, ComponentItem] = {}
        self.wires: dict[str, WireItem] = {}
        self._sync = False
        self._wire_source: dict | editing.WirePoint | Point | None = None
        self._wire_waypoints: list[tuple[Point, float | None]] = []
        self._wire_pointer_origin: QPointF | None = None
        self._wire_leg_bias: float | None = None
        self._cue_pin: PinItem | None = None
        self._route_preview_wire: WireItem | None = None
        self._wire_routing = DEFAULT_WIRE_ROUTING
        self.schematic_grid = SchematicGridSettings()
        self._draft = QGraphicsPathItem()
        self._draft.setPen(QPen(QColor(canvas_colors()["accent"]), DEFAULT_WIRE_WIDTH))
        self._draft.setZValue(10)
        self._draft.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.addItem(self._draft)
        self.setSceneRect(-5000, -5000, 10000, 10000)
        self.selectionChanged.connect(self._selection)

    @property
    def sheet_id(self) -> str:
        """@return Stable ID of the sheet currently rendered."""
        return self._sheet_id

    def set_sheet(self, sheet_id: str) -> bool:
        """@brief Change the visible sheet while keeping the complete circuit and its live state.
        @param sheet_id ID of a sheet in the current project.
        @return True if the sheet changed.
        """
        sheet = next((s for s in project_sheets(self.project) if s["id"] == sheet_id), None)
        if sheet is None or sheet_id == self._sheet_id:
            return False
        self._show_sheet(sheet)
        return True

    def set_project(self, project: dict, *, refresh_kind: str | None = None):
        """@brief Reconcile edits while retaining unaffected scene objects.
        @param project Circuit with stable component and pin IDs.
        @param refresh_kind Optional library kind whose symbols changed with no circuit edit.
        """
        self.project = deepcopy(project)
        sheets = project_sheets(self.project)
        sheet = next((s for s in sheets if s["id"] == self._sheet_id), sheets[0])
        self._show_sheet(sheet, refresh_kind)

    def _show_sheet(self, sheet, refresh_kind=None):
        self._sync = True
        self.cancel_grid_drag()
        self.cancel_wire()
        self._sheet = sheet
        self._sheet_id = sheet["id"]
        sheets = self.project.get("sheets") or [sheet]
        self._sheet_order = next(index for index, entry in enumerate(sheets, 1) if entry["id"] == self._sheet_id), len(sheets)
        self._sheet_bounds = QRectF(0, 0, sheet["width"], sheet["height"])
        self._show_sheet_images()
        self._show_sheet_drawings()
        components = [c for c in self.project["components"] if component_sheet_id(c, self.project) == self._sheet_id]
        self._port_links = port_sheet_links(self.project)
        sheet_names = {entry["id"]: entry["name"] for entry in project_sheets(self.project)}
        identifiers = {c["id"] for c in components}
        for identifier in set(self.parts) - identifiers:
            self.removeItem(self.parts.pop(identifier))
        wires = [w for w in self.project["wires"] if w["from"]["componentId"] in identifiers and w["to"]["componentId"] in identifiers]
        wire_ends = Counter(endpoint_key(wire[end]) for wire in wires for end in ("from", "to"))
        wire_ids = {w["id"] for w in wires}
        for identifier in set(self.wires) - wire_ids:
            self.removeItem(self.wires.pop(identifier))
        for component in components:
            existing = self.parts.get(component["id"])
            kind = component["kind"]
            refresh = existing is not None and kind == existing.component["kind"] == refresh_kind
            if existing is None or kind != existing.component["kind"] or refresh:
                replacement = ComponentItem(component, self.registry.get(kind), self)
                selected = refresh and existing.isSelected()
                if refresh:
                    replacement.state, replacement.lit = existing.state, existing.lit
                    for pin_id, pin in replacement.pins.items():
                        if pin_id in existing.pins:
                            pin.set_level(existing.pins[pin_id]._last_level)
                if existing is not None:
                    self.removeItem(existing)
                self.parts[component["id"]] = replacement
                self.addItem(replacement)
                if selected:
                    replacement.setSelected(True)
                existing = replacement
            existing.set_component(component)
            for pin_id, pin in existing.pins.items():
                pin.set_wire_ends(wire_ends[component["id"], pin_id])
            if existing.port_kind:
                name = port_net_name(component)
                linked_ids = self._port_links.get(name, {})
                peers = [label for identity, label in sheet_names.items()
                         if identity != self._sheet_id and identity in linked_ids]
                if peers:
                    details = "Matching sheets: " + ", ".join(peers)
                elif name:
                    details = "No matching symbol on another sheet."
                else:
                    details = "Set Net name in Properties to link matching connectors."
                if kind in NET_FLAG_KINDS:
                    details += "\nDouble-click to edit the name. Drag the node at the right edge to resize."
                existing.setToolTip(f"{existing.definition['name']}\nNet name: {name or 'Unassigned'}\n{details}")
            existing.setPos(component["position"]["x"], component["position"]["y"])
            existing.update()
        for wire in wires:
            if wire["id"] not in self.wires:
                item = WireItem(wire, self)
                self.wires[wire["id"]] = item
                self.addItem(item)
            self.wires[wire["id"]].wire = deepcopy(wire)
            self.wires[wire["id"]].refresh_theme()
        self.update_wires()
        bounds = self.sheet_fit_bounds()
        horizontal_margin, vertical_margin = max(800, bounds.width() / 2), max(800, bounds.height() / 2)
        self.setSceneRect(bounds.adjusted(-horizontal_margin, -vertical_margin, horizontal_margin, vertical_margin))
        self.invalidate(QRectF(), QGraphicsScene.SceneLayer.BackgroundLayer)
        self._sync = False
        if self._projection is not None:
            self.apply_projection(self._projection)
        self._selection()

    def _show_sheet_images(self):
        placements = {image["id"]: image for image in self.project.get("images", ())
                      if component_sheet_id(image, self.project) == self._sheet_id}
        for identifier in self.images.keys() - placements.keys():
            self.removeItem(self.images.pop(identifier))
        rasters = {item.asset: item.pixmap() for item in self.images.values() if not item.pixmap().isNull()}
        for identifier, image in placements.items():
            existing = self.images.get(identifier)
            if existing is not None and existing.asset == image["asset"]:
                existing.set_image(image)
                if not existing.pixmap().isNull():
                    continue
            artwork = rasters.get(image["asset"])
            if artwork is None:
                artwork = rasters[image["asset"]] = self._image_loader(image["asset"])
            if existing is not None:
                self.removeItem(existing)
            item = SchematicImageItem(image, artwork, self.commit_positions)
            self.images[identifier] = item
            self.addItem(item)

    def _show_sheet_drawings(self):
        drawings = {drawing["id"]: drawing for drawing in self.project.get("drawings", ())
                    if component_sheet_id(drawing, self.project) == self._sheet_id}
        for identifier in self.drawings.keys() - drawings.keys():
            self.removeItem(self.drawings.pop(identifier))
        for identifier, drawing in drawings.items():
            existing = self.drawings.get(identifier)
            if existing is not None:
                existing.set_drawing(drawing)
                continue
            item = SchematicDrawingItem(drawing, self.commit_positions)
            self.drawings[identifier] = item
            self.addItem(item)

    def sheet_fit_bounds(self) -> QRectF:
        """@return Sheet bounds plus visible items, including legacy parts outside the page."""
        return self._sheet_bounds.united(visible_scene_bounds(self.items()))

    @Slot()
    def _selection(self):
        # Qt can emit selectionChanged while destroying its selected items.
        if not getattr(self, "_sync", True):
            self.selection_changed.emit(self.selected_components(), self.selected_wires())

    def selected_components(self) -> list[str]:
        return [item.component["id"] for item in self.selectedItems() if isinstance(item, ComponentItem)]

    def selected_wires(self) -> list[str]:
        return [item.wire["id"] for item in self.selectedItems() if isinstance(item, WireItem)]

    def selected_images(self) -> list[str]:
        """@brief Return IDs of the illustrations selected on the active sheet."""
        return [identifier for identifier, item in self.images.items() if item.isSelected()]

    def selected_schematic_drawings(self) -> list[str]:
        """@return IDs of the drawings selected on the active sheet."""
        return [identifier for identifier, item in self.drawings.items() if item.isSelected()]

    def select_schematic_drawings(self, identifiers: Iterable[str]) -> None:
        """@brief Replace the canvas selection with the specified drawings."""
        self.clearSelection()
        for identifier in identifiers:
            if identifier in self.drawings:
                self.drawings[identifier].setSelected(True)

    def select_components(self, identifiers):
        self.clearSelection()
        for identifier in identifiers:
            if identifier in self.parts:
                self.parts[identifier].setSelected(True)

    def pin_position(self, endpoint: dict):
        part = self.parts.get(endpoint["componentId"])
        pin = part.pins.get(endpoint["pinId"]) if part else None
        return pin.scenePos() if pin else None

    def update_wires(self):
        for item in self.wires.values():
            item.update_path()

    def refresh_theme(self):
        """@brief Repaint the active page, all symbols and wire paths."""
        for item in (*self.parts.values(), *self.wires.values()):
            item.refresh_theme()
        for item in (*self.images.values(), *self.drawings.values()):
            item.update()
        self._draft.setPen(QPen(QColor(canvas_colors()["accent"]), DEFAULT_WIRE_WIDTH))
        self.invalidate(QRectF(), QGraphicsScene.SceneLayer.BackgroundLayer)

    def commit_positions(self):
        """@brief Commit one drag gesture for components, illustrations and drawings."""
        if self._sync:
            return
        drag, self._grid_drag = self._grid_drag, None
        exact = {}
        if drag is not None and drag.offset is not None:
            # Persist the intended scene translation without viewport rounding.
            exact = {item: origin + drag.offset for item, origin in drag.positions.items()}

        def placement(item):
            position = exact.get(item, item.pos())
            return {"x": position.x(), "y": position.y()}

        positions = {identifier: placement(item) for identifier, item in self.parts.items()}
        moved = {c["id"] for c in self.project["components"]
                 if c["id"] in positions and c["position"] != positions[c["id"]]}
        image_positions = {identifier: placement(item) for identifier, item in self.images.items()}
        images = self.project.get("images", ())
        changed_images = {image["id"]: image_positions[image["id"]] for image in images
                          if image["id"] in image_positions and image_positions[image["id"]] != image["position"]}
        drawing_positions = {identifier: item.points_at(exact.get(item, item.pos()))
                             for identifier, item in self.drawings.items()}
        changed_drawings = {entry["id"]: drawing_positions[entry["id"]] for entry in self.project.get("drawings", ())
                            if entry["id"] in drawing_positions and drawing_positions[entry["id"]] != entry["points"]}
        if moved or changed_images or changed_drawings:
            routes = {}
            for identifier, wire in self.wires.items():
                if any(wire.wire[side]["componentId"] in moved for side in ("from", "to")):
                    route = wire.route_change(positions)
                    if route is not None:
                        routes[identifier] = route
            project = editing.move_components(self.project, positions, wire_routes=routes) if moved else deepcopy(self.project)
            for image in project.get("images", ()):
                if image["id"] in changed_images:
                    image["position"] = changed_images[image["id"]]
            for drawing in project.get("drawings", ()):
                if drawing["id"] in changed_drawings:
                    drawing["points"] = changed_drawings[drawing["id"]]
            self._commit(project)

    def _commit(self, project):
        self.set_project(project)
        self.project_edited.emit(deepcopy(project))

    def update_net_flag(self, identifier: str, *, width: int | None = None, name: str | None = None) -> None:
        """@brief Commit a resize or inline name edit through the normal schematic history.
        @param identifier Stable ID of the flag being edited.
        @param width Requested local display width, when resizing.
        @param name New case-sensitive net name, or an empty string to unassign it.
        """
        project = deepcopy(self.project)
        for component in project["components"]:
            if component["id"] == identifier and component["kind"] in NET_FLAG_KINDS:
                if width is not None:
                    component["properties"][NET_FLAG_WIDTH] = width
                if name is not None:
                    component["properties"]["netName"] = name
                break
        if project != self.project:
            self._commit(project)

    def connect_pins(self, a: dict, b: dict):
        """@brief Create a wire between two known terminals."""
        self._connect_attachment(a, b)

    def _connect_attachment(self, a, b, *, route=(), snap_bends=False, bias=None):
        try:
            if bias is None and snap_bends and not route:
                start, end = self._attachment_position(a), self._attachment_position(b)
                if start is not None and end is not None:
                    bias = self.schematic_grid.wire_bias(_point(start), _point(end), self._wire_routing)
            project = editing.connect_wire_points(self.project, a, b, self.registry, routing=self._wire_routing,
                                                  route=route, routing_bias=.5 if bias is None else bias,
                                                  sheet_id=self.sheet_id)
            if project != self.project:
                self._commit(project)
                message = f"Connected {a['pinId']} → {b['pinId']}" if isinstance(a, dict) and isinstance(b, dict) else "Wire connected"
                self.notice.emit(message)
        except ValueError as error:
            self.notice.emit(str(error))

    @property
    def wire_routing(self) -> str:
        """@return Current routing for new wires on the canvas."""
        return self._wire_routing

    def set_wire_routing(self, style: str):
        """@brief Set routing for future wires and commit one edit for selected wires.
        @param style Straight, orthogonal or diagonal routing.
        """
        self._wire_routing = validate_wire_routing(style)
        selected = set(self.selected_wires())
        if selected:
            project = deepcopy(self.project)
            edited = False
            for wire in project["wires"]:
                if wire["id"] in selected and (wire.get("routing", DEFAULT_WIRE_ROUTING) != style or "routingPoints" in wire):
                    wire["routing"] = style
                    wire.pop("routingBias", None)
                    wire.pop("routingPoints", None)
                    edited = True
            if edited:
                self._commit(project)
                return
        if self.wiring and self._draft.path().elementCount():
            self._update_draft(self._draft.path().currentPosition())

    def set_wire_appearance(self, *, color: str | None = None, width: float | None = None,
                            use_profile_color: bool = False) -> None:
        """@brief Commit color and width to the selected wires as one undoable edit.
        @param color Optional portable hexadecimal color. None keeps existing colors.
        @param width Optional native stroke width in scene units. None keeps existing widths.
        @param use_profile_color Restore the profile color on every selected wire.
        """
        if color is not None:
            validate_wire_color(color)
        if width is not None:
            validate_wire_width(width)
        selected = set(self.selected_wires())
        project = deepcopy(self.project)
        for wire in project["wires"]:
            if wire["id"] not in selected:
                continue
            if use_profile_color:
                set_wire_color(wire, None)
            elif color is not None:
                set_wire_color(wire, color)
            if width == DEFAULT_WIRE_WIDTH:
                wire.pop("strokeWidth", None)
            elif width is not None:
                wire["strokeWidth"] = width
        if project != self.project:
            self._commit(project)

    def _edit_wire_appearance(self) -> None:
        selected = self.selected_wires()
        if not selected:
            return
        dialog = WireAppearanceDialog([self.wires[identifier].wire for identifier in selected], self.views()[0])
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.set_wire_appearance(color=dialog.color, width=dialog.width,
                                     use_profile_color=dialog.use_profile_color)

    @property
    def wiring(self) -> bool:
        """@return Whether a wire draft is waiting for its second attachment."""
        return self._wire_source is not None

    def show_connection_cue(self, attachment=None) -> None:
        """@brief Highlight a terminal or junction anchor while the pointer targets it.
        @param attachment Target picked by the wiring tool, or None to clear the cue.
        """
        pin = None
        if isinstance(attachment, dict):
            component_id, pin_id = attachment["componentId"], attachment["pinId"]
            part = self.parts.get(component_id)
            if part is not None:
                pin = part.pins.get(pin_id)
                if pin is not None and not pin.can_show_connection_cue():
                    pin = None
        if pin is self._cue_pin:
            return
        if self._cue_pin is not None:
            self._cue_pin.set_connection_cue(False)
        self._cue_pin = pin
        if pin is not None:
            pin.set_connection_cue(True)

    def attachment_at(self, position, radius=0, *, excluding_wire=None):
        """@brief Pick a visible pin or one wire near the pointer."""
        exact = self.items(position)
        for item in exact:
            if isinstance(item, PinItem):
                return item.endpoint
            if isinstance(item, _ComponentCaption):
                continue
            if isinstance(item, ComponentItem) or isinstance(item.parentItem(), ComponentItem):
                return None
        area = QRectF(position.x() - radius, position.y() - radius, 2 * radius, 2 * radius)
        candidates = exact if radius <= 0 else self.items(area)
        if excluding_wire is None and isinstance(self._wire_source, editing.WirePoint):
            excluding_wire = self._wire_source.wire_id
        wire_hits = []
        pointer = _point(position)
        for index, wire in enumerate(candidates):
            if not isinstance(wire, WireItem) or wire.wire["id"] == excluding_wire:
                continue
            tap = wire.attachment_at(position)
            distance = math.dist(pointer, tap.position)
            if distance <= radius or wire in exact:
                wire_hits.append((distance, not wire.isSelected(), index, tap))
        return min(wire_hits)[3] if wire_hits else None

    def start_wire(self, source: dict | editing.WirePoint | Point, *, freeform: bool = False,
                   pointer_origin: QPointF | None = None, initial_bias: float | None = None) -> None:
        """@brief Start a reversible draft from a terminal, wire attachment or open position.
        @param source Starting attachment or scene position in open space.
        @param freeform Whether to show instructions for the Wire tool's waypoint gestures.
        @param pointer_origin Raw pointer position before snapping to the starting attachment.
        @param initial_bias First orthogonal segment direction already observed before a drag starts.
        """
        self._wire_source = self.schematic_grid.snap_point(source) if isinstance(source, tuple) else deepcopy(source)
        self._wire_waypoints.clear()
        self._wire_pointer_origin = (QPointF(pointer_origin) if pointer_origin is not None
                                     else self._attachment_position(self._wire_source))
        self._wire_leg_bias = initial_bias
        self.show_connection_cue(source)
        message = ("Click to add a bend or connect. Double-click to end in open space. Right-click or Esc cancels."
                   if freeform else "Click a pin or wire to connect. Right-click or Esc cancels.")
        self.notice.emit(message)

    def add_wire_waypoint(self, position: QPointF) -> None:
        """@brief Hold a bend in the draft without changing the circuit.
        @param position Scene position to use as a waypoint.
        """
        origin = self._attachment_position(self._wire_source)
        if origin is None:
            return
        waypoint = self.schematic_grid.snap_point(_point(position))
        previous = self._wire_waypoints[-1][0] if self._wire_waypoints else _point(origin)
        if waypoint != previous:
            self._wire_waypoints.append((waypoint, self._wire_leg_bias))
            self._wire_pointer_origin = QPointF(position)
            self._wire_leg_bias = None
            self._update_draft(QPointF(*waypoint))

    def finish_wire(self, destination):
        """@brief Commit a draft wire and all needed junctions as one circuit edit."""
        source = self._wire_source
        if isinstance(destination, tuple):
            destination = self.schematic_grid.snap_point(destination)
        route = self._draft_route(self._attachment_position(destination)) if self._wire_waypoints else ()
        bias = self._wire_leg_bias if self._wire_routing == "orthogonal" else None
        self.cancel_wire()
        if source is not None:
            self._connect_attachment(source, destination, route=route, snap_bends=True, bias=bias)

    def pin_clicked(self, endpoint, position):
        if self.wiring:
            self.finish_wire(endpoint)
        else:
            self.start_wire(endpoint, pointer_origin=position)

    def cancel_wire(self):
        self._wire_source = None
        self._wire_waypoints.clear()
        self._wire_pointer_origin = None
        self._wire_leg_bias = None
        self.show_connection_cue()
        self._clear_segment_preview()
        self._draft.setPath(QPainterPath())

    def _clear_segment_preview(self):
        if self._route_preview_wire is not None:
            self._route_preview_wire.setOpacity(1)
            self._route_preview_wire = None

    def _dragged_segment_route(self, source: editing.WirePoint, offset: QPointF):
        wire = self.wires.get(source.wire_id)
        if wire is None or wire._route != source.route:
            return None
        return move_wire_segment(source.route, source.position, _point(offset),
                                 wire.wire.get("routing", DEFAULT_WIRE_ROUTING),
                                 spacing=self.schematic_grid.refined_spacing)

    def preview_wire_drag(self, source: editing.WirePoint, offset: QPointF, destination):
        """@brief Show either the moved segment or the branch at a compatible drop target."""
        route = self._dragged_segment_route(source, offset)
        self.show_connection_cue(destination if route is not None else None)
        if route is not None and destination is None and route != source.route:
            wire = self.wires[source.wire_id]
            if self._route_preview_wire is not wire:
                self._clear_segment_preview()
                self._route_preview_wire = wire
                wire.setOpacity(.25)
            self._draft.setPath(_route_path(route))
            return
        self._clear_segment_preview()
        if route is not None and destination is not None:
            target = self._attachment_position(destination)
            self._draft.setPath(_route_path(self._wire_segment(source.position, _point(target))))
        else:
            self._draft.setPath(QPainterPath())

    def finish_wire_drag(self, source: editing.WirePoint, offset: QPointF, destination):
        """@brief Commit one drag as either a route change or a branch to another attachment."""
        route = self._dragged_segment_route(source, offset)
        self.cancel_wire()
        if route is None:
            return
        if destination is not None:
            self._connect_attachment(source, destination, snap_bends=True)
        elif route != source.route:
            try:
                self._commit(editing.set_wire_route(self.project, source.wire_id, route, self.registry))
            except ValueError as error:
                self.notice.emit(str(error))

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self.cancel_grid_drag()
        super().mousePressEvent(event)
        grabber = self.mouseGrabberItem()
        movable = (ComponentItem, SchematicImageItem, SchematicDrawingItem)
        snapping_anchors = (ComponentItem, SchematicDrawingItem)
        if not isinstance(grabber, movable):
            return
        items = [item for item in self.selectedItems() if isinstance(item, movable)]
        if grabber not in items:
            items.append(grabber)
        anchor = grabber if isinstance(grabber, snapping_anchors) else next(
            (part for part in (*self.parts.values(), *self.drawings.values()) if part in items), None
        )
        if anchor is None and self.schematic_grid.refined_spacing:
            anchor = grabber
        if anchor is not None:
            positions = {item: item.pos() for item in items}
            points = [point for item, position in positions.items()
                      for point in (item.points_at(position) if isinstance(item, SchematicDrawingItem)
                                    else [position.toTuple()])]
            xs, ys = zip(*points)
            bounds = QRectF(QPointF(min(xs), min(ys)), QPointF(max(xs), max(ys)))
            component_ids = {item.component["id"] for item in items if isinstance(item, ComponentItem)}
            terminal_offsets = self._connected_pin_offsets(component_ids) if self.schematic_grid.resolution > 1 else ()
            self._grid_drag = _GridDrag(grabber, positions[anchor], positions, bounds, terminal_offsets)

    def _connected_pin_offsets(self, moving: set[str]) -> tuple[Point, ...]:
        """@brief Record offsets that would align moving pins with their fixed wire ends."""
        offsets = []
        for item in self.wires.values():
            start, end = item.wire["from"], item.wire["to"]
            start_moves, end_moves = start["componentId"] in moving, end["componentId"] in moving
            if start_moves == end_moves:
                continue
            if end_moves:
                start, end = end, start
            first, second = self.pin_position(start), self.pin_position(end)
            if first is not None and second is not None:
                offsets.append(_point(second - first))
        return tuple(offsets)

    def _snap_item_drag(self, drag: _GridDrag, delta: QPointF, viewport) -> QPointF:
        snapped = self.schematic_grid.snap_drag_offset(drag.anchor, delta, drag.bounds)
        if not drag.terminal_offsets or delta.isNull():
            return snapped
        limit = 100_000
        transform = next((view.transform() for view in self.views() if view.viewport() is viewport), QTransform())
        scale = math.hypot(transform.m11(), transform.m12())
        tolerance = _PIN_ALIGNMENT_THRESHOLD_PIXELS / (scale or 1)
        x, y = delta.x(), delta.y()
        # A connected pin may be between grid lines. Prefer exact alignment nearby.
        align_x = [dx for dx, dy in drag.terminal_offsets if abs(x - dx) <= tolerance < abs(y - dy)
                   and -limit <= drag.bounds.left() + dx and drag.bounds.right() + dx <= limit]
        align_y = [dy for dx, dy in drag.terminal_offsets if abs(y - dy) <= tolerance < abs(x - dx)
                   and -limit <= drag.bounds.top() + dy and drag.bounds.bottom() + dy <= limit]
        return QPointF(min(align_x, key=lambda dx: abs(x - dx), default=snapped.x()),
                       min(align_y, key=lambda dy: abs(y - dy), default=snapped.y()))

    def mouseMoveEvent(self, event):
        self.preview_wire(event.scenePos())
        drag = self._grid_drag
        left = Qt.MouseButton.LeftButton
        if drag is None or not event.buttons() & left or self.mouseGrabberItem() is not drag.grabber:
            super().mouseMoveEvent(event)
            return
        if drag.offset is None:
            distance = (event.screenPos() - event.buttonDownScreenPos(left)).manhattanLength()
            if distance < QApplication.startDragDistance():
                event.accept()
                return
        raw_position = event.scenePos()
        press_position = event.buttonDownScenePos(left)
        drag.offset = self._snap_item_drag(drag, raw_position - press_position, event.widget())
        # Qt applies this pointer displacement to every movable selected item.
        event.setScenePos(press_position + drag.offset)
        try:
            super().mouseMoveEvent(event)
        finally:
            event.setScenePos(raw_position)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self._grid_drag = None

    def cancel_grid_drag(self) -> None:
        """@brief Restore the initial positions of an interrupted grid drag."""
        drag, self._grid_drag = self._grid_drag, None
        if drag is None:
            return
        if self.mouseGrabberItem() is drag.grabber:
            drag.grabber.ungrabMouse()
        if drag.offset is not None:
            for item, position in drag.positions.items():
                item.setPos(position)
            if not self._sync:
                self.update_wires()

    def _attachment_position(self, attachment):
        if isinstance(attachment, editing.WirePoint):
            return QPointF(*attachment.position)
        if isinstance(attachment, tuple):
            return QPointF(*attachment)
        return self.pin_position(attachment) if attachment is not None else None

    def preview_wire(self, position, radius=0, *, show_pin_cue=False,
                     direction_threshold: float = _WIRE_DIRECTION_THRESHOLD_PIXELS):
        """@brief Draw the draft snapped to a target and show its connection cue.
        @param position Pointer position in the scene.
        @param radius Distance in scene units for snapping to a wire.
        @param show_pin_cue Also show unwired terminal cues before a draft starts.
        @param direction_threshold Minimum pointer movement in scene units that can choose a first segment.
        """
        if not (self.wiring or show_pin_cue):
            return
        endpoint = self.attachment_at(position, radius)
        self.show_connection_cue(endpoint)
        if self.wiring:
            if (self._wire_routing == "orthogonal" and self._wire_leg_bias is None
                    and self._wire_pointer_origin is not None):
                movement = position - self._wire_pointer_origin
                self._wire_leg_bias = orthogonal_motion_bias(_point(movement), direction_threshold)
            snapped = (self._attachment_position(endpoint) if endpoint is not None
                       else QPointF(*self.schematic_grid.snap_point(_point(position))))
            self._update_draft(snapped)

    def _update_draft(self, target: QPointF):
        route = self._draft_route(target)
        if route:
            self._draft.setPath(_route_path(route))

    def _draft_route(self, target: QPointF | None) -> tuple[Point, ...]:
        origin = self._attachment_position(self._wire_source)
        if origin is None or target is None:
            return ()
        start = _point(origin)
        route = [start]
        for end, bias in (*self._wire_waypoints, (_point(target), self._wire_leg_bias)):
            route.extend(self._wire_segment(start, end, bias=bias)[1:])
            start = end
        return compact_wire_route(tuple(route))

    def _wire_segment(self, start: Point, end: Point, *, bias: float | None = None) -> tuple[Point, ...]:
        if bias is None or self._wire_routing != "orthogonal":
            bias = self.schematic_grid.wire_bias(start, end, self._wire_routing)
        return wire_points(start, end, self._wire_routing, bias=bias)

    def insert_junction(self, location: editing.WirePoint):
        """@brief Insert an independent junction along the selected wire's visible route."""
        self.split_wire(location.wire_id, *location.position, route=location.route)

    def toggle_no_connect(self, pin: dict) -> bool:
        """@brief Commit a terminal annotation as one undoable edit.
        @param pin Target named terminal on this schematic.
        @return True when a marker was added or removed.
        """
        try:
            self._commit(editing.toggle_no_connect(self.project, pin, self.registry))
        except ValueError as error:
            self.notice.emit(str(error))
            return False
        return True

    def split_wire(self, identifier, x, y, *, route=()):
        try:
            project = editing.split_wire(self.project, identifier, x, y, self.registry, route=route)
            if project != self.project:
                self._commit(project)
        except ValueError as error:
            self.notice.emit(str(error))

    def apply_projection(self, projection: dict):
        """@brief Update only real live values; no structural scene rebuild per frame."""
        self._projection = projection
        for identifier, item in self.parts.items():
            state = projection.get("components", {}).get(identifier, {})
            changed = item.state != state
            if changed:
                item.state = state
            lit = projection.get("ledStates", {}).get(identifier)
            next_lit = lit if type(lit) is bool else None
            if item.render_kind in {"uno", "nano", "mega2560"}:
                onboard = projection.get("pinStates", {}).get(identifier, {}).get("D13")
                next_lit = bool(onboard) if type(onboard) in (bool, int) and onboard in (0, 1) else None
            if item.lit != next_lit:
                item.lit = next_lit
                changed = True
            for pin_id, pin in item.pins.items():
                levels = projection.get("pinStates", {}).get(identifier, {})
                model_pin = pin.definition.get("enginePinId", pin_id)
                level = levels.get(model_pin) if isinstance(levels, dict) else None
                if isinstance(level, dict):
                    level = level.get("level", level.get("state"))
                pin.set_level(level)
            if changed:
                item.update()

    def clear_projection(self):
        self._projection = None
        for part in self.parts.values():
            part.state = {}
            part.lit = False
            for pin in part.pins.values():
                pin.set_level(None)
            part.update()

    def set_schematic_grid(self, settings: SchematicGridSettings) -> None:
        """@brief Apply grid appearance and snap spacing without editing the circuit.
        @param settings Grid style and base spacing for this scene.
        """
        self.schematic_grid = settings
        self.invalidate(QRectF(), QGraphicsScene.SceneLayer.BackgroundLayer)

    def drawBackground(self, painter, rect):
        colors = canvas_colors()
        painter.fillRect(rect, QColor(colors["outside"]))
        page = rect.intersected(self._sheet_bounds)
        if not page.isEmpty():
            painter.fillRect(page, QColor(colors["page"]))
        if self._show_grid:
            theme = current_canvas_theme()
            grid_area = rect if theme == DARK_WHITE_CANVAS else page
            paint_themed_schematic_grid(painter, grid_area, self.schematic_grid)
        if page.isEmpty():
            return
        painter.setPen(QPen(QColor(colors["border"]), 0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(self._sheet_bounds)
        paint_sheet_frame(painter, self._sheet_bounds, rect, self._sheet,
                          project_name=self.project["name"], sheet_order=self._sheet_order, colors=colors)

    def contextMenuEvent(self, event):
        target = self.itemAt(event.scenePos(), self.views()[0].transform())
        while target and not isinstance(target, (ComponentItem, WireItem, SchematicImageItem, SchematicDrawingItem)):
            target = target.parentItem()
        if target and not target.isSelected():
            self.clearSelection()
            target.setSelected(True)
        menu = QMenu()
        commands = [("Copy", "copy"), ("Paste", "paste"), ("Duplicate", "duplicate")]
        if not isinstance(target, (SchematicImageItem, SchematicDrawingItem)):
            commands.append(("Rotate 90°", "rotate"))
        if isinstance(target, ComponentItem) and target.render_kind != "junction":
            commands.extend([("Rotate 90° Counterclockwise", "rotate_ccw"), ("Flip Horizontal", "flip_horizontal"),
                             ("Vertical Flip", "flip_vertical")])
        commands.extend([("Delete selection", "delete"), ("Select all", "select_all"), ("Fit circuit", "fit"), ("Fit Canvas", "fit_sheet")])
        for title, command in commands:
            menu.addAction(title, lambda _checked=False, value=command: self.command_requested.emit(value))
        menu.addSeparator()
        if self.selected_wires():
            menu.addAction("Edit Wire Appearance…", self._edit_wire_appearance)
        if isinstance(target, WireItem):
            wire_point = target.attachment_at(event.scenePos())
            menu.addAction("Add junction here", lambda: self.insert_junction(wire_point))
            menu.addAction("Start branch here", lambda: self.start_wire(wire_point))
        if isinstance(target, ComponentItem) and target.port_kind:
            self._add_matching_port_actions(menu, target.component)
        if isinstance(target, ComponentItem) and target.render_kind in BOARDS:
            identity = target.component["id"]
            menu.addAction("Load reference firmware…", lambda: self.reference_firmware_requested.emit(identity))
            label = "Load merged flash BIN…" if target.render_kind == "yd-esp32-s3" else "Load Intel HEX firmware…"
            menu.addAction(label, lambda: self.firmware_requested.emit(identity))
        if isinstance(target, ComponentItem) and target.render_kind == "keypad-4x4":
            keys = target.state.get("values", {}).get("keys", target.component["properties"].get("keys", ""))
            keypad_menu = menu.addMenu("Matrix keys")
            for key in KEYPAD_KEYS:
                action = keypad_menu.addAction(key)
                action.setCheckable(True)
                action.setChecked(key in keys)
                action.triggered.connect(lambda _checked=False, value=key: self.keypad_toggled.emit(target.component["id"], value))
        if isinstance(target, ComponentItem) and target.render_kind == PIEZO_PICKUP_KIND:
            menu.addAction("Tap piezo pickup", lambda: self.piezo_knocked.emit(target.component["id"]))
        if isinstance(target, ComponentItem) and target.render_kind in {"serial-monitor", "debugger"}:
            menu.addAction("Open instrument", lambda: self.instrument_requested.emit(target.component["id"]))
        menu.exec(event.screenPos())

    def _add_matching_port_actions(self, menu: QMenu, component: dict):
        links = self._port_links.get(port_net_name(component), {})
        destinations = [sheet for sheet in project_sheets(self.project)
                        if sheet["id"] != self._sheet_id and sheet["id"] in links]
        if not destinations:
            return
        matches = menu.addMenu("Go to Matching Sheet")
        matches.setObjectName("matching-connector-sheets")
        for sheet in destinations:
            sheet_id = sheet["id"]
            label = sheet["name"].replace("&", "&&")
            action = matches.addAction(label)
            action.triggered.connect(lambda _checked=False, destination=sheet_id, ids=links[sheet_id]:
                                     self.matching_ports_requested.emit(destination, ids))


class CircuitView(QGraphicsView):
    """@brief Native zoom/pan/rubber-band editing and catalogue drop target."""

    component_picked = Signal(str, QPoint)
    drawingCreated = Signal(dict)
    schematicDrawingToolChanged = Signal(str)

    def __init__(self, scene: CircuitScene, parent=None):
        super().__init__(scene, parent)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.BoundingRectViewportUpdate)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setRubberBandSelectionMode(Qt.ItemSelectionMode.IntersectsItemShape)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._space = False
        self._pan: QPoint | None = None
        self._pan_button = Qt.MouseButton.NoButton
        self._pan_started = False
        self._placement_kind: str | None = None
        self._wiring_action: str | None = None
        self._wire_tool_press: tuple[QPoint, bool] | None = None
        self._preview_press: QPoint | None = None
        self._wire_press: tuple[dict | editing.WirePoint, QPoint] | None = None
        self._wire_press_bias: float | None = None
        self._wire_dragging = False
        self._drawing_gesture: SchematicDrawingGesture | None = None
        self._drawing_preview: SchematicDrawingItem | None = None
        self._drawing_pointer: Point | None = None
        self._drawing_resize: SchematicResizeGesture | None = None
        self._resize_hover: str | None = None
        self._measurement_active = False
        self._measurement_pointer: QPoint | None = None
        self.measurement = SchematicMeasurement()
        self._minimum_zoom = .08
        scene.selection_changed.connect(self._refresh_resize_controls)
        self.viewport().setMouseTracking(True)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.centerOn(400, 240)

    def fit_circuit(self):
        """@brief Fit the visible circuit and annotations, or fit the sheet if empty."""
        items = (*self.scene().parts.values(), *self.scene().images.values(), *self.scene().drawings.values())
        rect = visible_scene_bounds(graphic for item in items
                                    for graphic in (item, *item.childItems()))
        if rect.isNull():
            self.fit_sheet()
        else:
            self._fit_bounds(rect)

    def fit_sheet(self):
        """@brief Fit the current sheet and any visible artwork outside its border."""
        self._fit_bounds(self.scene().sheet_fit_bounds())

    def _fit_bounds(self, rect):
        self.fitInView(rect.adjusted(-70, -70, 70, 70), Qt.AspectRatioMode.KeepAspectRatio)
        scale = self.transform().m11()
        if scale > 1.5:
            self.scale(1.5 / scale, 1.5 / scale)
        self._minimum_zoom = min(.08, scale)

    def begin_component_placement(self, kind: str):
        """@brief Arm placement of a single component at the next left-click coordinate.
        @param kind Component type, interpreted by the host through request_place.
        """
        self.cancel_component_placement()
        self._placement_kind = kind
        self._arm_placement()

    def begin_wiring_action(self, action: str) -> None:
        """@brief Arm the Wire tool, junction placement or a pin marker toggle.
        @param action `wire`, `junction` or `no-connect`.
        """
        instructions = {
            "wire": "Click or drag from a pin, wire or open canvas. Right-click or Esc returns to selection.",
            "junction": "Click a wire or open canvas to place a junction. Escape cancels.",
            "no-connect": "Click an unwired component pin to toggle No Connect. Escape cancels.",
        }
        if action not in instructions:
            raise ValueError(f"Unknown wiring tool: {action}")
        self.cancel_component_placement()
        self._wiring_action = action
        self._arm_placement()
        self.scene().notice.emit(instructions[action])

    def begin_measurement(self) -> None:
        """@brief Start an editor-only distance measurement on the active schematic."""
        self.cancel_component_placement()
        self._measurement_active = True
        self._arm_placement()
        self.scene().notice.emit("Click a pin or point to start measuring. Right-click to clear.")

    def set_measurement_unit(self, unit: str) -> None:
        """@brief Update the displayed unit without changing the measured points.
        @param unit Millimetres (`mm`) or thousandths of an inch (`mil`).
        """
        self.measurement.unit = unit
        self.viewport().update()

    def _measurement_point(self, point: QPoint, *, axis_locked: bool) -> QPointF:
        position = self.mapToScene(point)
        radius = 8 / self.transform().m11()
        area = QRectF(position.x() - radius, position.y() - radius, 2 * radius, 2 * radius)
        candidates = (item for item in self.scene().items(area) if isinstance(item, PinItem))
        pin = min(candidates, key=lambda item: math.dist(_point(item.scenePos()), _point(position)), default=None)
        if pin is not None and math.dist(_point(pin.scenePos()), _point(position)) <= radius:
            target = self.measurement.endpoint(pin.scenePos(), axis_locked=axis_locked)
            self.scene().show_connection_cue(pin.endpoint if target == pin.scenePos() else None)
            return target
        self.scene().show_connection_cue()
        return self.measurement.endpoint(position, axis_locked=axis_locked)

    def _refresh_measurement_preview(self, *, axis_locked: bool) -> None:
        if self._measurement_pointer is not None:
            point = self._measurement_point(self._measurement_pointer, axis_locked=axis_locked)
            self.measurement.preview(point)
            self.viewport().update()

    def start_schematic_drawing(self, kind: str, style: dict, *, text: str = "") -> None:
        """@brief Start a one-shot annotation tool on the active schematic.
        @param kind Rectangle, polygon, circle, line or text identifier.
        @param style Stroke, fill and font properties supplied by the host.
        @param text Initial label content for the text tool.
        """
        instructions = {
            "rectangle": "Drag or click two corners to draw a rectangle.",
            "circle": "Drag or click two corners of the circle's bounds.",
            "line": "Drag or click two endpoints to draw a line.",
            "polygon": "Click the polygon vertices. Double-click or press Enter to close the polygon.",
            "text": "Enter the label in Properties, then click to place it.",
        }
        if kind not in instructions:
            raise ValueError(f"Unknown drawing tool: {kind}")
        self.cancel_component_placement()
        self._drawing_gesture = SchematicDrawingGesture(kind, normalize_drawing_style(style), text)
        self._arm_placement()
        self.schematicDrawingToolChanged.emit(kind)
        self.scene().notice.emit(instructions[kind] + " Right-click or Esc cancels.")

    def update_schematic_drawing_style(self, style: dict, *, text: str | None = None) -> None:
        """@brief Update the current draft's appearance without dropping its anchored points."""
        gesture = self._drawing_gesture
        if gesture is None:
            return
        gesture.style = normalize_drawing_style(style)
        if text is not None:
            gesture.text = text
        self._refresh_schematic_drawing_preview()

    def _drawing_point(self, point: QPoint) -> Point:
        return self.scene().schematic_grid.snap_point(_point(self.mapToScene(point)))

    def _refresh_schematic_drawing_preview(self) -> None:
        if self._drawing_gesture is None or self._drawing_pointer is None:
            return
        draft = self._drawing_gesture.preview(self._drawing_pointer)
        if draft is None:
            if self._drawing_preview is not None:
                self._drawing_preview.hide()
        elif self._drawing_preview is None:
            self._drawing_preview = SchematicDrawingItem(draft)
            self.scene().addItem(self._drawing_preview)
        else:
            self._drawing_preview.set_drawing(draft)
            self._drawing_preview.show()

    def _clear_schematic_drawing(self) -> None:
        if self._drawing_gesture is None:
            return
        self._drawing_gesture = None
        self._drawing_pointer = None
        if self._drawing_preview is not None:
            self.scene().removeItem(self._drawing_preview)
            self._drawing_preview = None
        self.schematicDrawingToolChanged.emit("")

    def _place_schematic_drawing(self, drawing: dict) -> None:
        self.cancel_component_placement()
        self.drawingCreated.emit(drawing)

    def _finish_drawing_polygon(self, point: Point | None = None) -> None:
        draft = self._drawing_gesture.finish_polygon(point)
        if draft is None:
            self.scene().notice.emit("Choose at least three distinct vertices to draw a polygon.")
        else:
            self._place_schematic_drawing(draft)

    def _resize_target(self):
        scene = self.scene()
        if self._placement_kind or self._wiring_action or self._drawing_gesture or scene.wiring or self._measurement_active:
            return None
        selection = scene.selectedItems()
        if len(selection) == 1 and isinstance(selection[0], SchematicDrawingItem):
            item = selection[0]
            if item.drawing["kind"] in RESIZABLE_SCHEMATIC_KINDS:
                return item
        return None

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        if self._measurement_active:
            self.measurement.paint(painter)
        elif (drawing := self._resize_target()) is not None:
            paint_resize_handles(painter, drawing)

    def _set_resize_hover(self, handle):
        if handle == self._resize_hover:
            return
        if handle is None:
            self._restore_interaction_cursor()
        else:
            self._resize_hover = handle
            self.viewport().setCursor(RESIZE_CURSORS[handle])

    def _cancel_drawing_resize(self):
        gesture, self._drawing_resize = self._drawing_resize, None
        if gesture is None:
            return
        scene = self.scene()
        identifier = gesture.original["id"]
        if scene.drawings.get(identifier) is gesture.item:
            # Selections and sheet reconciliation can change during a gesture.
            current = next((entry for entry in scene.project.get("drawings", ()) if entry["id"] == identifier), None)
            if current is not None:
                gesture.item.set_drawing(current)
        self._set_resize_hover(None)
        self.viewport().update()

    def _refresh_resize_controls(self, *_selection):
        self._cancel_drawing_resize()
        self._set_resize_hover(None)
        self.viewport().update()

    def _begin_drawing_resize(self, point):
        item = self._resize_target()
        handle = resize_handle_at(item, self.viewportTransform(), point) if item is not None else None
        if handle is None:
            return False
        self._preview_press = None
        self.scene().show_connection_cue()
        self._drawing_resize = SchematicResizeGesture(item, handle, self.mapToScene(point))
        self._set_resize_hover(handle)
        self.setFocus()
        return True

    def _preview_drawing_resize(self, point):
        self._drawing_resize.preview(self.mapToScene(point), spacing=self.scene().schematic_grid.spacing)
        self.viewport().update()

    def _cancel_item_interaction(self):
        scene = self.scene()
        self._cancel_drawing_resize()
        scene.cancel_grid_drag()
        grabbed = scene.mouseGrabberItem()
        if isinstance(grabbed, (_ComponentCaption, NetFlagResizeHandle)):
            grabbed.ungrabMouse()
        for item in scene.selectedItems():
            if isinstance(item, ComponentItem):
                item._finish_flag_name_edit()

    def _arm_placement(self):
        self._cancel_item_interaction()
        self.scene().cancel_wire()
        self._preview_press = self._wire_press = None
        self._wire_tool_press = None
        self._wire_dragging = False
        self._restore_interaction_cursor()
        self.viewport().update()
        self.setFocus()

    def cancel_component_placement(self):
        """@brief Clear pending placement and measurement tools without changing the document."""
        self._placement_kind = None
        self._wiring_action = None
        self._wire_tool_press = None
        self._clear_schematic_drawing()
        self._measurement_active = False
        self._measurement_pointer = None
        self.measurement.clear()
        self.scene().show_connection_cue()
        if not self._pan_started:
            self._restore_interaction_cursor()
        self.viewport().update()

    def cancel_pending_interaction(self):
        """@brief Cancel the current canvas tool or drag without committing edits."""
        scene = self.scene()
        wire_active = self._wiring_action == "wire" or scene.wiring
        self._cancel_item_interaction()
        self._wire_press = None
        self._wire_dragging = False
        scene.cancel_wire()
        self.viewport().update()
        if self._measurement_active:
            self.cancel_component_placement()
            scene.notice.emit("Measurement cleared")
        elif wire_active or self._placement_kind or self._wiring_action or self._drawing_gesture:
            self.cancel_component_placement()
            scene.notice.emit("Selection mode" if wire_active else "Placement canceled")

    def _restore_interaction_cursor(self):
        if self._wiring_action == "wire":
            cursor = Qt.CursorShape.CrossCursor
        elif self._space:
            cursor = Qt.CursorShape.OpenHandCursor
        elif self._placement_kind or self._wiring_action or self._drawing_gesture or self._measurement_active:
            cursor = Qt.CursorShape.CrossCursor
        else:
            cursor = Qt.CursorShape.ArrowCursor
        self._set_tool_cursor(cursor)

    def _set_tool_cursor(self, cursor):
        self._resize_hover = None
        self.setCursor(cursor)
        if self._wiring_action == "wire" or self._drawing_gesture or self._measurement_active:
            self.viewport().setCursor(cursor)
        else:
            self.viewport().unsetCursor()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            scale = self.transform().m11()
            target = scale * (1.17 if delta > 0 else 1 / 1.17)
            factor = min(7.0, max(self._minimum_zoom, target)) / scale
            self.scale(factor, factor)
        event.accept()

    def viewportEvent(self, event):
        if event.type() in (QEvent.Type.Leave, QEvent.Type.Hide) and (scene := self.scene()) is not None:
            scene.show_connection_cue()
            if self._drawing_preview is not None:
                self._drawing_preview.hide()
            if self._measurement_active:
                self._measurement_pointer = None
                self.measurement.preview(None)
                self.viewport().update()
            if event.type() == QEvent.Type.Hide:
                self._cancel_drawing_resize()
                scene.cancel_grid_drag()
            elif self._drawing_resize is None:
                self._set_resize_hover(None)
        return super().viewportEvent(event)

    def mousePressEvent(self, event):
        if self._pan is not None:
            event.accept()
            return
        button = event.button()
        wire_tool = self._wiring_action == "wire"
        if button == Qt.MouseButton.RightButton and (wire_tool or self.scene().wiring or self._drawing_gesture
                                                     or self._drawing_resize or self._measurement_active):
            self.cancel_pending_interaction()
            event.accept()
            return
        if self._drawing_resize is not None:
            event.accept()
            return
        if button == Qt.MouseButton.LeftButton and wire_tool:
            self._begin_wire_tool_gesture(event.position().toPoint())
            event.accept()
            return
        if button in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton) or (self._space and button == Qt.MouseButton.LeftButton):
            self.scene().show_connection_cue()
            self._pan = event.position().toPoint()
            self._pan_button = button
            self._pan_started = button != Qt.MouseButton.RightButton
            if self._pan_started:
                self._set_tool_cursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if button == Qt.MouseButton.LeftButton and self._measurement_active:
            event.accept()
            return
        if button == Qt.MouseButton.LeftButton and self._drawing_gesture:
            self._drawing_pointer = self._drawing_point(event.position().toPoint())
            self._drawing_gesture.press(self._drawing_pointer)
            self._refresh_schematic_drawing_preview()
            event.accept()
            return
        if button == Qt.MouseButton.LeftButton and self._wiring_action:
            self._apply_wiring_action(event.position().toPoint())
            event.accept()
            return
        if button == Qt.MouseButton.LeftButton and self._placement_kind:
            kind = self._placement_kind
            self.cancel_component_placement()
            position = self.mapToScene(event.position().toPoint())
            self.scene().request_place.emit(kind, position.x(), position.y())
            event.accept()
            return
        if button == Qt.MouseButton.LeftButton:
            point = event.position().toPoint()
            if self._begin_drawing_resize(point):
                event.accept()
                return
            if not self.scene().wiring and isinstance(self.itemAt(point), _ComponentCaption):
                self._preview_press = None
                super().mousePressEvent(event)
                return
            endpoint = self._pick_attachment(point)
            if endpoint is not None and (self.scene().wiring or not event.modifiers() or isinstance(endpoint, dict)):
                self._wire_press = endpoint, point
                self._wire_press_bias = None
                self._wire_dragging = False
                self.setFocus()
                event.accept()
                return
            self._preview_press = point
        super().mousePressEvent(event)

    def _snap_radius(self):
        return 5 / self.transform().m11()

    def _apply_wiring_action(self, point: QPoint) -> None:
        scene = self.scene()
        target = self._pick_attachment(point)
        if self._wiring_action == "no-connect":
            if not isinstance(target, dict):
                scene.notice.emit("Choose an unwired component pin for No Connect.")
            elif scene.toggle_no_connect(target):
                self.cancel_component_placement()
        elif isinstance(target, editing.WirePoint):
            self.cancel_component_placement()
            scene.insert_junction(target)
        elif target is None and self.itemAt(point) is None:
            self.cancel_component_placement()
            position = self.mapToScene(point)
            scene.request_place.emit("junction", position.x(), position.y())
        else:
            scene.notice.emit("Choose a wire segment or open canvas for the junction.")

    def _pick_attachment(self, point, *, excluding_wire=None):
        return self.scene().attachment_at(self.mapToScene(point), self._snap_radius(), excluding_wire=excluding_wire)

    def _begin_wire_tool_gesture(self, point: QPoint) -> None:
        scene = self.scene()
        started = not scene.wiring
        if started:
            source = self._pick_attachment(point)
            position = self.mapToScene(point)
            scene.start_wire(source if source is not None else _point(position), freeform=True, pointer_origin=position)
        self._wire_tool_press = point, started

    def _apply_wire_tool_point(self, point: QPoint, *, finish_open: bool) -> None:
        scene = self.scene()
        target = self._pick_attachment(point)
        if target is not None:
            scene.finish_wire(target)
        else:
            position = self.mapToScene(point)
            if finish_open:
                scene.finish_wire(_point(position))
            else:
                scene.add_wire_waypoint(position)

    def _start_wire_drag(self, point):
        scene = self.scene()
        if self._wire_dragging or scene.wiring:
            return
        source, origin = self._wire_press
        movement = point - origin
        # Capture direction even when the pointer has yet to cross Qt's drag threshold.
        if isinstance(source, dict) and scene.wire_routing == "orthogonal" and self._wire_press_bias is None:
            self._wire_press_bias = orthogonal_motion_bias(movement.toTuple(), _WIRE_DIRECTION_THRESHOLD_PIXELS)
        if movement.manhattanLength() < QApplication.startDragDistance():
            return
        self._wire_dragging = True
        if isinstance(source, dict):
            scene.start_wire(source, pointer_origin=self.mapToScene(origin), initial_bias=self._wire_press_bias)

    def _wire_drag_target(self, source, point, origin):
        offset = self.mapToScene(point) - self.mapToScene(origin)
        return offset, self._pick_attachment(point, excluding_wire=source.wire_id)

    def _preview_wire(self, point: QPoint, *, show_pin_cue: bool = False) -> None:
        self.scene().preview_wire(self.mapToScene(point), self._snap_radius(), show_pin_cue=show_pin_cue,
                                  direction_threshold=_WIRE_DIRECTION_THRESHOLD_PIXELS / self.transform().m11())

    def _move_pan(self, current):
        delta = current - self._pan
        if not self._pan_started:
            if delta.manhattanLength() < QApplication.startDragDistance():
                return
            self._pan_started = True
            self._set_tool_cursor(Qt.CursorShape.ClosedHandCursor)
        self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
        self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
        self._pan = current

    def mouseMoveEvent(self, event):
        if self._pan is not None:
            self._move_pan(event.position().toPoint())
            event.accept()
            return
        point = event.position().toPoint()
        if self._measurement_active:
            self._measurement_pointer = point
            self._refresh_measurement_preview(axis_locked=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            event.accept()
            return
        if self._drawing_resize is not None:
            self._preview_drawing_resize(point)
            event.accept()
            return
        if self._drawing_gesture:
            self._drawing_pointer = self._drawing_point(point)
            self._refresh_schematic_drawing_preview()
            event.accept()
            return
        if self._wiring_action == "wire":
            if self.viewport().cursor().shape() not in (Qt.CursorShape.CrossCursor, Qt.CursorShape.BlankCursor):
                self.viewport().setCursor(Qt.CursorShape.CrossCursor)
            self._preview_wire(point, show_pin_cue=True)
            event.accept()
            return
        if self._wire_press is not None:
            self._start_wire_drag(point)
            source, origin = self._wire_press
            if self._wire_dragging and isinstance(source, editing.WirePoint):
                offset, target = self._wire_drag_target(source, point, origin)
                self.scene().preview_wire_drag(source, offset, target)
            else:
                self._preview_wire(point)
            event.accept()
            return
        if self._preview_press is not None and not self._is_preview_click(point):
            self._preview_press = None
        item = self._resize_target()
        if item is not None and not (event.buttons() or self._space):
            handle = resize_handle_at(item, self.viewportTransform(), point)
            self._set_resize_hover(handle)
            if handle is not None:
                self.scene().show_connection_cue()
                event.accept()
                return
        if self.scene().wiring and not event.buttons():
            self._preview_wire(point)
            event.accept()
            return
        if event.buttons() or self._space or self._placement_kind or self._wiring_action == "junction":
            self.scene().show_connection_cue()
        else:
            self.scene().preview_wire(self.mapToScene(point), show_pin_cue=True)
        super().mouseMoveEvent(event)
        if item is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.viewport().update()

    def _is_preview_click(self, point):
        return (self._preview_press is not None and
                (point - self._preview_press).manhattanLength() < QApplication.startDragDistance())

    def mouseReleaseEvent(self, event):
        if self._pan is not None:
            event.accept()
            if event.button() != self._pan_button:
                return
            position = event.position().toPoint()
            self._move_pan(position)
            open_context_menu = self._pan_button == Qt.MouseButton.RightButton and not self._pan_started
            self._pan = None
            self._pan_button = Qt.MouseButton.NoButton
            self._pan_started = False
            self._restore_interaction_cursor()
            if open_context_menu:
                context = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, position, event.globalPosition().toPoint(), event.modifiers())
                super().contextMenuEvent(context)
            return
        if event.button() == Qt.MouseButton.LeftButton and self._measurement_active:
            axis_locked = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self.measurement.click(self._measurement_point(event.position().toPoint(), axis_locked=axis_locked))
            self._measurement_pointer = None
            if self.measurement.complete:
                self.scene().show_connection_cue()
            message = ("Click to start another measurement. Right-click to clear." if self.measurement.complete
                       else "Click the second pin or point. Hold Shift to lock the axis. Right-click to clear.")
            self.scene().notice.emit(message)
            self.viewport().update()
            event.accept()
            return
        if self._drawing_resize is not None:
            if event.button() == Qt.MouseButton.LeftButton:
                self._preview_drawing_resize(event.position().toPoint())
                self._drawing_resize = None
                self._set_resize_hover(None)
                self.scene().commit_positions()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._drawing_gesture:
            self._drawing_pointer = self._drawing_point(event.position().toPoint())
            draft = self._drawing_gesture.release(self._drawing_pointer)
            if draft is not None:
                self._place_schematic_drawing(draft)
            elif self._drawing_gesture.kind == "text":
                self.scene().notice.emit("Enter the label in Properties before placing it.")
            else:
                self._refresh_schematic_drawing_preview()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._wiring_action == "wire":
            if self._wire_tool_press is not None:
                origin, started = self._wire_tool_press
                self._wire_tool_press = None
                point = event.position().toPoint()
                dragged = (point - origin).manhattanLength() >= QApplication.startDragDistance()
                if dragged or not started:
                    self._apply_wire_tool_point(point, finish_open=dragged)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._wire_press is not None:
            self._finish_wire_gesture(event.position().toPoint())
            self.viewport().update()
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            position = event.position().toPoint()
            clicked = self._is_preview_click(position)
            self._preview_press = None
            if not clicked:
                return
            pointer = event.globalPosition().toPoint()
            item = self.itemAt(position)
            while item is not None and not isinstance(item, (ComponentItem, PinItem)):
                item = item.parentItem()
            if isinstance(item, ComponentItem):
                self.component_picked.emit(item.component["id"], pointer)
            elif item is None and not self.scene().selected_components():
                self.component_picked.emit("", pointer)

    def _finish_wire_gesture(self, point):
        self._start_wire_drag(point)
        source, origin = self._wire_press
        self._wire_press = None
        if self.scene().wiring:
            destination = self._pick_attachment(point)
            if destination is not None:
                self.scene().finish_wire(destination)
            elif self._wire_dragging:
                self.scene().cancel_wire()
        elif isinstance(source, editing.WirePoint):
            if self._wire_dragging:
                offset, target = self._wire_drag_target(source, point, origin)
                self.scene().finish_wire_drag(source, offset, target)
            else:
                wire = self.scene().wires.get(source.wire_id)
                if wire is not None:
                    self.scene().clearSelection()
                    wire.setSelected(True)
        else:
            self.scene().start_wire(source, pointer_origin=self.mapToScene(point))
        self._wire_dragging = False

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._measurement_active:
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._begin_drawing_resize(event.position().toPoint()):
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._drawing_gesture:
            point = self._drawing_point(event.position().toPoint())
            if self._drawing_gesture.kind == "polygon":
                self._finish_drawing_polygon(point)
            else:
                self._drawing_gesture.press(point)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._wiring_action == "wire":
            self._wire_tool_press = None
            if self.scene().wiring:
                self._apply_wire_tool_point(event.position().toPoint(), finish_open=True)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._pan is None and not self.scene().wiring:
            location = self._pick_attachment(event.position().toPoint())
            if isinstance(location, editing.WirePoint):
                self._wire_press = self._preview_press = None
                self._wire_dragging = False
                self.scene().insert_junction(location)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        # Qt platforms can issue mouse context menus on press or release. Resolve the gesture once on release.
        if event.reason() == QContextMenuEvent.Reason.Mouse:
            event.accept()
        else:
            super().contextMenuEvent(event)

    def keyPressEvent(self, event):
        if self._measurement_active and event.key() == Qt.Key.Key_Shift:
            self._refresh_measurement_preview(axis_locked=True)
            event.accept()
            return
        if isinstance(self.scene().focusItem(), NetFlagNameEditor):
            super().keyPressEvent(event)
            return
        if event.key() == Qt.Key.Key_Space and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            if not event.isAutoRepeat() and self._wiring_action != "wire":
                scene = self.scene()
                if (self._pan is None and not (self._placement_kind or self._wiring_action or scene.wiring
                                               or self._drawing_gesture or self._measurement_active)
                        and any(isinstance(item, ComponentItem) and item.render_kind != "junction"
                                for item in scene.selectedItems())):
                    scene.command_requested.emit("rotate_step")
                else:
                    self._space = True
                    if not self._pan_started:
                        self._restore_interaction_cursor()
            event.accept()
        elif event.key() == Qt.Key.Key_Escape:
            self.cancel_pending_interaction()
            event.accept()
        elif event.key() in {Qt.Key.Key_Enter, Qt.Key.Key_Return} and self._drawing_gesture:
            if self._drawing_gesture.kind == "polygon":
                self._finish_drawing_polygon()
            event.accept()
        elif event.key() in {Qt.Key.Key_Delete, Qt.Key.Key_Backspace}:
            self.scene().command_requested.emit("delete")
            event.accept()
        elif event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            commands = {Qt.Key.Key_C: "copy", Qt.Key.Key_V: "paste", Qt.Key.Key_D: "duplicate", Qt.Key.Key_A: "select_all"}
            if event.key() in commands:
                self.scene().command_requested.emit(commands[event.key()])
                event.accept()
            else:
                super().keyPressEvent(event)
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if self._measurement_active and event.key() == Qt.Key.Key_Shift:
            self._refresh_measurement_preview(axis_locked=False)
            event.accept()
            return
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space = False
            if not self._pan_started:
                self._restore_interaction_cursor()
        super().keyReleaseEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat("application/x-simulab-component"):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        event.acceptProposedAction()

    def dropEvent(self, event):
        if event.mimeData().hasFormat("application/x-simulab-component"):
            kind = bytes(event.mimeData().data("application/x-simulab-component")).decode("utf-8")
            position = self.mapToScene(event.position().toPoint())
            self.cancel_component_placement()
            self.scene().request_place.emit(kind, position.x(), position.y())
            event.acceptProposedAction()
