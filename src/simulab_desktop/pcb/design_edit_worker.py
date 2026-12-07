"""@brief Operate on staged KiCad boards using the bundled pcbnew interpreter."""

import json
import math
from pathlib import Path
import sys

import pcbnew as pcb


_AUTO_ROUTE_GROUP = "SimuLab Auto Route: "


def _key(item):
    return item.m_Uuid.AsString()


def _xy(point):
    return pcb.ToMM(point.x), pcb.ToMM(point.y)


def _point(x, y):
    return pcb.VECTOR2I(pcb.FromMM(x), pcb.FromMM(y))


def _point_key(point):
    return point.x, point.y


def _parent_groups(board):
    # GetParentGroup returns the EDA_GROUP mixin in KiCad's bindings. Use the
    # actual PCB_GROUP objects for lock and native board deletion operations.
    return {_key(item): group for group in board.Groups() for item in group.GetItems()}


def _locked(item, groups):
    if item.IsLocked():
        return True
    group = groups.get(_key(item))
    while group is not None:
        if group.IsLocked():
            return True
        group = groups.get(_key(group))
    return False


def _copper_layers(board):
    return {board.GetStandardLayerName(layer): layer
            for layer in board.GetEnabledLayers().Seq() if pcb.IsCopperLayer(layer)}


def _copper_pads(board):
    for footprint in board.GetFootprints():
        for pad in footprint.Pads():
            if pad.GetNumber() and pad.GetAttribute() != pcb.PAD_ATTRIB_NPTH:
                yield footprint, pad


def _straight_tracks(board):
    return [track for track in board.GetTracks() if track.Type() == pcb.PCB_TRACE_T]


def _rectangle(board):
    """@brief Identify simple rectangles from a KiCad rectangle or four joined segments."""
    edges = [item for item in board.GetDrawings() if item.GetLayer() == pcb.Edge_Cuts]
    if any(item.Type() != pcb.PCB_SHAPE_T for item in edges):
        return None, ()
    if len(edges) == 1 and edges[0].GetShape() == pcb.SHAPE_T_RECT:
        first, last = _xy(edges[0].GetStart()), _xy(edges[0].GetEnd())
        left, right = sorted((first[0], last[0]))
        top, bottom = sorted((first[1], last[1]))
    elif len(edges) == 4 and all(item.GetShape() == pcb.SHAPE_T_SEGMENT for item in edges):
        sides = [frozenset((_xy(item.GetStart()), _xy(item.GetEnd()))) for item in edges]
        vertices = set().union(*sides)
        left, right = min(point[0] for point in vertices), max(point[0] for point in vertices)
        top, bottom = min(point[1] for point in vertices), max(point[1] for point in vertices)
        corners = ((left, top), (right, top), (right, bottom), (left, bottom))
        expected_sides = {frozenset((corners[index - 1], corner)) for index, corner in enumerate(corners)}
        if set(sides) != expected_sides:
            return None, ()
    else:
        return None, ()
    if left == right or top == bottom:
        return None, ()
    return {"x": left, "y": top, "width": right - left, "height": bottom - top}, edges


def _inspect(board):
    available = _copper_layers(board)
    groups = _parent_groups(board)
    pads, tracks = [], []
    for footprint, pad in _copper_pads(board):
        reference, number = footprint.GetReference(), pad.GetNumber()
        layers = [name for name, layer in available.items() if pad.IsOnLayer(layer)]
        if not layers:
            continue
        x, y = _xy(pad.GetPosition())
        size = _xy(pad.GetSize())
        pads.append({
            "uuid": _key(pad), "label": f"{reference} pad {number}", "reference": reference, "number": number,
            "net": pad.GetNetname(), "x": x, "y": y, "layers": layers,
            "size": size, "angle": pad.GetOrientationDegrees(),
            "round": pad.GetShape() in (pcb.PAD_SHAPE_CIRCLE, pcb.PAD_SHAPE_OVAL, pcb.PAD_SHAPE_ROUNDRECT),
        })
    for track in _straight_tracks(board):
        tracks.append({
            "uuid": _key(track), "net": track.GetNetname(), "layer": board.GetStandardLayerName(track.GetLayer()),
            "width": pcb.ToMM(track.GetWidth()), "start": _xy(track.GetStart()), "end": _xy(track.GetEnd()),
            "locked": _locked(track, groups),
        })
    outline, edges = _rectangle(board)
    return {
        "pads": sorted(pads, key=lambda row: (row["reference"], row["number"], row["uuid"])),
        "tracks": sorted(tracks, key=lambda row: row["uuid"]),
        "outline": outline, "outline_locked": any(_locked(item, groups) for item in edges),
    }


