"""@brief Native scene graph with explicit pin wiring and incremental live state.
@details Coordinates affect artwork only. Electrical connections always use pin IDs.
"""

from __future__ import annotations

from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass
import math

from PySide6.QtCore import QEvent, QLineF, QPoint, QPointF, QRectF, Qt, Signal, Slot
from PySide6.QtGui import QColor, QContextMenuEvent, QFont, QFontMetrics, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QApplication, QDialog, QGraphicsEllipseItem, QGraphicsItem, QGraphicsLineItem, QGraphicsPathItem, QGraphicsRectItem, QGraphicsScene, QGraphicsSimpleTextItem, QGraphicsView, QMenu

from ..components.artwork import DEFAULT_SYMBOL_BODY_BOUNDS, normalize_symbol_body
from ..core import editing
from ..core.component_captions import caption_defaults, component_captions
from ..core.inline_tools import VOLTAGE_PROBE_KIND, format_probe_voltage
from ..core.native_parts import KEYPAD_KEYS, RESISTOR_PRESETS
from ..core.no_connect import NO_CONNECT_PINS
from ..core.ports import (LABELED_PORT_KINDS, NET_FLAG_KINDS, NET_FLAG_MAX_WIDTH, NET_FLAG_MIN_WIDTH, NET_FLAG_WIDTH,
                          PORT_KINDS, PORT_PIN, port_net_name, port_sheet_links)
from ..core.schematic_geometry import (DEFAULT_WIRE_ROUTING, DEFAULT_WIRE_WIDTH, Point, common_wire_offset,
                                       compact_wire_route, lead_length,
                                       move_wire_segment, nearest_wire_point, routed_wire_points, symbol_body_height,
                                       set_wire_color, symbol_pin_origin, validate_wire_color, validate_wire_routing,
                                       validate_wire_width, wire_points, wire_uses_profile_color)
from ..core.sheets import component_sheet_id, project_sheets
from .component_symbols import LATCHING_SWITCHES, paint_schematic, schematic_layout, switch_closed
from .editor_preferences import editor_preferences
from .native_part_symbols import keypad_key_at, paint_native_symbol
from .net_flag_controls import NetFlagNameEditor, NetFlagResizeHandle
from .led_symbol_artwork import (LED_HALO_SCALE, LED_LENS_DEFAULT, LED_LENS_RADIUS, LED_LENS_WIDTH,
                                 LED_OFF_FILL, LED_OFF_STROKE, paint_addressable_pixels)
from .port_symbols import (POWER_PORT_HEIGHT, net_flag_font, net_flag_resize_point, net_flag_text_rect,
                           paint_port, port_layout, supply_bar)
from .schematic_images import SchematicImageItem
from .schematic_colors import readable_schematic_color, schematic_symbol_role
from .schematic_grid import SchematicGridSettings, paint_schematic_grid
from .sheet_title_block import paint_sheet_frame
from .symbol_artwork import paint_symbol_artwork
from .theme import canvas_colors, canvas_stroke, no_connect_color, schematic_selection_color
from .wire_appearance import WireAppearanceDialog

BOARDS = {"uno", "nano", "mega2560", "yd-esp32-s3"}
_PIN_SIDES = ("left", "right", "top", "bottom")


