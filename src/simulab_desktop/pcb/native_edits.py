"""@brief Apply transactions to a local PCB document without starting a design tool."""

from math import dist, isfinite
import re
from uuid import UUID, uuid4

from .native_clearance import NativeClearance, arc_points, pad_polygon, polygon_edges, routing_rules
from .native_document import Node, atom, inspect_board, net_of, quoted


AUTO_GROUP = "SimuLab Auto Route: "


def _numeric(board):
    version = board.get("version")
    return bool(board.all("net")) or (version is not None and version.number() < 20260206)


def _set_net(board, item, net):
    if _numeric(board):
        match = next((node for node in board.all("net") if node.value(1) == net), None)
        if match is None:
            raise ValueError(f"The board is missing a numeric entry for net {net}.")
        item.set("net", atom(match.value()))
    else:
        item.set("net", quoted(net))


def _uuid(board, item):
    key = str(uuid4())
    version = board.get("version")
    if version is not None and version.number() < 20240101:
        item.set("tstamp", atom(key))
    else:
        item.set("uuid", quoted(key))
    return key


def new_track(board, first, last, layer, net, width):
    """@brief Add a straight tagged copper segment to a native board document."""
    track = Node("segment", (Node("start", first), Node("end", last), Node("width", (width,)),
                             Node("layer", (quoted(layer),))))
    _set_net(board, track, net)
    _uuid(board, track)
    board.items.append(track)
    return track


def new_via(board, point, outer_layers, net, width, drill):
    """@brief Add a native plated through-via spanning the outer copper layers."""
    via = Node("via", (Node("at", point), Node("size", (width,)), Node("drill", (drill,)),
                       Node("layers", tuple(quoted(layer) for layer in outer_layers))))
    _set_net(board, via, net)
    _uuid(board, via)
    board.items.append(via)
    return via


def _property(footprint, name):
    return next((node for node in footprint.all("property") if node.value() == name), None)


def _set_property(footprint, name, value):
    existing = _property(footprint, name)
    if existing is None:
        existing = next((node for node in footprint.all("fp_text") if node.value() == name.casefold()), None)
    if existing is not None:
        existing.items[1] = quoted(value)
    else:
        footprint.items.append(Node("property", (quoted(name), quoted(value), Node("at", (0, 0, 0)),
                                                Node("layer", (quoted("F.Fab"),)), Node("hide", ("yes",)),
                                                Node("effects", (Node("font", (Node("size", (1, 1)),
                                                                              Node("thickness", (.15,)))),)))))


def _side_layer(layer):
    return {"F.": "B.", "B.": "F."}.get(layer[:2], layer[:2]) + layer[2:]


def reorient_footprint(footprint, x, y, angle, side):
    """@brief Update a footprint's board anchor, orientation, and front or back geometry.
    @param footprint Native footprint expression with geometry in footprint coordinates.
    @param x,y Board anchor in millimetres.
    @param angle Absolute board rotation in degrees.
    @param side Front or back population side.
    """
    old_at = footprint.get("at")
    old_angle = old_at.number(2) if old_at else 0.
    layer = footprint.get("layer")
    before = layer.value() if layer is not None else "F.Cu"
    target = "B.Cu" if side == "back" else "F.Cu"
    flip = target != before
    delta = angle - old_angle
    if flip or abs(delta) > 1e-8:
        for item in footprint.items:
            if not isinstance(item, Node) or item.tag in ("at", "layer", "uuid"):
                continue
            at = item.get("at")
            if at is not None:
                # Pad and text angles are stored relative to board axes. Positions are footprint-local.
                heading = at.number(2)
                if flip:
                    heading = 2 * old_angle - heading
                    at.items[1] = atom(-at.number(1))
                heading = (heading + delta + 180) % 360 - 180
                if len(at.items) > 2 and not isinstance(at.items[2], Node):
                    at.items[2] = atom(heading)
                elif heading:
                    at.items.insert(2, atom(heading))
            if flip:
                _reflect_local_geometry(item)
                if item.tag in ("property", "fp_text", "fp_text_box") and (effects := item.get("effects")):
                    justify = effects.get("justify") or effects.set("justify")
                    if "mirror" in justify.items:
                        justify.items.remove("mirror")
                        if not justify.items:
                            effects.items.remove(justify)
                    else:
                        justify.items.append(atom("mirror"))
    footprint.set("at", atom(x), atom(y), atom((angle + 180) % 360 - 180))
    if flip or layer is None:
        footprint.set("layer", quoted(target))


