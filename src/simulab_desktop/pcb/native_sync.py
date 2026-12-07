"""@brief Synchronize simulation placements and named nets through native PCB documents."""

from __future__ import annotations

from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..footprints import export_kicad_footprint, load_footprint
from ..footprints.catalog import footprint_catalog
from .native_document import (
    Node, atom, board_outline, footprint_geometry, footprint_property as _value,
    is_locked as _locked, locked_ids as _locked_members, net_of, net_table, parse, quoted,
)


_PART = "SimuLab Component ID"
_HASH = "SimuLab Footprint Hash"
_SOURCE = "SimuLab Footprint Source"
_PINS = "SimuLab Pad Numbers"
_NETS = "SimuLab Pad Nets"
_VALUE = "SimuLab Value"
_SCHEMATIC_REFERENCE = "SimuLab Schematic Reference"
_AUTO_ROUTE_PREFIX = "SimuLab Auto Route: "
_FOOTPRINT_ID = re.compile(r"([^\\/:]+):([^\\/:]+)")
_SCHEMATIC_DESIGNATOR = re.compile(r"[A-Z]{1,8}[0-9]{1,9}")
_SPACING = 2.0
_NAMED_NET_VERSION = 20260206
_NEW_BOARD = '''(kicad_pcb
  (version 20260206)
  (generator "SimuLab")
  (general (thickness 1.6))
  (paper "A4")
  (layers
    (0 "F.Cu" signal) (2 "B.Cu" signal)
    (9 "F.Adhes" user "F.Adhesive") (11 "B.Adhes" user "B.Adhesive")
    (13 "F.Paste" user) (15 "B.Paste" user)
    (5 "F.SilkS" user "F.Silkscreen") (7 "B.SilkS" user "B.Silkscreen")
    (1 "F.Mask" user) (3 "B.Mask" user)
    (17 "Dwgs.User" user "User.Drawings") (19 "Cmts.User" user "User.Comments")
    (21 "Eco1.User" user "User.Eco1") (23 "Eco2.User" user "User.Eco2")
    (25 "Edge.Cuts" user) (27 "Margin" user)
    (31 "F.CrtYd" user "F.Courtyard") (29 "B.CrtYd" user "B.Courtyard")
    (35 "F.Fab" user) (33 "B.Fab" user))
  (setup (pad_to_mask_clearance 0))
)
'''


def _footprint_roots():
    for name in ("KICAD10_FOOTPRINT_DIR", "KICAD9_FOOTPRINT_DIR", "KICAD8_FOOTPRINT_DIR"):
        if configured := os.environ.get(name):
            yield Path(configured).expanduser()
    if configured := os.environ.get("SIMULAB_KICAD_BIN"):
        yield Path(configured).expanduser().parent / "share" / "kicad" / "footprints"
    if cli := shutil.which("kicad-cli"):
        yield Path(cli).resolve().parent.parent / "share" / "kicad" / "footprints"
    installation = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "KiCad"
    for directory in sorted(installation.glob("[0-9]*"), reverse=True):
        yield directory / "share" / "kicad" / "footprints"
    yield Path("/usr/share/kicad/footprints")
    yield Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints")


def resolve_footprint(source: str, *, footprint_root: str | Path | None = None) -> tuple[str, bytes]:
    """@brief Read a footprint from disk without launching a library application.
    @param source Local .kicad_mod, SimuLab footprint document, or library and footprint ID.
    @param footprint_root Optional explicit directory containing stock .pretty libraries.
    @return Qualified footprint ID and KiCad library file bytes.
    """
    if source.startswith("SimuLabCatalog:"):
        entry = footprint_catalog().get(source.partition(":")[2])
        path = entry.native_path() if entry else None
        if path is None:
            raise ValueError(f"Unknown SimuLab catalog footprint: {source}")
    elif stock := _FOOTPRINT_ID.fullmatch(source):
        library, item = stock.groups()
        if library in (".", "..") or item in (".", ".."):
            raise ValueError(f"Invalid footprint library identifier: {source}")
        roots = (Path(footprint_root),) if footprint_root is not None else _footprint_roots()
        for root in roots:
            path = root / f"{library}.pretty" / f"{item}.kicad_mod"
            if path.is_file():
                return source, path.read_bytes()
        raise FileNotFoundError(f"Footprint {source} is missing. Select its .kicad_mod file or set KICAD10_FOOTPRINT_DIR.")
    else:
        path = Path(source).expanduser()
    if path.name.casefold().endswith(".simulab-footprint.json"):
        geometry = load_footprint(path)
        with TemporaryDirectory(prefix="simulab-footprint-") as directory:
            module = Path(directory) / f"{geometry.name}.kicad_mod"
            export_kicad_footprint(module, geometry)
            return f"SimuLab:{geometry.name}", module.read_bytes()
    if path.suffix.casefold() != ".kicad_mod":
        raise ValueError("Choose a .kicad_mod file or a SimuLab footprint document.")
    return f"SimuLab:{path.stem}", path.read_bytes()


