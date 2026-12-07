"""@brief Find and materialize clearance-aware routes with local KiCad bindings.

Runs under KiCad's interpreter with a staged board and standard-library dependencies.
"""

from dataclasses import dataclass
from fnmatch import fnmatchcase
from heapq import heappop, heappush
from itertools import count, groupby
import json
import math
from pathlib import Path
import sys
from time import monotonic

import pcbnew as pcb


ROUTE_GROUP = "SimuLab Auto Route: "
_FRONT = pcb.F_Cu
_BACK = pcb.B_Cu
_PLANES = (_FRONT, _BACK)
_BUCKET = 5.0
_DIRECTIONS = ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1))
_GUARD = 0.025


def _xy(point):
    return pcb.ToMM(point.x), pcb.ToMM(point.y)


def _point(xy):
    return pcb.VECTOR2I(*(pcb.FromMM(value) for value in xy))


def _box(box):
    return _xy(box.GetOrigin()), _xy(box.GetEnd())


def _layers(item):
    return tuple(layer for layer in _PLANES if item.IsOnLayer(layer))


def _bounds(first, second, margin=0.0):
    return (
        (min(first[0], second[0]) - margin, min(first[1], second[1]) - margin),
        (max(first[0], second[0]) + margin, max(first[1], second[1]) + margin),
    )


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _point_segment(point, start, end):
    dx, dy = end[0] - start[0], end[1] - start[1]
    norm = dx * dx + dy * dy
    if norm == 0:
        return math.dist(point, start)
    position = ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / norm
    factor = max(0.0, min(position, 1.0))
    return math.hypot(point[0] - start[0] - factor * dx, point[1] - start[1] - factor * dy)


def _segment_distance(a, b, c, d):
    if (_cross(a, b, c) * _cross(a, b, d) < 0 and _cross(c, d, a) * _cross(c, d, b) < 0):
        return 0.0
    return min(
        _point_segment(a, c, d), _point_segment(b, c, d),
        _point_segment(c, a, b), _point_segment(d, a, b),
    )


def _segment_hits_box(start, end, low, high, margin):
    lower, upper = 0.0, 1.0
    for axis in (0, 1):
        first = start[axis]
        delta = end[axis] - first
        lo, hi = low[axis] - margin, high[axis] + margin
        if delta == 0:
            if not lo <= first <= hi:
                return False
            continue
        start_fraction, end_fraction = sorted(((lo - first) / delta, (hi - first) / delta))
        lower, upper = max(lower, start_fraction), min(upper, end_fraction)
        if lower > upper:
            return False
    return True


def _point_inside(point, ring):
    x, y = point
    inside = False
    for first, second in zip(ring, (*ring[1:], ring[0])):
        if (first[1] > y) != (second[1] > y):
            cut = first[0] + (y - first[1]) * (second[0] - first[0]) / (second[1] - first[1])
            if x < cut:
                inside = not inside
    return inside


def _ring(line):
    return tuple(_xy(line.CPoint(index)) for index in range(line.PointCount()))


def _rings(polygons):
    return [
        (_ring(polygons.COutline(index)),
         [_ring(polygons.CHole(index, hole)) for hole in range(polygons.HoleCount(index))])
        for index in range(polygons.OutlineCount())
    ]


@dataclass(frozen=True)
class _Obstacle:
    first: tuple
    second: tuple
    net: int = -1
    radius: float | None = None
    via_only: bool = False

    def hits(self, start, end, margin):
        if self.radius is None:
            return _segment_hits_box(start, end, self.first, self.second, margin)
        return _segment_distance(start, end, self.first, self.second) <= margin + self.radius


class _SpatialIndex:
    def __init__(self):
        self.buckets = {}

    @staticmethod
    def _cells(low, high):
        for x in range(math.floor(low[0] / _BUCKET), math.floor(high[0] / _BUCKET) + 1):
            for y in range(math.floor(low[1] / _BUCKET), math.floor(high[1] / _BUCKET) + 1):
                yield x, y

    def add(self, obstacle):
        low, high = _bounds(obstacle.first, obstacle.second, obstacle.radius or 0)
        for cell in self._cells(low, high):
            self.buckets.setdefault(cell, set()).add(obstacle)

    def hits(self, start, end, margin, net, via=False):
        cells = self._cells(*_bounds(start, end, margin))
        for cell in cells:
            for obstacle in self.buckets.get(cell, ()):
                if obstacle.net != net and (not obstacle.via_only or via):
                    if obstacle.hits(start, end, margin):
                        return True
        return False