def _reflect_local_geometry(item):
    for child in item.items:
        if not isinstance(child, Node):
            continue
        if child.tag in ("start", "mid", "end", "center", "xy", "offset", "rect_delta") and len(child.items) >= 2:
            child.items[1] = atom(-child.number(1))
        elif child.tag == "angle" and item.tag in ("fp_arc", "gr_arc") and item.get("mid") is None:
            child.items[0] = atom(-child.number())
        elif child.tag in ("layer", "layers"):
            child.items[:] = [quoted(_side_layer(value)) if isinstance(value, str) and value.startswith(("F.", "B.")) else value
                              for value in child.items]
            _reflect_local_geometry(child)
        elif child.tag in ("pts", "primitives", "gr_poly", "gr_arc", "gr_line", "gr_rect", "gr_circle", "polygon", "padstack", "drill"):
            _reflect_local_geometry(child)


def footprint_request(identity, edits):
    """@brief Validate and normalize public footprint editing arguments."""
    try:
        identity = str(UUID(identity))
    except (AttributeError, TypeError, ValueError) as error:
        raise ValueError("Choose a valid placed footprint.") from error
    properties = {key: value for key, value in edits.items() if value is not None}
    for key in ("x", "y", "angle"):
        if key in properties and (type(properties[key]) not in (int, float) or not isfinite(properties[key])
                                  or abs(properties[key]) > 2000):
            raise ValueError("Enter finite board coordinates and rotation.")
    if properties.get("side", "front") not in ("front", "back"):
        raise ValueError("Choose the front or back side.")
    if "locked" in properties and type(properties["locked"]) is not bool:
        raise ValueError("Choose whether the footprint is locked.")
    if "reference" in properties:
        reference = properties["reference"]
        if not isinstance(reference, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_+./-]{0,79}", reference):
            raise ValueError("Enter a valid PCB reference, such as R1 or J2.")
    value = properties.get("value", "")
    if not isinstance(value, str) or len(value) > 400 or (value and not value.isprintable()):
        raise ValueError("Enter a footprint value on one line.")
    return {"operation": "edit-footprint", "uuid": identity, "properties": properties}


def _get_item(board, kinds, identity):
    found = next((node for kind in kinds for node in board.all(kind) if node.identity == identity), None)
    if found is None:
        raise ValueError("The selected PCB item no longer exists. Refresh the board.")
    return found


def _removed_members(board, identities, *, remove_items):
    if remove_items:
        board.items[:] = [node for node in board.items if not (isinstance(node, Node) and node.identity in identities)]
    for group in board.all("group"):
        members = group.get("members")
        if members is not None and any(member in identities for member in members.items):
            members.items[:] = [member for member in members.items if member not in identities]
            if not members.items and group.value(default="").startswith((AUTO_GROUP, "SimuLab Track Links: ")):
                board.items.remove(group)