def _load_footprint(raw: bytes) -> Node:
    try:
        footprint = parse(raw.decode("utf-8-sig"))
    except (UnicodeError, ValueError) as error:
        raise ValueError("The footprint is not a valid KiCad library document.") from error
    if footprint.tag not in ("footprint", "module") or not footprint.value():
        raise ValueError("Expected a single named KiCad footprint.")
    return footprint


def _pads(footprint):
    return [pad for pad in footprint.all("pad") if pad.value() and pad.value(1) != "np_thru_hole"]


def inspect_footprints(directory: str | Path, items) -> dict[str, tuple[str, ...]]:
    """@brief Read electrical pad numbers from a local .pretty library.
    @param directory Directory containing .kicad_mod files.
    @param items Footprint file names without extensions.
    @return Unique electrical pad numbers for each requested footprint.
    """
    entries = {}
    for name in items:
        if not isinstance(name, str) or not name or name in (".", "..") or any(char in name for char in "/\\:"):
            raise ValueError("Invalid footprint library item name.")
        footprint = _load_footprint((Path(directory) / f"{name}.kicad_mod").read_bytes())
        entries[name] = tuple(dict.fromkeys(pad.value() for pad in _pads(footprint)))
    return entries


def standalone_footprint_info(source: str) -> tuple[str, tuple[str, ...]]:
    """@brief Read the suggested value and numbered copper pads for a standalone footprint.
    @param source Footprint path or catalog identifier accepted by resolve_footprint.
    @return Footprint name and the distinct electrical pad numbers.
    """
    _name, data = resolve_footprint(source)
    footprint = _load_footprint(data)
    return footprint.value(), tuple(dict.fromkeys(pad.value() for pad in _pads(footprint)))


def _property(footprint, name):
    return next((item for item in footprint.all("property") if item.value() == name), None)


def _set_property(footprint, name, value):
    if prop := _property(footprint, name):
        if prop.value(1) != value:
            prop.items[1] = quoted(value)
        return
    if name in ("Reference", "Value"):
        legacy = next((item for item in footprint.all("fp_text") if item.value() == name.casefold()), None)
        if legacy is not None:
            legacy.items[1] = quoted(value)
            return
    back = footprint.get("layer").value() == "B.Cu"
    layer = ("B." if back else "F.") + ("Fab" if name == "Value" else "SilkS")
    items = [quoted(name), quoted(value), Node("at", (atom(0), atom(0), atom(0))), Node("layer", (quoted(layer),)),
             Node("uuid", (quoted(uuid4()),)), parse("(effects (font (size 1 1) (thickness .15)))")]
    if name not in ("Reference", "Value"):
        items.append(Node("hide", (atom("yes"),)))
    footprint.items.append(Node("property", items))


def _managed(board):
    managed = {}
    for footprint in _board_footprints(board):
        identity = _value(footprint, _PART)
        if not identity:
            continue
        if identity in managed:
            raise ValueError(f"Two PCB footprints share simulation identity {identity}.")
        managed[identity] = footprint
    return managed


def _board_footprints(board):
    return board.all("footprint") + board.all("module")


def _group_members(group):
    row = group.get("members")
    return set(value for value in row.items if isinstance(value, str)) if row else set()


def _remove(board, item):
    board.items.remove(item)
    if item.identity:
        for group in board.all("group"):
            if members := group.get("members"):
                members.items[:] = [member for member in members.items if member != item.identity]


