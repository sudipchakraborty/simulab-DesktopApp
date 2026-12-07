"""@brief Local PCB outline and copper geometry checks in millimetres."""

from collections import defaultdict
from dataclasses import dataclass
from fnmatch import fnmatchcase
from math import atan2, ceil, cos, dist, floor, hypot, pi, radians, sin


_EPS = 1e-6


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def point_distance(point, start, end):
    """@brief Return the shortest distance from a point to a closed segment."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    norm = dx * dx + dy * dy
    t = max(0., min(1., ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / norm)) if norm else 0.
    return hypot(point[0] - start[0] - t * dx, point[1] - start[1] - t * dy)


def segment_distance(a, b, c, d):
    """@brief Return the distance between closed segments, including collinear touches."""
    if _cross(a, b, c) * _cross(a, b, d) < 0 and _cross(c, d, a) * _cross(c, d, b) < 0:
        return 0.
    return min(point_distance(a, c, d), point_distance(b, c, d), point_distance(c, a, b), point_distance(d, a, b))


def polygon_edges(points):
    """@brief Iterate a polygon's sides in order, including its closing side."""
    return zip(points, (*points[1:], points[0]))


def _inside(point, polygon):
    x, y = point
    return sum((a[1] > y) != (b[1] > y) and x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
               for a, b in polygon_edges(polygon)) % 2 == 1


def _polygon_distance(start, end, polygon):
    if _inside(start, polygon) or _inside(end, polygon):
        return 0.
    return min(segment_distance(start, end, first, last) for first, last in polygon_edges(polygon))


def pad_polygon(pad):
    """@brief Return a conservative oriented copper envelope for a PCB pad."""
    x, y = pad["x"], pad["y"]
    width, height = pad["size"]
    a, b = width / 2, height / 2
    angle = radians(-pad.get("angle", 0))
    rotation = cos(angle), sin(angle)
    if pad.get("shape") in ("circle", "oval"):
        radius = min(a, b)
        points = []
        for index, (cx, cy) in enumerate(((a - radius, b - radius), (-a + radius, b - radius),
                                          (-a + radius, -b + radius), (a - radius, -b + radius))):
            for step in range(5):
                theta = index * pi / 2 + step * pi / 8
                inflated = radius / cos(pi / 16)
                points.append((cx + inflated * cos(theta), cy + inflated * sin(theta)))
    else:
        points = ((-a, -b), (a, -b), (a, b), (-a, b))
    c, s = rotation
    return tuple((x + px * c - py * s, y + px * s + py * c) for px, py in points)


def arc_points(start, mid, end):
    """@brief Sample an arc given its start, middle and end board coordinates."""
    ax, ay = start
    bx, by = mid[0] - ax, mid[1] - ay
    cx, cy = end[0] - ax, end[1] - ay
    factor = 2 * (bx * cy - by * cx)
    if abs(factor) < _EPS:
        return start, mid, end
    bb, cc = bx * bx + by * by, cx * cx + cy * cy
    x, y = ax + (cy * bb - by * cc) / factor, ay + (bx * cc - cx * bb) / factor
    angles = [atan2(py - y, px - x) for px, py in (start, mid, end)]
    initial, middle, final = angles
    sweep = (final - initial) % (2 * pi)
    if (middle - initial) % (2 * pi) > sweep:
        sweep -= 2 * pi
    radius = dist(start, (x, y))
    steps = max(5, min(180, ceil(abs(sweep) * max(8., radius ** .5 * 5))))
    return (start, *((x + radius * cos(initial + sweep * i / steps), y + radius * sin(initial + sweep * i / steps))
                     for i in range(1, steps)), end)


def _edge_rings(edges):
    rings, paths = [], []
    for edge in edges:
        points = tuple(tuple(point) for point in edge["points"])
        kind = edge["kind"].removeprefix("gr_").removeprefix("fp_")
        if kind in ("line", "segment") and len(points) == 2:
            paths.append(points)
        elif kind == "arc" and len(points) == 3:
            paths.append(arc_points(*points))
        elif kind in ("poly", "polygon") and len(points) >= 3:
            rings.append(points[:-1] if points[0] == points[-1] else points)
        elif kind in ("rect", "rectangle") and len(points) >= 2:
            (x1, y1), (x2, y2) = points[:2]
            rings.append(((x1, y1), (x2, y1), (x2, y2), (x1, y2)))
        elif kind == "circle" and len(points) == 2:
            center, end = points
            radius = dist(center, end)
            rings.append(tuple((center[0] + radius * cos(i * pi / 50), center[1] + radius * sin(i * pi / 50))
                               for i in range(100)))
        else:
            return ()
    while paths:
        ring = list(paths.pop())
        while dist(ring[0], ring[-1]) > _EPS:
            match = next(((i, path if dist(path[0], ring[-1]) <= _EPS else path[::-1])
                          for i, path in enumerate(paths) if min(dist(path[0], ring[-1]), dist(path[-1], ring[-1])) <= _EPS), None)
            if match is None:
                return ()
            index, path = match
            paths.pop(index)
            ring.extend(path[1:])
        if len(ring) < 4:
            return ()
        rings.append(tuple(ring[:-1]))
    return tuple(rings)


