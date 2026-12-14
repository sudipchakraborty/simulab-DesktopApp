"""@brief Decorative schematic dimensions and routing, independent of Qt and net topology."""
from __future__ import annotations

from math import copysign, dist, hypot, isclose, isfinite
import re

from .no_connect import NO_CONNECT_PINS
from .ports import NET_FLAG_WIDTH, PORT_SCALE_PROPERTIES
from .schematic_style import SCHEMATIC_STROKE_WIDTH

LEAD_LENGTH_MIN = 0
LEAD_LENGTH_MAX = 120
DEFAULT_LEAD_LENGTH = 0
CAPTION_OFFSET_LIMIT = 100_000
CAPTION_PROPERTIES = frozenset({"legendOffsetX", "legendOffsetY", "valueOffsetX", "valueOffsetY"})
CAPTION_VISIBILITY_PROPERTIES = frozenset({"showReference", "showValue", "showPinLabels"})
FLIP_PROPERTIES = frozenset({"flipHorizontal", "flipVertical"})
SCHEMATIC_DISPLAY_PROPERTIES = (CAPTION_PROPERTIES | CAPTION_VISIBILITY_PROPERTIES | FLIP_PROPERTIES
                                | PORT_SCALE_PROPERTIES | {"designator", "leadLength", NET_FLAG_WIDTH})
DEFAULT_WIRE_COLOR = "#5bbfa8"
WIRE_COLOR_OVERRIDE = "wireColorOverride"
DEFAULT_WIRE_WIDTH = SCHEMATIC_STROKE_WIDTH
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


def symbol_pin_body_start(point: Point, outward: Point, bounds: tuple[float, float, float, float], *,
                          lead_length: float = 0.0) -> Point:
    """@brief Connect an edge-mounted lead to a body edge it can reach.
    @param point Natural terminal position along the drawing frame.
    @param outward Direction along the lead towards its wiring endpoint.
    @param bounds Body edges in local scene units, ordered left, top, right, bottom.
    @param lead_length Distance from the natural terminal position to its wiring endpoint.
    @return Lead start on the body when the terminal lines up with its edge.
    """
    x, y = point
    dx, dy = outward
    left, top, right, bottom = bounds
    edge = point
    if dx and top <= y <= bottom:
        edge = (left if dx < 0 else right), y
    elif dy and left <= x <= right:
        edge = x, (top if dy < 0 else bottom)
    return edge if (edge[0] - x) * dx + (edge[1] - y) * dy <= lead_length else point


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


def wire_uses_profile_color(wire: dict) -> bool:
    """@brief Resolve legacy default-colored wires and explicit color overrides.
    @param wire Native or portable wire document.
    @return True if the schematic profile supplies the wire's color.
    """
    return (wire.get("color", DEFAULT_WIRE_COLOR).lower() == DEFAULT_WIRE_COLOR
            and wire.get(WIRE_COLOR_OVERRIDE) is not True)


def set_wire_color(wire: dict, color: str | None) -> None:
    """@brief Store the portable color and disambiguate an explicit legacy default RGB.
    @param wire Wire document to update.
    @param color Hexadecimal override, or None to use the schematic profile.
    """
    wire["color"] = DEFAULT_WIRE_COLOR if color is None else validate_wire_color(color)
    if color is not None and color.lower() == DEFAULT_WIRE_COLOR:
        wire[WIRE_COLOR_OVERRIDE] = True
    else:
        wire.pop(WIRE_COLOR_OVERRIDE, None)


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


def orthogonal_motion_bias(delta: Point, threshold: float) -> float | None:
    """@brief Pick a right-angle wire's first axis from clear pointer movement.
    @param delta Pointer displacement from the start of the current leg.
    @param threshold Minimum displacement along the dominant axis in the same units as delta.
    @return 0 for vertical-first, 1 for horizontal-first, or None while the direction is unclear.
    """
    horizontal, vertical = map(abs, delta)
    if max(horizontal, vertical) < threshold or isclose(horizontal, vertical):
        return None
    return 1.0 if horizontal > vertical else 0.0


def wire_points(start: Point, end: Point, style: str = DEFAULT_WIRE_ROUTING, *, bias: float = .5) -> tuple[Point, ...]:
    """@brief Generate a deterministic polyline between the two electrical terminals.
    @param start First terminal in scene coordinates.
    @param end Second terminal or cursor position in scene coordinates.
    @param style Straight, orthogonal or diagonal routing.
    @param bias Fraction of the straight offset before the central segment. In orthogonal routing,
        0 and 1 give a single elbow with a vertical and horizontal first segment respectively.
    @return Polyline points ordered from start to end.
    """
    validate_wire_routing(style)
    dx, dy = end[0] - start[0], end[1] - start[1]
    if style == "straight" or dx == 0 or dy == 0:
        return start, end
    if style == "orthogonal":
        if bias == 0:
            return start, (start[0], end[1]), end
        if bias == 1:
            return start, (end[0], start[1]), end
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