def _edit_footprint(board, data, request, project, *, route_time_limit):
    identity, edits = request["uuid"], request["properties"]
    placements = data["info"]["footprint_locations"]
    original = next((part for part in placements if part["uuid"] == identity), None)
    if original is None:
        raise ValueError("The selected footprint no longer exists.")
    original = {**original, "angle": original["angle"] % 360}
    updated = {**original, **edits}
    updated["angle"] %= 360
    if all(original.get(key) == updated.get(key) for key in ("x", "y", "angle", "side", "locked", "reference", "value")):
        return {"changed": False, "removed_tracks": 0}
    if original["group_locked"]:
        raise ValueError("This footprint belongs to a locked group.")
    if original["reference"] != updated["reference"] and any(p["uuid"] != identity and
            p["reference"].casefold() == updated["reference"].casefold() for p in placements):
        raise ValueError(f"Reference {updated['reference']} already belongs to another footprint.")
    footprint = _get_item(board, ("footprint", "module"), identity)
    rerouted_nets, pending_routes = 0, False
    if any(original[key] != updated[key] for key in ("x", "y", "angle", "side")):
        from .native_placement_routes import plan_placement_routes, reroute_placement

        if original["locked"] and updated["locked"]:
            raise ValueError("Unlock this footprint before moving or rotating it.")
        design = data["design"]
        layout = NativeClearance(design)
        pads = [pad for pad in design["pads"] if pad.get("footprint_uuid") == identity]
        nets = {pad["net"] for pad in pads if pad["net"]}
        if any(zone.get("net") in nets and not zone.get("managed") for zone in design.get("zones", ())):
            raise ValueError("This footprint touches a copper zone. Refill the zone after changing the layout in the board editor.")
        plan = plan_placement_routes(data, layout, identity)
        reorient_footprint(footprint, updated["x"], updated["y"], updated["angle"], updated["side"])
        data = inspect_board(board)
        current = next(p for p in data["info"]["footprint_locations"] if p["uuid"] == identity)
        outline = design.get("outline")
        if outline and not {"x", "y"}.intersection(edits) and current["bounds"]:
            left, top, right, bottom = current["bounds"]
            x1, y1 = outline["x"], outline["y"]
            x2, y2 = x1 + outline["width"], y1 + outline["height"]
            dx = x1 + .25 - left if left < x1 else min(0., x2 - .25 - right) if right > x2 else 0.
            dy = y1 + .25 - top if top < y1 else min(0., y2 - .25 - bottom) if bottom > y2 else 0.
            if dx or dy:
                reorient_footprint(footprint, updated["x"] + dx, updated["y"] + dy, updated["angle"], updated["side"])
                data = inspect_board(board)
                current = next(p for p in data["info"]["footprint_locations"] if p["uuid"] == identity)
        _check_placement(data, layout, current, project, plan.retire)
        if plan.nets:
            if reroute_placement(board, plan, project, time_limit=route_time_limit):
                rerouted_nets = len(plan.nets)
            else:
                _check_placement(data, layout, current, project, ())
                pending_routes = True
    if original["reference"] != updated["reference"]:
        if original.get("id") and _property(footprint, "SimuLab Schematic Reference") is None:
            _set_property(footprint, "SimuLab Schematic Reference", original["reference"])
        _set_property(footprint, "Reference", updated["reference"])
    if original.get("value") != updated.get("value"):
        _set_property(footprint, "Value", updated["value"])
    if original["locked"] != updated["locked"]:
        if updated["locked"]:
            footprint.set("locked", "yes")
        else:
            footprint.items[:] = [node for node in footprint.items if node != "locked" and
                                  not (isinstance(node, Node) and node.tag == "locked")]
    return {"changed": True, "removed_tracks": 0, "rerouted_nets": rerouted_nets, "pending_routes": pending_routes}


def _check_placement(data, old_layout, footprint, project, removed):
    if footprint["bounds"]:
        left, top, right, bottom = footprint["bounds"]
        bounds = ((left, top), (right, top), (right, bottom), (left, bottom))
        if not all(old_layout.inside(first, last) for first, last in polygon_edges(bounds)):
            raise ValueError("The footprint would extend outside the closed board outline.")
        for other in data["info"]["footprint_locations"]:
            if other["uuid"] != footprint["uuid"] and other["side"] == footprint["side"] and other["bounds"]:
                x1, y1, x2, y2 = other["bounds"]
                if min(right, x2) > max(left, x1) and min(bottom, y2) > max(top, y1):
                    raise ValueError(f"The footprint would overlap {other['reference']}.")
    for pad in data["design"]["pads"]:
        if pad.get("footprint_uuid") != footprint["uuid"]:
            continue
        rules = routing_rules(project, pad["net"])
        # Checking pad edges plus its center covers newly introduced copper contacts.
        x, y = pad["x"], pad["y"]
        polygon = pad_polygon(pad)
        lines = (*polygon_edges(polygon), *((point, (x, y)) for point in polygon))
        if any(old_layout.hits(first, last, pad["layers"], pad["net"], 0., rules,
                               ignore=removed, owner=footprint["uuid"]) for first, last in lines):
            raise ValueError("The footprint's pads would violate a copper clearance.")


