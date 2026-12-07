"""@brief Translate a selected PCB segment and reconnect its stationary copper."""

from math import dist
from time import monotonic
from uuid import uuid4

from .native_autoroute import route_lead
from .native_clearance import NativeClearance, routing_rules
from .native_connectivity import _electrical_partitions, _items, _shape, _touches, net_connections
from .native_document import Node, atom, inspect_board, is_locked, quoted


_LINK_GROUP = "SimuLab Track Links: "
_COPPER = ("tracks", "arcs", "vias")


def _project(point, first, last):
    dx, dy = last[0] - first[0], last[1] - first[1]
    length = dx * dx + dy * dy
    if not length:
        return tuple(first)
    fraction = min(1., max(0., ((point[0] - first[0]) * dx + (point[1] - first[1]) * dy) / length))
    return round(first[0] + fraction * dx, 9), round(first[1] + fraction * dy, 9)


def _group_members(group):
    members = group.get("members")
    return set(members.items) if members is not None else set()


def _owned_links(board, design, identity):
    """Discard generated links on repeated moves only while their copper is still editor-owned."""
    groups = board.all("group")
    name = _LINK_GROUP + identity
    owner = next((group for group in groups if group.value() == name), None)
    if owner is None:
        return None, set()
    members = _group_members(owner) - {identity}
    if is_locked(owner) or owner.identity in design["locked_ids"]:
        return None, set()
    if any((members | {owner.identity}) & _group_members(group) for group in groups if group is not owner):
        return None, set()
    candidates = {item["uuid"] for key in _COPPER for item in design[key] if not item["locked"]}
    if not members.issubset(candidates):
        return None, set()
    return owner, members


def _partition_design(design, net, shifted):
    fixed, moving = {}, {}
    for key in (*_COPPER, "pads", "zone_fills"):
        fixed[key], moving[key] = [], []
        for item in design.get(key, ()):
            if item.get("net") == net:
                (moving if item.get("uuid") in shifted else fixed)[key].append(item)
    return fixed, moving


def _copper_contacts(stationary, carried):
    layers, shape, _ = stationary
    return any(set(layers).intersection(other_layers) and _touches(shape, other_shape)
               for other_layers, other_shape, _ in carried)


def _copper_anchors(item, ends):
    layers, shape, anchors = item
    points = set(anchors or shape.points)
    if not shape.filled:
        # A stationary trace might be touched at a T-junction in between its endpoints.
        points.update(_project(point, first, last) for point in ends for first, last in shape.segments)
    return tuple((point, layers) for point in sorted(points))


def _contact_links(design, track, moving_ids, shifted):
    """Collect one new lead for each independent stationary copper component.

    Stationary net components that did not touch the old route are left open, as
    are free track ends. A component already contacting the new segment needs no lead.
    """
    net, layer = track["net"], track["layer"]
    if not net:
        return []
    fixed_rows, moved_rows = _partition_design(design, net, moving_ids)
    stack = design["copper_layers"]
    fixed = [(layers, shape, anchors) for _, layers, shape, anchors in _items(fixed_rows, stack) if layers]
    carried = [(layers, shape, anchors) for _, layers, shape, anchors in _items(moved_rows, stack) if layers]
    old = tuple(track["start"]), tuple(track["end"])
    radius = track["width"] / 2
    shifted_shape = _shape(shifted, radius)
    old_shape = _shape(old, radius)
    caps = tuple(_shape((point,), radius) for point in old)
    links = []
    for group in _electrical_partitions(fixed):
        if any(layer in layers and _touches(shifted_shape, shape) for layers, shape, _ in group):
            continue
        touched = [item for item in group if _copper_contacts(item, carried)]
        if not touched:
            continue
        options = []
        for item in touched:
            layers, shape, _ = item
            ends = tuple(index for index, cap in enumerate(caps) if layer in layers and _touches(cap, shape))
            for anchor, anchor_layers in _copper_anchors(item, (*old, *shifted)):
                if ends:
                    start = min((shifted[index] for index in ends), key=lambda point: dist(point, anchor))
                elif layer in layers and _touches(old_shape, shape):
                    start = _project(anchor, *shifted)
                else:
                    index = min(range(2), key=lambda index: dist(old[index], anchor))
                    start = shifted[index]
                options.append((dist(start, anchor) + (2. if layer not in anchor_layers else 0.),
                                start, anchor, anchor_layers))
        if options:
            _, start, anchor, anchor_layers = min(options)
            links.append((start, anchor, anchor_layers))
    return links