class _Layout:
    def __init__(self, board):
        outlines = pcb.SHAPE_POLY_SET()
        if not board.GetBoardPolygonOutlines(outlines, False) or outlines.OutlineCount() == 0:
            raise ValueError("The router needs a closed KiCad board outline.")
        self.rings = _rings(outlines)
        self.low, self.high = _box(outlines.BBox())
        self.rim = _SpatialIndex()
        self.copper = {layer: _SpatialIndex() for layer in _PLANES}
        for perimeter, holes in self.rings:
            for ring in (perimeter, *holes):
                for first, second in zip(ring, (*ring[1:], ring[0])):
                    self.rim.add(_Obstacle(first, second, radius=0.0))
        self.rectangle = len(self.rings) == 1 and not self.rings[0][1] and set(self.rings[0][0]) == {
            (x, y) for x in (self.low[0], self.high[0]) for y in (self.low[1], self.high[1])
        }
        self.items = {}
        for footprint in board.GetFootprints():
            for pad in footprint.Pads():
                self.items[pad.m_Uuid.AsString()] = pad
                if pad.GetAttribute() != pcb.PAD_ATTRIB_NPTH:
                    self._add(_layers(pad), _Obstacle(*_box(pad.GetBoundingBox()), pad.GetNetCode()))
                drill = _xy(pad.GetDrillSize())
                if min(drill) > 0.0:
                    radius = max(drill) / 2
                    center = _xy(pad.GetPosition())
                    self._add(_PLANES, _Obstacle(
                        center, center, pad.GetNetCode() if pad.GetAttribute() != pcb.PAD_ATTRIB_NPTH else -1,
                        radius,
                    ))
                    self._add(_PLANES, _Obstacle(center, center, radius=radius, via_only=True))
            for item in footprint.GraphicalItems():
                self._add_graphic(item)
        for item in board.GetTracks():
            self.items[item.m_Uuid.AsString()] = item
            net = item.GetNetCode()
            if item.Type() == pcb.PCB_VIA_T:
                center = _xy(item.GetPosition())
                self._add(_layers(item), _Obstacle(center, center, net, pcb.ToMM(item.GetWidth()) / 2))
                self._add(_PLANES, _Obstacle(center, center, radius=pcb.ToMM(item.GetDrillValue()) / 2, via_only=True))
            elif item.Type() == pcb.PCB_TRACE_T:
                self._add(_layers(item), _Obstacle(*map(_xy, (item.GetStart(), item.GetEnd())),
                                                  net, pcb.ToMM(item.GetWidth()) / 2))
            else:
                self._add(_layers(item), _Obstacle(*_box(item.GetBoundingBox()), net))
        for item in board.GetDrawings():
            self._add_graphic(item)
        for zone in board.Zones():
            if zone.GetIsRuleArea():
                if zone.GetDoNotAllowTracks() or zone.GetDoNotAllowVias():
                    self._add(_layers(zone), _Obstacle(
                        *_box(zone.GetBoundingBox()), via_only=not zone.GetDoNotAllowTracks(),
                    ))
            else:
                # Other-net zones are reserved for their own copper.
                self._add(_layers(zone), _Obstacle(*_box(zone.GetBoundingBox()), zone.GetNetCode()))

    def _add(self, layers, obstacle):
        for layer in layers:
            self.copper[layer].add(obstacle)

    def _add_graphic(self, item):
        if item.GetLayer() in _PLANES:
            self._add((item.GetLayer(),), _Obstacle(*_box(item.GetBoundingBox())))

    def _inside(self, point, margin):
        if not all(self.low[axis] + margin <= point[axis] <= self.high[axis] - margin for axis in (0, 1)):
            return False
        return self.rectangle or any(
            _point_inside(point, perimeter) and not any(_point_inside(point, hole) for hole in holes)
            for perimeter, holes in self.rings
        )

    def clears(self, start, end, layers, net, radius, rules, *, via=False):
        edge = radius + rules.edge
        if not self._inside(start, edge) or not self._inside(end, edge):
            return False
        if not self.rectangle and self.rim.hits(start, end, edge, net):
            return False
        return not any(self.copper[layer].hits(start, end, radius + rules.clearance, net, via) for layer in layers)

    def register(self, start, end, layers, net, radius, drill=0.0):
        self._add(layers, _Obstacle(start, end, net, radius))
        if drill:
            self._add(layers, _Obstacle(start, end, radius=drill / 2, via_only=True))


