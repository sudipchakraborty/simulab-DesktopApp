"""@brief Fill marked copper polygons in process with stored PCB clearance geometry."""

from fnmatch import fnmatchcase
from math import acos, ceil, cos, dist, isfinite, pi, sin
from uuid import uuid4

from shapely import GeometryCollection, LineString, Point, Polygon, box, make_valid, set_precision, union_all
from shapely.affinity import rotate, translate
from shapely.geometry.polygon import orient

from .native_clearance import _edge_rings, routing_rules
from .native_document import (
    MANAGED_COPPER_ZONE_NAME, Node, arc_geometry, atom, footprint_point, inspect_board, is_managed_zone,
    net_of, net_table, point, quoted,
)


_GRID = .000001
_TOLERANCE = _GRID * 6
_CURVE_ERROR = .004
_QUADRANT_STEPS = 24


def _polygons(geometry):
    if geometry.is_empty:
        return
    if geometry.geom_type == "Polygon":
        yield geometry
    elif geometry.geom_type in ("MultiPolygon", "GeometryCollection"):
        for part in geometry.geoms:
            yield from _polygons(part)


def _buffer(geometry, distance, *, outside=True):
    radius = distance / cos(pi / (4 * _QUADRANT_STEPS)) if outside else distance
    return geometry.buffer(radius, quad_segs=_QUADRANT_STEPS)


def _arc_points(first, middle, last):
    geometry = arc_geometry(first, middle, last)
    if geometry is None:
        return first, middle, last
    (x, y), radius, angle, sweep = geometry
    step = 2 * acos(max(-1., 1 - _CURVE_ERROR / radius))
    count = max(2, ceil(abs(sweep) / min(pi / 8, step)))
    return (first, *((x + radius * cos(angle + sweep * i / count), y + radius * sin(angle + sweep * i / count))
                     for i in range(1, count)), last)


def _circle_points(center, end):
    radius = dist(center, end)
    if radius <= 0:
        return ()
    step = 2 * acos(max(-1., 1 - _CURVE_ERROR / radius))
    count = max(16, ceil(2 * pi / step))
    return tuple((center[0] + radius * cos(i * 2 * pi / count), center[1] + radius * sin(i * 2 * pi / count))
                 for i in range(count))


def _board_region(design, rules):
    edges = []
    for edge in design["edges"]:
        if edge["kind"] == "arc" and len(edge["points"]) == 3:
            points = _arc_points(*edge["points"])
            edges.extend({"kind": "line", "points": (first, last)} for first, last in zip(points, points[1:]))
        elif edge["kind"] == "circle" and len(edge["points"]) == 2:
            edges.append({"kind": "poly", "points": _circle_points(*edge["points"])})
        else:
            edges.append(edge)
    rings = _edge_rings(edges)
    if not rings:
        raise ValueError("Close the board outline on Edge.Cuts before pouring copper.")
    outline = GeometryCollection()
    for ring in rings:
        contour = Polygon(ring)
        if not contour.is_valid or contour.area <= 0:
            raise ValueError("Copper pour requires simple, closed Edge.Cuts contours.")
        if not outline.is_empty and outline.boundary.intersects(contour.boundary):
            raise ValueError("Copper pour requires Edge.Cuts contours that do not intersect.")
        outline = outline.symmetric_difference(contour)
    curved = any(edge["kind"] in ("arc", "circle") for edge in design["edges"])
    return _buffer(outline, -(rules.edge + _TOLERANCE + (_CURVE_ERROR if curved else 0)))


