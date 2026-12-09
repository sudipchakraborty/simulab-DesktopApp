"""@brief ZS-042 component-side artwork and DS3231 terminal mapping."""

from .artwork import SymbolPrimitive, encode_symbol_artwork
from .design import SYMBOL_UNITS_PER_MM


DS3231_MODULE_KIND = "ds3231-module"
_BODY_WIDTH_MM = 38
_BODY_HEIGHT_MM = 22
_HEADER_PROJECTION_MM = 6
_FULL_WIDTH_MM = _BODY_WIDTH_MM + _HEADER_PROJECTION_MM
_PITCH_MM = 2.54
_LEFT = ("32K", "SQW", "SCL", "SDA", "VCC", "GND")
_RIGHT = ("SCL", "SDA", "VCC", "GND")

# The published outline sets the envelope. Feature offsets below are artwork
# references from the UNAM component-side photo, not a carrier drill drawing.
_LEFT_Y_MM = tuple(5.12 + i * _PITCH_MM for i in range(len(_LEFT)))
_RIGHT_Y_MM = tuple(7.27 + i * _PITCH_MM for i in range(len(_RIGHT)))
_RIGHT_X_MM = 36.81
_SILK = "#d6e8ee"
_METAL = "#b1b9b9"
_TRACE = "#246889"


def _point(x, y):
    return (x + _HEADER_PROJECTION_MM) / _FULL_WIDTH_MM, y / _BODY_HEIGHT_MM


def _shape(kind, points, stroke, fill="", *, width=1.4, text=""):
    return SymbolPrimitive(kind, tuple(_point(*point) for point in points), stroke, fill, width, text=text)


def _box(x1, y1, x2, y2, stroke, fill="", *, width=1.4):
    return _shape("rectangle", ((x1, y1), (x2, y2)), stroke, fill, width=width)


def _circle(x, y, radius, stroke, fill="", *, width=1.4):
    return _shape("ellipse", ((x - radius, y - radius), (x + radius, y + radius)), stroke, fill, width=width)


def _mark(text, x1, y1, x2, y2, color=_SILK):
    return _shape("text", ((x1, y1), (x2, y2)), color, text=text)


def _chip(text, x, y, width, height, leads, pitch):
    start = x + (width - (leads - 1) * pitch) / 2
    pins = []
    for index in range(leads):
        lead = start + index * pitch
        pins.extend((_box(lead - .21, y - 1.95, lead + .21, y, _METAL, "#888f91"),
                     _box(lead - .21, y + height, lead + .21, y + height + 1.6, _METAL, "#888f91")))
    return (*pins, _box(x, y, x + width, y + height, "#697984", "#252c31"),
            _circle(x + .75, y + .8, .22, "#8a9599", "#788385"),
            _mark(text, x + 1.4, y + 1.4, x + width - .7, y + height - .7, "#c1cbce"))


