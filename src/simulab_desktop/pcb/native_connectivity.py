"""@brief Electrical connectivity of the copper geometry stored in a native PCB document."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import ceil, cos, pi, radians, sin, sqrt

from .airwires import connection_guides
from .native_document import arc_geometry


_EPSILON = 1e-6
_Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class _CopperShape:
    points: tuple[_Point, ...]
    segments: tuple[tuple[_Point, _Point], ...]
    bounds: tuple[float, float, float, float]
    radius: float
    filled: bool


def _shape(points, radius=0., *, filled=False):
    points = tuple(points)
    xs, ys = zip(*points)
    segments = tuple(zip(points, (*points[1:], points[0]))) if filled else tuple(zip(points, points[1:]))
    return _CopperShape(points, segments or ((points[0], points[0]),),
                        (min(xs) - radius, min(ys) - radius, max(xs) + radius, max(ys) + radius), radius, filled)


def _distance2(point, first, last):
    x, y = point
    ax, ay = first
    dx, dy = last[0] - ax, last[1] - ay
    span = dx * dx + dy * dy
    fraction = max(0., min(1., ((x - ax) * dx + (y - ay) * dy) / span)) if span else 0.
    return (x - ax - fraction * dx) ** 2 + (y - ay - fraction * dy) ** 2


def _cross(first, second):
    return first[0] * second[1] - first[1] * second[0]


def _segment_distance2(a, b, c, d):
    ab, cd = (b[0] - a[0], b[1] - a[1]), (d[0] - c[0], d[1] - c[1])
    offset = c[0] - a[0], c[1] - a[1]
    cross = _cross(ab, cd)
    if cross and 0. <= _cross(offset, cd) / cross <= 1. and 0. <= _cross(offset, ab) / cross <= 1.:
        return 0.
    return min(_distance2(a, c, d), _distance2(b, c, d), _distance2(c, a, b), _distance2(d, a, b))


def _contains(polygon, point):
    x, y = point
    inside = False
    for (ax, ay), (bx, by) in polygon.segments:
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            inside = not inside
    return inside


def _touches(first, second):
    if first.filled and _contains(first, second.points[0]) or second.filled and _contains(second, first.points[0]):
        return True
    limit = (first.radius + second.radius + _EPSILON) ** 2
    return any(_segment_distance2(a, b, c, d) <= limit for a, b in first.segments for c, d in second.segments)


def _pad_shape(pad):
    width, height = pad.get("size", (0., 0.))
    x, y = pad["x"], pad["y"]
    angle = -radians(pad.get("angle", 0.))
    sine, cosine = sin(angle), cos(angle)

    def at(u, v):
        return x + u * cosine - v * sine, y + u * sine + v * cosine

    if pad.get("shape") in ("oval", "circle"):
        dx, dy = max(0., width - height) / 2, max(0., height - width) / 2
        return _shape((at(-dx, -dy), at(dx, dy)), min(width, height) / 2)
    radius = min(width, height) * pad.get("roundrect_ratio", .25) if pad.get("shape") == "roundrect" else 0.
    half_width, half_height = max(0., width / 2 - radius), max(0., height / 2 - radius)
    return _shape((at(-half_width, -half_height), at(half_width, -half_height),
                   at(half_width, half_height), at(-half_width, half_height)), radius, filled=True)


def _arc_shape(track):
    start, middle, end = track["start"], track["mid"], track["end"]
    arc = arc_geometry(start, middle, end)
    if arc is None:
        return _shape((start, middle, end), track["width"] / 2)
    (x, y), radius, angle, sweep = arc
    # Chords deviate from their circular centerline by no more than a few microns.
    step = min(pi / 18, sqrt(.016 / radius))
    count = max(2, ceil(abs(sweep) / step))
    points = ((x + radius * cos(angle + sweep * i / count), y + radius * sin(angle + sweep * i / count))
              for i in range(1, count))
    return _shape((start, *points, end), track["width"] / 2)


def _copper_spans(layers, stack):
    if len(layers) != 2 or layers[0] not in stack or layers[1] not in stack:
        return layers
    first, last = sorted((stack.index(layers[0]), stack.index(layers[1])))
    return stack[first:last + 1]


def _items(design, stack):
    for pad in design.get("pads", ()):
        center = pad["x"], pad["y"]
        layers = tuple(pad.get("layers", ()))
        shape = _pad_shape(pad)
        if pad.get("kind") in ("smd", "connect") and len(layers) > 1:
            for layer in layers:
                yield pad.get("net"), (layer,), shape, (center,)
        else:
            yield pad.get("net"), layers, shape, (center,)
    for track in design.get("tracks", ()):
        endpoints = tuple(track["start"]), tuple(track["end"])
        yield track.get("net"), (track["layer"],), _shape(endpoints, track["width"] / 2), endpoints
    for track in design.get("arcs", ()):
        yield track.get("net"), (track["layer"],), _arc_shape(track), (tuple(track["start"]), tuple(track["end"]))
    for via in design.get("vias", ()):
        center = via["x"], via["y"]
        layers = _copper_spans(tuple(via.get("layers", ())), stack)
        yield via.get("net"), layers, _shape((center,), via["size"] / 2), (center,)
    for fill in design.get("zone_fills", ()):
        points = tuple(map(tuple, fill["points"]))
        if len(points) >= 3:
            # A saved pour can connect pads but its outline vertices are not route anchors.
            yield fill.get("net"), (fill["layer"],), _shape(points, filled=True), ()


def pad_touches_route(pad: dict, point: _Point, width: float = 0.) -> bool:
    """@brief Test an endpoint's round trace cap against the oriented copper pad.
    @param pad Saved native pad geometry.
    @param point Endpoint in absolute board millimeters.
    @param width Track width in millimeters, or zero to test the point itself.
    @return Whether the pad and endpoint touch in the plane.
    """
    return _touches(_pad_shape(pad), _shape((tuple(point),), width / 2))


def trim_terminal_is_safe(design: dict, track: dict, moving_pad_ids, fixed_point: _Point | None) -> bool:
    """@brief Check that trimming a straight track keeps its stationary contacts.
    @param design Native board design geometry including pads, routes and fills.
    @param track Straight track to be replaced at a moved footprint.
    @param moving_pad_ids UUIDs of pads being repositioned in this transaction.
    @param fixed_point Preserved endpoint, or None when both ends move.
    @return Whether every stationary same-net contact overlaps the preserved cap.
    """
    excluded = {identity for identity in moving_pad_ids if identity}
    if identity := track.get("uuid"):
        excluded.add(identity)
    net, layer = track.get("net"), track["layer"]
    copper = {
        key: [item for item in design.get(key, ())
              if item is not track and item.get("net") == net and item.get("uuid") not in excluded]
        for key in ("pads", "tracks", "arcs", "vias", "zone_fills")
    }
    radius = track["width"] / 2
    route = _shape((tuple(track["start"]), tuple(track["end"])), radius)
    fixed = _shape((tuple(fixed_point),), radius) if fixed_point is not None else None
    return all(fixed is not None and _touches(fixed, shape)
               for _, layers, shape, _ in _items(copper, tuple(design.get("copper_layers", ())))
               if layer in layers and _touches(route, shape))


def _electrical_partitions(items):
    parents = list(range(len(items)))

    def find(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    by_layer = defaultdict(list)
    for index, (layers, shape, _) in enumerate(items):
        for layer in layers:
            by_layer[layer].append((index, shape))
    for shapes in by_layer.values():
        active = []
        for index, shape in sorted(shapes, key=lambda item: item[1].bounds[0]):
            left, top, _, bottom = shape.bounds
            active = [(i, other) for i, other in active if other.bounds[2] + _EPSILON >= left]
            for other_index, other in active:
                first, second = find(index), find(other_index)
                if (first != second and other.bounds[3] + _EPSILON >= top and other.bounds[1] - _EPSILON <= bottom
                        and _touches(shape, other)):
                    parents[second] = first
            active.append((index, shape))

    groups = defaultdict(list)
    for index, item in enumerate(items):
        groups[find(index)].append(item)
    return groups.values()


def _electrical_groups(items):
    groups = ({point for _, _, anchors in component for point in anchors}
              for component in _electrical_partitions(items))
    return sorted(tuple(sorted(group)) for group in groups if group)


def net_connections(inspection: dict) -> dict[str, tuple[tuple[_Point, _Point], ...]]:
    """@brief Compute airwire endpoints grouped by net using saved copper geometry.
    @param inspection Output of the native board inspection, with pad, trace, via and fill geometry.
    @return Absolute millimeter endpoints of the nearest bridges between electrically isolated copper groups.
    """
    info, design = inspection["info"], inspection["design"]
    stack = tuple(info.get("copper_layers", ()))
    by_net = defaultdict(list)
    for net, layers, shape, anchors in _items(design, stack):
        if net and layers:
            by_net[net].append((layers, shape, anchors))
    result = {}
    for net, items in sorted(by_net.items()):
        if len(items) > 1 and (guides := connection_guides(_electrical_groups(items))):
            result[net] = tuple(guides)
    return result
