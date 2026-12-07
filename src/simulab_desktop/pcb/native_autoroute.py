"""@brief Time-bounded local PCB routing, using the editable board and shared clearance model."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from heapq import heappop, heappush
from itertools import count, product
from math import dist, hypot, inf, isfinite
from time import monotonic
from uuid import uuid4

from .autorouting import RoutingResult
from .manual_route import route_leg
from .native_clearance import NativeClearance, point_distance, routing_rules
from .native_connectivity import net_connections
from .native_document import Node, atom, inspect_board, quoted
from .native_edits import AUTO_GROUP, new_track, new_via


_EPSILON = 1e-6
_DIRECTIONS = tuple((x, y) for x, y in product((-1, 0, 1), repeat=2) if x or y)


def _interpolate(first, last, fraction):
    return tuple(round(a + (b - a) * fraction, 6) for a, b in zip(first, last))


def _compressed(path):
    result = []
    for point, layer in path:
        if result and result[-1] == (point, layer):
            continue
        if len(result) >= 2:
            first, first_layer = result[-2]
            middle, middle_layer = result[-1]
            if first_layer == middle_layer == layer and point_distance(middle, first, point) < _EPSILON:
                result.pop()
        result.append((point, layer))
    return result


class _Search:
    def __init__(self, layout, rules, net, deadline):
        self.layout, self.rules, self.net, self.deadline = layout, rules, net, deadline

    def _clear(self, first, last, layer):
        return self.layout.clears(first, last, (layer,), self.net, self.rules.width / 2, self.rules)

    def _via(self, point):
        return len(self.layout.layers) > 1 and self.layout.clears(
            point, point, self.layout.layers, self.net, self.rules.via_width / 2, self.rules, via=True,
        )

    def _leg(self, first, last, layer):
        for diagonal_first in (True, False):
            path = (first, *route_leg(first, last, diagonal_first=diagonal_first))
            if all(self._clear(a, b, layer) for a, b in zip(path, path[1:])):
                return [(point, layer) for point in path]
        return None

    def _bridge(self, first, last, starts, ends):
        # Try straightforward through-via transitions before building a grid.
        for source, destination in product(starts, ends):
            if source != destination:
                for fraction in (.5, .25, .75, .1, .9):
                    anchor = _interpolate(first, last, fraction)
                    if self._via(anchor):
                        before = self._leg(first, anchor, source)
                        after = self._leg(anchor, last, destination)
                        if before and after:
                            return before + after
        if len(self.layout.layers) < 2:
            return None
        distance = dist(first, last)
        for source in (layer for layer in starts if layer in ends):
            alternatives = tuple(layer for layer in self.layout.layers if layer != source)
            for offset in (1.0, 1.8, 2.6):
                fraction = min(.28, offset / distance)
                a, b = _interpolate(first, last, fraction), _interpolate(last, first, fraction)
                # Distinct holes must meet the drill clearance even on the same net.
                if dist(a, b) < (self.rules.via_width + self.rules.drill) / 2 + self.rules.hole_clearance:
                    continue
                if not self._via(a) or not self._via(b):
                    continue
                before, after = self._leg(first, a, source), self._leg(b, last, source)
                if before and after:
                    for alternate in alternatives:
                        if bridge := self._leg(a, b, alternate):
                            return before + bridge + after
        return None

    def path(self, first, last, starts, ends):
        if first == last:
            if self._via(first):
                return [(first, self.layout.layers[0]), (first, self.layout.layers[-1])]
            return None
        for layer in (layer for layer in starts if layer in ends):
            if direct := self._leg(first, last, layer):
                return direct
        if shortcut := self._bridge(first, last, starts, ends):
            return shortcut
        step = max(.35, min(self.rules.width * 1.5, .8))
        for spacing in (step, min(.18, step / 2)):
            if path := self._grid(first, last, starts, ends, spacing):
                return _compressed(path)
        return None

    def _grid(self, first, last, starts, ends, step):
        def mm(key):
            return round(key[0] * step, 6), round(key[1] * step, 6)

        seeds, targets = {}, {}
        for point, layers, links, reverse in ((first, starts, seeds, False), (last, ends, targets, True)):
            x, y = (round(value / step) for value in point)
            for i, j, layer in product(range(x - 1, x + 2), range(y - 1, y + 2), layers):
                key = i, j, layer
                a, b = (mm(key), point) if reverse else (point, mm(key))
                if path := self._leg(a, b, layer):
                    links[key] = path
        if not seeds or not targets:
            return None

        planes = tuple(layer for layer in self.layout.layers
                       if layer in (*starts, *ends, self.layout.layers[0], self.layout.layers[-1]))
        queue, scores, past, direction = [], {}, {}, {}
        serial = count()

        def push(key, cost, previous, heading):
            if cost < scores.get(key, inf):
                scores[key], past[key], direction[key] = cost, previous, heading
                heappush(queue, (cost + dist(mm(key), last), next(serial), cost, key))

        for key in seeds:
            push(key, dist(first, mm(key)), None, None)
        for iteration in range(24_000):
            if not queue:
                return None
            if iteration % 64 == 0 and monotonic() > self.deadline:
                raise ValueError("Local routing reached its time limit. The board was preserved.")
            _, _, cost, key = heappop(queue)
            if scores[key] != cost:
                continue
            i, j, layer = key
            position = mm(key)
            if key in targets:
                tail = targets[key]
                path = []
                while past[key] is not None:
                    path.append((mm(key), key[2]))
                    key = past[key]
                return seeds[key] + list(reversed(path)) + tail
            for dx, dy in _DIRECTIONS:
                next_key = i + dx, j + dy, layer
                bend = 0.08 if direction[key] not in (None, (dx, dy)) else 0.
                estimate = cost + hypot(dx, dy) * step + bend
                if estimate < scores.get(next_key, inf) and self._clear(position, mm(next_key), layer):
                    push(next_key, estimate, key, (dx, dy))
            blocked = tuple(other for other in planes if other != layer and cost + 3.5 < scores.get((i, j, other), inf))
            if blocked and self._via(position):
                for other in blocked:
                    push((i, j, other), cost + 3.5, key, None)
        return None


def _anchors(design):
    positions = defaultdict(set)
    for pad in (*design["pads"], *design["vias"]):
        positions[pad["net"], (pad["x"], pad["y"])].update(pad["layers"])
    for track in (*design["tracks"], *design["arcs"]):
        for point in ("start", "end"):
            positions[track["net"], tuple(track[point])].add(track["layer"])
    return positions


def _write_route(document, layout, path, rules, net):
    items = []
    length = 0.
    compact = _compressed(path)
    for (first, layer), (last, following) in zip(compact, compact[1:]):
        if layer != following:
            if dist(first, last) > _EPSILON or not layout.clears(
                first, first, layout.layers, net, rules.via_width / 2, rules, via=True,
            ):
                raise ValueError(f"The local route for {net} would violate through-via clearance.")
            outer = layout.layers[0], layout.layers[-1]
            items.append(new_via(document, first, outer, net, rules.via_width, rules.drill))
            layout.register(first, first, layout.layers, net, rules.via_width / 2, rules.drill)
        elif dist(first, last) >= _EPSILON:
            if not layout.clears(first, last, (layer,), net, rules.width / 2, rules):
                raise ValueError(f"The local route for {net} would violate copper clearance.")
            items.append(new_track(document, first, last, layer, net, rules.width))
            layout.register(first, last, (layer,), net, rules.width / 2)
            length += dist(first, last)
    return items, length


def route_lead(document, layout, project, *, net, width, start, end, start_layers, end_layers, deadline):
    """@brief Append a checked path between two specific copper anchors.
    @param document Staged PCB receiving the replacement lead.
    @param layout Current placement, outline and copper clearance index.
    @param project Local board and net-class settings.
    @param net,width Net name and original lead width in millimetres.
    @param start,end Absolute pad or copper anchor coordinates.
    @param start_layers,end_layers Copper layers present at the two anchors, in preferred order.
    @param deadline Monotonic time limit shared by the placement transaction.
    @return Added track and via expressions, or an empty list for a common anchor.
    """
    if dist(start, end) < _EPSILON and set(start_layers).intersection(end_layers):
        return []
    if not start_layers or not end_layers or monotonic() > deadline:
        raise ValueError(f"No local path available for {net} within the placement budget.")
    rules = routing_rules(project, net)
    rules = replace(rules, width=max(width, rules.minimum_width))
    path = _Search(layout, rules, net, deadline).path(start, end, start_layers, end_layers)
    if not path:
        raise ValueError(f"No local path found to reconnect {net}.")
    return _write_route(document, layout, path, rules, net)[0]


def _add_groups(document, groups, locked):
    named = {node.value(): node for node in document.all("group")}
    legacy = bool(document.get("version") and document.get("version").number() < 20240101)
    encode = atom if legacy else quoted
    for net, items in groups.items():
        name = AUTO_GROUP + net
        group = named.get(name)
        if group and (group.identity in locked or (field := group.get("locked")) and field.value(default="yes") != "no"):
            index = 2
            while f"{name} ({index})" in named:
                index += 1
            name = f"{name} ({index})"
            group = None
        if group is None:
            group = Node("group", (quoted(name),))
            group.set("id" if legacy else "uuid", encode(uuid4()))
            document.items.append(group)
            named[name] = group
        members = group.get("members") or group.set("members")
        members.items.extend(encode(item.identity) for item in items)


def route_document(document: Node, project: dict, *, time_limit: float = 6., nets=None, widths=None) -> RoutingResult:
    """@brief Route the saved board geometry locally and install a complete set of checked tracks.
    @param document Editable native PCB tree. A failed search leaves it byte-identical.
    @param project Companion project data defining net-class and minimum routing rules.
    @param time_limit Maximum search time in seconds, including blocked-path exploration.
    @param nets Optional set of nets to route while treating all other copper as fixed.
    @param widths Optional per-net preferred widths, in millimetres.
    @return Added track/via counts and length after the local connectivity and clearance checks.
    """
    if not isfinite(time_limit) or time_limit <= 0:
        raise ValueError("Enter a positive finite local routing time limit.")
    deadline = monotonic() + time_limit
    inspection = inspect_board(document)
    pending = {net: pairs for net, pairs in net_connections(inspection).items() if nets is None or net in nets}
    if not pending:
        return RoutingResult(0, 0, 0, 0, 0., False)
    design = inspection["design"]
    layout = NativeClearance(design)
    if not layout.edges:
        raise ValueError("Close the board outline before routing copper.")
    anchors = _anchors(design)
    pending_pairs = sorted((dist(a, b), net, a, b) for net, pairs in pending.items() for a, b in pairs)
    rules_by_net = {net: routing_rules(project, net) for net, _ in anchors if net}
    conservative = max(rules.clearance for rules in rules_by_net.values())
    draft = Node(document.tag, document.items)
    groups = defaultdict(list)
    length = 0.
    for _, net, start, end in pending_pairs:
        if monotonic() > deadline:
            raise ValueError("Local routing reached its time limit. The board was preserved.")
        starts = tuple(layer for layer in layout.layers if layer in anchors[net, start])
        ends = tuple(layer for layer in layout.layers if layer in anchors[net, end])
        rules = rules_by_net[net]
        width = (widths or {}).get(net, rules.width)
        rules = replace(rules, clearance=conservative, width=max(width, rules.minimum_width))
        if not starts or not ends or not (path := _Search(layout, rules, net, deadline).path(start, end, starts, ends)):
            raise ValueError(f"No local copper path for {net} satisfies the board outline and clearance rules.")
        items, added_length = _write_route(draft, layout, path, rules, net)
        groups[net].extend(items)
        length += added_length
    if remaining := sum(len(pairs) for net, pairs in net_connections(inspect_board(draft)).items() if net in pending):
        raise ValueError(f"{remaining} connection(s) remain unrouted. The board was preserved.")
    copper = draft.items[len(document.items):]
    tracks = sum(item.tag == "segment" for item in copper)
    vias = len(copper) - tracks
    document.items.extend(copper)
    _add_groups(document, groups, design["locked_ids"])
    return RoutingResult(tracks, vias, 0, 0, length, bool(copper))