def _route(board, design, request, project):
    pads = {pad["uuid"]: pad for pad in design["pads"] if pad["layers"]}
    first, last = (pads.get(request[key]) for key in ("start", "end"))
    if not first or not last or first is last or not first["net"] or first["net"] != last["net"]:
        raise ValueError("Choose two different pads on the same net.")
    layer, width, net = request["layer"], request["width"], first["net"]
    changes = request["transitions"]
    final_layer = list(changes.values())[-1] if changes else layer
    if layer not in first["layers"] or final_layer not in last["layers"]:
        raise ValueError("Choose a route layer present on each endpoint pad.")
    rules = routing_rules(project, net)
    if width < rules.minimum_width:
        raise ValueError(f"Track width must meet the board minimum of {rules.minimum_width:g} mm.")
    layout = NativeClearance(design)
    points = [(first["x"], first["y"]), *map(tuple, request["waypoints"]), (last["x"], last["y"])]
    tracks, vias, length = 0, 0, 0.
    existing = {(round(row["x"], 6), round(row["y"], 6)) for row in design.get("vias", ())
                if row["net"] == net and set(layout.layers).issubset(row["layers"])}
    segments = {(frozenset((tuple(row["start"]), tuple(row["end"]))), row["layer"], row["net"], row["width"])
                for row in design["tracks"]}
    for index, (start, end) in enumerate(zip(points, points[1:])):
        if index - 1 in changes:
            layer = changes[index - 1]
            if layer not in layout.layers:
                raise ValueError("Choose an enabled copper layer for the through-via.")
            if dist(points[index - 1], start) < 1e-6 or dist(start, end) < 1e-6:
                raise ValueError("Place each via between two nonzero track segments.")
            key = tuple(round(value, 6) for value in start)
            if key not in existing:
                if not layout.clears(start, start, layout.layers, net, rules.via_width / 2, rules, via=True):
                    raise ValueError("The through-via would violate copper, drill, or board-edge clearance.")
                new_via(board, start, ("F.Cu", "B.Cu"), net, rules.via_width, rules.drill)
                layout.register(start, start, layout.layers, net, rules.via_width / 2, rules.drill)
                existing.add(key)
                vias += 1
        if dist(start, end) < 1e-6:
            continue
        key = frozenset((start, end)), layer, net, width
        if key in segments:
            continue
        if not layout.inside(start, end, width / 2 + rules.edge):
            raise ValueError("The route would extend outside the board outline or cross its edge clearance.")
        if layout.hits(start, end, (layer,), net, width / 2, rules):
            raise ValueError("The route would violate copper clearance on its layer.")
        new_track(board, start, end, layer, net, width)
        segments.add(key)
        tracks += 1
        length += dist(start, end)
    return {"changed": bool(tracks or vias), "tracks_added": tracks, "vias_added": vias,
            "length_mm": length, "net": net, "layer": request["layer"]}


def _track_edit(board, design, request, project):
    identity = request["uuid"]
    track = next((item for item in design["tracks"] if item["uuid"] == identity), None)
    if track is None:
        raise ValueError("The selected segment is no longer present.")
    if track["locked"]:
        raise ValueError("The selected segment is locked.")
    operation = request["operation"]
    if operation != "edit-track":
        net = track["net"]
        if operation == "delete-track":
            _removed_members(board, {identity}, remove_items=True)
            return {"changed": True}
        if not net:
            raise ValueError("Select a track on a named net.")
        items = [row for kind in ("tracks", "vias", "arcs") for row in design.get(kind, ()) if row["net"] == net]
        if any(item["locked"] for item in items):
            raise ValueError("This net includes locked copper. Unlock it before unrouting the net.")
        vias = sum(row["net"] == net for row in design.get("vias", ()))
        _removed_members(board, {item["uuid"] for item in items}, remove_items=True)
        return {"changed": bool(items), "net": net, "removed_tracks": len(items) - vias, "removed_vias": vias}
    width = track["width"] if request["width"] is None else request["width"]
    layer = request["layer"] or track["layer"]
    if width == track["width"] and layer == track["layer"]:
        return {"changed": False, "layer": layer, "width": width}
    layout, rules = NativeClearance(design), routing_rules(project, track["net"])
    if layer not in layout.layers or width < rules.minimum_width:
        raise ValueError("Choose an enabled copper layer and a width that meets the board minimum.")
    start, end = track["start"], track["end"]
    if not layout.inside(start, end, width / 2 + rules.edge) or layout.hits(
            start, end, (layer,), track["net"], width / 2, rules, ignore=(identity,)):
        raise ValueError("The segment would violate copper or board-edge clearance.")
    node = _get_item(board, ("segment",), identity)
    node.set("layer", quoted(layer))
    node.set("width", atom(width))
    if layer != track["layer"] and track["net"]:
        from .native_connectivity import net_connections

        before = net_connections({"design": design}).get(track["net"], ())
        after = net_connections(inspect_board(board)).get(track["net"], ())
        if len(after) > len(before):
            raise ValueError("Changing the segment's layer would disconnect copper. Add a via or reroute the net.")
    _removed_members(board, {identity}, remove_items=False)
    return {"changed": True, "width": width, "layer": layer}


