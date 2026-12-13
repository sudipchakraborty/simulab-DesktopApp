"""@brief Validate native schematic drawings independently of Qt and the netlist."""
from __future__ import annotations

from collections.abc import Mapping
from math import isclose
import re
from types import MappingProxyType


DRAWING_KINDS = ("rectangle", "polygon", "circle", "line", "text")
DRAWING_LINE_STYLES = ("solid", "dashed", "dotted")
DRAWING_LINE_WIDTH_RANGE = (0.5, 20)
DRAWING_FONT_SIZE_RANGE = (6, 144)
MAX_DRAWINGS = 2000
MAX_DRAWING_POINTS = 256
MAX_DRAWING_TEXT = 500
DRAWING_COORDINATE_LIMIT = 100_000
DEFAULT_DRAWING_STYLE = MappingProxyType({
    "strokeColor": "#596f85", "fillColor": "#a8bad0", "filled": False,
    "lineWidth": 1.5, "lineStyle": "solid", "fontSize": 12,
})

_IDENTIFIER = re.compile(r"[\w.-]{1,100}", re.ASCII)
_RGB_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
_COORDINATE_RANGE = (-DRAWING_COORDINATE_LIMIT, DRAWING_COORDINATE_LIMIT)


def _bounded_number(value, bounds, field):
    minimum, maximum = bounds
    if type(value) not in (int, float) or not minimum <= value <= maximum:
        raise ValueError(f"{field} must be between {minimum:g} and {maximum:g}.")
    return value


def normalize_drawing_style(style: Mapping | None = None) -> dict:
    """@brief Validate graphic style overrides and return a detached style.
    @param style Optional loaded profile settings or drawing-specific overrides.
    @return Fully specified colors, stroke, fill, and font size.
    """
    if style is not None and not isinstance(style, Mapping):
        raise ValueError("Drawing style must be an object.")
    source = {**DEFAULT_DRAWING_STYLE, **(style or {})}
    result = {}
    for key, name in (("strokeColor", "Drawing color"), ("fillColor", "Fill color")):
        value = source[key]
        if not isinstance(value, str) or _RGB_COLOR.fullmatch(value) is None:
            raise ValueError(f"{name} must use #RRGGBB.")
        result[key] = value.lower()
    filled, line_style = source["filled"], source["lineStyle"]
    if type(filled) is not bool:
        raise ValueError("Drawing fill state must be true or false.")
    if line_style not in DRAWING_LINE_STYLES:
        raise ValueError("Drawing line style must be solid, dashed, or dotted.")
    return {
        **result, "filled": filled, "lineStyle": line_style,
        "lineWidth": _bounded_number(source["lineWidth"], DRAWING_LINE_WIDTH_RANGE, "Line width"),
        "fontSize": _bounded_number(source["fontSize"], DRAWING_FONT_SIZE_RANGE, "Text size"),
    }


def _drawing_id(value, field):
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise ValueError(f"Invalid {field}.")
    return value


def _drawing_points(value, kind) -> list[list]:
    if not isinstance(value, (tuple, list)):
        raise ValueError("Drawing points must be an array.")
    if kind == "polygon":
        if not 3 <= len(value) <= MAX_DRAWING_POINTS:
            raise ValueError(f"A polygon requires 3 to {MAX_DRAWING_POINTS} vertices.")
    elif len(value) != (1 if kind == "text" else 2):
        raise ValueError(f"Invalid point count for {kind}.")
    points = []
    for point in value:
        if not isinstance(point, (tuple, list)) or len(point) != 2:
            raise ValueError("Each drawing point requires x and y coordinates.")
        points.append([_bounded_number(coord, _COORDINATE_RANGE, "Drawing coordinate") for coord in point])
    if kind == "polygon" and len({tuple(point) for point in points}) < 3:
        raise ValueError("A polygon requires three distinct vertices.")
    if kind in ("rectangle", "circle"):
        (x1, y1), (x2, y2) = points
        width, height = abs(x2 - x1), abs(y2 - y1)
        if width == 0 or height == 0:
            raise ValueError(f"A {kind} requires positive width and height.")
        if kind == "circle" and not isclose(width, height, abs_tol=1e-8):
            raise ValueError("A circle requires square bounds.")
    if kind == "line" and points[0] == points[1]:
        raise ValueError("A line requires distinct endpoints.")
    return points


def normalize_schematic_drawing(raw: Mapping, *, sheet_ids: set[str] | None = None) -> dict:
    """@brief Sanitize a sheet-local annotation from a file or canvas edit.
    @param raw Drawing with a stable ID, a kind, points, and optional style values.
    @param sheet_ids Optional valid sheet IDs for checking a drawing's membership.
    @return Detached drawing record in the native workspace format.
    """
    if not isinstance(raw, Mapping) or raw.get("kind") not in DRAWING_KINDS:
        raise ValueError("Invalid schematic drawing kind.")
    kind = raw["kind"]
    identity = _drawing_id(raw.get("id"), "drawing ID")
    parsed = {
        "id": identity, "kind": kind, "points": _drawing_points(raw.get("points"), kind),
        "style": normalize_drawing_style(raw.get("style")),
    }
    if "sheetId" in raw:
        sheet_id = _drawing_id(raw["sheetId"], "drawing sheet ID")
        if sheet_ids is not None and sheet_id not in sheet_ids:
            raise ValueError(f"Drawing '{identity}' refers to an unknown sheet.")
        parsed["sheetId"] = sheet_id
    if kind == "text":
        text = raw.get("text")
        if (not isinstance(text, str) or not 1 <= len(text) <= MAX_DRAWING_TEXT or not text.strip()
                or any((ord(char) < 32 and char not in "\n\t") or 0xD800 <= ord(char) <= 0xDFFF for char in text)):
            raise ValueError(f"Enter valid drawing text of 1 to {MAX_DRAWING_TEXT} characters.")
        parsed["text"] = text
    return parsed


def normalize_schematic_drawings(value, *, sheet_ids: set[str]) -> list[dict]:
    """@brief Validate a native workspace's drawings and their independent identities.
    @param value Drawing records loaded from the workspace.
    @param sheet_ids Stable IDs of all its sheets.
    @return List of validated drawing records in saved order.
    """
    if not isinstance(value, list) or len(value) > MAX_DRAWINGS:
        raise ValueError(f"Expected at most {MAX_DRAWINGS} schematic drawings.")
    drawings = [normalize_schematic_drawing(raw, sheet_ids=sheet_ids) for raw in value]
    if len({drawing["id"] for drawing in drawings}) != len(drawings):
        raise ValueError("Duplicate schematic drawing ID.")
    return drawings
