"""@brief Draw compact circuit symbols with matching pin coordinates for the canvas."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF

from ..components.artwork import SymbolPrimitive, encode_symbol_artwork
from ..core.capacitors import CERAMIC_104_KIND
from ..core.inline_tools import SHORT_LINK_KIND, VOLTAGE_PROBE_KIND
from ..core.native_parts import RESISTOR_PRESETS
from ..core.schematic_style import ENLARGED_SYMBOL_SCALE, SCHEMATIC_STROKE_WIDTH
from ..core.variants import MAGNETIC_SWITCH, MOMENTARY_SWITCH, SWITCH_VARIANTS
from .led_symbol_artwork import (COMPACT_LED_HEIGHT, COMPACT_LED_WIDTH, COMPACT_LED_WIRE_Y, SINGLE_LED_KINDS,
                                 compact_led_artwork, paint_addressable_pixels)
from .symbol_artwork import paint_symbol_artwork
from .theme import canvas_colors, schematic_selection_color


@dataclass(frozen=True)
class SchematicLayout:
    """@brief Symbol size, pin locations, and optional mouse-operated push-button cap."""

    width: int
    height: int
    pins: dict[str, tuple[int, int]]
    actuator: tuple[int, int, int, int] | None = None


LATCHING_SWITCHES = SWITCH_VARIANTS - {MOMENTARY_SWITCH}
STOCK_RESISTOR_KINDS = RESISTOR_PRESETS | {"resistor", "resistor-rectangle", "resistor-zigzag"}
ENLARGED_TOOL_KINDS = frozenset({SHORT_LINK_KIND, VOLTAGE_PROBE_KIND, "test-pin", CERAMIC_104_KIND,
                                 "resistor-rectangle", "resistor-zigzag"})

_TWO_PIN_SWITCHES = {"switch-spst", "switch-toggle", MOMENTARY_SWITCH, MAGNETIC_SWITCH}
_RESISTOR_LAYOUT = SchematicLayout(84, 40, {"1": (0, 20), "2": (84, 20)})
# Retain the old single-pin fallback frame and terminal for existing projects.
_TEST_POINT_LAYOUT = SchematicLayout(174, 128, {"1": (0, 58)})
_LED_LAYOUT = SchematicLayout(COMPACT_LED_WIDTH, COMPACT_LED_HEIGHT, {
    "A": (0, COMPACT_LED_WIRE_Y), "K": (COMPACT_LED_WIDTH, COMPACT_LED_WIRE_Y),
})


def _pair(left: str, right: str, *, actuator=None) -> SchematicLayout:
    return SchematicLayout(166, 101, {left: (0, 59), right: (166, 59)}, actuator)


def _transfer(poles: int, *, relay=False, normally_open_only=False) -> SchematicLayout:
    width = 270 if relay else 202
    pins = {"COIL_POS": (0, 52), "COIL_NEG": (0, 110)} if relay else {}
    for pole in range(poles):
        y = (69 if relay else 65) + 67 * pole
        suffix = str(pole + 1) if poles > 1 else ""
        pins[f"COM{suffix}"] = (width if relay else 0, y + 29 if relay else y)
        pins[f"NO{suffix}"] = (width, y - 12)
        if not normally_open_only:
            pins[f"NC{suffix}"] = (width, y + 12)
    height = (151 if relay else 103) + 67 * (poles - 1)
    return SchematicLayout(width, height, pins)


_LAYOUTS = {
    **dict.fromkeys(SINGLE_LED_KINDS, _LED_LAYOUT),
    **dict.fromkeys(STOCK_RESISTOR_KINDS, _RESISTOR_LAYOUT),
    "test-pin": _TEST_POINT_LAYOUT,
    "switch-spst": _pair("1", "2"),
    "switch-toggle": _pair("1", "2"),
    MAGNETIC_SWITCH: SchematicLayout(118, 58, {"1": (0, 35), "2": (118, 35)}),
    MOMENTARY_SWITCH: _pair("1", "2", actuator=(56, 23, 54, 24)),
    "switch-spdt": _transfer(1),
    "switch-dpdt": _transfer(2),
    "relay-spdt": _transfer(1, relay=True),
    "relay-dpdt": _transfer(2, relay=True),
    "relay-spst-12v": _transfer(1, relay=True, normally_open_only=True),
    "relay": SchematicLayout(258, 128, {
        "VCC": (0, 41), "GND": (0, 67), "IN": (0, 95), "COM": (258, 102),
        "NO": (258, 56), "NC": (258, 80),
    }),
    "ws2812": SchematicLayout(144, 84, {
        "VDD": (0, 38), "DIN": (0, 66), "GND": (144, 38), "DOUT": (144, 66),
    }),
    "dc-supply": _pair("POS", "NEG"),
}


def schematic_layout(kind: str, pins: set[str]) -> SchematicLayout | None:
    """@brief Select a symbol when its terminal IDs match the supplied component.
    @param kind Stable registered component kind.
    @param pins Electrical terminal IDs of the component's definition.
    @return Matching scalable layout, or None for the host's general renderer.
    """
    layout = _LAYOUTS.get(kind)
    return layout if layout and pins == layout.pins.keys() else None


def switch_closed(component: dict, state: dict) -> bool:
    """@brief Prefer the running switch state over its saved initial position."""
    live = state.get("values", {}).get("pressed")
    return live if isinstance(live, bool) else component.get("properties", {}).get("pressed", False)


def _trace(painter: QPainter, *points):
    painter.drawPolyline(QPolygonF([QPointF(*point) for point in points]))


def _legend(painter, x, y, width, text, *, align=Qt.AlignmentFlag.AlignCenter, scale=1.0):
    painter.save()
    painter.setPen(QColor(canvas_colors()["muted"]))
    font = QFont("Consolas")
    font.setPointSizeF(8 * scale)
    painter.setFont(font)
    painter.drawText(QRectF(x, y, width, 18 * scale), align | Qt.AlignmentFlag.AlignVCenter, text)
    painter.restore()


def compact_resistor_artwork(kind: str, *, enlarged: bool = False) -> tuple[SymbolPrimitive, ...]:
    """@brief Build the stock resistor and its leads as editable vector shapes.
    @param kind Stock resistor kind selecting the zigzag or IEC rectangle.
    @param enlarged Fit a larger stock body between the existing lead endpoints.
    @return Normalized artwork ending at the layout's two electrical terminals.
    """
    layout = _RESISTOR_LAYOUT
    x1, y = layout.pins["1"]
    x2, _ = layout.pins["2"]
    half_height = 7 * ENLARGED_SYMBOL_SCALE if enlarged else 7
    lead = SCHEMATIC_STROKE_WIDTH if enlarged else 14
    left, right = x1 + lead, x2 - lead

    def shape(shape_kind, coordinates):
        points = tuple((x / layout.width, py / layout.height) for x, py in coordinates)
        return SymbolPrimitive(shape_kind, points)

    if kind == "resistor-rectangle":
        body = shape("rectangle", ((left, y - half_height), (right, y + half_height)))
    else:
        offsets = (0, 1, -1, 1, -1, 1, -1, 0)
        body = shape("polyline", ((left + (right - left) * index / 7, y + offset * half_height)
                                  for index, offset in enumerate(offsets)))
    return shape("line", ((x1, y), (left, y))), body, shape("line", ((right, y), (x2, y)))


def enlarge_inline_artwork(kind: str, artwork: tuple) -> tuple:
    """@brief Enlarge a stock toolbox symbol inside its unchanged terminal frame.
    @param kind Stock part kind.
    @param artwork Normalized symbols from the installed catalog.
    @return Detached artwork with stationary wiring endpoints.
    """
    def scale_point(x, y):
        scale = ENLARGED_SYMBOL_SCALE
        if kind == VOLTAGE_PROBE_KIND:
            return .5 + (x - .5) * scale, 1 + (y - 1) * scale
        if kind == SHORT_LINK_KIND:
            return .5 + (x - .5) * min(scale, 1.4) if y != .5 else x, .5 + (y - .5) * scale
        return .5 + (x - .5) * scale, y if y in (0, 1) else .5 + (y - .5) * scale

    return tuple({**shape, "points": tuple(scale_point(*point) for point in shape["points"])} for shape in artwork)


def test_point_bounds(layout: SchematicLayout, *, scale: float, show_pin_labels: bool = False) -> QRectF:
    """@brief Bound the test-point glyph independently of its original rotation frame.
    @param layout The matched terminal layout.
    @param scale Drawing multiplier about the fixed connection point.
    @param show_pin_labels Include the optional terminal label below the glyph.
    @return Rectangle around the un-stroked glyph and optional label.
    """
    x, y = layout.pins["1"]
    radius = 6 * scale
    bounds = QRectF(x, y - radius, 25 * scale, 2 * radius)
    return bounds.united(QRectF(x + 4, y + 4, 20 * scale, 18 * scale)) if show_pin_labels else bounds


def _test_point(painter, layout, scale):
    bounds = test_point_bounds(layout, scale=scale)
    radius = bounds.height() / 2
    center = QPointF(bounds.right() - radius, bounds.center().y())
    painter.drawLine(QLineF(bounds.left(), center.y(), center.x() - radius, center.y()))
    painter.drawEllipse(center, radius, radius)


def _blade(painter, pivot, end, closed):
    painter.save()
    painter.setPen(QPen(QColor(canvas_colors()["on"]) if closed else painter.pen().color(), 2.2))
    painter.drawLine(QLineF(pivot[0] + 4, pivot[1], end[0] - 4, end[1]))
    painter.restore()


def _two_pin_switch(painter, layout, kind, pressed, *, transparent_body):
    left, right = layout.width / 2 - 35, layout.width / 2 + 35
    y = layout.pins["1"][1]
    if kind == MAGNETIC_SWITCH:
        painter.save()
        painter.setPen(QPen(QColor(canvas_colors()["muted"]), 1.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(left - 9, y - 23, right - left + 18, 37), 12, 12)
        painter.restore()
    _trace(painter, (0, y), (left - 4, y))
    _trace(painter, (right + 4, y), (layout.width, y))
    for x in (left, right):
        painter.drawEllipse(QPointF(x, y), 4, 4)
    _blade(painter, (left, y), (right, y if pressed else y - 15), pressed)
    if layout.actuator:
        x, top, width, height = layout.actuator
        rect = QRectF(x, top + 3, width, height - 8)
        if transparent_body:
            if pressed:
                pen = painter.pen()
                pen.setColor(QColor(canvas_colors()["on"]))
                painter.setPen(pen)
        else:
            fill = QColor(canvas_colors()["on"]) if pressed else painter.pen().color()
            fill.setAlpha(52)
            painter.setBrush(fill)
        painter.drawRoundedRect(rect, 4, 4)
        _legend(painter, x, rect.y(), width, "HOLD")
    elif kind == "switch-toggle":
        _trace(painter, (left + 21, y + 20), (right - 21, y + 20))
        handle_x = right - 25 if pressed else left + 25
        painter.drawEllipse(QPointF(handle_x, y + 20), 3, 3)


def _coil(painter, layout, voltage, *, show_value, show_pin_labels):
    x = 50
    top = layout.pins["COIL_POS"][1]
    bottom = layout.pins["COIL_NEG"][1]
    painter.drawLine(QLineF(0, top, x, top))
    painter.drawLine(QLineF(0, bottom, x, bottom))
    coil = QPainterPath(QPointF(x, top))
    for y in range(top, bottom, 14):
        end = min(y + 14, bottom)
        coil.cubicTo(x + 19, y, x + 19, end, x, end)
    painter.drawPath(coil)
    for rail_x in (71, 76):
        painter.drawLine(QLineF(rail_x, top - 5, rail_x, bottom + 5))
    if show_pin_labels:
        _legend(painter, 5, top - 18, 45, "COIL+")
        _legend(painter, 5, bottom + 1, 45, "COIL−")
    if show_value:
        _legend(painter, 52, bottom + 1, 53, f"{voltage:g} V")


def _contacts(painter, layout, *, energized, right_common, show_pin_labels, driver=False):
    common_pins = [name for name in layout.pins if name.startswith("COM")]
    pivot_x = layout.width - 121 if right_common else 63
    throw_x = layout.width - 63
    pivots = []
    for common in common_pins:
        suffix = common[3:]
        no, nc = f"NO{suffix}", f"NC{suffix}"
        y = layout.pins[no][1] + 12
        pivots.append(y)
        com_x, com_y = layout.pins[common]
        if right_common:
            _trace(painter, (pivot_x, y + 4), (pivot_x, com_y), (com_x, com_y))
            if show_pin_labels:
                _legend(painter, layout.width - 49, com_y + 1, 42, common)
        else:
            _trace(painter, (com_x, com_y), (pivot_x - 4, y))
            if show_pin_labels:
                _legend(painter, 6, y + 1, 46, common)
        painter.drawEllipse(QPointF(pivot_x, y), 4, 4)
        for target in (no, nc):
            if target not in layout.pins:
                continue
            tx, ty = layout.pins[target]
            _trace(painter, (throw_x + 4, ty), (tx, ty))
            painter.drawEllipse(QPointF(throw_x, ty), 4, 4)
            if show_pin_labels:
                _legend(painter, layout.width - 53, ty - 18, 46, target)
        selected = no if energized else nc
        terminal = layout.pins.get(selected)
        _blade(painter, (pivot_x, y), (throw_x, terminal[1] if terminal else y - 1), terminal is not None)

    arm_x = (pivot_x + throw_x) / 2 - 4
    painter.save()
    painter.setPen(QPen(QColor(canvas_colors()["muted"]), 1, Qt.PenStyle.DashLine))
    if len(pivots) == 2:
        painter.drawLine(QLineF(arm_x, pivots[0] + 5, arm_x, pivots[1] - 5))
    if right_common and not driver:
        painter.drawLine(QLineF(81, pivots[0], pivot_x - 8, pivots[0]))
    painter.restore()


def _relay_module(painter, layout, energized, *, show_value, show_pin_labels):
    left = 57
    box = QRectF(left, 33, 63, 71)
    painter.drawRoundedRect(box, 4, 4)
    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, "5 V\ndriver" if show_value else "Driver")
    for pin in ("VCC", "GND", "IN"):
        x, y = layout.pins[pin]
        painter.drawLine(QLineF(x, y, left, y))
        if show_pin_labels:
            _legend(painter, 2, y - 18, 47, pin)
    _contacts(painter, layout, energized=energized, right_common=True, show_pin_labels=show_pin_labels, driver=True)


def _addressable_led(painter, layout, values, *, show_pin_labels):
    vdd, din = (layout.pins[pin][1] for pin in ("VDD", "DIN"))
    box = QRectF(layout.width / 2 - 27, vdd - 12, 54, din - vdd + 24)
    painter.drawRoundedRect(box, 5, 5)
    for pin, (x, y) in layout.pins.items():
        edge = box.left() if x == 0 else box.right()
        painter.drawLine(QLineF(x, y, edge, y))
        if show_pin_labels:
            _legend(painter, min(x, edge), y - 17, abs(x - edge), pin)
    paint_addressable_pixels(painter, box.center(), values)


def paint_schematic(painter: QPainter, layout: SchematicLayout, component: dict, state: dict,
                    *, lit=False, selected=False, show_captions=True, show_pin_labels=True, symbol_ink=None,
                    transparent_body: bool = False, enlarged_tool: bool = False):
    """@brief Paint schematic artwork using runtime state without modifying document data.
    @param painter Painter with the component's local coordinate transform.
    @param layout Matched schematic layout with all electrical terminals.
    @param component Current component instance including label/properties.
    @param state Most recent runtime state for this component.
    @param lit Electrical LED conduction from runtime projection.
    @param selected Highlight the symbol geometry in the canvas selection color.
    @param show_captions Include built-in reference and value text for detached previews.
    @param show_pin_labels Include terminal identifiers without affecting the terminals.
    @param symbol_ink Optional profile color for the compact symbol's strokes.
    @param transparent_body Keep body backgrounds transparent over the schematic page.
    @param enlarged_tool Use the larger stock toolbox symbol without moving its terminals.
    """
    painter.save()
    colors = canvas_colors()
    kind = component["kind"]
    resistor = kind in STOCK_RESISTOR_KINDS
    selection_ink = schematic_selection_color() if selected else None
    scale = ENLARGED_SYMBOL_SCALE if enlarged_tool else 1.0
    stroke_width = SCHEMATIC_STROKE_WIDTH if enlarged_tool else None
    painter.setBrush(Qt.BrushStyle.NoBrush)
    ink = selection_ink or symbol_ink or QColor(colors["ink"])
    painter.setPen(QPen(ink, stroke_width or 1.8))
    painter.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
    if show_captions and not resistor:
        label = painter.fontMetrics().elidedText(component["label"], Qt.TextElideMode.ElideRight, layout.width - 8)
        painter.drawText(QRectF(4, 3, layout.width - 8, 18), Qt.AlignmentFlag.AlignCenter, label)
    props = component.get("properties", {})
    values = state.get("values", {})
    center, y = layout.width / 2, 59
    if kind in SINGLE_LED_KINDS:
        y = layout.pins["A"][1]
        color = QColor(props.get("color", "#ef6461"))
        geometry = compact_led_artwork(color)
        artwork = encode_symbol_artwork(geometry)
        paint_symbol_artwork(painter, QRectF(0, 0, layout.width, layout.height), artwork, painter.pen().color(),
                             led_lit=lit, selection_ink=selection_ink, transparent_body=transparent_body)
        if show_pin_labels:
            _legend(painter, 4, y + 5, 20, "A")
            _legend(painter, layout.width - 24, y + 5, 20, "K")
    elif kind == "ws2812":
        _addressable_led(painter, layout, values, show_pin_labels=show_pin_labels)
    elif resistor:
        artwork = encode_symbol_artwork(compact_resistor_artwork(kind, enlarged=enlarged_tool))
        paint_symbol_artwork(painter, QRectF(0, 0, layout.width, layout.height), artwork, painter.pen().color(),
                             transparent_body=transparent_body, stroke_width=stroke_width)
    elif kind == "test-pin":
        _test_point(painter, layout, scale)
    elif kind in _TWO_PIN_SWITCHES:
        _two_pin_switch(painter, layout, kind, switch_closed(component, state), transparent_body=transparent_body)
    elif kind in LATCHING_SWITCHES:
        _contacts(painter, layout, energized=switch_closed(component, state), right_common=False,
                  show_pin_labels=show_pin_labels)
    elif kind.startswith("relay-"):
        _coil(painter, layout, props.get("ratedVoltage", 12 if kind == "relay-spst-12v" else 5),
              show_value=show_captions, show_pin_labels=show_pin_labels)
        _contacts(painter, layout, energized=values.get("energized", False), right_common=True,
                  show_pin_labels=show_pin_labels)
    elif kind == "relay":
        _relay_module(painter, layout, values.get("energized", False),
                      show_value=show_captions, show_pin_labels=show_pin_labels)
    elif kind == "dc-supply":
        painter.drawEllipse(QPointF(center, y), 18, 18)
        painter.drawLine(QLineF(0, y, center - 18, y))
        painter.drawLine(QLineF(center + 18, y, layout.width, y))
        painter.drawText(QRectF(center - 17, y - 10, 34, 20), Qt.AlignmentFlag.AlignCenter, "+  −")
        if show_captions:
            _legend(painter, 0, 80, layout.width, f"{props.get('voltage', 12):g} V DC")
    if show_pin_labels and (resistor or kind in _TWO_PIN_SWITCHES or kind in ("dc-supply", "test-pin")):
        for pin, (x, y) in layout.pins.items():
            width = 20 * scale
            _legend(painter, 4 if x == 0 else layout.width - 4 - width, y + 4, width, pin, scale=scale)
    painter.restore()
