"""@brief Standalone board operations executed by KiCad's own Python interpreter."""

import json
import math
from pathlib import Path
import re
import sys

import pcbnew as pcb


_PART_ID = "SimuLab Component ID"
_SOURCE = "SimuLab Footprint Hash"
_PINS = "SimuLab Pad Numbers"
_NETS = "SimuLab Pad Nets"
_VALUE = "SimuLab Value"
_SCHEMATIC_REFERENCE = "SimuLab Schematic Reference"
_AUTO_ROUTE_PREFIX = "SimuLab Auto Route: "
_SPACING = pcb.FromMM(2)
_OUTLINE_ORIGIN = pcb.FromMM(40)
_EDITABLE_PAD_SHAPES = {
    pcb.PAD_SHAPE_CIRCLE: "circle",
    pcb.PAD_SHAPE_RECT: "rect",
    pcb.PAD_SHAPE_OVAL: "oval",
    pcb.PAD_SHAPE_ROUNDRECT: "roundrect",
}
_PAD_SHAPES = {name: shape for shape, name in _EDITABLE_PAD_SHAPES.items()}
_PAD_TYPES = {
    "through_hole": pcb.PAD_ATTRIB_PTH,
    "smd_front": pcb.PAD_ATTRIB_SMD,
    "smd_bottom": pcb.PAD_ATTRIB_SMD,
    "mounting_hole": pcb.PAD_ATTRIB_NPTH,
    "connector_front": pcb.PAD_ATTRIB_CONN,
    "connector_bottom": pcb.PAD_ATTRIB_CONN,
}
_OUTLINE_LAYERS = {
    pcb.F_SilkS: "silkscreen", pcb.B_SilkS: "silkscreen",
    pcb.F_Fab: "fabrication", pcb.B_Fab: "fabrication",
    pcb.F_CrtYd: "courtyard", pcb.B_CrtYd: "courtyard", pcb.Edge_Cuts: "cutout",
}
_OUTLINE_SHAPES = {
    pcb.SHAPE_T_SEGMENT: ("line", ("GetStart", "GetEnd")),
    pcb.SHAPE_T_RECT: ("rect", ("GetStart", "GetEnd")),
    pcb.SHAPE_T_CIRCLE: ("circle", ("GetCenter", "GetEnd")),
    pcb.SHAPE_T_ARC: ("arc", ("GetCenter", "GetStart", "GetArcMid", "GetEnd")),
    pcb.SHAPE_T_BEZIER: ("bezier", ("GetStart", "GetBezierC1", "GetBezierC2", "GetEnd")),
}


def _point(x, y):
    return pcb.VECTOR2I(int(x), int(y))


def _bounds(box):
    return (box.GetX(), box.GetY(), box.GetX() + box.GetWidth(), box.GetY() + box.GetHeight())


def _property(footprint, name):
    try:
        return footprint.GetFieldText(name)
    except KeyError:
        return ""


def _set_property(footprint, name, text):
    footprint.SetField(name, text)
    footprint.GetField(name).SetVisible(False)


def _managed_footprints(board):
    managed = {}
    for footprint in board.GetFootprints():
        identity = _property(footprint, _PART_ID)
        if not identity:
            continue
        if identity in managed:
            raise ValueError(
                f"Two board footprints share SimuLab identity {identity}. Remove the duplicate's "
                "SimuLab Component ID property in KiCad before updating."
            )
        managed[identity] = footprint
    return managed


def _mapped_pads(footprint):
    return set(json.loads(_property(footprint, _PINS) or "[]"))


def _part_pads(part):
    return set(part["mapped_pads"]) | part["pads"].keys()


def _electrical_pads(footprint):
    return [pad for pad in footprint.Pads() if pad.GetNumber() and pad.GetAttribute() != pcb.PAD_ATTRIB_NPTH]


def _check_pad_numbers(footprint, part):
    actual = {pad.GetNumber() for pad in _electrical_pads(footprint)}
    missing = sorted(_part_pads(part) - actual)
    if missing:
        raise ValueError(f"{part['label']}: footprint is missing electrical pad(s) {', '.join(missing)}.")


def _load_footprint(part):
    library = part["library"]
    footprint = pcb.FootprintLoad(library["directory"], library["item"])
    if footprint is None:
        raise ValueError(f"{part['label']}: KiCad could not load footprint {part['footprint']}.")
    footprint.SetFPIDAsString(f"{library['nickname']}:{library['item']}")
    _check_pad_numbers(footprint, part)
    return footprint


def _inspect_footprints(directory, items):
    # One reader caches the staged library, which is unchanged throughout inspection.
    reader = pcb.PCB_IO_KICAD_SEXPR()
    result = {}
    for item in items:
        footprint = reader.GetEnumeratedFootprint(directory, item)
        if footprint is None:
            raise ValueError(f"KiCad could not load footprint {item}.")
        result[item] = list(dict.fromkeys(pad.GetNumber() for pad in _electrical_pads(footprint)))
    return result


def _footprint_from_library(request):
    footprint = pcb.FootprintLoad(request["directory"], request["item"])
    if footprint is None:
        raise ValueError(f"KiCad could not load footprint {request['item']}.")
    return footprint