@dataclass(frozen=True)
class _Rules:
    width: float
    clearance: float
    edge: float
    via_width: float
    drill: float


class _RuleBook:
    def __init__(self, board, settings):
        self.native = board.GetDesignSettings()
        self.minimums = settings.get("board", {}).get("design_settings", {}).get("rules", {})
        nets = settings.get("net_settings", {})
        self.classes = {row["name"]: row for row in nets.get("classes", ())}
        self.assignments = nets.get("netclass_assignments", {})
        self.patterns = nets.get("netclass_patterns", ())

    def _minimum(self, key, native):
        return max(pcb.ToMM(getattr(self.native, native)), self.minimums.get(key, 0.0))

    def for_net(self, name):
        classes = [self.classes.get("Default", {})]
        assigned = self.assignments.get(name, ())
        if isinstance(assigned, str):
            assigned = (assigned,)
        matches = [row["netclass"] for row in self.patterns if fnmatchcase(name, row["pattern"])]
        classes += [self.classes[key] for key in (*assigned, *matches) if key in self.classes]
        drill = max(self._minimum("min_through_hole_diameter", "m_MinThroughDrill"),
                    *(row.get("via_drill", 0.3) for row in classes))
        return _Rules(
            max(self._minimum("min_track_width", "m_TrackMinWidth"),
                *(row.get("track_width", 0.2) for row in classes)),
            max(self._minimum("min_clearance", "m_MinClearance"),
                self._minimum("min_hole_clearance", "m_HoleClearance"),
                self._minimum("min_hole_to_hole", "m_HoleToHoleMin"),
                *(row.get("clearance", 0.2) for row in self.classes.values()), 0.2) + _GUARD,
            max(self._minimum("min_copper_edge_clearance", "m_CopperEdgeClearance"), 0.25) + _GUARD,
            max(self._minimum("min_via_diameter", "m_ViasMinSize"),
                drill + 2 * self._minimum("min_via_annular_width", "m_ViasMinAnnularWidth"),
                *(row.get("via_diameter", 0.65) for row in classes)),
            drill,
        )


def _elbows(start, end):
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = min(abs(dx), abs(dy))
    if length < 1e-7 or abs(abs(dx) - abs(dy)) < 1e-7:
        yield (start, end)
        return
    x, y = math.copysign(length, dx), math.copysign(length, dy)
    yield (start, (start[0] + x, start[1] + y), end)
    yield (start, (end[0] - x, end[1] - y), end)


def _segments(points):
    return zip(points, points[1:])


def _path_length(points):
    return sum(math.dist(first, second) for first, second in _segments(points))