class _Nets:
    def __init__(self, board):
        self.board = board
        self.names = net_table(board)
        self.codes = {name: int(code) for code, name in self.names.items() if code.isdigit()}
        self.named = board.get("version").number() >= _NAMED_NET_VERSION and not self.codes

    def get(self, item):
        return net_of(self.board, item, nets=self.names)

    def set(self, item, name):
        if not name:
            if old := item.get("net"):
                item.items.remove(old)
            return
        if self.named:
            item.set("net", quoted(name))
            return
        if name not in self.codes:
            code = max(self.codes.values(), default=0) + 1
            self.codes[name] = code
            self.names[str(code)] = name
            node = Node("net", (atom(code), quoted(name)))
            nets = self.board.all("net")
            if nets:
                index = self.board.items.index(nets[-1]) + 1
            else:
                header = {"version", "generator", "generator_version", "general", "paper", "layers", "setup", "title_block"}
                index = next((index for index, item in enumerate(self.board.items)
                              if isinstance(item, Node) and item.tag not in header), len(self.board.items))
            self.board.items.insert(index, node)
        item.set("net", atom(self.codes[name]), quoted(name))


def place_standalone_footprint(board, request):
    """@brief Place a library footprint without a source simulation component.
    @param board Native board document receiving the placement.
    @param request Footprint source, reference, value, board coordinates, and named nets by pad.
    @return Change summary with the native footprint identifier.
    """
    reference = request.get("reference", "").strip()
    value = request.get("value", "").strip()
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", reference) is None:
        raise ValueError("Enter a reference beginning with a letter, such as R1 or J2.")
    if any(_value(part, "Reference").casefold() == reference.casefold() for part in _board_footprints(board)):
        raise ValueError(f"Reference {reference} already exists on this board.")
    if not value or len(value) > 200 or not value.isprintable():
        raise ValueError("Enter a footprint value of 1 to 200 printable characters.")
    x, y = (float(request[axis]) for axis in ("x", "y"))
    if not all(math.isfinite(coordinate) and abs(coordinate) <= 5000 for coordinate in (x, y)):
        raise ValueError("Footprint coordinates must be between −5000 and 5000 mm.")
    resolved, data = resolve_footprint(request["source"])
    footprint = _new_footprint(resolved, data)
    pads = _pads(footprint)
    pad_nets = request.get("pad_nets", {})
    if not isinstance(pad_nets, dict) or pad_nets.keys() - {pad.value() for pad in pads}:
        raise ValueError("Assign nets only to numbered electrical pads on the selected footprint.")
    if any(not isinstance(net, str) or len(net) > 200 or not net.isprintable() for net in pad_nets.values()):
        raise ValueError("Net names must use 1 to 200 printable characters.")
    _set_property(footprint, "Reference", reference)
    _set_property(footprint, "Value", value)
    footprint.set("at", atom(x), atom(y))
    nets = _Nets(board)
    for pad in pads:
        name = pad_nets.get(pad.value())
        if name:
            nets.set(pad, name)
    board.items.append(footprint)
    return {"changed": True, "reference": reference, "uuid": footprint.identity}


def _part_pads(part):
    return set(part["mapped_pads"]) | part["pads"].keys()


def _metadata(footprint):
    try:
        previous = json.loads(_value(footprint, _NETS) or "{}")
        mapped = json.loads(_value(footprint, _PINS) or "[]")
        if not isinstance(previous, dict) or not isinstance(mapped, list) or any(not isinstance(pad, str) for pad in mapped):
            raise ValueError("Invalid mapping")
    except ValueError as error:
        raise ValueError(f"{_value(footprint, 'Reference')} has invalid saved simulation pad mappings.") from error
    return previous, set(mapped)


def _pad_changes(footprint, part, nets):
    previous, mapped = _metadata(footprint)
    controlled = mapped | _part_pads(part)
    changes = []
    for pad in _pads(footprint):
        number, current = pad.value(), nets.get(pad)
        desired = part["pads"].get(number, "")
        if number in controlled and current != desired and (desired or previous.get(number)):
            changes.append((pad, current, desired))
    return changes


def _references(managed, board, desired):
    requests = {}
    used = {_value(part, "Reference").upper() for part in _board_footprints(board) if part not in managed.values()}
    for identity, part in desired.items():
        chosen = part.get("reference")
        footprint = managed.get(identity)
        current = _value(footprint, "Reference") if footprint else ""
        if footprint and (not chosen or chosen == _value(footprint, _SCHEMATIC_REFERENCE)):
            chosen = current
        if chosen:
            if chosen != current and not _SCHEMATIC_DESIGNATOR.fullmatch(chosen):
                raise ValueError("Invalid schematic reference in PCB update.")
            if chosen.upper() in used:
                raise ValueError(f"Reference {chosen} already belongs to another footprint on this board.")
            used.add(chosen.upper())
            requests[identity] = chosen
    for identity, part in desired.items():
        if identity in requests:
            continue
        prefix = part["reference_prefix"]
        prefix = prefix if re.fullmatch(r"[A-Z][A-Z0-9]*", prefix) else "U"
        number = 1
        while f"{prefix}{number}" in used:
            number += 1
        requests[identity] = f"{prefix}{number}"
        used.add(requests[identity])
    return requests