def _pad_type(pad):
    attribute = pad.GetAttribute()
    if attribute == pcb.PAD_ATTRIB_PTH:
        return "through_hole"
    if attribute == pcb.PAD_ATTRIB_NPTH:
        return "mounting_hole"
    if attribute not in (pcb.PAD_ATTRIB_SMD, pcb.PAD_ATTRIB_CONN):
        return None
    layers = pad.GetLayerSet()
    front, bottom = layers.Contains(pcb.F_Cu), layers.Contains(pcb.B_Cu)
    if front == bottom:
        return None
    family = "smd" if attribute == pcb.PAD_ATTRIB_SMD else "connector"
    return f"{family}_{'front' if front else 'bottom'}"


def _editable_geometry(pad, index):
    shape = _EDITABLE_PAD_SHAPES.get(pad.GetShape())
    kind = _pad_type(pad)
    if shape is None or kind is None or pad.Padstack().Mode() != pcb.PADSTACK.MODE_NORMAL:
        return None
    if any(size.x or size.y for size in (pad.GetOffset(), pad.GetSecondaryDrillSize(), pad.GetTertiaryDrillSize())):
        return None
    size = pad.GetSize()
    drill = pad.GetDrillSize()
    if kind == "mounting_hole" and (shape not in ("circle", "oval") or size.x != drill.x or size.y != drill.y):
        return None
    position = pad.GetFPRelativePosition()
    return {
        "index": index, "number": pad.GetNumber(), "shape": shape, "kind": kind,
        "x": pcb.ToMM(position.x), "y": pcb.ToMM(position.y),
        "width": pcb.ToMM(size.x), "height": pcb.ToMM(size.y),
        "rotation": pad.GetFPRelativeOrientation().AsDegrees(),
        "drill_width": pcb.ToMM(drill.x), "drill_height": pcb.ToMM(drill.y),
        "corner_ratio": pad.GetRoundRectRadiusRatio() if shape == "roundrect" else None,
        "source_number": pad.GetNumber(),
    }


def _footprint_outlines(footprint):
    origin = footprint.GetPosition()
    angle = math.radians(footprint.GetOrientation().AsDegrees())
    cosine, sine = math.cos(angle), math.sin(angle)

    def local(point):
        x, y = pcb.ToMM(point.x - origin.x), pcb.ToMM(point.y - origin.y)
        return x * cosine - y * sine, x * sine + y * cosine

    for graphic in footprint.GraphicalItems():
        if not isinstance(graphic, pcb.PCB_SHAPE) or graphic.GetLayer() not in _OUTLINE_LAYERS:
            continue
        appearance = {"group": _OUTLINE_LAYERS[graphic.GetLayer()], "stroke": pcb.ToMM(graphic.GetWidth())}
        kind = graphic.GetShape()
        if kind in _OUTLINE_SHAPES:
            shape, getters = _OUTLINE_SHAPES[kind]
            yield {"shape": shape, "points": [local(getattr(graphic, getter)()) for getter in getters], **appearance}
        elif kind == pcb.SHAPE_T_POLY:
            polygons = graphic.GetPolyShape()
            for index in range(polygons.OutlineCount()):
                chain = polygons.COutline(index)
                points = [local(chain.CPoint(vertex)) for vertex in range(chain.PointCount())]
                yield {"shape": "polygon", "points": points, **appearance}


def _footprint_geometry(request):
    footprint = _footprint_from_library(request)
    pads = list(footprint.Pads())
    editable = [geometry for index, pad in enumerate(pads) if (geometry := _editable_geometry(pad, index)) is not None]
    return {
        "pad_numbers": list(dict.fromkeys(pad.GetNumber() for pad in _electrical_pads(footprint))),
        "editable_pads": editable,
        "unsupported_pads": len(pads) - len(editable),
        "outlines": list(_footprint_outlines(footprint)),
    }


def _new_pad_layers(kind):
    if kind == "through_hole":
        return pcb.F_Cu, pcb.PAD.PTHMask()
    if kind == "mounting_hole":
        return pcb.F_Cu, pcb.PAD.UnplatedHoleMask()
    bottom = kind.endswith("_bottom")
    copper, mask, paste = (pcb.B_Cu, pcb.B_Mask, pcb.B_Paste) if bottom else (pcb.F_Cu, pcb.F_Mask, pcb.F_Paste)
    layers = pcb.LSET()
    layers.AddLayer(copper)
    layers.AddLayer(mask)
    if kind.startswith("smd_"):
        layers.AddLayer(paste)
    return copper, layers