def compact_wire_route(route: tuple[Point, ...]) -> tuple[Point, ...]:
    """@brief Drop zero-length and redundant collinear segments without removing turns."""
    compact: list[Point] = []
    for point in route:
        if compact and dist(compact[-1], point) < 1e-7:
            continue
        if len(compact) >= 2:
            a, b = compact[-2:]
            ux, uy = b[0] - a[0], b[1] - a[1]
            vx, vy = point[0] - b[0], point[1] - b[1]
            if ux * vx + uy * vy >= 0 and abs(ux * vy - uy * vx) <= 1e-7 * hypot(ux, uy):
                compact[-1] = point
                continue
        compact.append(point)
    return (*compact[:-1], route[-1]) if len(compact) > 1 else (route[0], route[-1])


def move_wire_segment(route: tuple[Point, ...], hit: Point, delta: Point, style: str, *,
                      spacing: float = 0) -> tuple[Point, ...]:
    """@brief Slide the segment at the pointer and reconnect it to the fixed route.
    @param route Displayed polyline between its original electrical terminals.
    @param hit Point used to pick one segment of the polyline.
    @param delta Cursor displacement from the start of the gesture.
    @param style Routing style used to join either end of the shifted segment.
    @param spacing Snap interval in scene units, or zero for continuous movement.
    @return New polyline with the same terminal positions.
    """
    _, segment = _nearest_wire_segment(hit, route)
    a, b = route[segment:segment + 2]
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = hypot(dx, dy)
    if not length:
        return route
    normal_x, normal_y = -dy / length, dx / length
    distance = delta[0] * normal_x + delta[1] * normal_y
    if abs(distance) < 1e-7:
        return route
    if spacing:
        # Axis-aligned segments land on the grid. Angled segments snap their travel.
        origin = a[0] * normal_x + a[1] * normal_y if dx == 0 or dy == 0 else 0
        distance = round((origin + distance) / spacing) * spacing - origin
        if abs(distance) < 1e-7:
            return route
    x, y = distance * normal_x, distance * normal_y
    before = route[:segment] or (a,)
    after = route[segment + 2:] or (b,)
    lead_in = wire_points(before[-1], (a[0] + x, a[1] + y), style)
    lead_out = wire_points((b[0] + x, b[1] + y), after[0], style)
    return compact_wire_route((*before[:-1], *lead_in, *lead_out, *after[1:]))


def common_wire_offset(first: Point, second: Point) -> Point:
    """@brief Translate a manual route only when both terminals move together."""
    return first if dist(first, second) < 1e-7 else (0, 0)


def routed_wire_points(start: Point, end: Point, wire: dict, *, offset: Point = (0, 0)) -> tuple[Point, ...]:
    """@brief Render the stored route, following both terminals when a component moves.
    @param wire Wire artwork settings, including any absolute intermediate points.
    @param offset Temporary translation when both ends move together during a drag.
    @return Polyline from the live start to the live end terminal.
    """
    style = wire.get("routing", DEFAULT_WIRE_ROUTING)
    points = tuple((point["x"] + offset[0], point["y"] + offset[1]) for point in wire.get("routingPoints", ()))
    if not points:
        return wire_points(start, end, style, bias=wire.get("routingBias", .5))
    first = wire_points(start, points[0], style)
    last = wire_points(points[-1], end, style)
    return compact_wire_route((*first[:-1], *points, *last[1:]))


_WIRE_POINT_LIMIT = 200_000
_WIRE_BEND_LIMIT = 256
_MOVE_TOLERANCE = 1e-7


def _direction(a: Point, b: Point) -> tuple[int, int]:
    def sign(delta):
        return 1 if delta > _MOVE_TOLERANCE else -1 if delta < -_MOVE_TOLERANCE else 0

    return sign(b[0] - a[0]), sign(b[1] - a[1])