class _Search:
    def __init__(self, layout, rules, net, deadline):
        self.layout, self.rules, self.net, self.deadline = layout, rules, net, deadline

    def _clear(self, first, second, layer):
        return self.layout.clears(first, second, (layer,), self.net, self.rules.width / 2, self.rules)

    def _direct(self, start, end, layer):
        for path in _elbows(start, end):
            if all(self._clear(first, second, layer) for first, second in _segments(path)):
                return path
        return None

    def path(self, start, end, starts, ends):
        for layer in (layer for layer in starts if layer in ends):
            direct = self._direct(start, end, layer)
            if direct:
                return [(point, layer) for point in direct]
        main_step = max(0.35, min(self.rules.width * 1.5, 0.8))
        for step in (main_step, min(0.18, main_step / 2)):
            result = self._grid(start, end, starts, ends, step)
            if result:
                return self._smooth(result)
        return None

    def _smooth(self, path):
        smoothed = []
        for layer, nodes in groupby(_compressed(path), key=lambda node: node[1]):
            points = [point for point, _ in nodes]
            smoothed.append((points[0], layer))
            index = 0
            while index < len(points) - 1:
                for target in range(len(points) - 1, index, -1):
                    direct = self._direct(points[index], points[target], layer)
                    if direct and len(direct) - 1 <= target - index:
                        smoothed.extend((point, layer) for point in direct[1:])
                        index = target
                        break
                else:
                    # The existing adjacent step already passed clearance during search.
                    index += 1
                    smoothed.append((points[index], layer))
        return smoothed

    def _grid(self, start, end, starts, ends, step):
        def nearby(point):
            x, y = (round(value / step) for value in point)
            return ((i, j) for i in range(x - 1, x + 2) for j in range(y - 1, y + 2))

        def coordinate(key):
            return key[0] * step, key[1] * step

        seeds, targets = {}, {}
        for edge, layers, entries, reverse in ((start, starts, seeds, False), (end, ends, targets, True)):
            for layer in layers:
                for x, y in nearby(edge):
                    key = x, y, layer
                    lat = coordinate(key)
                    direct = self._direct(lat, edge, layer) if reverse else self._direct(edge, lat, layer)
                    if direct:
                        entries[key] = direct
        if not seeds or not targets:
            return None

        tie_break = count()
        frontier, cost, past, heading = [], {}, {}, {}

        def enqueue(key, score, previous, direction):
            if score >= cost.get(key, math.inf):
                return
            cost[key], past[key], heading[key] = score, previous, direction
            estimate = math.dist(coordinate(key), end)
            heappush(frontier, (score + estimate, next(tie_break), score, key))

        for key, link in seeds.items():
            enqueue(key, _path_length(link) + (0.06 if key[2] == _BACK else 0), None, None)
        goal, best = None, math.inf
        for iteration in range(65_000):
            if not frontier:
                break
            if iteration % 256 == 0 and monotonic() > self.deadline:
                raise ValueError("Offline routing reached its time limit. The original board was preserved.")
            estimate, _, score, key = heappop(frontier)
            if score != cost[key]:
                continue
            if estimate >= best:
                break
            if key in targets:
                total = score + _path_length(targets[key])
                if total < best:
                    goal, best = key, total
            x, y, layer = key
            first = coordinate(key)
            for dx, dy in _DIRECTIONS:
                new = x + dx, y + dy, layer
                second = coordinate(new)
                bend = 0.1 if heading[key] not in (None, (dx, dy)) else 0.0
                score_next = score + step * math.hypot(dx, dy) + bend + (0.008 if layer == _BACK else 0)
                if score_next < cost.get(new, math.inf) and self._clear(first, second, layer):
                    enqueue(new, score_next, key, (dx, dy))
            other = _BACK if layer == _FRONT else _FRONT
            on_other = x, y, other
            via_cost = 3.5
            if score + via_cost < cost.get(on_other, math.inf) and self.layout.clears(
                first, first, _PLANES, self.net, self.rules.via_width / 2, self.rules, via=True,
            ):
                enqueue(on_other, score + via_cost, key, None)
        if goal is None:
            return None
        end_link = [(point, goal[2]) for point in targets[goal][1:]]
        path = []
        key = goal
        while past[key] is not None:
            path.append((coordinate(key), key[2]))
            key = past[key]
        return [(point, key[2]) for point in seeds[key]] + list(reversed(path)) + end_link


def _compressed(path):
    result = []
    for point, layer in path:
        if result and math.dist(result[-1][0], point) < 1e-6:
            if result[-1][1] == layer:
                continue
        if len(result) >= 2:
            first, first_layer = result[-2]
            middle, middle_layer = result[-1]
            if first_layer == middle_layer == layer and _point_segment(middle, first, point) < 1e-6:
                result.pop()
        result.append((point, layer))
    return result


