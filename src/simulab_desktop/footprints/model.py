"""@brief Immutable package and pin-to-pad geometry, independent of any component catalogue."""

from collections.abc import Iterable
from dataclasses import dataclass
import re


_PACKAGE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_ .+()-]{0,79}")
_DEVICE_NAME = re.compile(r"(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])", re.IGNORECASE)
_PIN_ID = re.compile(r"[A-Za-z0-9_.-]{1,100}")
_PAD_NUMBER = re.compile(r"[A-Za-z0-9_.+-]{1,32}")
_KINDS = ("through_hole", "smd", "mounting_hole")
_SHAPES = ("circle", "rect", "oval", "roundrect")
_MAX_PADS = 512
_MAX_MM = 1000
_DECIMAL_PLACES = 6
_MIN_MM = 10 ** -_DECIMAL_PLACES


@dataclass(frozen=True)
class Pad:
    """@brief One electrical pad or round non-plated hole relative to the footprint origin.

    @param number Physical pad identifier, empty for mounting holes.
    @param pin_id Optional logical pin identifier, independent of the pad number.
    @param kind through_hole, smd or mounting_hole.
    @param shape circle, rect, oval or roundrect. Mounting holes are round.
    @param x Horizontal pad centre in mm, increasing to the right.
    @param y Vertical pad centre in mm, increasing down from the origin.
    @param width Copper width or non-plated hole width in mm.
    @param height Copper height or non-plated hole height in mm.
    @param drill Round drill diameter in mm. Set to zero for SMD.
    @param rotation Counter-clockwise rotation in degrees as viewed from the front.
    @param corner_ratio Rounded rectangle radius relative to the smaller copper dimension.
    """

    number: str = ""
    pin_id: str = ""
    kind: str = "through_hole"
    shape: str = "circle"
    x: float = 0
    y: float = 0
    width: float = 1.8
    height: float = 1.8
    drill: float = 0.9
    rotation: float = 0
    corner_ratio: float = 0.25


@dataclass(frozen=True)
class Footprint:
    """@brief Physical package geometry and logical pin bindings.

    @param name Cross-platform footprint library name.
    @param component_kind Stable ID supplied by the host component catalogue.
    @param pads Physical objects in editor order.
    @param description Optional plain-text package description.
    @param body_width Width of the rectangular body centred on the origin, or zero.
    @param body_height Height of the rectangular body centred on the origin, or zero.
    @param body_line_width Fabrication outline stroke width in millimetres.
    """

    name: str
    component_kind: str
    pads: tuple[Pad, ...] = ()
    description: str = ""
    body_width: float = 0
    body_height: float = 0
    body_line_width: float = 0.1


def _in_range(value: float, minimum: float, maximum: float) -> bool:
    return type(value) in (int, float) and minimum <= value <= maximum