def _pin_caption(definition: dict) -> str:
    return definition.get("displayLabel", definition.get("label", definition["id"]))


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
    if (type(width) is int and width >= 40 and shape in ("rounded", "rectangle", "none")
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
    """

    def __init__(self, component: dict, definition: dict, parent: QGraphicsItem, *,
                 wireable: bool, compact: bool = False, junction: bool = False):
        radius = 7 if compact else 5
        super().__init__(-radius, -radius, radius * 2, radius * 2, parent)
        self.endpoint = {"componentId": component["id"], "pinId": definition["id"]}
        self.definition = definition
        self._wireable = wireable
        self._junction = junction
        self._no_connect = False
        self._connection_cue = False
        self.setPen(QPen(QColor("#8ca4b6"), 1.4))
        self.setZValue(6)
        if wireable:
            self.setCursor(Qt.CursorShape.CrossCursor)
            self.setAcceptHoverEvents(True)
        self._last_level = None
        caption = _pin_caption(definition)
        number = ", ".join(definition.get("padNumbers", (definition["id"],)))
        if "displayLabel" in definition and caption != number:
            caption = f"{caption} ({number})"
        self._tooltip = f"{component['label']} · {caption}\n{definition.get('electricalType', 'passive')}\nClick or drag to another pin or wire. Escape cancels."
        self.setToolTip(self._tooltip)
        self.set_no_connect(definition["id"] in component.get(NO_CONNECT_PINS, ()))

    def paint(self, painter, _option, _widget=None):
        if self._wireable and not (self._connection_cue or self._junction or self._no_connect):
            return
        colors = canvas_colors()
        painter.save()
        if self._no_connect:
            painter.setPen(QPen(no_connect_color(), 1.8, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap))
            painter.drawLine(QLineF(-4, -4, 4, 4))
            painter.drawLine(QLineF(-4, 4, 4, -4))
        else:
            if self._junction and self.parentItem().isSelected():
                color = schematic_selection_color()
            elif self._connection_cue:
                color = colors["accent"]
            elif self._last_level in (1, "high", "HIGH"):
                color = colors["on"]
            elif self._last_level in (0, "low", "LOW"):
                color = "#607383"
            else:
                color = colors["on"] if self._junction else self.pen().color()
            radius = 3.2 if self._junction else (2.6 if self._connection_cue else 1.8)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(canvas_stroke(color))
            painter.drawEllipse(QPointF(), radius, radius)
        painter.restore()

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
        self._no_connect = marked
        suffix = "\nNo Connect. Drawing a wire clears this marker." if marked else ""
        self.setToolTip(self._tooltip + suffix)
        self.update()

    def mousePressEvent(self, event):
        connect_pin = getattr(self.scene(), "pin_clicked", None)
        if event.button() == Qt.MouseButton.LeftButton and callable(connect_pin):
            connect_pin(self.endpoint, self.scenePos())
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
    @param schematic_presentation Honor schematic annotation settings. Authoring views instead
        show model details and terminal labels independently of those settings.
    """

    def __init__(self, component: dict, definition: dict, scene: "CircuitScene | None", *,
                 schematic_presentation: bool = True):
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
        self.state: dict = {}
        self.lit = False
        self.pins: dict[str, PinItem] = {}
        self._pin_origins: dict[str, QPointF] = {}
        self._imported_lead_starts: dict[str, QPointF] = {}
        self._leads: dict[str, QGraphicsLineItem] = {}
        self._outside_labels: list[QGraphicsSimpleTextItem] = []
        self._pin_labels: list[QGraphicsSimpleTextItem] = []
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
        self._bodyless = style.get("shape") == "none"
        artwork = style.get("artwork", ())
        self._artwork = artwork if isinstance(artwork, (list, tuple)) else ()
        authored_height = style.get("height")
        self._explicit_height = type(authored_height) is int and 40 <= authored_height <= 1000
        self._lead_color = _style_color(style, "leadColor")
        self._artwork_outline = _style_color(style, "outlineColor")
        self._outline_color = self._artwork_outline or QColor("#425a6b")
        self._text_color = _style_color(style, "textColor")
        self._outline_width = _style_width(style, "outlineWidth", 1.2)
        self._lead_width = _style_width(style, "leadWidth", 1.8)
        if self._symbol:
            self.width = self._symbol["width"]
            row_count = max(sum(pin["side"] == side for pin in pins) for side in ("left", "right"))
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
        body_bounds = normalize_symbol_body(style.get("bodyBounds")) if not self._bodyless else None
        left, top, right, bottom = body_bounds or DEFAULT_SYMBOL_BODY_BOUNDS
        self._body_rect = QRectF(left * self.width, top * self.height,
                                 (right - left) * self.width, (bottom - top) * self.height)
        if self._symbol is None and self.schematic is None and self.port_kind is None and self.render_kind != "junction":
            if any(not pin["electricalType"].startswith("virtual") for pin in pins):
                # Reserve straight leads on fallback bodies without moving their terminal anchors.
                self._body_rect.adjust(10, 0, -10, 0)
        self._inset_body = self._body_rect != QRectF(0, 0, self.width, self.height)
        if scene is not None:
            self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
                          | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
        # Retain the compact flag pivot so resizing rotated flags leaves their wire anchors in place.
        pivot_width = NET_FLAG_MIN_WIDTH if self._is_net_flag else self.width
        # Keep the attachment point of existing rotated and flipped ground symbols.
        pivot_height = POWER_PORT_HEIGHT if self.port_kind == "power-ground" else self.height
        self.setTransformOriginPoint(pivot_width / 2, pivot_height / 2)
        if self.render_kind == "junction":
            self.setTransformOriginPoint(0, 0)
        tip = definition.get("description", "")
        if component["kind"] in LATCHING_SWITCHES:
            tip = f"{tip}\nDouble-click to toggle."
        elif self.actuator is not None:
            tip = f"{tip}\nPress and hold the cap to close the switch."
        self.setToolTip(tip)
        self._create_pins()
        self._refresh_pin_palette()
        if self._is_net_flag and scene is not None:
            self.flag_resize_handle = NetFlagResizeHandle(self, lambda: self.width, self._preview_flag_width,
                                                         self._commit_flag_width, self._start_flag_name_edit)
            self.flag_resize_handle.setPos(net_flag_resize_point(self.port_kind, self.width))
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
        for pin in self.pins.values():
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
        bar = supply_bar(self.component["kind"])
        if bar is not None:
            first, last = self.mapToScene(bar.p1()), self.mapToScene(bar.p2())
            bar_center = (first + last) / 2
            # Put the voltage clear of the stem, even when the rail is inverted.
            value_above = self.pins[PORT_PIN].scenePos().y() >= bar_center.y() - 1e-6
            bar_y = min(first.y(), last.y()) - 2 if value_above else max(first.y(), last.y()) + 2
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
            caption.display(text, ink, anchor=anchor, offset=offset, above=above)
            caption.setVisible(visible and bool(text))

    def _show_pin_labels(self):
        return not self._schematic_presentation or self.component["properties"].get("showPinLabels", False)

    def _refresh_pin_labels(self):
        visible = self._show_pin_labels()
        for label in self._pin_labels:
            label.setVisible(visible)

    def _refresh_pin_palette(self):
        selection = self._selection_ink()
        if selection is not None:
            inner, outer = readable_schematic_color(selection, self._body_fill()), selection
        elif self._schematic_presentation:
            inner = self._text_color or _schematic_ink("labels", self._body_fill())
            outer = self._text_color or _schematic_ink("labels")
        else:
            inner = self._pin_ink
            outer = self._text_color or QColor(canvas_colors()["ink"])
        for label in self._pin_labels:
            label.setBrush(inner)
        for label in self._outside_labels:
            label.setBrush(outer)

    def _create_pins(self):
        pins = self.definition.get("pins", [])
        midpoint = math.ceil(len(pins) / 2)
        sides = [pin["side"] for pin in pins] if self._symbol else ["left"] * midpoint + ["right"] * (len(pins) - midpoint)
        counts = {side: sides.count(side) for side in _PIN_SIDES}
        rows = dict.fromkeys(_PIN_SIDES, 0)
        font = QFont("Consolas", 8)
        metrics = QFontMetrics(font)
        freeform = self._bodyless
        for definition, side in zip(pins, sides):
            pin = PinItem(self.component, definition, self, wireable=self.host_scene is not None,
                          compact=self.port_kind in LABELED_PORT_KINDS, junction=self.render_kind == "junction")
            if self._lead_color is not None or self._lead_width != 1.8:
                pin.setPen(QPen(self._lead_color or pin.pen().color(), self._lead_width))
            self.pins[definition["id"]] = pin
            if self.schematic is not None:
                self._pin_origins[definition["id"]] = QPointF(*self.schematic.pins[definition["id"]])
                continue
            if self.port_kind:
                origin = QPointF(*port_layout(self.port_kind)[2:])
                self._pin_origins[definition["id"]] = origin
                label = QGraphicsSimpleTextItem(_pin_caption(definition), self)
                label.setFont(font)
                label.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                label.setPos(origin.x() + 8, origin.y() - label.boundingRect().height())
                self._pin_labels.append(label)
                self._outside_labels.append(label)
                continue
            if self.render_kind == "junction":
                self._pin_origins[definition["id"]] = QPointF()
                continue
            row = rows[side]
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
                    side, row, counts[side], self.width, self.height,
                    evenly_spaced=self._bodyless or self._explicit_height,
                    edge_position=definition.get("edgePosition") if self._symbol else None,
                ))
            self._pin_origins[pin_id] = origin
            caption = _pin_caption(definition)
            if "padNumber" in definition:
                caption = " ".join(dict.fromkeys(text for text in (
                    ", ".join(definition["padNumbers"]) if definition["showPinNumber"] else "",
                    caption if definition["showPinName"] else "",
                ) if text))
                if not caption:
                    continue
            if self._symbol:
                available = (max(12, int(self.width / (counts[side] + 1)) - 7) if vertical_lead
                             else max(24, self.width // 2 - 42))
                caption = metrics.elidedText(caption, Qt.TextElideMode.ElideRight, available)
            label = QGraphicsSimpleTextItem(caption, self)
            label.setFont(font)
            label.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self._pin_labels.append(label)
            bounds = label.boundingRect()
            if point is not None:
                self._outside_labels.append(label)
                inner = self._imported_lead_starts[pin_id]
                if vertical_lead:
                    label.setPos(inner.x() + 4, (inner.y() + origin.y() - bounds.height()) / 2)
                else:
                    label.setPos((inner.x() + origin.x() - bounds.width()) / 2, inner.y() - bounds.height() - 2)
            elif freeform or vertical_lead:
                self._outside_labels.append(label)
                if vertical_lead:
                    label.setPos(origin.x() + 7, origin.y() - bounds.height() - 2 if side == "top" else origin.y() + 2)
                else:
                    x = origin.x() - bounds.width() - 7 if side == "left" else origin.x() + 7
                    label.setPos(x, origin.y() - bounds.height() - 2)
            else:
                left, right = (self._body_rect.left(), self._body_rect.right()) if (
                    self._body_rect.top() <= origin.y() <= self._body_rect.bottom()) else (0, self.width)
                x = left + 12 if side == "left" else right - bounds.width() - 12
                label.setPos(x, origin.y() - 8)
            translated = self._drawn_pin_endpoint(definition)
            if translated is not None:
                natural_end = origin + lead_length(self.component, self.definition) * self._pin_lead_direction(pin_id, origin)
                label.setPos(label.pos() + translated - natural_end)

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

    def _body_lead_start(self, origin: QPointF, direction: QPointF) -> QPointF:
        body = self._body_rect
        if direction.x() and body.top() <= origin.y() <= body.bottom():
            return QPointF(body.left() if direction.x() < 0 else body.right(), origin.y())
        if direction.y() and body.left() <= origin.x() <= body.right():
            return QPointF(origin.x(), body.top() if direction.y() < 0 else body.bottom())
        return origin

    def _move_leads(self):
        length = lead_length(self.component, self.definition)
        for pin_id, origin in self._pin_origins.items():
            pin = self.pins[pin_id]
            if pin.definition.get("electricalType", "").startswith("virtual"):
                pin.setPos(origin)
                continue
            start, end, _ = self._pin_lead_geometry(pin_id, origin, length)
            pin.setPos(end)
            lead = self._leads.get(pin_id)
            visible = start != end
            if visible and lead is None:
                lead = self._leads[pin_id] = QGraphicsLineItem(self)
                lead.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                lead.setPen(self._lead_pen())
            if lead is not None:
                authored = "drawnLeadLength" in pin.definition or "drawnPinPosition" in pin.definition
                lead.setFlag(QGraphicsItem.GraphicsItemFlag.ItemStacksBehindParent, not authored)
                lead.setLine(QLineF(start, end))
                lead.setVisible(visible)

    def _pin_lead_geometry(self, pin_id, origin, length):
        definition = self.pins[pin_id].definition
        direction = self._pin_lead_direction(pin_id, origin)
        if pin_id in self._imported_lead_starts:
            start = self._imported_lead_starts[pin_id]
        else:
            start = self._body_lead_start(origin, direction) if self._inset_body else origin
        end = origin + length * direction
        vector = start - end
        distance = math.hypot(vector.x(), vector.y())
        inward = vector / distance if distance else -direction
        if "drawnLeadLength" in definition:
            start = end + definition["drawnLeadLength"] * inward
        translated = self._drawn_pin_endpoint(definition)
        if translated is not None:
            start = start + translated - end
            end = translated
        return start, end, inward

    def editable_pin_lead(self, pin_id):
        """@brief Return the local inner end, fixed wiring end, and inward direction of a lead.
        @param pin_id Stable registry pin ID.
        @return Geometry tuple, or None for a virtual or unknown pin.
        """
        pin = self.pins.get(pin_id)
        if pin is None or pin.definition.get("electricalType", "").startswith("virtual"):
            return None
        return self._pin_lead_geometry(pin_id, self._pin_origins[pin_id], lead_length(self.component, self.definition))

    def set_component(self, component: dict):
        """@brief Apply an updated instance including decorative captions and orientation."""
        old_length = lead_length(self.component, self.definition)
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

    def _body_fill(self) -> QColor:
        page = QColor(canvas_colors()["page"])
        if self._schematic_presentation and self._symbol is None and page.lightnessF() > 0.55:
            return page
        return self._body_color

    def _lead_pen(self) -> QPen:
        return QPen(self._selection_ink() or self._lead_color or self._symbol_ink(), self._lead_width)

    def refresh_theme(self):
        """@brief Repaint the symbol and its extended leads using the current palette."""
        pen = self._lead_pen()
        for lead in self._leads.values():
            lead.setPen(pen)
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
        return QRectF(-8, -8, self.width + 16, self.height + 16)

    def paint(self, painter, _option, _widget=None):
        kind = self.render_kind
        selection = self._selection_ink()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.schematic is not None:
            paint_schematic(painter, self.schematic, self.component, self.state, lit=self.lit,
                            selected=selection is not None,
                            show_captions=not self.captions, show_pin_labels=self._show_pin_labels(),
                            symbol_ink=self._symbol_ink())
            return
        outline = selection or self._artwork_outline or (
            self._symbol_ink() if self._schematic_presentation else self._outline_color
        )
        painter.setPen(QPen(outline, self._outline_width))
        painter.setBrush(self._body_fill())
        if self.port_kind:
            self._paint_port(painter)
            return
        if kind == "junction":
            return
        drawing = QRectF(0, 0, self.width, self.height)
        if not self._bodyless:
            if self._symbol and self._symbol["shape"] == "rectangle":
                painter.drawRect(self._body_rect)
            else:
                painter.drawRoundedRect(self._body_rect, 10, 10)
            painter.save()
            if self._inset_body:
                painter.setClipRect(self._body_rect, Qt.ClipOperation.IntersectClip)
                painter.translate(self._body_rect.topLeft())
            self._paint_body_contents(painter, kind, self._body_rect.width(), self._body_rect.height())
            painter.restore()
        if self._artwork:
            outline = self._artwork_outline or self._symbol_ink()
            paint_symbol_artwork(painter, drawing, self._artwork, outline, values=self.state.get("values"),
                                 led_lit=self._single_led_is_lit(), selection_ink=selection)
        if kind == VOLTAGE_PROBE_KIND:
            reading = format_probe_voltage(self.state.get("values", {}).get("voltageV"))
            painter.setFont(QFont("Consolas", 10, QFont.Weight.DemiBold))
            painter.setPen(selection or QColor(canvas_colors()["ink"]))
            painter.drawText(QRectF(0, 0, self.width, 22), Qt.AlignmentFlag.AlignCenter, reading)

    def _paint_body_contents(self, painter, kind, width, height):
        selection = self._selection_ink()
        painter.setPen(self._ink if selection is None else readable_schematic_color(selection, self._body_fill()))
        painter.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
        if not self.captions:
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
            painter.setPen(_schematic_ink("labels", self._body_fill()) if self._schematic_presentation else QColor("#7ee2cb"))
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
        text_width = QFontMetricsF(net_flag_font()).horizontalAdvance(name)
        compact_text_width = net_flag_text_rect(self.port_kind, NET_FLAG_MIN_WIDTH).width()
        fitted = NET_FLAG_MIN_WIDTH + math.ceil(text_width - compact_text_width + 2)
        return min(NET_FLAG_MAX_WIDTH, max(NET_FLAG_MIN_WIDTH, requested, fitted))

    def _set_flag_width(self, width: int) -> None:
        if self.width != width:
            self.prepareGeometryChange()
            self.width = width
            if self.flag_resize_handle is not None:
                self.flag_resize_handle.setPos(net_flag_resize_point(self.port_kind, width))
            self._refresh_captions()
            self.update()
        if self._flag_editor is not None:
            self._flag_editor.setGeometry(net_flag_text_rect(self.port_kind, width))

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
            editor.setGeometry(net_flag_text_rect(self.port_kind, self.width))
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
        if paint_native_symbol(painter, kind, x, y, self.state.get("values", {}), self.component["properties"]):
            return
        ink = self._selection_ink() or (self._symbol_ink() if self._schematic_presentation else QColor("#7caab6"))
        painter.setPen(QPen(ink, 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if kind in BOARDS:
            painter.setBrush(QColor("#10282e"))
            painter.drawRoundedRect(QRectF(x - 30, y - 38, 60, 70), 4, 4)
            for offset in range(-25, 30, 10):
                painter.drawLine(QPointF(x - 38, y + offset), QPointF(x - 30, y + offset))
                painter.drawLine(QPointF(x + 30, y + offset), QPointF(x + 38, y + offset))
            painter.setPen(QColor("#88c7c8"))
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
            painter.setBrush(QColor("#111e29"))
            painter.drawRoundedRect(QRectF(x - 48, y - 25, 96, 46), 4, 4)
            painter.setPen(QColor("#63e5bf"))
            painter.setFont(QFont("Consolas", 14))
            text = "V" if kind == "voltmeter" else "A" if kind == "ammeter" else ">_" if kind == "serial-monitor" else "CPU"
            painter.drawText(QRectF(x - 45, y - 25, 90, 46), Qt.AlignmentFlag.AlignCenter, text)
        else:
            fill = self._body_fill() if self._schematic_presentation else QColor("#263d4b")
            painter.setBrush(fill)
            painter.drawRoundedRect(QRectF(x - 26, y - 24, 52, 45), 6, 6)
            painter.setPen(_schematic_ink("labels", fill) if self._schematic_presentation else QColor("#adc9d6"))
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
        a, b = self.host_scene.pin_position(self.wire["from"]), self.host_scene.pin_position(self.wire["to"])
        if a is None or b is None:
            return
        offset = (0, 0)
        if "routingPoints" in self.wire:
            offset = common_wire_offset(self._part_offset("from"), self._part_offset("to"))
        self._route = routed_wire_points(_point(a), _point(b), self.wire, offset=offset)
        self.setPath(_route_path(self._route))

    def _part_offset(self, side):
        part = self.host_scene.parts[self.wire[side]["componentId"]]
        saved = part.component["position"]
        return part.x() - saved["x"], part.y() - saved["y"]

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
        self._wire_waypoints: list[Point] = []
        self._connected_pins: set[tuple[str, str]] = set()
        self._cue_pin: PinItem | None = None
        self._route_preview_wire: WireItem | None = None
        self._wire_routing = DEFAULT_WIRE_ROUTING
        self.schematic_grid = SchematicGridSettings()
        self._draft = QGraphicsPathItem()
        self._draft.setPen(QPen(QColor(canvas_colors()["accent"]), 2, Qt.PenStyle.DashLine))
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
        components = [c for c in self.project["components"] if component_sheet_id(c, self.project) == self._sheet_id]
        self._port_links = port_sheet_links(self.project)
        sheet_names = {entry["id"]: entry["name"] for entry in project_sheets(self.project)}
        identifiers = {c["id"] for c in components}
        for identifier in set(self.parts) - identifiers:
            self.removeItem(self.parts.pop(identifier))
        wires = [w for w in self.project["wires"] if w["from"]["componentId"] in identifiers and w["to"]["componentId"] in identifiers]
        self._connected_pins = {(wire[end]["componentId"], wire[end]["pinId"])
                                for wire in wires for end in ("from", "to")}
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
        for image in self.images.values():
            image.update()
        self._draft.setPen(QPen(QColor(canvas_colors()["accent"]), 2, Qt.PenStyle.DashLine))
        self.invalidate(QRectF(), QGraphicsScene.SceneLayer.BackgroundLayer)

    def commit_positions(self):
        """@brief Commit one drag gesture, including moved components and illustrations."""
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
        changed = any(c["id"] in positions and c["position"] != positions[c["id"]] for c in self.project["components"])
        image_positions = {identifier: placement(item) for identifier, item in self.images.items()}
        images = self.project.get("images", ())
        changed_images = {image["id"]: image_positions[image["id"]] for image in images
                          if image["id"] in image_positions and image_positions[image["id"]] != image["position"]}
        if changed or changed_images:
            project = editing.move_components(self.project, positions) if changed else deepcopy(self.project)
            for image in project.get("images", ()):
                if image["id"] in changed_images:
                    image["position"] = changed_images[image["id"]]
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

    def _connect_attachment(self, a, b, *, route=()):
        try:
            project = editing.connect_wire_points(self.project, a, b, self.registry, routing=self._wire_routing,
                                                  route=route, sheet_id=self.sheet_id)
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
        """@brief Highlight one unwired terminal while the pointer targets it.
        @param attachment Target picked by the wiring tool, or None to clear the cue.
        """
        pin = None
        if isinstance(attachment, dict):
            component_id, pin_id = attachment["componentId"], attachment["pinId"]
            part = self.parts.get(component_id)
            if part is not None and (component_id, pin_id) not in self._connected_pins:
                pin = part.pins.get(pin_id)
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
        wire_hits = [
            (math.dist(_point(position), tap.position), not wire.isSelected(), index, tap)
            for index, wire in enumerate(candidates)
            if isinstance(wire, WireItem) and wire.wire["id"] != excluding_wire
            for tap in (wire.attachment_at(position),)
        ]
        if wire_hits:
            distance, _, _, tap = min(wire_hits)
            if radius <= 0 or distance <= radius:
                return tap
        return None

    def start_wire(self, source: dict | editing.WirePoint | Point, *, freeform: bool = False) -> None:
        """@brief Start a reversible draft from a terminal, wire attachment or open position.
        @param source Starting attachment or scene position in open space.
        @param freeform Whether to show instructions for the Wire tool's waypoint gestures.
        """
        self._wire_source = deepcopy(source)
        self._wire_waypoints.clear()
        self.show_connection_cue(source)
        message = ("Click to add a bend or connect. Double-click to end in open space. Right-click exits Wire."
                   if freeform else "Click a pin or wire to connect. Escape cancels.")
        self.notice.emit(message)

    def add_wire_waypoint(self, position: QPointF) -> None:
        """@brief Hold a bend in the draft without changing the circuit.
        @param position Scene position to use as a waypoint.
        """
        origin = self._attachment_position(self._wire_source)
        if origin is None:
            return
        waypoint = _point(position)
        previous = self._wire_waypoints[-1] if self._wire_waypoints else _point(origin)
        if waypoint != previous:
            self._wire_waypoints.append(waypoint)
            self._update_draft(position)

    def finish_wire_at_waypoint(self) -> None:
        """@brief Commit to the last clicked bend, or cancel a draft with only a start."""
        if self._wire_waypoints:
            self.finish_wire(self._wire_waypoints.pop())
        else:
            self.cancel_wire()

    def finish_wire(self, destination):
        """@brief Commit a draft wire and all needed junctions as one circuit edit."""
        source = self._wire_source
        route = self._draft_route(self._attachment_position(destination)) if self._wire_waypoints else ()
        self.cancel_wire()
        if source is not None:
            self._connect_attachment(source, destination, route=route)

    def pin_clicked(self, endpoint, _position):
        if self.wiring:
            self.finish_wire(endpoint)
        else:
            self.start_wire(endpoint)

    def cancel_wire(self):
        self._wire_source = None
        self._wire_waypoints.clear()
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
                                 wire.wire.get("routing", DEFAULT_WIRE_ROUTING))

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
            self._draft.setPath(_route_path(wire_points(source.position, _point(target), self._wire_routing)))
        else:
            self._draft.setPath(QPainterPath())

    def finish_wire_drag(self, source: editing.WirePoint, offset: QPointF, destination):
        """@brief Commit one drag as either a route change or a branch to another attachment."""
        route = self._dragged_segment_route(source, offset)
        self.cancel_wire()
        if route is None:
            return
        if destination is not None:
            self._connect_attachment(source, destination)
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
        if not isinstance(grabber, (ComponentItem, SchematicImageItem)):
            return
        items = [item for item in self.selectedItems() if isinstance(item, (ComponentItem, SchematicImageItem))]
        if grabber not in items:
            items.append(grabber)
        anchor = grabber if isinstance(grabber, ComponentItem) else next(
            (part for part in self.parts.values() if part in items), None
        )
        if anchor is not None:
            positions = {item: item.pos() for item in items}
            xs, ys = zip(*(position.toTuple() for position in positions.values()))
            bounds = QRectF(QPointF(min(xs), min(ys)), QPointF(max(xs), max(ys)))
            self._grid_drag = _GridDrag(grabber, positions[anchor], positions, bounds)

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
        drag.offset = self.schematic_grid.snap_drag_offset(drag.anchor, raw_position - press_position, drag.bounds)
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

    def preview_wire(self, position, radius=0, *, show_pin_cue=False):
        """@brief Draw the draft snapped to a target and show its connection cue.
        @param position Pointer position in the scene.
        @param radius Distance in scene units for snapping to a wire.
        @param show_pin_cue Also show unwired terminal cues before a draft starts.
        """
        if not (self.wiring or show_pin_cue):
            return
        endpoint = self.attachment_at(position, radius)
        self.show_connection_cue(endpoint)
        if self.wiring:
            snapped = self._attachment_position(endpoint) if endpoint is not None else position
            self._update_draft(snapped)

    def _update_draft(self, target: QPointF):
        route = self._draft_route(target)
        if route:
            self._draft.setPath(_route_path(route))

    def _draft_route(self, target: QPointF | None) -> tuple[Point, ...]:
        origin = self._attachment_position(self._wire_source)
        if origin is None or target is None:
            return ()
        if not self._wire_waypoints:
            return wire_points(_point(origin), _point(target), self._wire_routing)
        knots = (_point(origin), *self._wire_waypoints, _point(target))
        return compact_wire_route(tuple(point for start, end in zip(knots, knots[1:])
                                        for point in wire_points(start, end, self._wire_routing)))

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
        """@brief Apply grid appearance and drag spacing without editing the circuit.
        @param settings Grid style and base spacing for this scene.
        """
        self.schematic_grid = settings
        self.invalidate(QRectF(), QGraphicsScene.SceneLayer.BackgroundLayer)

    def drawBackground(self, painter, rect):
        colors = canvas_colors()
        painter.fillRect(rect, QColor(colors["outside"]))
        page = rect.intersected(self._sheet_bounds)
        if page.isEmpty():
            return
        painter.fillRect(page, QColor(colors["page"]))
        if self._show_grid:
            paint_schematic_grid(painter, page, QColor(colors["grid"]), self.schematic_grid)
        painter.setPen(QPen(QColor(colors["border"]), 0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(self._sheet_bounds)
        paint_sheet_frame(painter, self._sheet_bounds, rect, self._sheet,
                          project_name=self.project["name"], sheet_order=self._sheet_order, colors=colors)

    def contextMenuEvent(self, event):
        target = self.itemAt(event.scenePos(), self.views()[0].transform())
        while target and not isinstance(target, (ComponentItem, WireItem, SchematicImageItem)):
            target = target.parentItem()
        if target and not target.isSelected():
            self.clearSelection()
            target.setSelected(True)
        menu = QMenu()
        commands = [("Copy", "copy"), ("Paste", "paste"), ("Duplicate", "duplicate")]
        if not isinstance(target, SchematicImageItem):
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
        self._wire_dragging = False
        self._minimum_zoom = .08
        self.viewport().setMouseTracking(True)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.centerOn(400, 240)

    def fit_circuit(self):
        """@brief Fit the components on the current sheet, or fit the sheet if empty."""
        items = (*self.scene().parts.values(), *self.scene().images.values())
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
        self._wiring_action = None
        self._placement_kind = kind
        self._arm_placement()

    def begin_wiring_action(self, action: str) -> None:
        """@brief Arm the Wire tool, junction placement or a pin marker toggle.
        @param action `wire`, `junction` or `no-connect`.
        """
        instructions = {
            "wire": "Click or drag from a pin, wire or open canvas. Right-click exits Wire.",
            "junction": "Click a wire or open canvas to place a junction. Escape cancels.",
            "no-connect": "Click an unwired component pin to toggle No Connect. Escape cancels.",
        }
        if action not in instructions:
            raise ValueError(f"Unknown wiring tool: {action}")
        self._placement_kind = None
        self._wiring_action = action
        self._arm_placement()
        self.scene().notice.emit(instructions[action])

    def _cancel_item_interaction(self):
        scene = self.scene()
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
        self.setFocus()

    def cancel_component_placement(self):
        """@brief Clear any pending placement without changing the document."""
        self._placement_kind = None
        self._wiring_action = None
        self._wire_tool_press = None
        self.scene().show_connection_cue()
        if not self._pan_started:
            self._restore_interaction_cursor()

    def cancel_pending_interaction(self):
        """@brief Cancel draft caption, flag, wire and placement gestures without committing edits."""
        self._cancel_item_interaction()
        self._wire_press = None
        self._wire_dragging = False
        self.scene().cancel_wire()
        if self._placement_kind or self._wiring_action:
            self.cancel_component_placement()
            self.scene().notice.emit("Placement canceled")

    def _restore_interaction_cursor(self):
        if self._wiring_action == "wire":
            cursor = Qt.CursorShape.CrossCursor
        elif self._space:
            cursor = Qt.CursorShape.OpenHandCursor
        elif self._placement_kind or self._wiring_action:
            cursor = Qt.CursorShape.CrossCursor
        else:
            cursor = Qt.CursorShape.ArrowCursor
        self._set_tool_cursor(cursor)

    def _set_tool_cursor(self, cursor):
        self.setCursor(cursor)
        if self._wiring_action == "wire":
            self.viewport().setCursor(cursor)
        else:
            self.viewport().unsetCursor()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            scale = self.transform().m11()
            target = scale * (1.17 if delta > 0 else 1 / 1.17)
            factor = min(3.5, max(self._minimum_zoom, target)) / scale
            self.scale(factor, factor)
        event.accept()

    def viewportEvent(self, event):
        if event.type() in (QEvent.Type.Leave, QEvent.Type.Hide) and (scene := self.scene()) is not None:
            scene.show_connection_cue()
            if event.type() == QEvent.Type.Hide:
                scene.cancel_grid_drag()
        return super().viewportEvent(event)

    def mousePressEvent(self, event):
        if self._pan is not None:
            event.accept()
            return
        button = event.button()
        if self._wiring_action == "wire":
            if button == Qt.MouseButton.RightButton:
                self.scene().finish_wire_at_waypoint()
                self.cancel_component_placement()
                self.scene().notice.emit("Selection mode")
                event.accept()
                return
            if button == Qt.MouseButton.LeftButton:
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
            if not self.scene().wiring and isinstance(self.itemAt(point), _ComponentCaption):
                self._preview_press = None
                super().mousePressEvent(event)
                return
            endpoint = self._pick_attachment(point)
            if endpoint is not None and (self.scene().wiring or not event.modifiers() or isinstance(endpoint, dict)):
                self._wire_press = endpoint, point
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
            scene.start_wire(source if source is not None else _point(self.mapToScene(point)), freeform=True)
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
        source, origin = self._wire_press
        if (not self._wire_dragging and not self.scene().wiring and
                (point - origin).manhattanLength() >= QApplication.startDragDistance()):
            self._wire_dragging = True
            if not isinstance(source, editing.WirePoint):
                self.scene().start_wire(source)

    def _wire_drag_target(self, source, point, origin):
        offset = self.mapToScene(point) - self.mapToScene(origin)
        return offset, self._pick_attachment(point, excluding_wire=source.wire_id)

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
        if self._wiring_action == "wire":
            if self.viewport().cursor().shape() not in (Qt.CursorShape.CrossCursor, Qt.CursorShape.BlankCursor):
                self.viewport().setCursor(Qt.CursorShape.CrossCursor)
            self.scene().preview_wire(self.mapToScene(point), self._snap_radius(), show_pin_cue=True)
            event.accept()
            return
        if self._wire_press is not None:
            self._start_wire_drag(point)
            source, origin = self._wire_press
            if self._wire_dragging and isinstance(source, editing.WirePoint):
                offset, target = self._wire_drag_target(source, point, origin)
                self.scene().preview_wire_drag(source, offset, target)
            else:
                self.scene().preview_wire(self.mapToScene(point), self._snap_radius())
            event.accept()
            return
        if self._preview_press is not None and not self._is_preview_click(point):
            self._preview_press = None
        if self.scene().wiring and not event.buttons():
            self.scene().preview_wire(self.mapToScene(point), self._snap_radius())
            event.accept()
            return
        if event.buttons() or self._space or self._placement_kind or self._wiring_action == "junction":
            self.scene().show_connection_cue()
        else:
            self.scene().preview_wire(self.mapToScene(point), show_pin_cue=True)
        super().mouseMoveEvent(event)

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
            self.scene().start_wire(source)
        self._wire_dragging = False

    def mouseDoubleClickEvent(self, event):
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
        if isinstance(self.scene().focusItem(), NetFlagNameEditor):
            super().keyPressEvent(event)
            return
        if event.key() == Qt.Key.Key_Space and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            if not event.isAutoRepeat() and self._wiring_action != "wire":
                scene = self.scene()
                if (self._pan is None and not (self._placement_kind or self._wiring_action or scene.wiring)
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