def _anchors(finding, layout):
    if len(finding["items"]) != 2:
        raise ValueError("KiCad returned an unsupported routing connection.")
    pair = []
    for endpoint in finding["items"]:
        item = layout.items.get(endpoint["uuid"])
        if item is None or not _layers(item):
            raise ValueError(f"Local routing cannot attach this connection: {endpoint['description']}.")
        position = endpoint["pos"]["x"], endpoint["pos"]["y"]
        if item.Type() in (pcb.PCB_TRACE_T, pcb.PCB_ARC_T):
            options = [_xy(item.GetStart()), _xy(item.GetEnd())]
            position = min(options, key=lambda point: math.dist(position, point))
        else:
            position = _xy(item.GetPosition())
        pair.append((item, position))
    return pair


def _through_via(board, point, rules):
    item = pcb.PCB_VIA(board)
    item.SetViaType(pcb.VIATYPE_THROUGH)
    item.SetPosition(_point(point))
    item.SetLayerPair(_FRONT, _BACK)
    item.SetWidth(pcb.FromMM(rules.via_width))
    item.SetDrill(pcb.FromMM(rules.drill))
    return item


def _make_copper(board, layout, net, rules, path):
    new_items = []
    length = 0.0
    for (start, layer), (end, next_layer) in _segments(_compressed(path)):
        if layer != next_layer:
            item = _through_via(board, start, rules)
            layout.register(start, start, _PLANES, net.GetNetCode(), rules.via_width / 2, rules.drill)
        elif math.dist(start, end) >= 1e-6:
            item = pcb.PCB_TRACK(board)
            item.SetStart(_point(start))
            item.SetEnd(_point(end))
            item.SetLayer(layer)
            item.SetWidth(pcb.FromMM(rules.width))
            layout.register(start, end, (layer,), net.GetNetCode(), rules.width / 2)
            length += math.dist(start, end)
        else:
            continue
        item.SetNet(net)
        board.Add(item)
        new_items.append(item)
    return new_items, length


def _route(request):
    board = pcb.LoadBoard(request["board"])
    layout = _Layout(board)
    rules = _RuleBook(board, request["project"])
    connections = sorted(
        (_anchors(finding, layout) for finding in request["connections"]),
        key=lambda pair: (math.dist(pair[0][1], pair[1][1]), pair[0][0].GetNetname(), pair[0][1], pair[1][1]),
    )
    deadline = monotonic() + 65
    groups = {}
    length_mm, tracks, vias = 0.0, 0, 0
    for (first, start), (second, end) in connections:
        if monotonic() > deadline:
            raise ValueError("Offline routing reached its time limit. The original board was preserved.")
        if first.GetNetCode() <= 0 or first.GetNetCode() != second.GetNetCode():
            raise ValueError("KiCad returned a routing connection without a common net.")
        net = first.GetNet()
        current = rules.for_net(net.GetNetname())
        search = _Search(layout, current, net.GetNetCode(), deadline)
        path = search.path(start, end, _layers(first), _layers(second))
        if path is None:
            raise ValueError(f"No copper path found for {net.GetNetname()} within the board and clearance rules.")
        items, length = _make_copper(board, layout, net, current, path)
        if items:
            groups.setdefault(net.GetNetname(), []).extend(items)
            length_mm += length
            vias += sum(item.Type() == pcb.PCB_VIA_T for item in items)
            tracks += sum(item.Type() == pcb.PCB_TRACE_T for item in items)
    existing = {group.GetName(): group for group in board.Groups() if not group.IsLocked()}
    names = {group.GetName() for group in board.Groups()}
    for name, items in groups.items():
        group_name = ROUTE_GROUP + name
        group = existing.get(group_name)
        if group is None:
            index = 2
            while group_name in names:
                group_name = f"{ROUTE_GROUP}{name} ({index})"
                index += 1
            group = pcb.PCB_GROUP(board)
            group.SetName(group_name)
            board.Add(group)
            names.add(group_name)
        for item in items:
            group.AddItem(item)
    if not pcb.SaveBoard(request["board"], board):
        raise ValueError("KiCad could not save the routing candidate.")
    return {"tracks": tracks, "vias": vias, "length_mm": length_mm}


if __name__ == "__main__":
    try:
        request = json.load(sys.stdin)
        result = _route(request)
        Path(request["response"]).write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
    except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
