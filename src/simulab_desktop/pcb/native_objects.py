"""@brief Edit a selection of native PCB objects in one board transaction."""

from dataclasses import dataclass
from math import dist, isfinite

from .native_artwork import resize_artwork_image
from .native_clearance import NativeClearance, arc_points, routing_rules
from .native_connectivity import net_connections
from .native_document import (Node, _rotate, _text, arc_geometry, atom, footprint_property, indexed_nodes,
                              inspect_board, is_locked, net_of, net_table, parse, point, quoted)
from .native_edits import (_check_placement, _numeric, _removed_members, _set_net, _set_property,
                           _uuid, reorient_footprint)
from .native_placement_routes import PlacementRouting, plan_placement_routes, reroute_placement


_FOOTPRINTS = {"footprint", "module"}
_COPPER = {"segment", "arc", "via"}
_GRAPHICS = {"gr_line", "gr_rect", "gr_circle", "gr_arc", "gr_poly", "gr_curve"}
_TEXT = {"gr_text", "property", "fp_text"}
_BOARD_OBJECTS = _FOOTPRINTS | _COPPER | _GRAPHICS | {"gr_text", "image"}


@dataclass(frozen=True)
class _Object:
    key: str
    node: Node
    owner: Node | None = None
    owner_key: str = ""


def _objects(document, ids):
    keys = set(ids)
    found = {}
    for key, node in indexed_nodes(document):
        if key in keys and node.tag in _BOARD_OBJECTS:
            found[key] = _Object(key, node)
        if node.tag in _FOOTPRINTS:
            found.update({child_key: _Object(child_key, child, node, key)
                          for child_key, child in indexed_nodes(node, prefix=key)
                          if child_key in keys and child.tag in _TEXT})
    if keys - found.keys():
        raise ValueError("A selected PCB object no longer exists.")
    return [item for item in found.values() if item.owner_key not in keys]


def copy_board_objects(document, ids):
    """@brief Serialize a selection for pasting into a native PCB, including between sheets."""
    items = []
    nets = net_table(document)
    for item in _objects(document, ids):
        node = item.node
        if item.owner is not None:
            label = _text(node, item.owner)
            if label is None:
                continue
            fields = [field for tag in ("layer", "effects") if (field := node.get(tag)) is not None]
            node = Node("gr_text", (quoted(label["text"]), Node("at", (label["x"], label["y"], label["angle"])), *fields))
        elif node.tag in _COPPER | _FOOTPRINTS:
            node = parse(node.dump())
            electrical = node.all("pad") if node.tag in _FOOTPRINTS else [node]
            for copper in electrical:
                copper.set("net", quoted(net_of(document, copper, nets=nets)))
        items.append(node.dump())
    return tuple(items)


def _coordinate(value):
    if len(value) != 2:
        raise ValueError("Provide a PCB X/Y coordinate.")
    xy = tuple(float(axis) for axis in value)
    if not all(isfinite(axis) and abs(axis) < 100000 for axis in xy):
        raise ValueError("PCB coordinates must be finite millimetres.")
    return xy


def _transform(request):
    action = request["action"]
    angle = float(request.get("angle", 0.)) if action == "rotate" else 0.
    if not isfinite(angle) or angle % 90:
        raise ValueError("Rotate the selection in 90 degree increments.")
    dx, dy = _coordinate((request.get("dx", 0.), request.get("dy", 0.)))
    pivot_x, pivot_y = _coordinate(request.get("pivot", (0., 0.)))

    def apply(xy):
        x, y = _rotate((xy[0] - pivot_x, xy[1] - pivot_y), angle)
        return x + pivot_x + dx, y + pivot_y + dy

    return apply, (angle + 180.) % 360. - 180.


def _unlocked(items, locked):
    if any(is_locked(node) or node.identity in locked for item in items
           for node in (item.node, item.owner) if node is not None):
        raise ValueError("Unlock the selected PCB objects before changing them.")