def _new_footprint(source, raw):
    result = _load_footprint(raw)
    result.tag = "footprint"
    result.items[0] = quoted(source)
    result.items[:] = [item for item in result.items if not isinstance(item, Node)
                       or item.tag not in ("version", "generator", "generator_version", "tedit", "path", "sheetname", "sheetfile")]
    if result.get("layer") is None:
        result.set("layer", quoted("F.Cu"))
    result.set("at", atom(0), atom(0))
    identity_map, groups = {}, []
    pending = [result]
    while pending:
        item = pending.pop()
        pending.extend(child for child in item.items if isinstance(child, Node)
                       and child.tag not in ("uuid", "tstamp"))
        if item.tag == "group":
            groups.append(item)
        if item is result or item.tag in ("pad", "property", "zone", "group") or item.tag.startswith("fp_"):
            original, identity = item.identity, str(uuid4())
            for tag in ("tstamp", "id"):
                if field := item.get(tag):
                    item.items.remove(field)
            item.set("uuid", quoted(identity))
            if original:
                identity_map[original] = identity
        if item.tag == "pad" and (net := item.get("net")):
            item.items.remove(net)
    for group in groups:
        if members := group.get("members"):
            members.items[:] = [quoted(identity_map.get(member, member)) if isinstance(member, str) else member
                                for member in members.items]
    return result


def _outline(width, height):
    if any(type(value) not in (int, float) or not math.isfinite(value) or not 1 <= value <= 2000
           for value in (width, height)):
        raise ValueError("Board width and height must be in 1–2000 mm.")
    return parse(f'(gr_rect (start 40 40) (end {atom(40 + width)} {atom(40 + height)}) '
                 f'(stroke (width .05) (type solid)) (fill no) (layer "Edge.Cuts") (uuid "{uuid4()}"))')


def _bounds(footprint):
    return tuple(footprint_geometry(footprint, include_fabrication=True)[0]["bounds"])


def _fits(box, area):
    left, top, right, bottom = box
    return (area[0] <= left <= right <= area[2] and area[1] <= top <= bottom <= area[3])


def _clear(box, obstacles):
    left, top, right, bottom = box
    return all(right + _SPACING <= x or left >= max_x + _SPACING or bottom + _SPACING <= y or top >= max_y + _SPACING
               for x, y, max_x, max_y in obstacles)


def _place(footprint, area, obstacles, *, require_fit, park=True):
    obstacles = tuple(obstacles)
    left, top, right, bottom = _bounds(footprint)
    width, height = right - left, bottom - top
    x_start, y_start = area[0] + _SPACING, area[1] + _SPACING
    xs = sorted({x_start, *(box[2] + _SPACING for box in obstacles)})
    ys = sorted({y_start, *(box[3] + _SPACING for box in obstacles)})
    location = next(((x, y) for y in ys if y_start <= y <= area[3] - _SPACING - height
                     for x in xs if x_start <= x <= area[2] - _SPACING - width
                     and _clear((x, y, x + width, y + height), obstacles)), None)
    fits = location is not None
    if not fits:
        if require_fit:
            raise ValueError(f"{_value(footprint, 'Reference')} does not fit within the board outline.")
        if not park:
            return False
        location = max((area[2], *(box[2] for box in obstacles))) + 2 * _SPACING, y_start
    x, y = location
    at = footprint.get("at")
    at.items[:2] = atom(at.number() + x - left), atom(at.number(1) + y - top)
    return fits


def _resolve_part(part, existing, resolver, cache):
    requested = part["footprint"]
    if requested not in cache:
        try:
            source, raw = resolver(requested)
        except FileNotFoundError as error:
            if existing is not None and requested in (_value(existing, _SOURCE), existing.value()):
                return None
            raise ValueError(f"{part['label']}: {error}") from error
        except (OSError, ValueError) as error:
            raise ValueError(f"{part['label']}: {error}") from error
        cache[requested] = source, raw, sha256(raw).hexdigest()
    return cache[requested]