def _resize(board, data, request):
    design = data["design"]
    outline = design.get("outline")
    if not outline or design.get("outline_locked"):
        raise ValueError("Select an unlocked rectangular board outline.")
    width, height = request["width"], request["height"]
    result = {"changed": (width, height) != (outline["width"], outline["height"]), "width": width, "height": height}
    if not result["changed"]:
        return result
    x, y = outline["x"], outline["y"]
    envelopes = [part["bounds"] for part in data["info"]["footprint_locations"] if part["bounds"]]
    for kind in ("tracks", "arcs", "vias", "zones"):
        for item in design.get(kind, ()):
            if kind == "vias":
                points, radius = [(item["x"], item["y"])], item["size"] / 2
            elif kind == "zones":
                points, radius = [p for polygon in item.get("polygons", ()) for p in polygon], 0.
            else:
                points = arc_points(item["start"], item["mid"], item["end"]) if kind == "arcs" else (item["start"], item["end"])
                radius = item["width"] / 2
            if points:
                envelopes.append((min(p[0] for p in points) - radius, min(p[1] for p in points) - radius,
                                  max(p[0] for p in points) + radius, max(p[1] for p in points) + radius))
    if any(left < x or top < y or right > x + width or bottom > y + height for left, top, right, bottom in envelopes):
        raise ValueError("The resized outline would leave a footprint, track, via or zone outside the board.")
    for kind in ("gr_rect", "gr_line"):
        for item in board.all(kind):
            layer = item.get("layer")
            if layer is None or layer.value() != "Edge.Cuts":
                continue
            for key in ("start", "end"):
                point = item.get(key)
                point.items[:2] = [atom(x if point.number() == x else x + width),
                                    atom(y if point.number(1) == y else y + height)]
    return result


def apply_native_edit(document, request, project, *, inspection=None, route_time_limit=None):
    """@brief Apply a validated edit request to a disposable draft of a local PCB.
    @param document Mutable draft board document. The caller publishes only on success.
    @param request Edit operation and board-space arguments.
    @param project Parsed companion project settings for geometry checks.
    @param inspection Optional read-only model of the board before editing.
    @param route_time_limit Optional shorter planning budget for a live movement frame, in seconds.
    @return Change flag and operation-specific result details.
    """
    operation = request["operation"]
    if operation == "place-footprint":
        from .native_sync import place_standalone_footprint

        return place_standalone_footprint(document, request)
    if operation == "edit-title-block":
        from .title_block import edit_title_block

        return edit_title_block(document, request)
    data = inspect_board(document) if inspection is None else inspection
    if operation == "edit-footprint":
        return _edit_footprint(document, data, request, project,
                               route_time_limit=1.5 if route_time_limit is None else route_time_limit)
    if operation == "route":
        return _route(document, data["design"], request, project)
    if operation == "move-track":
        from .native_track_move import relocate_track

        return relocate_track(document, data, request, project,
                              time_limit=.8 if route_time_limit is None else route_time_limit)
    if operation == "draw-artwork":
        from .native_artwork import draw_board_artwork

        return draw_board_artwork(document, request)
    if operation == "edit-objects":
        from .native_objects import edit_board_objects

        return edit_board_objects(document, data, request, project,
                                  route_time_limit=1.5 if route_time_limit is None else route_time_limit)
    if operation == "copper-pour":
        from .native_copper_pour import pour_copper

        return pour_copper(document, data, request, project)
    if operation == "refill-copper":
        from .native_copper_pour import refill_generated_zones

        return refill_generated_zones(document, project)
    if operation == "resize":
        return _resize(document, data, request)
    return _track_edit(document, data["design"], request, project)