def _pad_geometry(pad, *, drill=False, outside=True, center=None):
    width, height = pad["drill" if drill else "size"]
    if width <= 0 or height <= 0:
        return GeometryCollection()
    shape = "oval" if drill else pad.get("shape", "rect")
    a, b = width / 2, height / 2
    if shape in ("circle", "oval"):
        x, y = max(0., a - b), max(0., b - a)
        centerline = LineString(((-x, -y), (x, y))) if x or y else Point(0., 0.)
        geometry = _buffer(centerline, min(a, b), outside=outside)
    elif shape == "roundrect":
        radius = max(0., min(min(a, b), min(width, height) * pad.get("roundrect_ratio", .25)))
        x, y = a - radius, b - radius
        inner = (box(-x, -y, x, y) if x and y else
                 LineString(((-x, -y), (x, y))) if x or y else Point(0., 0.))
        geometry = _buffer(inner, radius, outside=outside) if radius else inner
    elif shape == "chamfered_rect" and not outside:
        # Edge midpoints are inside every supported chamfered rectangle.
        geometry = Polygon(((-a, 0.), (0., -b), (a, 0.), (0., b)))
    else:
        geometry = box(-a, -b, a, b)
    angle = -pad.get("angle", 0.)
    x, y = center if center is not None else (pad["x"], pad["y"])
    return translate(rotate(geometry, angle, origin=(0., 0.)) if angle else geometry, xoff=x, yoff=y)