def sync_board(document: Node | None, plan: dict, *, resolve=None) -> tuple[Node, dict]:
    """@brief Build a detached native PCB from the active simulation's mapped board plan.
    @param document Existing native board snapshot, or None for an empty layout.
    @param plan Validated physical parts, desired named nets, outline and confirmed removals.
    @param resolve Optional footprint resolver accepting a local path or library ID.
    @return Updated board document and added, updated, removed and warning results.
    """
    resolver = resolve or resolve_footprint
    board = parse(document.dump()) if document is not None else parse(_NEW_BOARD)
    if board.tag != "kicad_pcb" or board.get("version") is None:
        raise ValueError("Select a versioned KiCad PCB document.")
    if document is None:
        board.items.append(_outline(plan["width"], plan["height"]))
    managed = _managed(board)
    desired = {part["id"]: part for part in plan["parts"]}
    obsolete = managed.keys() - desired.keys()
    confirmed = plan.get("remove_ids", [])
    if (len(desired) != len(plan["parts"])
            or not isinstance(confirmed, list) or any(not isinstance(identity, str) for identity in confirmed)
            or len(confirmed) != len(obsolete) or set(confirmed) != obsolete):
        raise ValueError("Confirm the current component removal list before updating this board.")
    warnings = list(plan.get("warnings", ()))
    locked = _locked_members(board)
    nets = _Nets(board)
    cache, replacements, changes = {}, {}, {}
    affected = {nets.get(pad) for identity in obsolete for pad in _pads(managed[identity])}
    for identity, part in desired.items():
        old = managed.get(identity)
        resolved = _resolve_part(part, old, resolver, cache)
        if resolved is not None and (old is None or _value(old, _HASH) != resolved[2]):
            source, raw, digest = resolved
            replacements[identity] = (_new_footprint(source, raw), digest)
            if old is not None:
                affected.update(nets.get(pad) for pad in _pads(old))
                affected.update(part["pads"].values())
        elif old is not None:
            changes[identity] = _pad_changes(old, part, nets)
            affected.update(name for _, current, target in changes[identity] for name in (current, target))
    copper_kinds = ("segment", "arc", "via")
    if plan.get("replace_automatic_routes") is True:
        copper = {item.identity: item for kind in copper_kinds for item in board.all(kind) if item.identity}
        cleared = _clear_routes(board, copper, affected - {""}, nets, locked)
        if cleared:
            warnings.append(f"Cleared {cleared} previously generated copper items on affected nets.")
    routed = {nets.get(item) for kind in (*copper_kinds, "zone") for item in board.all(kind)} - {""}
    for identity in sorted(obsolete):
        old = managed[identity]
        _guard_existing(old, _pads(old), {nets.get(pad) for pad in _pads(old)}, nets, locked, routed)
        _remove(board, old)

    references = _references(managed, board, desired)

    outline = board_outline(board)
    must_fit = plan.get("require_fit") is True
    if must_fit and not outline:
        raise ValueError("A closed rectangular board outline is required for automatic placement.")
    fresh = {identity: row[0] for identity, row in replacements.items() if identity not in managed}
    updated = set()
    for identity, part in desired.items():
        old, replacement = managed.get(identity), replacements.get(identity)
        footprint, digest = replacement if replacement is not None else (old, _value(old, _HASH))
        before = old.dump() if old is not None else None
        if old is not None and replacement is not None:
            previous = _pads(old)
            _guard_existing(old, previous, {nets.get(pad) for pad in previous} | set(part["pads"].values()), nets, locked, routed)
            _adopt_placement(old, footprint)
            board.items[board.items.index(old)] = footprint
        elif old is not None:
            deltas = changes.get(identity, ())
            if deltas:
                _guard_existing(old, [pad for pad, _, _ in deltas],
                                {name for _, current, target in deltas for name in (current, target)}, nets, locked, routed)
            if references[identity] != _value(old, "Reference") and (_locked(old) or old.identity in locked):
                raise ValueError(f"{_value(old, 'Reference')} is locked. Unlock it before changing its reference.")
        else:
            board.items.append(footprint)
        missing = sorted(_part_pads(part) - {pad.value() for pad in _pads(footprint)})
        if missing:
            raise ValueError(f"{part['label']}: footprint is missing electrical pad(s) {', '.join(missing)}.")
        _set_property(footprint, "Reference", references[identity])
        for pad, _, name in _pad_changes(footprint, part, nets):
            nets.set(pad, name)
        _configure(footprint, old, part, digest)
        if before is not None and footprint.dump() != before:
            updated.add(identity)
    _place_added(board, fresh, managed, desired, outline, must_fit, nets, locked, routed, warnings, updated)
    return board, {"added": len(fresh), "updated": len(updated), "removed": len(obsolete), "warnings": warnings}