def _position(field, coordinates):
    field.items[:2] = [atom(axis) for axis in coordinates]


def _transform_object(item, apply, angle):
    node = item.node
    at = node.get("at")
    if node.tag in _FOOTPRINTS:
        if not node.identity:
            raise ValueError("This footprint is missing its PCB identity.")
        layer = node.get("layer")
        side = "back" if layer and layer.value() == "B.Cu" else "front"
        reorient_footprint(node, *apply(point(at)), (at.number(2) if at else 0.) + angle, side)
    elif node.tag in _TEXT:
        current = _text(node, item.owner)
        if current is None:
            raise ValueError("Show the selected text before editing it.")
        x, y = apply((current["x"], current["y"]))
        if item.owner is not None:
            origin = item.owner.get("at")
            ox, oy = point(origin)
            x, y = _rotate((x - ox, y - oy), -origin.number(2) if origin else 0.)
        heading = (current["angle"] + angle + 180.) % 360. - 180.
        if at is None:
            node.set("at", atom(x), atom(y), atom(heading))
        else:
            _position(at, (x, y))
            count = 3 if len(at.items) > 2 and not isinstance(at.items[2], Node) else 2
            at.items[2:count] = [atom(heading)]
    else:
        for tag in ("start", "mid", "end", "center", "at"):
            if field := node.get(tag):
                _position(field, apply(point(field)))
        if coordinates := node.get("pts"):
            for field in coordinates.all("xy"):
                _position(field, apply(point(field)))
        if node.tag == "image" and angle:
            rotate = node.get("rotate")
            node.set("rotate", atom(((rotate.number() if rotate else 0.) + angle) % 360.))


def _resize_object(document, item, request):
    node = item.node
    if node.tag == "image" and "image_axis" in request:
        resize_artwork_image(document, node, size=request.get("image_size"), center=request.get("image_center"),
                             axis=request["image_axis"], png=request.get("png"))
        return
    if node.tag in _TEXT or node.tag == "image":
        factor = float(request.get("scale", 0.))
        if not .01 <= factor <= 100.:
            raise ValueError("Choose a resize factor between 1% and 10000%.")
        if node.tag == "image":
            scale = node.get("scale")
            node.set("scale", atom(factor * (scale.number(default=1.) if scale else 1.)))
        else:
            effects = node.get("effects") or node.set("effects")
            font = effects.get("font") or effects.set("font")
            size = point(font.get("size")) if font.get("size") is not None else (1., 1.)
            new_size = tuple(axis * factor for axis in size)
            if not all(.05 <= axis <= 100. for axis in new_size):
                raise ValueError("PCB text must be between 0.05 and 100 mm high and wide per character.")
            thickness = font.get("thickness")
            font.set("size", *(atom(axis) for axis in new_size))
            font.set("thickness", atom(max(.01, (thickness.number() if thickness else .15) * factor)))
        return
    if node.tag not in _GRAPHICS:
        raise ValueError("Choose a drawing, label or reference image to resize.")
    coordinates = tuple(_coordinate(xy) for xy in request.get("points", ()))
    if node.tag in {"gr_poly", "gr_curve"}:
        fields = node.get("pts").all("xy")
    elif node.tag == "gr_arc":
        if node.get("mid") is None:
            raise ValueError("Redraw this legacy arc to give it three editable points.")
        fields = [node.get(tag) for tag in ("start", "mid", "end")]
        if len(coordinates) != 3 or arc_geometry(*coordinates) is None:
            raise ValueError("Keep the three arc points separated and off a straight line.")
    else:
        fields = [node.get(tag) for tag in (("center", "end") if node.tag == "gr_circle" else ("start", "end"))]
    if len(coordinates) != len(fields) or len(set(coordinates)) < 2:
        raise ValueError("The drawing must keep distinct points.")
    if node.tag == "gr_rect" and any(abs(a - b) < .01 for a, b in zip(*coordinates)):
        raise ValueError("The rectangle must have a width and height of at least 0.01 mm.")
    if node.tag in {"gr_line", "gr_circle"} and dist(*coordinates) < .01:
        raise ValueError("The drawing is too small.")
    for field, xy in zip(fields, coordinates):
        _position(field, xy)