def _graphic_geometry(shape):
    points, kind = shape["points"], shape["kind"]
    if not points:
        return GeometryCollection()
    width = max(shape.get("width", 0.), _TOLERANCE)
    solid = shape.get("fill") in ("yes", "solid")
    if kind == "circle" and len(points) == 2:
        center, edge = points
        radius = dist(center, edge)
        geometry = _buffer(Point(center), radius + width / 2)
        if not solid and radius > width / 2:
            geometry = geometry.difference(_buffer(Point(center), radius - width / 2, outside=False))
        return geometry
    if kind == "line" and len(points) == 2:
        return _buffer(LineString(points), width / 2)
    if kind == "arc" and len(points) == 3:
        return _buffer(LineString(_arc_points(*points)), width / 2 + _CURVE_ERROR)
    if kind == "rect" and len(points) >= 2:
        (x1, y1), (x2, y2) = points[:2]
        geometry = box(min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
    elif kind == "poly" and len(points) >= 3:
        geometry = make_valid(Polygon(points))
    else:
        return _buffer(LineString(points).convex_hull, width / 2) if len(points) > 1 else _buffer(Point(points[0]), width / 2)
    return _buffer(geometry if solid else geometry.boundary, width / 2)


def _zone_geometry(outlines, footprint=None, *, filled=False):
    pieces = []
    for outline in outlines:
        coordinates = [point(vertex) for vertex in (outline.get("pts") or Node("pts")).all("xy")]
        if footprint is not None:
            coordinates = [footprint_point(footprint, position) for position in coordinates]
        if len(coordinates) >= 3:
            pieces.append(union_all(list(_polygons(make_valid(Polygon(coordinates))))))
    if filled:
        return union_all(pieces)
    region = GeometryCollection()
    for geometry in pieces:
        region = region.symmetric_difference(geometry)
    return region


def _on_layer(zone, layer):
    single, multiple = zone.get("layer"), zone.get("layers")
    masks = multiple.items if multiple is not None else (single.value(default=""),) if single is not None else ()
    return any(isinstance(mask, str) and (fnmatchcase(layer, mask) or (mask == "F&B.Cu" and layer in ("F.Cu", "B.Cu")))
               for mask in masks)


def _zone_obstacles(board, layer, net, candidate, clearance, blockers, anchors):
    def add_zone(zone, footprint=None):
        if not _on_layer(zone, layer):
            return
        keepout = zone.get("keepout")
        if keepout is not None:
            pads = keepout.get("copperpour")
            if pads is None or pads.value() != "allowed":
                blockers.append(_zone_geometry(zone.all("polygon"), footprint))
            return
        fills = [fill for fill in zone.all("filled_polygon") if _on_layer(fill, layer)]
        if any(fill.get("island") is not None for fill in fills) and net and net_of(board, zone) == net:
            fills = [fill for fill in fills if fill.get("island") is None]
        if net and net_of(board, zone) == net:
            if fills:
                anchors.append(_zone_geometry(fills, footprint, filled=True).intersection(candidate))
        else:
            # Keep existing stored copper clear. An unfilled foreign zone still reserves its outline.
            foreign = _zone_geometry(fills or zone.all("polygon"), footprint, filled=bool(fills))
            if foreign.intersects(candidate):
                blockers.append(_buffer(foreign, clearance))

    for zone in board.all("zone"):
        add_zone(zone)
    for footprint in board.all("footprint") + board.all("module"):
        for zone in footprint.all("zone"):
            add_zone(zone, footprint)


def _drill_offsets(board):
    offsets = {}
    for footprint in board.all("footprint") + board.all("module"):
        for pad in footprint.all("pad"):
            drill = pad.get("drill")
            offset = drill.get("offset") if drill is not None else None
            if offset is not None:
                # Drill offset is measured in pad axes. Rotation uses screen convention.
                at = pad.get("at")
                angle = -(at.number(2) if at is not None else 0.) * pi / 180
                center = footprint_point(footprint, point(at))
                x, y = point(offset)
                offsets[footprint.identity, pad.identity, pad.value(default=""), *center] = (
                    x * cos(angle) - y * sin(angle), x * sin(angle) + y * cos(angle),
                )
    return offsets


def _copper_regions(board, design, polygon, layer, net, clearance, project, *, allow_empty=False):
    rules = routing_rules(project, net)
    clearance = max(clearance, rules.clearance) + _TOLERANCE
    candidate = polygon.intersection(_board_region(design, rules))
    if candidate.is_empty:
        if allow_empty:
            return []
        raise ValueError("The marked zone lies outside the PCB's usable copper area.")
    blockers, anchors = [], []

    def add_copper(geometry, same_net, allowance=0.):
        target = geometry if same_net else _buffer(geometry, clearance + allowance)
        if target.intersects(candidate):
            (anchors if same_net else blockers).append(target)

    offsets = _drill_offsets(board)
    for pad in design["pads"]:
        same_net = bool(net) and pad.get("net") == net
        hole = GeometryCollection()
        if all(value > 0 for value in pad.get("drill", ())):
            key = pad["footprint_uuid"], pad["uuid"], pad["number"], pad["x"], pad["y"]
            dx, dy = offsets.get(key, (0., 0.))
            hole = _pad_geometry(pad, drill=True, center=(pad["x"] + dx, pad["y"] + dy))
            blockers.append(_buffer(hole, _TOLERANCE if same_net else max(rules.hole_clearance + _TOLERANCE, clearance)))
        if layer in pad.get("layers", ()):
            if pad.get("shape") in ("custom", "trapezoid") or pad.get("complex_stack"):
                raise ValueError(f"Copper pour cannot verify custom pad geometry at {pad['label']} on {layer}.")
            copper = _pad_geometry(pad, outside=not same_net)
            add_copper(copper.difference(hole) if same_net else copper, same_net)
    for track in (*design["tracks"], *design.get("arcs", ())):
        if track["layer"] != layer:
            continue
        arc = "mid" in track
        same_net = bool(net) and track.get("net") == net
        points = _arc_points(track["start"], track["mid"], track["end"]) if arc else (track["start"], track["end"])
        radius = track["width"] / 2 - (_CURVE_ERROR if arc and same_net else 0)
        if radius > 0:
            add_copper(_buffer(LineString(points), radius, outside=not same_net), same_net, _CURVE_ERROR if arc else 0.)
    for via in design.get("vias", ()):
        if layer not in via["layers"]:
            continue
        center = Point(via["x"], via["y"])
        same_net = bool(net) and via.get("net") == net
        hole = _buffer(center, via["drill"] / 2)
        blockers.append(_buffer(hole, _TOLERANCE if same_net else max(rules.hole_clearance + _TOLERANCE, clearance)))
        copper = _buffer(center, via["size"] / 2, outside=not same_net)
        add_copper(copper.difference(hole) if same_net else copper, same_net)
    for graphic in design.get("graphics", ()):
        if graphic["layer"] == layer:
            add_copper(_graphic_geometry(graphic), False)
    if any(label["layer"] == layer for label in design.get("texts", ())):
        raise ValueError("Move copper-layer text onto a non-copper drawing layer before pouring this layer.")
    _zone_obstacles(board, layer, net, candidate, clearance, blockers, anchors)
    copper = candidate.difference(union_all(blockers)) if blockers else candidate
    half_width = max(rules.minimum_width / 2, _TOLERANCE)
    core = _buffer(copper, -half_width)
    copper = copper.intersection(_buffer(core, half_width, outside=False))
    # A zone with no net deliberately creates isolated copper. Named zones
    # only retain regions with actual area contact to a same-net pad/trace/pour.
    anchors = union_all(anchors)
    fill = [region for region in _polygons(set_precision(copper, _GRID))
            if region.area > _GRID and (not net or region.intersection(anchors).area > _GRID)]
    if not fill and not allow_empty:
        raise ValueError("The marked zone has no fillable copper or no contact with the chosen net.")
    return sorted(fill, key=lambda part: (-part.area, part.bounds))


def _fractured_ring(region):
    """@brief Link each hole boundary to its shell with a reversed zero-width slit."""
    polygon = orient(region, sign=1.)
    ring = list(polygon.exterior.coords)[:-1]
    holes = sorted((list(hole.coords)[:-1] for hole in polygon.interiors),
                   key=lambda coordinates: -max(x for x, _ in coordinates))
    for hole in holes:
        right = max(range(len(hole)), key=lambda i: (hole[i][0], -hole[i][1]))
        x, y = target = hole[right]
        candidates = []
        for index, ((ax, ay), (bx, by)) in enumerate(zip(ring, (*ring[1:], ring[0]))):
            if (ay > y) != (by > y):
                crossing = ax + (y - ay) * (bx - ax) / (by - ay)
                if crossing >= x - _GRID / 2:
                    candidates.append((crossing, index))
        if not candidates:
            raise ValueError("A copper clearance hole could not be linked to its filled outline.")
        crossing, index = min(candidates)
        anchor = round(crossing, 6), y
        ring[index + 1:index + 1] = [anchor, *hole[right:], *hole[:right], target, anchor]
    points = []
    for coordinate in ring:
        if not points or points[-1] != coordinate:
            points.append(coordinate)
    return points[:-1] if points[0] == points[-1] else points


def _point_list(points):
    return Node("pts", tuple(Node("xy", (atom(round(x, 6)), atom(round(y, 6)))) for x, y in points))


def _filled_nodes(regions, layer):
    return [Node("filled_polygon", (Node("layer", (quoted(layer),)), _point_list(_fractured_ring(region))))
            for region in regions]


def _marked_polygon(points):
    if not isinstance(points, (tuple, list)) or not 3 <= len(points) <= 2048:
        raise ValueError("Mark a simple polygon with 3 to 2048 vertices for the copper pour.")
    coordinates = []
    for corner in points:
        if not isinstance(corner, (tuple, list)) or len(corner) != 2 or not all(
                type(n) in (int, float) and isfinite(n) and abs(n) <= 2100. for n in corner):
            raise ValueError("Enter finite board coordinates for the copper pour.")
        coordinate = tuple(round(value, 6) for value in corner)
        if not coordinates or coordinate != coordinates[-1]:
            coordinates.append(coordinate)
    if len(set(coordinates)) < 3:
        raise ValueError("Mark a simple polygon with at least three distinct points.")
    polygon = Polygon(coordinates)
    if not polygon.is_valid or polygon.area <= _GRID:
        raise ValueError("Mark a simple polygon without crossing edges for the copper pour.")
    return polygon


def _validate_options(design, layer, net, clearance):
    if layer not in design["copper_layers"]:
        raise ValueError("Choose an enabled copper layer for the pour.")
    known = {row["net"] for family in ("pads", "tracks", "arcs", "vias", "zones") for row in design.get(family, ())}
    if not isinstance(net, str) or (net and net not in known):
        raise ValueError("Choose a net present on the PCB, or choose No net for isolated copper.")
    if type(clearance) not in (int, float) or not isfinite(clearance) or not .01 <= clearance <= 20.:
        raise ValueError("Enter a copper clearance from 0.01 to 20 mm.")


def pour_copper(board, data, request, project):
    """@brief Add a marked, cleared, filled copper zone to a staged PCB.
    @param board Native PCB document to edit.
    @param data Geometry from inspect_board for this revision.
    @param request Layer, net name or empty string, clearance and polygon vertices in mm.
    @param project PCB design settings used to enforce minimum clearances.
    @return Transaction change flag, new zone identity, filled-region count and filled area.
    """
    design = data["design"]
    layer, net, clearance = request.get("layer"), request.get("net", ""), request.get("clearance")
    _validate_options(design, layer, net, clearance)
    polygon = _marked_polygon(request.get("points"))
    rules = routing_rules(project, net)
    clearance = max(clearance, rules.clearance)
    regions = _copper_regions(board, design, polygon, layer, net, clearance, project)
    identity = str(uuid4())
    version = board.get("version")
    version_number = version.number() if version is not None else 20260206
    legacy = net_table(board) or version_number < 20260206
    if legacy:
        net_code = next((code for code, label in net_table(board).items() if label == net), "0" if not net else None)
        if net_code is None:
            raise ValueError("The legacy PCB has no numeric entry for the selected net.")
        entries = [Node("net", (atom(net_code),)), Node("net_name", (quoted(net),))]
    else:
        entries = [Node("net", (quoted(net),))]
    entries.extend((Node("layer", (quoted(layer),)),
                    Node("tstamp" if version_number < 20240101 else "uuid", (quoted(identity),)),
                    Node("name", (quoted(MANAGED_COPPER_ZONE_NAME + (f" {net}" if net else "")),)),
                    Node("hatch", (atom("edge"), atom(.5))),
                    Node("connect_pads", (atom("yes"), Node("clearance", (atom(clearance),)))),
                    Node("min_thickness", (atom(rules.minimum_width),)),
                    Node("fill", (atom("yes"), Node("thermal_gap", (atom(.3),)),
                                  Node("thermal_bridge_width", (atom(.3),)),
                                  Node("island_removal_mode", (atom(1 if not net else 0),)))),
                    Node("polygon", (_point_list(polygon.exterior.coords[:-1]),))))
    entries.extend(_filled_nodes(regions, layer))
    board.items.append(Node("zone", entries))
    return {"changed": True, "uuid": identity, "layer": layer, "net": net,
            "filled_regions": len(regions), "area_mm2": sum(region.area for region in regions)}


def discard_generated_zone_fills(board) -> bool:
    """@brief Clear only native-generated fills before a provisional PCB edit.
    @param board Staged PCB document. Authored outlines, zone settings and external fills are retained.
    @return True when this document has managed zone outlines to refill before publication.
    """
    managed = [zone for zone in board.all("zone") if is_managed_zone(zone)]
    for zone in managed:
        zone.items[:] = [item for item in zone.items if not (isinstance(item, Node) and item.tag == "filled_polygon")]
    return bool(managed)


def refill_generated_zones(board, project):
    """@brief Recalculate only SimuLab copper pours and commit all fills together.
    @param board Native editable PCB document.
    @param project PCB design settings used to enforce copper and drill minima.
    @return Transaction result including the regenerated zone and region counts.
    """
    local = [zone for zone in board.all("zone") if is_managed_zone(zone)]
    if not local:
        return {"changed": False, "zones": 0, "filled_regions": 0}
    shadow = Node(board.tag, (item for item in board.items if item not in local))
    replacements = []
    for zone in local:
        net, layer = net_of(board, zone), zone.get("layer").value()
        geometry = _zone_geometry(zone.all("polygon"))
        connection = zone.get("connect_pads")
        clearance = connection.get("clearance").number(default=.2) if connection and connection.get("clearance") else .2
        design = inspect_board(shadow)["design"]
        if layer not in design["copper_layers"]:
            raise ValueError("A saved SimuLab copper pour uses a disabled copper layer.")
        regions = _copper_regions(shadow, design, geometry, layer, net, clearance, project, allow_empty=True)
        fills = _filled_nodes(regions, layer)
        entries = [item for item in zone.items if not (isinstance(item, Node) and item.tag == "filled_polygon")]
        shadow.items.append(Node("zone", (*entries, *fills)))
        replacements.append((zone, entries, fills))
    changed = False
    for zone, entries, fills in replacements:
        if [item.dump().strip() for item in zone.all("filled_polygon")] != [item.dump().strip() for item in fills]:
            zone.items[:] = [*entries, *fills]
            changed = True
    return {"changed": changed, "zones": len(local), "filled_regions": sum(len(items) for _, _, items in replacements)}