def _clear_routes(board, copper, affected, nets, locked):
    removed = 0
    for group in board.all("group"):
        if not group.value(default="").startswith(_AUTO_ROUTE_PREFIX) or _locked(group) or group.identity in locked:
            continue
        members = _group_members(group)
        if not members or not members <= copper.keys() or any(member in locked or _locked(copper[member]) for member in members):
            continue
        names = {nets.get(copper[member]) for member in members}
        if len(names) == 1 and names <= affected:
            for member in members:
                _remove(board, copper.pop(member))
            _remove(board, group)
            removed += len(members)
    return removed


def _guard_existing(footprint, pads, affected, nets, locked, routed):
    reference = _value(footprint, "Reference")
    if _locked(footprint) or footprint.identity in locked:
        raise ValueError(f"{reference} is locked. Unlock its placement before applying simulation changes.")
    if affected & routed:
        raise ValueError(f"{reference} has routed copper or a zone on an affected net. Unroute it before updating this footprint.")
    previous, _ = _metadata(footprint)
    if any(nets.get(pad) and nets.get(pad) != previous.get(pad.value()) for pad in pads):
        raise ValueError(f"{reference} has manually assigned pad nets. Clear those assignments before replacing them.")


def _adopt_placement(original, updated):
    at, layer = original.get("at"), original.get("layer")
    side = "back" if layer is not None and layer.value() == "B.Cu" else "front"
    if at and (at.number(2) or layer is not None and layer.value() != updated.get("layer").value()):
        from .native_edits import reorient_footprint

        reorient_footprint(updated, at.number(), at.number(1), at.number(2), side)
    elif at:
        updated.set("at", *at.items)
    if original.identity:
        updated.set("uuid", quoted(original.identity))


def _configure(footprint, old, part, digest):
    label = part["label"]
    old_label = _value(old, _VALUE) if old is not None else ""
    old_value = _value(old, "Value") if old is not None else ""
    actual = old_value if old_label and old_value != old_label else label
    _set_property(footprint, "Value", actual)
    _set_property(footprint, _PART, part["id"])
    _set_property(footprint, _HASH, digest)
    _set_property(footprint, _SOURCE, part["footprint"])
    _set_property(footprint, _PINS, json.dumps(sorted(_part_pads(part))))
    _set_property(footprint, _NETS, json.dumps(part["pads"], sort_keys=True))
    _set_property(footprint, _VALUE, label)
    if "reference" in part:
        _set_property(footprint, _SCHEMATIC_REFERENCE, part["reference"])


def _place_added(board, fresh, originals, desired, outline, must_fit, nets, locked, routed, warnings, updated):
    rows = [footprint for footprint in _board_footprints(board) if footprint not in fresh.values()]
    boxes = {part: _bounds(part) for part in rows}
    if outline:
        x, y = outline["x"], outline["y"]
        area = (x, y, x + outline["width"], y + outline["height"])
    else:
        right = max((40.0, *(box[2] for box in boxes.values())))
        area = (right, 40.0, right, 40.0)
    bounds = {footprint: _bounds(footprint) for footprint in fresh.values()}
    for footprint in sorted(bounds, key=lambda row: bounds[row][1] - bounds[row][3]):
        if not _place(footprint, area, boxes.values(), require_fit=must_fit):
            warnings.append(f"{_value(footprint, 'Reference')} was placed beside the outline. Move it onto the board.")
        boxes[footprint] = _bounds(footprint)
    if outline:
        by_id = {_value(footprint, _PART): footprint for footprint in rows}
        for identity in desired.keys() & originals.keys():
            part = by_id[identity]
            if (_fits(boxes[part], area) or _locked(part) or part.identity in locked
                    or routed.intersection(nets.get(pad) for pad in _pads(part))):
                continue
            if _place(part, area, (box for footprint, box in boxes.items() if footprint is not part), require_fit=must_fit, park=False):
                boxes[part] = _bounds(part)
                updated.add(identity)