def _fresh_copy(document, node, isolated_net):
    disallowed = {"uuid", "tstamp", "locked", "path", "sheetname", "sheetfile"}
    keep = []
    for field in node.items:
        if (node.tag in _FOOTPRINTS and isinstance(field, Node) and field.tag == "property"
                and field.value(default="").startswith("SimuLab ")):
            continue
        if field != "locked" and (not isinstance(field, Node) or field.tag not in disallowed):
            keep.append(field)
    node.items[:] = keep
    if node.tag in _COPPER | {"pad"}:
        source = node.get("net")
        net = isolated_net(source.value(default="")) if source is not None else ""
        node.items[:] = [field for field in node.items if not isinstance(field, Node) or field.tag not in {"net", "net_name"}]
        if net:
            _set_net(document, node, net)
            if node.tag == "pad" and _numeric(document):
                node.get("net").items.append(quoted(net))
        elif node.tag in _COPPER:
            node.set("net", atom(0) if _numeric(document) else quoted(""))
    for field in tuple(node.items):
        if isinstance(field, Node) and (field.identity or field.tag == "pad"):
            _fresh_copy(document, field, isolated_net)
    return _uuid(document, node)


def _paste(document, before, request):
    apply, angle = _transform(request)
    references = {part["reference"].casefold() for part in before["info"]["footprint_locations"]}
    layers = set(before["info"]["layers"])
    names = set(net_table(document).values())
    for key in ("pads", "tracks", "arcs", "vias", "zones"):
        names.update(item["net"] for item in before["design"][key])
    existing = {name.casefold() for name in names}
    numeric = _numeric(document)
    next_id = max((int(key) for key in net_table(document) if key.isdecimal()), default=0) + 1
    isolated = {}

    def isolated_net(source):
        nonlocal next_id
        if not source:
            return ""
        if source not in isolated:
            name, index = f"{source}_COPY", 0
            while name.casefold() in existing:
                index += 1
                name = f"{source}_COPY{index}"
            existing.add(name.casefold())
            isolated[source] = name
            if numeric:
                # The net table precedes drawings and placed copper in legacy PCB files.
                insert_at = 1 + max((index for index, field in enumerate(document.items)
                                     if isinstance(field, Node) and field.tag in {"layers", "setup", "net"}), default=-1)
                document.items.insert(insert_at, Node("net", (atom(next_id), quoted(name))))
                next_id += 1
        return isolated[source]

    copied = []
    for source in request.get("items", ()):
        node = parse(source)
        if node.tag not in _BOARD_OBJECTS:
            raise ValueError("The PCB clipboard contains an unsupported object.")
        layer = node.get("layer")
        layers_field = node.get("layers")
        if ((layer is not None and layer.value() not in layers) or
                (layers_field is not None and any(name not in layers for name in layers_field.items))):
            raise ValueError("Enable the copied object's layer on this PCB before pasting.")
        identity = _fresh_copy(document, node, isolated_net)
        if node.tag in _FOOTPRINTS:
            base = footprint_property(node, "Reference") or "REF"
            reference, index = base, 0
            while reference.casefold() in references:
                index += 1
                reference = f"{base}_COPY{index}"
            _set_property(node, "Reference", reference)
            references.add(reference.casefold())
        item = _Object(identity, node)
        _transform_object(item, apply, angle)
        document.items.append(node)
        copied.append(item)
    return copied