def _matches(pattern: re.Pattern[str], value: str) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _pad_issues(pad: Pad, pin_ids: set[str] | None, numbers: set[str]) -> list[str]:
    if not isinstance(pad, Pad):
        return ["expected a pad object."]
    issues = []
    if pad.kind not in _KINDS:
        issues.append("choose through-hole, surface-mount or mounting hole.")
    if pad.shape not in _SHAPES:
        issues.append("choose a circular, rectangular, oval or rounded rectangle shape.")
    if not _in_range(pad.corner_ratio, 0.001, 0.5):
        issues.append("corner ratio must be between 0.001 and 0.5.")
    if pad.kind == "mounting_hole":
        if pad.number != "" or pad.pin_id != "":
            issues.append("mounting holes must have an empty number and pin.")
    else:
        if not _matches(_PAD_NUMBER, pad.number):
            issues.append("enter a pad number using letters, digits, underscores, dots, plus or minus.")
        elif pad.number in numbers:
            issues.append(f"duplicate pad number {pad.number}.")
        else:
            numbers.add(pad.number)
        if pad.pin_id != "" and (
            not _matches(_PIN_ID, pad.pin_id) or (pin_ids is not None and pad.pin_id not in pin_ids)
        ):
            issues.append(f"unknown pin '{pad.pin_id}'.")

    for label, value, limit in (("X coordinate", pad.x, _MAX_MM), ("Y coordinate", pad.y, _MAX_MM),
                                ("rotation", pad.rotation, 360)):
        if not _in_range(value, -limit, limit):
            issues.append(f"{label} must be between {-limit} and {limit}.")
    width_valid = _in_range(pad.width, _MIN_MM, _MAX_MM)
    height_valid = _in_range(pad.height, _MIN_MM, _MAX_MM)
    if not width_valid or not height_valid:
        issues.append(f"width and height must be between {_MIN_MM:g} and {_MAX_MM} mm.")
    elif pad.shape == "circle" and pad.width != pad.height:
        issues.append("circular pads must have equal width and height.")

    if pad.kind == "smd":
        if not _in_range(pad.drill, 0, 0):
            issues.append("surface-mount pads must have a drill diameter of 0 mm.")
    elif not _in_range(pad.drill, _MIN_MM, _MAX_MM):
        issues.append(f"drill diameter must be between {_MIN_MM:g} and {_MAX_MM} mm.")
    elif width_valid and height_valid:
        if pad.kind == "mounting_hole" and (pad.shape != "circle" or pad.drill != pad.width or pad.drill != pad.height):
            issues.append("mounting holes must be circular with width and height equal to the drill diameter.")
        if pad.kind == "through_hole" and round(pad.drill, _DECIMAL_PLACES) >= round(min(pad.width, pad.height), _DECIMAL_PLACES):
            issues.append("the plated drill must be smaller than both pad dimensions.")
    return issues


def validate_footprint(footprint: Footprint, pin_ids: Iterable[str] | None = None) -> list[str]:
    """@brief Report geometry and binding errors before saving or exporting.

    @param footprint Package to validate. At least one pad or hole is required.
    @param pin_ids Optional collection of available logical pin IDs. Empty mappings are allowed.
    @return User-facing problem descriptions. An empty list indicates valid input.
    """
    if not isinstance(footprint, Footprint):
        return ["Expected a footprint object."]
    issues = []
    name = footprint.name
    if (not _matches(_PACKAGE_NAME, name) or name.endswith((".", " "))
            or _DEVICE_NAME.fullmatch(name.partition(".")[0].rstrip())):
        issues.append("Enter a footprint name using letters, digits, spaces or _ . + ( ) -.")
    if not _matches(_PIN_ID, footprint.component_kind):
        issues.append("Choose a valid component kind.")
    description = footprint.description
    if not isinstance(description, str) or len(description) > 500 or (description and not description.isprintable()):
        issues.append("The description must be one line of at most 500 printable characters.")
    width, height = footprint.body_width, footprint.body_height
    no_body = _in_range(width, 0, 0) and _in_range(height, 0, 0)
    if not no_body and not (_in_range(width, 2 * _MIN_MM, _MAX_MM) and _in_range(height, 2 * _MIN_MM, _MAX_MM)):
        issues.append(f"Enter both body dimensions (up to {_MAX_MM} mm), or set both to 0 for no body.")
    if not _in_range(footprint.body_line_width, 0.01, 5):
        issues.append("Body outline line width must be between 0.01 and 5 mm.")
    if not isinstance(footprint.pads, tuple) or not 1 <= len(footprint.pads) <= _MAX_PADS:
        return issues + [f"Enter between 1 and {_MAX_PADS} pads or mounting holes."]

    available_pins = None if pin_ids is None else set(pin_ids)
    numbers: set[str] = set()
    centres: dict[tuple[float, float], int] = {}
    for row, pad in enumerate(footprint.pads, start=1):
        issues.extend(f"Row {row}: {issue}" for issue in _pad_issues(pad, available_pins, numbers))
        if (isinstance(pad, Pad) and _in_range(pad.x, -_MAX_MM, _MAX_MM)
                and _in_range(pad.y, -_MAX_MM, _MAX_MM)):
            # Distinct coordinates can coincide once formatted as KiCad millimetres.
            centre = (round(pad.x, _DECIMAL_PLACES), round(pad.y, _DECIMAL_PLACES))
            first_row = centres.setdefault(centre, row)
            if first_row != row:
                issues.append(f"Row {row}: pad or mounting hole has the same centre as row {first_row}.")
    return issues