def _artwork():
    outline = ((0, 1.65), (.23, .83), (.83, .23), (1.65, 0), (36.5, 0), (37.12, .82),
               (38, 1.32), (38, 20.72), (37.13, 21.26), (36.45, 22), (1.65, 22),
               (.83, 21.77), (.23, 21.17), (0, 20.35))
    shapes = [_shape("polygon", outline, "#4182a2", "#125575", width=2)]
    traces = (
        ((2.5, 15.28), (9.4, 15.28), (11.1, 13.45), (16.4, 13.45)),
        ((2.6, 17.82), (10.05, 17.82), (11.0, 18.75), (16.4, 18.75)),
        ((6.5, 6.4), (8.1, 4.95), (9.7, 4.95), (10.6, 3.4)),
        ((15.5, 14.0), (17.4, 15.2), (24.9, 15.2), (27.2, 13.0), (27.2, 2.9), (26.0, 1.9)),
        ((21.8, 18.65), (26.75, 18.65), (29.85, 15.6), (34.7, 15.6)),
        ((22.4, 19.55), (27.25, 19.55), (30.25, 16.7), (34.5, 16.7)),
    )
    shapes.extend(_shape("polyline", trace, _TRACE, width=2.3) for trace in traces)
    for x, y in ((8.45, 2.05), (34.0, 2.12), (8.45, 19.94)):
        shapes.append(_circle(x, y, 1.12, "#a3b5bb", "#283740", width=2.3))

    shapes.append(_box(-.55, 3.75, 2.3, 19.22, "#61747e", "#23282d", width=1.9))
    for y in _LEFT_Y_MM:
        shapes.extend((_box(-5.99, y - .27, .13, y + .27, _METAL, "#969fa3"),
                       _box(.84, y - .51, 2.05, y + .51, "#9aa8aa", "#56616a")))
    for index, y in enumerate(_RIGHT_Y_MM):
        if index == 0:
            shapes.append(_box(_RIGHT_X_MM - .76, y - .77, _RIGHT_X_MM + .76, y + .77,
                               _METAL, "#798d98"))
        shapes.append(_circle(_RIGHT_X_MM, y, .68, _METAL, "#263642", width=2))

    shapes.extend(_chip("DS3231SN", 16.35, 3.45, 10.65, 7.6, 8, 1.27))
    shapes.extend(_chip("AT24C32", 16.6, 16.0, 5.4, 4.02, 4, 1.27))
    shapes.extend((_mark("POWER", 10.6, .5, 15.6, 1.85),
                   _mark("ZS-042", 22.4, 15.55, 29.3, 17.15)))

    for y, color in ((3.4, "#dedcb8"), (5.96, "#30343a"), (8.48, "#b69e6b"), (10.94, "#b69e6b")):
        shapes.extend((_box(11.2, y - .65, 14.65, y + .65, _SILK, "#24516b"),
                       _box(11.62, y - .47, 14.23, y + .47, _METAL, color)))
    for y in (14.15, 18.0):
        shapes.extend((_box(11.4, y - 1.51, 14.65, y + 1.51, _SILK, "#254a60"),
                       _box(12.03, y - 1.15, 14.04, y + 1.15, _METAL, "#2e3339"),
                       _mark("472", 12.2, y - .38, 13.85, y + .38, "#a6b0b6")))
    shapes.extend((_box(28.85, 3.67, 30.46, 9.02, _SILK, "#244153"),
                   _box(29.15, 4.73, 30.17, 7.94, _METAL, "#a04c2f"),
                   _box(31.05, 3.95, 34.5, 5.52, _SILK, "#274d65"),
                   _mark("201", 31.52, 4.18, 34.2, 5.27, "#c0cbd0")))
    for index, x in enumerate((28.4, 30.48, 32.56)):
        shapes.extend((_box(x - .38, 17.8, x + .38, 19, _METAL, "#9daad0"),
                       _box(x - .38, 19.28, x + .38, 20.37, _METAL, "#9daad0"),
                       _mark(f"A{index}", x - .72, 20.64, x + .83, 21.63)))
    return encode_symbol_artwork(tuple(shapes))


def ds3231_module_definition(model: dict) -> dict:
    """@brief Build the ZS-042 catalogue entry at its published board dimensions.
    @param model Registered DS3231 model definition supplying terminal types and defaults.
    @return Independent artwork, connector positions and model aliases for the module.
    """
    model_pins = {pin["id"]: pin for pin in model["pins"]}
    primary = [{**model_pins[pin], "side": "left", "pinPoint": _point(-_HEADER_PROJECTION_MM, y),
                "pinInnerPoint": _point(1.51, y)} for pin, y in zip(_LEFT, _LEFT_Y_MM, strict=True)]
    passthrough = [{**model_pins[pin], "id": f"{pin}2", "enginePinId": pin, "side": "right",
                    "pinPoint": _point(_RIGHT_X_MM, y), "pinInnerPoint": _point(_RIGHT_X_MM, y)}
                   for pin, y in zip(_RIGHT, _RIGHT_Y_MM, strict=True)]
    return {
        "name": "DS3231 Module",
        "category": "Module",
        "description": "ZS-042 board, 38 × 22 mm. The 2.54 mm main header projects 6 mm. "
                       "The four pass-through pads share the matching I²C and supply connections. "
                       "Simulation uses the DS3231 RTC model. The on-board EEPROM and charging circuit are artwork only.",
        "engineKind": "ds3231",
        "pins": primary + passthrough,
        "internalNets": [(pin, f"{pin}2") for pin in _RIGHT],
        "defaultProperties": dict(model["defaultProperties"]),
        "symbol": {"shape": "none", "width": _FULL_WIDTH_MM * SYMBOL_UNITS_PER_MM,
                   "height": _BODY_HEIGHT_MM * SYMBOL_UNITS_PER_MM, "leadLength": 0,
                   "artwork": _artwork()},
    }