def _placement_plan(before, footprints, selected):
    design = before["design"]
    layout = NativeClearance(design)
    nets = {pad["net"] for pad in design["pads"] if pad["footprint_uuid"] in footprints and pad["net"]}
    if any(zone.get("net") in nets and not zone.get("managed") for zone in design.get("zones", ())):
        raise ValueError("The selection touches an imported copper zone. Refill the zone in the board editor after moving it.")
    plans = [plan_placement_routes(before, layout, key) for key in footprints]
    widths = {}
    for plan in plans:
        for net, width in plan.widths.items():
            widths[net] = max(width, widths.get(net, 0.))
    return PlacementRouting(frozenset().union(*(plan.nets for plan in plans)),
                            frozenset().union(*(plan.retire for plan in plans)) - selected, widths)


def _validate_copper(snapshot, project, footprints, copper, retired):
    layout = NativeClearance(snapshot["design"])
    for part in snapshot["info"]["footprint_locations"]:
        if part["uuid"] in footprints:
            _check_placement(snapshot, layout, part, project, retired)
    rows = [row for kind in ("tracks", "arcs", "vias") for row in snapshot["design"][kind] if row["uuid"] in copper]
    for row in rows:
        is_via = "size" in row
        radius = row["size"] / 2 if is_via else row["width"] / 2
        if is_via:
            vertices = ((row["x"], row["y"]),) * 2
        elif "mid" in row:
            vertices = arc_points(row["start"], row["mid"], row["end"])
        else:
            vertices = row["start"], row["end"]
        rules = routing_rules(project, row["net"])
        if any(not layout.inside(first, last, radius + rules.edge)
               or layout.hits(first, last, row["layers"], row["net"], radius, rules,
                              via=is_via, ignore=retired | {row["uuid"]})
               for first, last in zip(vertices, vertices[1:])):
            raise ValueError("The selected copper would violate a board or clearance limit.")


def edit_board_objects(document, before, request, project, *, route_time_limit=1.5):
    """@brief Transform, resize, remove or paste PCB canvas objects as one editable operation."""
    action = request["action"]
    if action == "paste":
        items = _paste(document, before, request)
    else:
        items = _objects(document, request.get("ids", ()))
        _unlocked(items, before["design"]["locked_ids"])
    if not items:
        return {"changed": False}
    footprints = {item.node.identity for item in items if item.node.tag in _FOOTPRINTS}
    copper = {item.node.identity for item in items if item.node.tag in _COPPER}
    plan = _placement_plan(before, footprints, copper) if footprints and action != "paste" else None
    if action in {"move", "rotate"}:
        apply, angle = _transform(request)
        if not angle and apply((0., 0.)) == (0., 0.):
            return {"changed": False}
        for item in items:
            _transform_object(item, apply, angle)
    elif action == "resize" and len(items) == 1:
        _resize_object(document, items[0], request)
    elif action == "delete":
        for item in items:
            if item.owner is not None and item.node.value(default="").casefold() in {"reference", "value"}:
                item.node.set("hide", "yes")
            else:
                (item.owner if item.owner is not None else document).items.remove(item.node)
        _removed_members(document, {item.node.identity for item in items if item.node.identity}, remove_items=False)
    elif action != "paste":
        raise ValueError("Choose a supported selection edit.")
    if (footprints or copper) and action != "delete":
        _validate_copper(inspect_board(document), project, footprints, copper, plan.retire if plan else frozenset())
    if plan and plan.nets and not reroute_placement(document, plan, project, time_limit=route_time_limit):
        raise ValueError("The selected footprints could not be rerouted at that location.")
    if (copper or plan and plan.nets) and action in {"move", "rotate"}:
        previous = net_connections(before)
        updated = net_connections(inspect_board(document))
        if any(len(guides) > len(previous.get(net, ())) for net, guides in updated.items()):
            raise ValueError("Move or rotate the connected copper and pads together to preserve their routes.")
    return {"changed": True, "selected_ids": tuple(item.key for item in items) if action == "paste" else (),
            "rerouted_nets": len(plan.nets) if plan else 0}