def _remember_links(board, design, identity, items, old_owner):
    # If the selected segment was previously a generated link, its parent group
    # must stop treating that manually relocated copper as disposable.
    groups = board.all("group")
    nested = set().union(*map(_group_members, groups))
    for group in groups:
        if (group is old_owner or (group.value(default="").startswith(_LINK_GROUP)
                                   and identity in _group_members(group)
                                   and group.identity not in design["locked_ids"] and not is_locked(group))):
            if group.identity in nested:
                members = group.get("members")
                members.items.remove(identity)
            else:
                board.items.remove(group)
    name = _LINK_GROUP + identity
    if not items or any(group.value() == name for group in board.all("group")):
        return
    legacy = bool(board.get("version") and board.get("version").number() < 20240101)
    encode = atom if legacy else quoted
    group = Node("group", (quoted(name),))
    group.set("id" if legacy else "uuid", encode(uuid4()))
    group.set("members", *(encode(item.identity) for item in items))
    board.items.append(group)


def relocate_track(board, data, request, project, *, time_limit=.8):
    """@brief Translate one unlocked straight track and reconnect copper in one draft edit.
    @param board Native PCB draft that the editor will publish after verification.
    @param data Inspection snapshot before the drag.
    @param request Validated segment identity and board-space delta.
    @param project Board and net-class clearance settings.
    @param time_limit Time in seconds for reconnecting the segment leads.
    @return Whether the track moved and how many stationary copper components were reconnected.
    """
    design = data["design"]
    identity = request["uuid"]
    track = next((item for item in design["tracks"] if item["uuid"] == identity), None)
    if not track:
        raise ValueError("The selected straight track is no longer present.")
    if track["locked"]:
        raise ValueError("Unlock the selected track before moving it.")
    dx, dy = request["dx"], request["dy"]
    if not dx and not dy:
        return {"changed": False, "reconnected_leads": 0}

    net, layer, width = track["net"], track["layer"], track["width"]
    shifted = tuple((round(track[key][0] + dx, 9), round(track[key][1] + dy, 9)) for key in ("start", "end"))
    owner, old_links = _owned_links(board, design, identity)
    removed = old_links | {identity}
    links = _contact_links(design, track, removed, shifted)
    spare_copper = {key: [item for item in design[key] if item["uuid"] not in removed] for key in _COPPER}
    layout = NativeClearance({**design, **spare_copper})
    if not layout.clears(*shifted, (layer,), net, width / 2, routing_rules(project, net)):
        raise ValueError("The displaced track would violate copper or board-edge clearance.")

    segment = next(item for item in board.all("segment") if item.identity == identity)
    for key, point in zip(("start", "end"), shifted):
        segment.set(key, *(atom(value) for value in point))
    if old_links:
        board.items[:] = [item for item in board.items if not (isinstance(item, Node) and item.identity in old_links)]
    layout.register(*shifted, (layer,), net, width / 2, uuid=identity)
    deadline = monotonic() + time_limit
    added = []
    for start, end, end_layers in sorted(links, key=lambda link: dist(link[0], link[1])):
        added.extend(route_lead(board, layout, project, net=net, width=width, start=start, end=end,
                                start_layers=(layer,), end_layers=end_layers, deadline=deadline))
    if net and len(net_connections(inspect_board(board)).get(net, ())) > len(net_connections(data).get(net, ())):
        raise ValueError("The revised track would disconnect existing copper.")
    _remember_links(board, design, identity, added, owner)
    return {"changed": True, "reconnected_leads": len(links)}