@dataclass(frozen=True)
class LocalRoutingRules:
    """@brief Shared local checks for clearance, copper width, edge spacing and vias."""

    width: float
    minimum_width: float
    clearance: float
    edge: float
    via_width: float
    drill: float
    hole_clearance: float


def routing_rules(project, net):
    """@brief Resolve routing sizes from the local project defaults and matching net classes.
    @param project Parsed companion PCB project settings.
    @param net Logical net name.
    @return Rules used by local pad and copper checks.
    """
    board = project.get("board", {}).get("design_settings", {}).get("rules", {})
    settings = project.get("net_settings", {})
    classes = {row.get("name"): row for row in settings.get("classes", ()) if isinstance(row, dict)}
    explicit = settings.get("netclass_assignments", {}).get(net, ())
    families = [explicit] if isinstance(explicit, str) else list(explicit)
    families.extend(row.get("netclass") for row in settings.get("netclass_patterns", ())
                    if isinstance(row, dict) and isinstance(row.get("pattern"), str) and fnmatchcase(net, row["pattern"]))
    matched = [classes.get("Default", {})] + [classes[name] for name in families if name in classes]

    def limit(key, default=0.):
        value = board.get(key, default)
        return value if type(value) in (float, int) and 0 <= value <= 20 else default

    def preferred(key, default):
        values = [entry[key] for entry in matched if type(entry.get(key)) in (float, int) and 0 <= entry[key] <= 20]
        return max(values, default=default)

    minimum = max(.01, limit("min_track_width"))
    drill = max(limit("min_through_hole_diameter"), preferred("via_drill", .3))
    other_clearances = [entry["clearance"] for entry in classes.values()
                        if type(entry.get("clearance")) in (float, int) and 0 <= entry["clearance"] <= 20]
    return LocalRoutingRules(max(minimum, preferred("track_width", .2)), minimum,
                             max(limit("min_clearance"), preferred("clearance", .2), *other_clearances),
                             limit("min_copper_edge_clearance", .25),
                             max(limit("min_via_diameter"), drill + 2 * limit("min_via_annular_width", .13),
                                 preferred("via_diameter", .65)), drill,
                             max(limit("min_hole_clearance", .25), limit("min_hole_to_hole", .25)))


@dataclass(frozen=True)
class _Copper:
    points: tuple
    net: str
    radius: float | None = None
    uuid: str | None = None
    owner: str | None = None
    hole: bool = False
    kind: str = "copper"

    def distance(self, first, last):
        if self.radius is None:
            return _polygon_distance(first, last, self.points)
        return segment_distance(first, last, *self.points) - self.radius