def _edit_pad_geometry(pad, original, edit):
    number = edit["number"]
    kind = edit.get("kind") or original["kind"]
    shape = edit["shape"]
    if kind not in _PAD_TYPES or shape not in _PAD_SHAPES:
        raise ValueError("Choose a supported pad type and shape.")
    if kind == "mounting_hole":
        number = ""
    elif number != original["number"] and (original["kind"] != "mounting_hole"
                                             or not isinstance(number, str)
                                             or not re.fullmatch(r"[A-Za-z0-9_.+-]{1,32}", number)):
        raise ValueError("Keep the number of an electrical pad or supply a number for a converted hole.")

    for key, minimum, maximum in (
        ("x", -1000, 1000), ("y", -1000, 1000), ("width", 0.000001, 1000),
        ("height", 0.000001, 1000), ("rotation", -360, 360),
        ("drill_width", 0, 1000), ("drill_height", 0, 1000),
    ):
        value = edit[key]
        if type(value) not in (int, float) or not math.isfinite(value) or not minimum <= value <= maximum:
            raise ValueError(f"Pad {number or 'hole'} {key} must be between {minimum} and {maximum}.")
    size = _point(pcb.FromMM(edit["width"]), pcb.FromMM(edit["height"]))
    if shape == "circle" and size.x != size.y:
        raise ValueError(f"Pad {number or 'hole'} must keep equal dimensions for a circular shape.")
    if kind == "mounting_hole" and shape not in ("circle", "oval"):
        raise ValueError("Choose a round or oval shape for a non-plated hole.")
    drill = _point(pcb.FromMM(edit["drill_width"]), pcb.FromMM(edit["drill_height"]))
    if kind == "mounting_hole":
        drill = size
    elif kind == "through_hole":
        if not drill.x or not drill.y or size.x < drill.x or size.y < drill.y:
            raise ValueError(f"Pad {number} needs a nonzero drill no larger than the pad.")
    else:
        drill = _point(0, 0)
    if shape == "roundrect":
        ratio = edit.get("corner_ratio")
        if ratio is None:
            ratio = 0.25
        if type(ratio) not in (int, float) or not 0 < ratio <= 0.5:
            raise ValueError(f"Pad {number} corner ratio must be between 0 and 0.5.")
        pad.SetRoundRectRadiusRatio(ratio)

    if kind != original["kind"]:
        pad.SetAttribute(_PAD_TYPES[kind])
        layer, layers = _new_pad_layers(kind)
        pad.SetLayer(layer)
        pad.SetLayerSet(layers)
    if shape != original["shape"]:
        pad.SetShape(_PAD_SHAPES[shape])
    if drill != pad.GetDrillSize() or kind != original["kind"]:
        pad.SetDrillShape(pcb.PAD_DRILL_SHAPE_CIRCLE if drill.x == drill.y else pcb.PAD_DRILL_SHAPE_OBLONG)
        pad.SetDrillSize(drill)
    pad.SetNumber(number)
    pad.SetSize(size)
    pad.SetFPRelativePosition(_point(pcb.FromMM(edit["x"]), pcb.FromMM(edit["y"])))
    pad.SetFPRelativeOrientation(pcb.EDA_ANGLE(edit["rotation"], pcb.DEGREES_T))


def _existing_editable_pad(pads, edit, seen):
    index = edit["index"]
    if type(index) is not int or not 0 <= index < len(pads) or index in seen:
        raise ValueError("Choose each existing KiCad pad at most once.")
    pad = pads[index]
    original = _editable_geometry(pad, index)
    source_number = edit.get("source_number")
    if original is None or (edit["number"] if source_number is None else source_number) != original["number"]:
        raise ValueError("The KiCad pad changed or has geometry that requires KiCad Footprint Editor.")
    seen.add(index)
    return pad, original


def _save_footprint_copy(request):
    footprint = _footprint_from_library(request)
    pads = list(footprint.Pads())
    seen = set()
    reserved_numbers = {pad.GetNumber() for pad in _electrical_pads(footprint)}
    for edit in request["pads"]:
        pad, original = _existing_editable_pad(pads, edit, seen)
        requested = {**original, **{key: value for key, value in edit.items() if value is not None}}
        _edit_pad_geometry(pad, original, requested)
        number = pad.GetNumber()
        if number:
            if original["kind"] == "mounting_hole" and number in reserved_numbers:
                raise ValueError(f"Converted hole pad number {number} is already in use.")
            reserved_numbers.add(number)
    for removal in request.get("removed_pads", ()):
        pad, _ = _existing_editable_pad(pads, removal, seen)
        footprint.Remove(pad)
    for addition in request.get("added_pads", ()):
        number = addition["number"]
        if addition.get("kind") != "mounting_hole":
            if not isinstance(number, str) or not re.fullmatch(r"[A-Za-z0-9_.+-]{1,32}", number):
                raise ValueError("Supply an electrical pad number for each new pad.")
            if number in reserved_numbers:
                raise ValueError(f"New pad number {number} is already in use.")
            reserved_numbers.add(number)
        pad = pcb.PAD(footprint)
        _edit_pad_geometry(pad, {"number": number, "kind": None, "shape": None}, addition)
        footprint.Add(pad)

    footprint.SetFPIDAsString(request["name"])
    pcb.PCB_IO_KICAD_SEXPR().FootprintSave(request["destination"], footprint)
    return {"edited": len(seen)}


def _outline(board, width, height):
    if any(type(value) not in (int, float) or not math.isfinite(value) or not 1 <= value <= 2000
           for value in (width, height)):
        raise ValueError("Board width and height must be in 1..2000 mm.")
    edge = pcb.PCB_SHAPE(board)
    edge.SetShape(pcb.SHAPE_T_RECT)
    edge.SetLayer(pcb.Edge_Cuts)
    edge.SetStart(_point(_OUTLINE_ORIGIN, _OUTLINE_ORIGIN))
    edge.SetEnd(_point(_OUTLINE_ORIGIN + pcb.FromMM(width), _OUTLINE_ORIGIN + pcb.FromMM(height)))
    edge.SetWidth(pcb.FromMM(0.05))
    board.Add(edge)