def _get_layer(board, label):
    try:
        return _copper_layers(board)[label]
    except KeyError:
        raise ValueError("Choose an enabled copper layer.") from None


def _route(board, request):
    pads = {_key(pad): pad for _, pad in _copper_pads(board)}
    try:
        first, last = pads[request["start"]], pads[request["end"]]
    except KeyError:
        raise ValueError("One of the selected pads is unavailable in the saved board.") from None
    if first.GetNetCode() <= 0 or first.GetNetCode() != last.GetNetCode():
        raise ValueError("Select two pads on the same net.")
    layer = _get_layer(board, request["layer"])
    changes = {int(index) + 1: _get_layer(board, name) for index, name in request.get("transitions", {}).items()}
    last_layer = next(reversed(changes.values())) if changes else layer
    if not first.IsOnLayer(layer) or not last.IsOnLayer(last_layer):
        raise ValueError("The selected pads must be present on their route's copper layers.")
    if _key(first) == _key(last):
        raise ValueError("Select two distinct pads.")
    points = [first.GetPosition(), *(_point(*point) for point in request["waypoints"]), last.GetPosition()]
    outline = pcb.SHAPE_POLY_SET()
    if not board.GetBoardPolygonOutlines(outline, False) or not outline.OutlineCount():
        raise ValueError("Close the board outline before routing copper.")
    if not all(outline.Contains(point) for point in points):
        raise ValueError("Keep route pads and waypoints inside the board outline.")
    if any(points[index] in (points[index - 1], points[index + 1]) for index in changes):
        raise ValueError("Place each via between two nonzero track segments.")
    width = pcb.FromMM(request["width"])
    occupied = {
        (item.GetLayer(), frozenset((_point_key(item.GetStart()), _point_key(item.GetEnd()))))
        for item in _straight_tracks(board)
        if item.GetNetCode() == first.GetNetCode() and item.GetWidth() == width
    }
    rules = None
    if changes:
        from autorouting_worker import _RuleBook, _through_via

        project = Path(request["input"]).with_suffix(".kicad_pro")
        settings = json.loads(project.read_text(encoding="utf-8-sig")) if project.exists() else {}
        rules = _RuleBook(board, settings).for_net(first.GetNetname())
    existing_vias = {_point_key(item.GetPosition()) for item in board.GetTracks()
                     if item.Type() == pcb.PCB_VIA_T and item.GetNetCode() == first.GetNetCode()
                     and item.GetViaType() == pcb.VIATYPE_THROUGH} if changes else set()
    added, via_count, length = 0, 0, 0.0
    for index, (start, end) in enumerate(zip(points, points[1:])):
        if index in changes:
            layer = changes[index]
            key = _point_key(start)
            if key not in existing_vias:
                via = _through_via(board, _xy(start), rules)
                via.SetNet(first.GetNet())
                board.Add(via)
                existing_vias.add(key)
                via_count += 1
        span = frozenset((_point_key(start), _point_key(end)))
        key = layer, span
        if len(span) < 2 or key in occupied:
            continue
        if not outline.Contains(pcb.VECTOR2I((start.x + end.x) // 2, (start.y + end.y) // 2)):
            raise ValueError("Keep each route segment inside the board outline.")
        track = pcb.PCB_TRACK(board)
        track.SetStart(start)
        track.SetEnd(end)
        track.SetLayer(layer)
        track.SetWidth(width)
        track.SetNet(first.GetNet())
        board.Add(track)
        occupied.add(key)
        added += 1
        length += math.dist(_xy(start), _xy(end))
    return {"changed": bool(added or via_count), "tracks_added": added, "vias_added": via_count, "length_mm": length,
            "net": first.GetNetname(), "layer": request["layer"]}


def _existing_track(board, identity, groups):
    track = next((track for track in _straight_tracks(board) if _key(track) == identity), None)
    if track is None:
        raise ValueError("The selected straight copper segment is no longer on the board.")
    if _locked(track, groups):
        raise ValueError("Unlock this track before editing it.")
    return track


def _connected_pad_groups(board, net):
    """@brief Enumerate physically connected pad UUID groups on one electrical net."""
    board.BuildConnectivity()
    connectivity = board.GetConnectivity()
    connectivity.RecalculateRatsnest()
    groups = []
    pending = {_key(pad): pad for _, pad in _copper_pads(board) if pad.GetNetCode() == net}
    while pending:
        identity, pad = pending.popitem()
        group = {identity}
        for item in connectivity.GetConnectedItems(pad):
            if item.Type() == pcb.PCB_PAD_T and _key(item) in pending:
                group.add(_key(item))
                pending.pop(_key(item))
        groups.append(group)
    return groups


def _edit_track(board, request):
    parents = _parent_groups(board)
    track = _existing_track(board, request["uuid"], parents)
    width = pcb.FromMM(request["width"]) if request["width"] is not None else track.GetWidth()
    layer = _get_layer(board, request["layer"]) if request["layer"] is not None else track.GetLayer()
    changed = (width, layer) != (track.GetWidth(), track.GetLayer())
    if changed:
        net = track.GetNetCode()
        groups = _connected_pad_groups(board, net) if net > 0 else []
        track.SetWidth(width)
        track.SetLayer(layer)
        if groups:
            updated = _connected_pad_groups(board, net)
            if any(not any(group <= connected for connected in updated) for group in groups):
                raise ValueError("The track edit would disconnect existing pads.")
        group = parents.get(_key(track))
        if group is not None and group.GetName().startswith(_AUTO_ROUTE_GROUP):
            _detach_track(board, group, track)
    return {"changed": changed, "width": pcb.ToMM(width), "layer": board.GetStandardLayerName(layer)}


def _detach_track(board, group, track):
    group.RemoveItem(track)
    if not group.GetItems():
        board.Delete(group)


def _delete_track(board, request):
    parents = _parent_groups(board)
    track = _existing_track(board, request["uuid"], parents)
    group = parents.get(_key(track))
    if group is not None:
        _detach_track(board, group, track)
    board.Delete(track)
    return {"changed": True}


def _unroute_net(board, request):
    parents = _parent_groups(board)
    track = _existing_track(board, request["uuid"], parents)
    net, label = track.GetNetCode(), track.GetNetname()
    if net <= 0:
        raise ValueError("Select a segment assigned to a net.")
    items = [item for item in board.GetTracks() if item.GetNetCode() == net]
    if any(_locked(item, parents) for item in items):
        raise ValueError("Unlock all copper on the selected net before unrouting it.")
    via_count = sum(item.Type() == pcb.PCB_VIA_T for item in items)
    for item in items:
        group = parents.get(_key(item))
        if group is not None:
            _detach_track(board, group, item)
        board.Delete(item)
    return {"changed": True, "net": label, "removed_tracks": len(items) - via_count, "removed_vias": via_count}


def _resize(board, request):
    outline, edges = _rectangle(board)
    if outline is None:
        raise ValueError("Resize requires a single rectangular board outline. Use KiCad for other outlines.")
    parents = _parent_groups(board)
    if any(_locked(item, parents) for item in edges):
        raise ValueError("Unlock the outline in KiCad before resizing it.")
    width, height = request["width"], request["height"]
    changed = (width, height) != (outline["width"], outline["height"])
    if not changed:
        return {"changed": False, "width": width, "height": height}
    x, y = outline["x"], outline["y"]
    right, bottom = x + width, y + height
    if any(abs(value) > 2100 for value in (x, y, right, bottom)):
        raise ValueError("The resized outline would exceed KiCad's board coordinate range.")
    start, end = _point(x, y), _point(right, bottom)
    boxes = [item.GetBoundingBox(False, False) for item in board.GetFootprints()]
    boxes.extend(item.GetBoundingBox() for item in [*board.GetTracks(), *board.Zones()])
    if any(box.GetX() < start.x or box.GetY() < start.y
           or box.GetX() + box.GetWidth() > end.x or box.GetY() + box.GetHeight() > end.y for box in boxes):
        raise ValueError("The resized outline would leave a footprint, track, via or zone outside the board.")
    if len(edges) == 1:
        edges[0].SetStart(start)
        edges[0].SetEnd(end)
    else:
        old_start = _point(x, y)
        for edge in edges:
            first, last = edge.GetStart(), edge.GetEnd()
            edge.SetStart(pcb.VECTOR2I(start.x if first.x == old_start.x else end.x,
                                       start.y if first.y == old_start.y else end.y))
            edge.SetEnd(pcb.VECTOR2I(start.x if last.x == old_start.x else end.x,
                                     start.y if last.y == old_start.y else end.y))
    return {"changed": True, "width": pcb.ToMM(end.x - start.x), "height": pcb.ToMM(end.y - start.y)}


def _main(request):
    board = pcb.LoadBoard(request["input"])
    operation = request["operation"]
    if operation == "inspect":
        return _inspect(board)
    edit = {"route": _route, "resize": _resize, "edit-track": _edit_track, "delete-track": _delete_track,
            "unroute-net": _unroute_net}
    result = edit[operation](board, request)
    if result["changed"] and not pcb.SaveBoard(request["output"], board):
        raise ValueError("KiCad could not save the staged board edit.")
    return result


if __name__ == "__main__":
    try:
        request = json.load(sys.stdin)
        result = _main(request)
        Path(request["response"]).write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
    except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