class NativeClearance:
    """@brief Spatial index for fast PCB placement and manual copper checks.
    @param design Current board geometry from the native document inspector.
    """

    def __init__(self, design):
        self.layers = tuple(design["copper_layers"])
        self.copper = defaultdict(list)
        self.rim = _edge_rings(design["edges"])
        self.rectangle = design.get("outline") if len(self.rim) == 1 else None
        self.edges = tuple(side for ring in self.rim for side in polygon_edges(ring))
        for pad in design["pads"]:
            net, key, owner = pad["net"], pad["uuid"], pad.get("footprint_uuid")
            if pad["layers"]:
                self._add(pad["layers"], _Copper(pad_polygon(pad), net, uuid=key, owner=owner, kind="pad"))
            if radius := max(pad.get("drill", (0., 0.))) / 2:
                point = pad["x"], pad["y"]
                self._add(self.layers, _Copper((point, point), net, radius, key, owner, True, "pad"))
        for track in design["tracks"]:
            self.register(track["start"], track["end"], (track["layer"],), track["net"], track["width"] / 2,
                          uuid=track["uuid"])
        for arc in design.get("arcs", ()):
            points = arc_points(arc["start"], arc["mid"], arc["end"])
            for first, last in zip(points, points[1:]):
                self.register(first, last, (arc["layer"],), arc["net"], arc["width"] / 2, uuid=arc["uuid"])
        for via in design.get("vias", ()):
            point = via["x"], via["y"]
            self.register(point, point, via["layers"], via["net"], via["size"] / 2, via["drill"], uuid=via["uuid"])
        managed_zones = set()
        for zone in design.get("zones", ()):
            if zone.get("managed"):
                managed_zones.add(zone["uuid"])
                continue
            for polygon in zone.get("polygons", ()):
                if len(polygon) > 2:
                    self._add(zone["layers"], _Copper(tuple(map(tuple, polygon)), zone.get("net", ""), kind="zone"))
        for fill in design.get("zone_fills", ()):
            if fill.get("zone_uuid") in managed_zones and len(fill["points"]) >= 3:
                self._add((fill["layer"],), _Copper(tuple(map(tuple, fill["points"])), fill["net"], kind="zone"))
        for shape in design.get("graphics", ()):
            if shape["layer"] in self.layers and shape.get("points"):
                points = shape["points"]
                if shape["kind"] == "arc" and len(points) == 3:
                    points = arc_points(*points)
                elif shape["kind"] == "circle" and len(points) == 2:
                    (x, y), end = points
                    radius = dist((x, y), end)
                    points = ((x-radius, y-radius), (x+radius, y+radius))
                x1, x2 = min(p[0] for p in points), max(p[0] for p in points)
                y1, y2 = min(p[1] for p in points), max(p[1] for p in points)
                radius = shape.get("width", 0.) / 2
                box = ((x1-radius, y1-radius), (x2+radius, y1-radius), (x2+radius, y2+radius), (x1-radius, y2+radius))
                self._add((shape["layer"],), _Copper(box, "", owner=shape.get("footprint_uuid"), kind="graphic"))

    @staticmethod
    def _cells(points, margin=0.):
        size = 5.
        left, top = (floor((min(p[axis] for p in points) - margin) / size) for axis in (0, 1))
        right, bottom = (floor((max(p[axis] for p in points) + margin) / size) for axis in (0, 1))
        return ((i, j) for i in range(left, right + 1) for j in range(top, bottom + 1))

    def _add(self, layers, obstacle):
        for cell in self._cells(obstacle.points, obstacle.radius or 0.):
            for layer in layers:
                self.copper[layer, cell].append(obstacle)

    def register(self, first, last, layers, net, radius, drill=0., *, uuid=None):
        """@brief Add a staged track or via to check subsequent local edits against it."""
        self._add(layers, _Copper((tuple(first), tuple(last)), net, radius, uuid))
        if drill:
            self._add(self.layers, _Copper((tuple(first), tuple(last)), net, drill / 2, uuid, hole=True))

    def inside(self, first, last, margin=0.):
        """@brief Test a line against the board outline and internal cutouts."""
        if self.rectangle:
            left, top = self.rectangle["x"] + margin, self.rectangle["y"] + margin
            right = self.rectangle["x"] + self.rectangle["width"] - margin
            bottom = self.rectangle["y"] + self.rectangle["height"] - margin
            return all(left - _EPS <= p[0] <= right + _EPS and top - _EPS <= p[1] <= bottom + _EPS for p in (first, last))
        if not all(sum(_inside(point, ring) for ring in self.rim) % 2 for point in (first, last)):
            return False
        return not any(segment_distance(first, last, start, end) < max(margin, _EPS) for start, end in self.edges)

    def _candidates(self, points, margin, layers):
        return {item for cell in self._cells(points, margin) for layer in layers for item in self.copper.get((layer, cell), ())}

    def hits(self, first, last, layers, net, radius, rules, *, via=False, ignore=(), owner=None, kinds=None):
        """@brief Return whether a trace, pad envelope or plated via intrudes into nearby copper."""
        margin = radius + max(rules.clearance, rules.hole_clearance)
        for item in self._candidates((first, last), margin, layers):
            if item.uuid in ignore or (owner is not None and item.owner == owner) or (kinds and item.kind not in kinds):
                continue
            if net and item.net == net and not (item.hole and via):
                continue
            clearance = rules.hole_clearance if item.hole else rules.clearance
            if item.distance(first, last) < radius + clearance - _EPS:
                return True
        return False

    def clears(self, first, last, layers, net, radius, rules, *, via=False):
        """@brief Return whether a proposed copper path meets local edge and clearance checks."""
        return (self.inside(first, last, radius + rules.edge)
                and not self.hits(first, last, layers, net, radius, rules, via=via))

    def connected_copper(self, pad):
        """@brief Collect native trace, arc and via UUIDs touching a pad on its net."""
        polygon = pad_polygon(pad)
        result = set()
        for item in self._candidates(polygon, 0., pad["layers"]):
            if item.kind == "copper" and item.net == pad["net"] and item.radius is not None and item.uuid:
                if _polygon_distance(*item.points, polygon) <= item.radius + _EPS:
                    result.add(item.uuid)
        return result