def _clear(x, y, width, height, obstacles):
    return all(
        x + width + _SPACING <= left or x >= right + _SPACING
        or y + height + _SPACING <= top or y >= bottom + _SPACING
        for left, top, right, bottom in obstacles
    )


def _place(footprint, area, obstacles, *, allow_overflow=True):
    left, top, right, bottom = area
    # Library placeholder values can be wider than the physical component or even the board.
    local_x, local_y, local_right, local_bottom = _bounds(footprint.GetBoundingBox(False, False))
    width, height = local_right - local_x, local_bottom - local_y
    positions_x = sorted({left + _SPACING, *(rect[2] + _SPACING for rect in obstacles)})
    positions_y = sorted({top + _SPACING, *(rect[3] + _SPACING for rect in obstacles)})
    location = next(
        ((x, y) for y in positions_y for x in positions_x
         if left + _SPACING <= x <= right - _SPACING - width
         and top + _SPACING <= y <= bottom - _SPACING - height
         and _clear(x, y, width, height, obstacles)),
        None,
    )
    if not location and not allow_overflow:
        return False
    x, y = location or (max([right, *(rect[2] for rect in obstacles)]) + _SPACING * 2, top + _SPACING)
    anchor = footprint.GetPosition()
    footprint.SetPosition(_point(anchor.x + x - local_x, anchor.y + y - local_y))
    obstacles.append((x, y, x + width, y + height))
    return location is not None


def _take_reference(prefix, used):
    if not re.fullmatch(r"[A-Z][A-Z0-9]*", prefix):
        prefix = "U"
    index = 1
    while f"{prefix}{index}" in used:
        index += 1
    reference = f"{prefix}{index}"
    used.add(reference)
    return reference


def _plan_references(board, desired):
    """@brief Reserve schematic references before allocating legacy board references."""
    selected = {identity: part["reference"] for identity, part in desired.items() if "reference" in part}
    used = set()
    for footprint in board.GetFootprints():
        identity = _property(footprint, _PART_ID)
        requested = selected.get(identity)
        if (requested is not None and requested == _property(footprint, _SCHEMATIC_REFERENCE)
                and requested != footprint.GetReference()):
            # This footprint already reflects that schematic reference and has a PCB-side override.
            selected.pop(identity)
            requested = None
        if requested is None:
            used.add(footprint.GetReference().upper())
    for reference in selected.values():
        if not isinstance(reference, str) or not re.fullmatch(r"[A-Z]{1,8}[0-9]{1,9}", reference):
            raise ValueError("Invalid schematic reference in PCB update.")
        if reference in used:
            raise ValueError(f"Reference {reference} already belongs to another footprint on this board.")
        used.add(reference)
    return selected, used


def _pad_net_changes(footprint, part):
    desired = part["pads"]
    previous = json.loads(_property(footprint, _NETS) or "{}")
    controlled = _mapped_pads(footprint) | _part_pads(part)
    changes = []
    for pad in _electrical_pads(footprint):
        number = pad.GetNumber()
        next_net = desired.get(number, "")
        if number in controlled and next_net != pad.GetNetname() and (next_net or previous.get(number)):
            changes.append((pad, next_net))
    return changes


def _manually_assigned(footprint, pads):
    previous = json.loads(_property(footprint, _NETS) or "{}")
    return any(pad.GetNetname() and pad.GetNetname() != previous.get(pad.GetNumber()) for pad in pads)


def _ensure_copper_preserved(board, footprint, affected, routed, required_pads):
    reference = footprint.GetReference()
    if footprint.IsLocked():
        raise ValueError(f"{reference} is locked in KiCad. Unlock it before applying simulation changes.")
    directly_connected = any(board.GetConnectivity().GetConnectedTracks(pad) for pad in required_pads)
    if affected & routed or directly_connected:
        raise ValueError(
            f"{reference} has routed copper or a copper zone on an affected net. "
            "Review and remove that routing or zone in KiCad, then save and update again."
        )


def _remove_affected_auto_routes(board, managed, desired):
    """@brief Clear owned, unlocked copper on changed nets from a staged board."""
    affected = set()
    for identity, footprint in managed.items():
        part = desired.get(identity)
        if part is None or _part_shape_differs(footprint, part):
            affected.update(pad.GetNetname() for pad in _electrical_pads(footprint))
            if part is not None:
                affected.update(part["pads"].values())
        else:
            for pad, renamed in _pad_net_changes(footprint, part):
                affected.update((pad.GetNetname(), renamed))
    return _remove_auto_routes(board, affected)


def _remove_auto_routes(board, nets):
    """@brief Remove complete unlocked copper groups created by SimuLab on the given nets."""
    affected = nets - {""}
    removed = set()
    group_locks = _locked_group_members(board)
    for group in list(board.Groups()):
        if (not group.GetName().startswith(_AUTO_ROUTE_PREFIX)
                or group.m_Uuid.AsString() in group_locks):
            continue
        items = list(group.GetItems())
        if not items or any(item.Type() not in (pcb.PCB_TRACE_T, pcb.PCB_VIA_T) or item.IsLocked() for item in items):
            continue
        nets = {item.GetNetname() for item in items}
        if len(nets) != 1 or not nets <= affected:
            continue
        for item in items:
            removed.add(item.m_Uuid.AsString())
            group.RemoveItem(item)
            board.Delete(item)
        board.Delete(group)
    return removed


