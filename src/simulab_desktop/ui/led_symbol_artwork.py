"""@brief Share editable stock and legacy LED drawing geometry with the schematic."""

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QPen

from ..components.artwork import DEFAULT_SYMBOL_BODY_BOUNDS, SYMBOL_STROKE_MIN, SymbolPrimitive
from ..core.variants import LED_COLORS


LED_LENS_RADIUS = 20
LED_LENS_WIDTH = 2
LED_OFF_FILL = "#585858"
LED_OFF_STROKE = "#a8a8a8"
LED_LENS_UNLIT = LED_OFF_FILL
LED_LENS_DEFAULT = "#fa786f"
LED_HALO_SCALE = 1.3
SINGLE_LED_KINDS = frozenset({"led", *(f"led-{color}" for color in LED_COLORS)})
COMPACT_LED_WIDTH = 128
COMPACT_LED_HEIGHT = 78
COMPACT_LED_WIRE_Y = 49


def compact_led_artwork(color, *, lit_fill="") -> tuple[SymbolPrimitive, ...]:
    """@brief Build the conventional diode, two light arrows and leads as editable vector shapes.
    @param color Model color, supplied as a QColor or hexadecimal RGB string.
    @param lit_fill Optional RGB fill for a stock LED with active current.
    @return Ordered schematic primitives within the compact LED bounds.
    """
    ink = QColor(color)
    stroke = ink.name() if ink.isValid() else LED_LENS_DEFAULT

    def shape(kind, coordinates, *, color="", fill="", width=1.8, channel=""):
        points = tuple((x / COMPACT_LED_WIDTH, y / COMPACT_LED_HEIGHT) for x, y in coordinates)
        return SymbolPrimitive(kind, points, color, fill, width, channel)

    y = COMPACT_LED_WIRE_Y
    return (
        shape("line", ((0, y), (49, y))),
        shape("line", ((76, y), (COMPACT_LED_WIDTH, y))),
        shape("polygon", ((49, y - 12), (49, y + 12), (76, y)), color=stroke, fill=lit_fill,
              width=2, channel="LED"),
        shape("line", ((76, y - 13), (76, y + 13)), color=stroke, width=2, channel="LED"),
        *(shape("polyline", ((x, y - 17), (x + 10, y - 27), (x + 10, y - 22)), color=stroke, width=2, channel="LED")
          for x in (64, 74)),
        *(shape("line", ((x + 5, y - 27), (x + 10, y - 27)), color=stroke, width=2, channel="LED")
          for x in (64, 74)),
    )


def paint_addressable_pixels(painter, center: QPointF, values: dict) -> None:
    """@brief Draw up to four directly decoded pixel colors, with gray for off and unknown.
    @param painter Active Qt painter in symbol coordinates.
    @param center Center of the group of pixel indicators.
    @param values Genuine runtime projection with a comma-separated colors sample.
    """
    colors = values.get("colors")
    samples = colors.split(",", 4)[:4] if isinstance(colors, str) and colors else [""]
    painter.setPen(QPen(QColor(LED_OFF_STROKE), 1.5))
    for column, sample in enumerate(samples):
        color = QColor(sample)
        painter.setBrush(color if color.isValid() and color.value() else QColor(LED_OFF_FILL))
        x = center.x() + (column - (len(samples) - 1) / 2) * 12
        painter.drawEllipse(QPointF(x, center.y()), 5, 5)


def editable_led_lens(properties, width, height, *, body_bounds=None) -> tuple[SymbolPrimitive, ...]:
    """@brief Create the existing LED lens using ordinary editable geometry.
    @param properties Instance properties supplying the LED color.
    @param width Current symbol canvas width in schematic units.
    @param height Current symbol canvas height in schematic units.
    @param body_bounds Optional normalized bounds of the existing renderer body.
    @return Lens artwork, or an empty tuple when the body has no visible lens.
    """
    left, top, right, bottom = body_bounds or DEFAULT_SYMBOL_BODY_BOUNDS
    body_width, body_height = width * (right - left), height * (bottom - top)
    if body_height < 64 or body_width <= 0:
        return ()
    if body_width >= 120 and body_height >= 128:
        center_y, scale = max(85, body_height / 2 + 12), 1.0
    else:
        center_y = (body_height + 42) / 2
        scale = min(body_width / 130, (body_height - 52) / 100)
    center_x = width * left + body_width / 2
    center_y += height * top
    radius = LED_LENS_RADIUS * scale
    points = ((max(0, (center_x - radius) / width), max(0, (center_y - radius) / height)),
              (min(1, (center_x + radius) / width), min(1, (center_y + radius) / height)))
    color = QColor(properties.get("color", LED_LENS_DEFAULT))
    return (SymbolPrimitive("ellipse", points, color.name() if color.isValid() else LED_LENS_DEFAULT,
                            LED_LENS_UNLIT, max(SYMBOL_STROKE_MIN, LED_LENS_WIDTH * scale), channel="LED"),)
