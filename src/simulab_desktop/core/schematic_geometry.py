"""@brief Decorative schematic dimensions and routing, independent of Qt and net topology."""
from __future__ import annotations

from math import copysign, isfinite
import re


LEAD_LENGTH_MIN = 0
LEAD_LENGTH_MAX = 120
DEFAULT_LEAD_LENGTH = 0
CAPTION_OFFSET_LIMIT = 100_000
CAPTION_PROPERTIES = frozenset({"legendOffsetX", "legendOffsetY", "valueOffsetX", "valueOffsetY"})
FLIP_PROPERTIES = frozenset({"flipHorizontal", "flipVertical"})
SCHEMATIC_DISPLAY_PROPERTIES = CAPTION_PROPERTIES | FLIP_PROPERTIES | {"designator", "leadLength"}
DEFAULT_WIRE_WIDTH = 2.2
WIRE_WIDTH_MIN = 0.5
WIRE_WIDTH_MAX = 12.0
DEFAULT_WIRE_ROUTING = "orthogonal"
WIRE_ROUTING_STYLES = {
    "straight": "Straight",
    "orthogonal": "90° bends",
    "diagonal": "45° bends",
}

Point = tuple[float, float]


def symbol_body_height(explicit_height: int, side_rows: int) -> int:
    """@brief Size the body from the design or the most crowded vertical edge.
    @param explicit_height Authored height in scene units, or zero for automatic sizing.
    @param side_rows The larger pin count on the left or right edge.
    @return Body height in scene units.
    """
    return explicit_height or max(128, 70 + side_rows * 22)


def symbol_pin_origin(
    side: str, row: int, count: int, width: int, height: int, *, evenly_spaced: bool, edge_position=None,
) -> Point:
    """@brief Locate a pin on a rectangular symbol body before applying lead length.
    @param side Body edge where the pin is mounted.
    @param row Zero-based order on that edge.
    @param count Number of pins on that edge.
    @param width Symbol body width in scene units.
    @param height Symbol body height in scene units.
    @param evenly_spaced Use proportional rows for automatic vertical placement.
    @param edge_position Optional percentage from the left or top, excluding corners.
    @return Pin origin in symbol-local scene units.
    """
    explicit = type(edge_position) in (int, float) and 0 < edge_position < 100
    fraction = edge_position / 100 if explicit else (row + 1) / (count + 1)
    if side in ("top", "bottom"):
        return width * fraction, 0 if side == "top" else height
    y = height * fraction if explicit or evenly_spaced else 58 + row * 22
    return 0 if side == "left" else width, y


def lead_length(component: dict, definition: dict) -> float:
    """@brief Resolve a placed part's lead extension, falling back to its symbol design.
    @param component Placed part with an optional per-instance lead extension.
    @param definition Component library definition with optional symbol metadata.
    @return A bounded decorative extension in scene units.
    """
    style = definition.get("symbol")
    default = style.get("leadLength", DEFAULT_LEAD_LENGTH) if isinstance(style, dict) else DEFAULT_LEAD_LENGTH
    if type(default) not in (int, float) or not LEAD_LENGTH_MIN <= default <= LEAD_LENGTH_MAX:
        default = DEFAULT_LEAD_LENGTH
    return component.get("properties", {}).get("leadLength", default)


def validate_wire_color(value: str) -> str:
    """@brief Validate a portable wire color in RGB hexadecimal format.
    @param value Candidate color in #RRGGBB notation.
    @return The original color when valid.
    """
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError("Wire color must use #RRGGBB")
    return value


def validate_wire_width(value: float) -> float:
    """@brief Validate a bounded decorative wire stroke width.
    @param value Desired stroke width in scene units.
    @return The original width when valid.
    """
    if type(value) not in (int, float) or not WIRE_WIDTH_MIN <= value <= WIRE_WIDTH_MAX:
        raise ValueError(f"Wire width must be {WIRE_WIDTH_MIN:g}..{WIRE_WIDTH_MAX:g} scene units")
    return value


def validate_wire_routing(style) -> str:
    """@brief Validate and return a native wire routing identifier."""
    if not isinstance(style, str) or style not in WIRE_ROUTING_STYLES:
        raise ValueError("Wire routing must be straight, orthogonal, or diagonal")
    return style