def _connected_net(board, cache, name):
    if name not in cache:
        net = board.FindNet(name) if name else board.FindNet(0)
        if net is None:
            net = pcb.NETINFO_ITEM(board, name)
            board.Add(net)
        cache[name] = net
    return cache[name]


def _part_shape_differs(footprint, part):
    return _property(footprint, _SOURCE) != part["library"]["digest"]


def _configure(footprint, part):
    label = part["label"]
    previous_label = _property(footprint, _VALUE)
    if not previous_label or previous_label == footprint.GetValue():
        footprint.SetValue(label)
    _set_property(footprint, _PART_ID, part["id"])
    _set_property(footprint, _SOURCE, part["library"]["digest"])
    _set_property(footprint, _PINS, json.dumps(sorted(_part_pads(part))))
    _set_property(footprint, _NETS, json.dumps(part["pads"], sort_keys=True))
    _set_property(footprint, _VALUE, label)
    if "reference" in part:
        _set_property(footprint, _SCHEMATIC_REFERENCE, part["reference"])


def _locked_group_members(board):
    """@brief Collect items locked by their native KiCad group or an enclosing group."""
    groups = {group.m_Uuid.AsString(): group for group in board.Groups()}
    pending = [identity for identity, group in groups.items() if group.IsLocked()]
    locked = set(pending)
    while pending:
        for item in groups[pending.pop()].GetItems():
            identity = item.m_Uuid.AsString()
            if identity not in locked:
                locked.add(identity)
                if identity in groups:
                    pending.append(identity)
    return locked


def _board_info(board):
    box = board.GetBoardEdgesBoundingBox()
    enabled = board.GetEnabledLayers().Seq()
    footprints = board.GetFootprints()
    group_locks = _locked_group_members(board)
    locations = []
    layout = []
    for footprint in footprints:
        uuid = footprint.m_Uuid.AsString()
        geometry = _bounds(footprint.GetBoundingBox(False, False))
        layout.append(geometry)
        locations.append({
            "id": _property(footprint, _PART_ID),
            "uuid": uuid,
            "reference": footprint.GetReference(),
            "value": footprint.GetValue(),
            "x": pcb.ToMM(footprint.GetX()),
            "y": pcb.ToMM(footprint.GetY()),
            "angle": footprint.GetOrientationDegrees(),
            "locked": footprint.IsLocked(),
            "group_locked": uuid in group_locks,
            "side": "back" if footprint.GetLayer() == pcb.B_Cu else "front",
            "bounds": [pcb.ToMM(coordinate) for coordinate in geometry],
        })
    layout.extend(_bounds(track.GetBoundingBox()) for track in board.GetTracks())
    footprint_bounds = (
        [min(item[0] for item in layout), min(item[1] for item in layout),
         max(item[2] for item in layout), max(item[3] for item in layout)] if layout else []
    )
    return {
        "layers": [board.GetStandardLayerName(layer) for layer in enabled],
        "copper_layers": [board.GetStandardLayerName(layer) for layer in enabled if pcb.IsCopperLayer(layer)],
        "width": pcb.ToMM(box.GetWidth()),
        "height": pcb.ToMM(box.GetHeight()),
        "footprints": len(footprints),
        "footprint_locations": sorted(locations, key=lambda item: item["reference"]),
        "plot_origin": _plot_origin(board),
        "layout_bounds": [pcb.ToMM(coordinate) for coordinate in footprint_bounds],
        "managed_ids": sorted({identity for footprint in footprints if (identity := _property(footprint, _PART_ID))}),
    }


def _inside_outline(geometry, outline):
    left, top, right, bottom = geometry
    perimeter = pcb.SHAPE_LINE_CHAIN()
    for x, y in ((left, top), (right, top), (right, bottom), (left, bottom)):
        perimeter.Append(_point(x, y))
    perimeter.SetClosed(True)
    outside = pcb.SHAPE_POLY_SET()
    outside.AddOutline(perimeter)
    outside.BooleanSubtract(outline)
    return not outside.OutlineCount()


def _move_footprint(board, reference, x, y, angle):
    """@brief Reposition an unrouted footprint inside the physical board outline."""
    matches = [item for item in board.GetFootprints() if item.GetReference() == reference]
    if len(matches) != 1:
        raise ValueError(f"Expected one footprint with reference {reference}.")
    return _edit_footprint_properties(board, matches[0], {"x": x, "y": y, "angle": angle})