def _terminal_route_anchor(route: tuple[Point, ...], short_run: float) -> int:
    """Reuse the route beyond a substantial turn or an out-and-back detour."""
    previous = None
    for index, (a, b) in enumerate(zip(route, route[1:])):
        if dist(a, b) <= short_run:
            continue
        direction = _direction(a, b)
        if previous is not None:
            last_index, last_direction = previous
            if direction == (-last_direction[0], -last_direction[1]):
                return last_index + 1
            if index == last_index + 1:
                # Let an ordinary elbow adjacent to the moved pin slide along its next run.
                return min(len(route) - 1, max(2, index))
        previous = index, direction
    return len(route) - 1


def _retarget_wire_terminal(route: tuple[Point, ...], terminal: Point, style: str,
                            short_run: float) -> tuple[Point, ...]:
    anchor_index = _terminal_route_anchor(route, short_run)
    anchor = route[anchor_index]
    approach = _direction(route[anchor_index - 1], anchor)
    tail = route[anchor_index + 1:]

    def option(bias):
        head = compact_wire_route(wire_points(terminal, anchor, style, bias=bias))
        candidate = compact_wire_route((*head, *tail))
        directions = [_direction(a, b) for a, b in zip(candidate, candidate[1:])]
        reversals = sum(b == (-a[0], -a[1]) for a, b in zip(directions, directions[1:]))
        short_segments = sum(dist(a, b) <= short_run for a, b in zip(candidate, candidate[1:]))
        # Prefer the original approach at the join when either elbow is clean.
        score = reversals, short_segments, _direction(*head[-2:]) != approach, len(candidate)
        return score, candidate

    return min((option(0.0), option(1.0)), key=lambda item: item[0])[1]


def reroute_moved_wire(start: Point, end: Point, wire: dict, *, first_offset: Point,
                       second_offset: Point, grid_spacing: float) -> tuple[Point, ...]:
    """@brief Reflow the approach to a moved terminal without accumulating short bends.
    @param start Live position of the first electrical terminal.
    @param end Live position of the second electrical terminal.
    @param wire Saved wire style and intermediate points.
    @param first_offset Translation of the first terminal relative to the saved route.
    @param second_offset Translation of the second terminal relative to the saved route.
    @param grid_spacing Runs up to one grid interval are treated as short stepping.
    @return Route using the existing endpoints and routing style.
    """
    ordinary = routed_wire_points(start, end, wire, offset=common_wire_offset(first_offset, second_offset))
    style = wire.get("routing", DEFAULT_WIRE_ROUTING)
    if (dist(first_offset, second_offset) < _MOVE_TOLERANCE or style == "straight"
            or (len(ordinary) == 2 and "routingPoints" not in wire)):
        return ordinary

    previous_start = start[0] - first_offset[0], start[1] - first_offset[1]
    previous_end = end[0] - second_offset[0], end[1] - second_offset[1]
    route = compact_wire_route(routed_wire_points(previous_start, previous_end, wire))
    short_run = grid_spacing + _MOVE_TOLERANCE
    if dist(start, previous_start) >= _MOVE_TOLERANCE:
        route = _retarget_wire_terminal(route, start, style, short_run)
    if dist(end, previous_end) >= _MOVE_TOLERANCE:
        route = _retarget_wire_terminal(route[::-1], end, style, short_run)[::-1]
    bends = route[1:-1]
    if len(bends) > _WIRE_BEND_LIMIT or any(abs(value) > _WIRE_POINT_LIMIT for point in bends for value in point):
        return ordinary
    return route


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
    project.pop("images", None)
    project.pop("drawings", None)
    for component in project["components"]:
        component.pop(NO_CONNECT_PINS, None)
        for key in SCHEMATIC_DISPLAY_PROPERTIES:
            component["properties"].pop(key, None)
    for wire in project["wires"]:
        wire.pop(WIRE_COLOR_OVERRIDE, None)
        wire.pop("routing", None)
        wire.pop("routingBias", None)
        wire.pop("routingPoints", None)
        wire.pop("strokeWidth", None)


def validate_schematic_display(properties: dict) -> None:
    """@brief Validate portable scalar fields used as native artwork metadata.
    @param properties Unchanged component properties from the workspace.
    """
    for key in CAPTION_PROPERTIES & properties.keys():
        value = properties[key]
        if type(value) not in (int, float) or not isfinite(value) or abs(value) > CAPTION_OFFSET_LIMIT:
            raise ValueError(f"{key} must be a finite offset within ±{CAPTION_OFFSET_LIMIT}.")
    for key in (FLIP_PROPERTIES | CAPTION_VISIBILITY_PROPERTIES) & properties.keys():
        if type(properties[key]) is not bool:
            raise ValueError(f"{key} must be boolean.")