def wire_points(start: Point, end: Point, style: str = DEFAULT_WIRE_ROUTING, *, bias: float = .5) -> tuple[Point, ...]:
    """@brief Generate a deterministic polyline between the two electrical terminals.
    @param start First terminal in scene coordinates.
    @param end Second terminal or cursor position in scene coordinates.
    @param style Straight, orthogonal or diagonal routing.
    @param bias Fraction of the straight offset placed before the central segment.
    @return Polyline points ordered from start to end.
    """
    validate_wire_routing(style)
    dx, dy = end[0] - start[0], end[1] - start[1]
    if style == "straight" or dx == 0 or dy == 0:
        return start, end
    if style == "orthogonal":
        middle = start[0] + dx * bias
        return start, (middle, start[1]), (middle, end[1]), end

    # The center segment uses equal x/y displacement. Split the leftover
    # distance evenly at the ends on the longer axis, so drawings reverse cleanly.
    extra = abs(dx) - abs(dy)
    if extra > 0:
        offset = copysign(extra, dx)
        return start, (start[0] + offset * bias, start[1]), (end[0] - offset * (1 - bias), end[1]), end
    if extra < 0:
        offset = copysign(-extra, dy)
        return start, (start[0], start[1] + offset * bias), (end[0], end[1] - offset * (1 - bias)), end
    return start, end


def nearest_wire_point(point: Point, route: tuple[Point, ...]) -> Point:
    """@brief Snap a wire hit to the exact nearest point on its drawn polyline."""
    return _nearest_wire_segment(point, route)[0]


def _nearest_wire_segment(point: Point, route: tuple[Point, ...]) -> tuple[Point, int]:
    closest, segment = route[0], 0
    best_distance = float("inf")
    for index, (start, end) in enumerate(zip(route, route[1:])):
        dx, dy = end[0] - start[0], end[1] - start[1]
        length_squared = dx * dx + dy * dy
        if not length_squared:
            continue
        along = ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / length_squared
        fraction = max(0, min(1, along))
        candidate = start[0] + fraction * dx, start[1] + fraction * dy
        distance = (point[0] - candidate[0]) ** 2 + (point[1] - candidate[1]) ** 2
        if distance < best_distance:
            closest, segment, best_distance = candidate, index, distance
    return closest, segment


def split_wire_route(point: Point, route: tuple[Point, ...]) -> tuple[tuple[Point, ...], tuple[Point, ...]]:
    """@brief Partition a displayed route at the closest point without moving its bends."""
    position, segment = _nearest_wire_segment(point, route)
    return (*route[:segment + 1], position), (position, *route[segment + 1:])


def wire_route_bias(route: tuple[Point, ...], style: str) -> float:
    """@brief Recover the bend offset from a section of a displayed route."""
    start, end = route[0], route[-1]
    x, y = abs(end[0] - start[0]), abs(end[1] - start[1])
    if not x or not y or style == "straight":
        return .5
    if style == "orthogonal":
        for a, b in zip(route, route[1:]):
            if a[0] == b[0] and a[1] != b[1]:
                return min(1, abs(a[0] - start[0]) / x)
    elif abs(x - y) > 1e-8:
        axis = 0 if x > y else 1
        for a, b in zip(route, route[1:]):
            if abs(a[0] - b[0]) > 1e-8 and abs(a[1] - b[1]) > 1e-8:
                return min(1, abs(a[axis] - start[axis]) / abs(x - y))
    return .5


def strip_schematic_geometry(project: dict) -> None:
    """@brief Remove native-only artwork fields from a detached circuit in place.
    @param project Circuit copy to prepare for engine, browser or connectivity comparison.
    """
    for component in project["components"]:
        for key in SCHEMATIC_DISPLAY_PROPERTIES:
            component["properties"].pop(key, None)
    for wire in project["wires"]:
        wire.pop("routing", None)
        wire.pop("routingBias", None)
        wire.pop("strokeWidth", None)


def validate_schematic_display(properties: dict) -> None:
    """@brief Validate portable scalar fields used as native artwork metadata.
    @param properties Unchanged component properties from the workspace.
    """
    for key in CAPTION_PROPERTIES & properties.keys():
        value = properties[key]
        if type(value) not in (int, float) or not isfinite(value) or abs(value) > CAPTION_OFFSET_LIMIT:
            raise ValueError(f"{key} must be a finite offset within ±{CAPTION_OFFSET_LIMIT}.")
    for key in FLIP_PROPERTIES & properties.keys():
        if type(properties[key]) is not bool:
            raise ValueError(f"{key} must be boolean.")