def _edit_footprint_properties(board, footprint, properties, *, clear_generated=False):
    """@brief Edit the placed board object without recreating its pads or UUID."""
    identity = footprint.m_Uuid.AsString()
    old_reference = footprint.GetReference()
    old_position = footprint.GetPosition()
    old_value = footprint.GetValue()
    old_angle = footprint.GetOrientationDegrees() % 360
    old_side = "back" if footprint.GetLayer() == pcb.B_Cu else "front"
    old_lock = footprint.IsLocked()
    reference = properties.get("reference", old_reference)
    value = properties.get("value", old_value)
    angle = properties.get("angle", old_angle) % 360
    side = properties.get("side", old_side)
    locked = properties.get("locked", old_lock)
    position = _point(pcb.FromMM(properties["x"]) if "x" in properties else old_position.x,
                      pcb.FromMM(properties["y"]) if "y" in properties else old_position.y)
    moved = position != old_position or angle != old_angle or side != old_side
    if reference != old_reference and any(item.m_Uuid.AsString() != identity
                                          and item.GetReference().casefold() == reference.casefold()
                                          for item in board.GetFootprints()):
        raise ValueError(f"Reference {reference} already belongs to another footprint.")
    changed = moved or reference != old_reference or value != old_value or locked != old_lock
    if not changed:
        return {"changed": False, "removed_tracks": 0}
    if identity in _locked_group_members(board):
        raise ValueError(f"{old_reference} belongs to a locked group. Unlock that group in KiCad before editing it.")
    if old_lock and not locked:
        footprint.SetLocked(False)
    removed = set()
    if moved:
        removed = _reposition_footprint(board, footprint, position, angle, side != old_side,
                                        clear_generated=clear_generated,
                                        allow_edge_adjustment="x" not in properties and "y" not in properties)
    if reference != old_reference:
        if _property(footprint, _PART_ID) and not _property(footprint, _SCHEMATIC_REFERENCE):
            _set_property(footprint, _SCHEMATIC_REFERENCE, old_reference)
        footprint.SetReference(reference)
    if value != old_value:
        footprint.SetValue(value)
    if locked != footprint.IsLocked():
        footprint.SetLocked(locked)
    return {"changed": True, "removed_tracks": len(removed)}


