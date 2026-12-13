"""@brief Group the existing N16R8 controller's terminals for schematic reading."""

from copy import deepcopy

from .artwork import SymbolPrimitive, encode_symbol_artwork


_WIDTH, _HEIGHT = 560, 760
_LEFT, _TOP, _RIGHT, _BOTTOM = 20, 40, 540, 720

# Pad numbers identify the same carrier terminals as the original symbol. Only
# their spacing along each edge changes to make room for the group captions.
_PIN_ROWS = {
    "1": 60, "2": 80, "3": 100,
    "4": 140, "5": 160,
    "6": 200, "7": 220, "8": 240,
    "9": 280, "10": 300, "11": 320,
    "12": 360, "13": 380, "14": 400, "15": 420,
    "16": 460, "17": 480, "18": 500, "19": 520,
    "20": 560, "21": 640, "22": 660,
    "44": 60, "42": 100, "43": 120,
    "41": 160, "40": 180, "39": 200, "38": 220,
    "37": 260, "36": 280, "35": 320,
    "34": 360, "33": 380, "32": 400,
    "31": 440, "30": 460, "29": 480,
    "28": 520, "27": 540, "26": 580, "25": 600,
    "24": 640, "23": 660,
}
_SERVICE_X = {"DEBUG": 160, "CONSOLE": 400}

# These suffixes describe the application shown in the reference schematic.
# Electrical types and GPIO names are taken from the established controller.
_PIN_ROLES = {
    "4": "UART1 TX", "5": "UART1 RX", "6": "UART2 TX", "7": "UART2 RX", "8": "RE-DE",
    "9": "BCLK", "10": "LRC", "11": "DIN", "12": "S0", "13": "S1", "14": "INT", "15": "S2",
    "16": "CS", "17": "MOSI", "18": "SCK", "19": "MISO", "20": "PWM",
    "42": "UART0 RX", "43": "UART0 TX", "41": "BZR", "38": "L-PWM",
    "37": "ENABLE", "36": "PWM", "35": "R-PWM", "30": "S3",
    "28": "SCL", "27": "SDA",
}
_LEFT_GROUPS = (
    ("DEBUG", "4", "5", 236), ("MODBUS", "6", "8", 236), ("I2S", "9", "11", 204),
    ("CD4067 MUX", "12", "15", 204), ("SPI / MICROSD", "16", "19", 214), ("PWM", "20", "20", 204),
)
_RIGHT_GROUPS = (
    ("PROGRAM UPLOAD", "42", "43", 302), ("PWM", "37", "36", 324),
    ("RESERVED FOR PSRAM", "34", "32", 335), ("I2C", "28", "27", 356), ("NATIVE USB", "26", "25", 346),
)


def _primitive(kind, *points, width=1.8, text=""):
    return SymbolPrimitive(kind, tuple((x / _WIDTH, y / _HEIGHT) for x, y in points), width=width, text=text)


def _group_artwork(groups, outside):
    """@brief Outline adjoining rows with the controller body as the outer edge."""
    for title, first, last, inside in groups:
        caption_left, caption_right = sorted((outside, inside))
        top, bottom = _PIN_ROWS[first] - 11, _PIN_ROWS[last] + 11
        yield _primitive("polyline", (outside, top), (inside, top), (inside, bottom), (outside, bottom), width=1.3)
        yield _primitive("text", (caption_left + 5, bottom + 4), (caption_right - 5, bottom + 15), text=title)


def _pin_layout(pin):
    if pin["id"] in _SERVICE_X:
        pin["edgePosition"] = _SERVICE_X[pin["id"]] * 100 / _WIDTH
        return
    pad = pin["padNumber"]
    pin["edgePosition"] = _PIN_ROWS[pad] * 100 / _HEIGHT
    if role := _PIN_ROLES.get(pad):
        gpio = pin["displayLabel"].split(maxsplit=1)[0]
        pin["displayLabel"] = f"{gpio} / {role}"


def grouped_n16r8_definition(base: dict) -> dict:
    """@brief Return a separately placed symbol with grouped N16R8 pins.
    @param base Original N16R8 catalog definition supplying model and physical pin identities.
    @return Independent definition for the functional-group schematic symbol.
    """
    definition = deepcopy(base)
    definition.update(
        name="YD-ESP32-S3-N16R8 (Grouped Pins)",
        description="YD-ESP32-S3 2022-V1.3 (V1120) with functional pin groups and 44 mapped carrier pads. "
                    "Role labels document the reference application. Firmware configures the GPIO functions.",
    )
    for pin in definition["pins"]:
        _pin_layout(pin)
    artwork = encode_symbol_artwork((
        _primitive("polyline", (190, _TOP), (190, 12), (370, 12), (370, _TOP)),
        *_group_artwork(_LEFT_GROUPS, _LEFT),
        *_group_artwork(_RIGHT_GROUPS, _RIGHT),
        _primitive("text", (220, 426), (340, 446), text="YD-ESP32-S3"),
        _primitive("text", (248, 456), (312, 472), text="N16R8"),
        _primitive("polyline", (120, _BOTTOM), (120, 686), (200, 686), (200, _BOTTOM)),
        _primitive("text", (142, 695), (178, 711), text="OTG"),
        _primitive("polyline", (360, _BOTTOM), (360, 686), (440, 686), (440, _BOTTOM)),
        _primitive("text", (382, 695), (418, 711), text="COM"),
    ))
    definition["symbol"].update(width=_WIDTH, height=_HEIGHT, leadLength=20,
                                bodyBounds=(_LEFT / _WIDTH, _TOP / _HEIGHT, _RIGHT / _WIDTH, _BOTTOM / _HEIGHT),
                                artwork=artwork)
    return definition