def _bring_inside_rectangle(board, footprint, box):
    """@brief Adjust the anchor just enough to fit an in-place rotation at a board edge."""
    from design_edit_worker import _rectangle

    rectangle, _ = _rectangle(board)
    if rectangle is None:
        return box
    left, top, right, bottom = _bounds(box)
    x_min = pcb.FromMM(rectangle["x"])
    y_min = pcb.FromMM(rectangle["y"])
    x_max = pcb.FromMM(rectangle["x"] + rectangle["width"])
    y_max = pcb.FromMM(rectangle["y"] + rectangle["height"])

    def offset(near, far, first, last):
        margin = min(pcb.FromMM(0.5), max(0, (last - first - (far - near)) // 2))
        if near < first:
            return first + margin - near
        if far > last:
            return last - margin - far
        return 0

    dx = offset(left, right, x_min, x_max)
    dy = offset(top, bottom, y_min, y_max)
    anchor = footprint.GetPosition()
    footprint.SetPosition(_point(anchor.x + dx, anchor.y + dy))
    return footprint.GetBoundingBox(False, False)


def _reposition_footprint(board, footprint, position, angle, flipped, *, clear_generated, allow_edge_adjustment):
    reference = footprint.GetReference()
    if footprint.IsLocked():
        raise ValueError(f"{reference} is locked. Unlock its placement before moving or rotating it.")
    pads = _electrical_pads(footprint)
    nets = {pad.GetNetname() for pad in pads} - {""}
    copper_zones = {zone.GetNetname() for zone in board.Zones() if not zone.GetIsRuleArea()}
    if nets & copper_zones:
        raise ValueError(f"{reference} touches a copper zone. Move it in KiCad and refill the board there.")
    removed = _remove_auto_routes(board, nets) if clear_generated else set()
    board.BuildConnectivity()
    if any(board.GetConnectivity().GetConnectedTracks(pad) for pad in pads):
        raise ValueError(
            f"{reference} touches manual or locked copper. Remove connected editable segments in Tracks, "
            "move the footprint, then use Route > Route Between Pads."
        )
    if flipped:
        footprint.Flip(footprint.GetPosition(), pcb.FLIP_DIRECTION_LEFT_RIGHT)
    footprint.SetPosition(position)
    footprint.SetOrientationDegrees(angle)
    box = footprint.GetBoundingBox(False, False)
    outline = pcb.SHAPE_POLY_SET()
    if not board.GetBoardPolygonOutlines(outline, False) or not outline.OutlineCount():
        raise ValueError("Close the board outline before moving a footprint.")
    if allow_edge_adjustment and not _inside_outline(_bounds(box), outline):
        box = _bring_inside_rectangle(board, footprint, box)
    if not _inside_outline(_bounds(box), outline):
        raise ValueError(f"{reference} would extend outside the board outline.")
    identity = footprint.m_Uuid.AsString()
    if any(item.m_Uuid.AsString() != identity and item.GetLayer() == footprint.GetLayer()
           and box.Intersects(item.GetBoundingBox(False, False)) for item in board.GetFootprints()):
        raise ValueError(f"{reference} would overlap another footprint.")
    return removed


def _recover_placements(board, existing, area, routed, *, require_fit):
    """@brief Advance previously parked, connected-by-net but unrouted packages onto the board."""
    outline = pcb.SHAPE_POLY_SET()
    if not board.GetBoardPolygonOutlines(outline, False) or not outline.OutlineCount():
        if require_fit:
            raise ValueError("Close the board outline before generating PCB copper.")
        return set(), []
    locations = [(_property(footprint, _PART_ID), footprint, _bounds(footprint.GetBoundingBox(False, False)))
                 for footprint in board.GetFootprints()]
    obstacles = [box for _, _, box in locations]
    recovered = set()
    warnings = []
    for identity, footprint, box in locations:
        if _inside_outline(box, outline):
            continue
        if identity in existing:
            reference = footprint.GetReference()
            pads = _electrical_pads(footprint)
            try:
                _ensure_copper_preserved(board, footprint, {pad.GetNetname() for pad in pads}, routed, pads)
                obstacles.remove(box)
                previous = footprint.GetPosition()
                if _place(footprint, area, obstacles, allow_overflow=False):
                    if _inside_outline(obstacles[-1], outline):
                        recovered.add(identity)
                        warnings.append(f"Placed previously off-board footprint {reference} inside the board.")
                        continue
                    footprint.SetPosition(previous)
                    obstacles.pop()
                obstacles.append(box)
            except ValueError:
                if require_fit:
                    raise
        if require_fit:
            raise ValueError(f"{footprint.GetReference()} does not fit inside the outline. "
                             "Increase the board dimensions or review its placement.")
    return recovered, warnings


def _plot_origin(board):
    """@brief Match the board-space origin used by KiCad's board-size SVG plotter."""
    box = board.ComputeBoundingBox(False, False)
    version = re.match(r"(\d+)\.(\d+)\.(\d+)", pcb.Version())
    if version and tuple(map(int, version.groups())) >= (10, 0, 1):
        outline = pcb.SHAPE_POLY_SET()
        if board.GetBoardPolygonOutlines(outline, False) and outline.OutlineCount() > 0:
            box = outline.BBox()
    return [pcb.ToMM(box.GetX()), pcb.ToMM(box.GetY())]


def _airwire_geometry(board, origin=None):
    connectivity = board.GetConnectivity()
    connectivity.RecalculateRatsnest()
    count = connectivity.GetUnconnectedCount(False)
    groups = {}
    if count:
        seen = set()
        for footprint in board.GetFootprints():
            for pad in footprint.Pads():
                net = pad.GetNetCode()
                identity = pad.m_Uuid.AsString()
                if net <= 0 or identity in seen:
                    continue
                seen.add(identity)
                anchors = {(pad.GetX(), pad.GetY())}
                for item in connectivity.GetConnectedItems(pad):
                    if item.GetNetCode() != net:
                        continue
                    kind = item.Type()
                    if kind == pcb.PCB_PAD_T:
                        seen.add(item.m_Uuid.AsString())
                        anchors.add((item.GetX(), item.GetY()))
                    elif kind in (pcb.PCB_TRACE_T, pcb.PCB_ARC_T):
                        anchors.update((point.x, point.y) for point in (item.GetStart(), item.GetEnd()))
                    elif kind == pcb.PCB_VIA_T:
                        anchors.add((item.GetX(), item.GetY()))
                groups.setdefault(net, []).append([[pcb.ToMM(x), pcb.ToMM(y)] for x, y in sorted(anchors)])
    return {"plot_origin": origin if origin is not None else _plot_origin(board),
            "unconnected_count": count, "net_groups": [sorted(groups[net]) for net in sorted(groups)]}


def _sync(board, plan, is_new):
    warnings = list(plan.get("warnings", []))
    if is_new:
        _outline(board, plan["width"], plan["height"])
    managed = _managed_footprints(board)
    desired = {part["id"]: part for part in plan["parts"]}
    if len(desired) != len(plan["parts"]):
        raise ValueError("Simulation contains duplicate component identities.")
    obsolete = managed.keys() - desired.keys()
    confirmed = plan.get("remove_ids", [])
    if (not isinstance(confirmed, list) or any(not isinstance(identity, str) for identity in confirmed)
            or len(confirmed) != len(set(confirmed)) or set(confirmed) != obsolete):
        raise ValueError(
            "Confirm the current component removal list before updating this board. "
            "Review the active simulation and retry."
        )

    # Snapshot identities and net names before deleting native track objects.
    tracks = {item.m_Uuid.AsString(): item.GetNetname() for item in board.GetTracks()}
    replaced_routes = set()
    if plan.get("replace_automatic_routes") is True:
        replaced_routes = _remove_affected_auto_routes(board, managed, desired)
    if replaced_routes:
        warnings.append(f"Cleared {len(replaced_routes)} previously generated copper items on affected nets.")
    board.BuildConnectivity()
    routed = {name for identity, name in tracks.items() if identity not in replaced_routes and name}
    routed.update(zone.GetNetname() for zone in board.Zones() if zone.GetNetname())
    for identity in sorted(obsolete):
        old = managed[identity]
        pads = _electrical_pads(old)
        _ensure_copper_preserved(board, old, {pad.GetNetname() for pad in pads}, routed, pads)
        if _manually_assigned(old, pads):
            raise ValueError(f"{old.GetReference()} has manually assigned nets. Clear those pad nets in KiCad before removing it.")
        board.Remove(old)

    references, used_references = _plan_references(board, desired)
    new_footprints = {identity: _load_footprint(part) for identity, part in desired.items() if identity not in managed}
    new_references = {identity: references.get(identity) or _take_reference(desired[identity]["reference_prefix"], used_references)
                      for identity in new_footprints}
    # Put taller packages down first so small passives can fill the remaining spaces.
    placement_order = [identity for identity in desired if identity in managed]
    placement_order.extend(sorted(new_footprints, key=lambda identity: (
        -new_footprints[identity].GetBoundingBox(False, False).GetHeight()
    )))
    obstacles = [_bounds(footprint.GetBoundingBox(False, False)) for footprint in board.GetFootprints()]
    area = _bounds(board.GetBoardEdgesBoundingBox())
    cache = {}
    updated_ids = set()
    counts = {"added": 0, "updated": 0, "removed": len(obsolete)}
    for identity in placement_order:
        part = desired[identity]
        old = managed.get(identity)
        reference = references.get(identity)
        renamed = old is not None and reference is not None and old.GetReference() != reference
        if renamed and old.IsLocked():
            raise ValueError(f"{old.GetReference()} is locked in KiCad. Unlock it before changing its reference.")
        replacement = old is not None and _part_shape_differs(old, part)
        if old is not None:
            old_pads = _electrical_pads(old)
            changes = _pad_net_changes(old, part)
            if replacement:
                if _manually_assigned(old, old_pads):
                    raise ValueError(f"{old.GetReference()} has manually assigned nets. Clear those pad nets in KiCad before replacing its footprint.")
                affected = {pad.GetNetname() for pad in old_pads}
                _ensure_copper_preserved(board, old, affected, routed, old_pads)
            elif changes:
                affected = {name for pad, next_net in changes for name in (pad.GetNetname(), next_net)}
                _ensure_copper_preserved(board, old, affected, routed, [pad for pad, _ in changes])

        if old is None or replacement:
            footprint = _load_footprint(part) if replacement else new_footprints[identity]
            if replacement:
                footprint.SetReference(reference or old.GetReference())
                footprint.SetPosition(old.GetPosition())
                if old.GetLayer() == pcb.B_Cu:
                    footprint.Flip(old.GetPosition(), pcb.FLIP_DIRECTION_LEFT_RIGHT)
                footprint.SetOrientationDegrees(old.GetOrientationDegrees())
                footprint.SetUuid(pcb.KIID(old.m_Uuid.AsString()))
                previous_label = _property(old, _VALUE)
                if previous_label:
                    footprint.SetValue(old.GetValue())
                    _set_property(footprint, _VALUE, previous_label)
                board.Remove(old)
                updated_ids.add(identity)
            else:
                footprint.SetReference(new_references[identity])
                if not _place(footprint, area, obstacles):
                    if plan.get("require_fit") is True:
                        raise ValueError(f"{footprint.GetReference()} does not fit inside the board. "
                                         "Increase the PCB width or height and try again.")
                    warnings.append(f"{footprint.GetReference()} was placed beside the outline. Move it onto the board in KiCad.")
                counts["added"] += 1
            board.Add(footprint)
        else:
            footprint = old
            _check_pad_numbers(footprint, part)
            if renamed:
                footprint.SetReference(reference)
            if renamed or changes or _property(footprint, _VALUE) != part["label"] or _mapped_pads(footprint) != _part_pads(part):
                updated_ids.add(identity)

        for pad, name in _pad_net_changes(footprint, part):
            pad.SetNet(_connected_net(board, cache, name))
        _configure(footprint, part)
    board.BuildConnectivity()
    recovered, placement_warnings = _recover_placements(
        board, managed.keys() & desired.keys(), area, routed, require_fit=plan.get("require_fit") is True,
    )
    counts["updated"] = len(updated_ids | recovered)
    warnings.extend(placement_warnings)
    return {**counts, "warnings": warnings}


def _main(request):
    if request["operation"] == "inspect-footprints":
        return _inspect_footprints(request["directory"], request["items"])
    if request["operation"] == "footprint-geometry":
        return _footprint_geometry(request)
    if request["operation"] == "save-footprint-copy":
        return _save_footprint_copy(request)
    source = request["input"]
    board = pcb.LoadBoard(source) if source else pcb.BOARD()
    if request["operation"] == "info":
        return _board_info(board)
    if request["operation"] == "airwires":
        return _airwire_geometry(board)
    if request["operation"] == "preview-snapshot":
        from design_edit_worker import _inspect

        info = _board_info(board)
        result = {"info": info, "design": {}, "airwires": None, "design_error": "", "airwire_error": ""}
        try:
            result["design"] = _inspect(board)
        except (AttributeError, RuntimeError, ValueError) as error:
            result["design_error"] = str(error)
        try:
            result["airwires"] = _airwire_geometry(board, info["plot_origin"])
        except (AttributeError, RuntimeError, ValueError) as error:
            result["airwire_error"] = str(error)
        return result
    if request["operation"] == "move-footprint":
        result = _move_footprint(board, request["reference"], request["x"], request["y"], request["angle"])
    elif request["operation"] == "edit-footprint":
        footprints = [item for item in board.GetFootprints() if item.m_Uuid.AsString() == request["uuid"]]
        if len(footprints) != 1:
            raise ValueError("The placed footprint no longer exists. Refresh the PCB layout.")
        result = _edit_footprint_properties(board, footprints[0], request["properties"], clear_generated=True)
    else:
        result = _sync(board, request["plan"], is_new=not source)
    if not pcb.SaveBoard(request["output"], board):
        raise ValueError("KiCad could not save the staged board.")
    return result


if __name__ == "__main__":
    try:
        request = json.load(sys.stdin)
        result = _main(request)
        Path(request["response"]).write_text(json.dumps(result, ensure_ascii=True), encoding="utf-8")
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
