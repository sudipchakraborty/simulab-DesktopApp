"""@brief Lossless KiCad board documents and local geometry, independent of Qt and KiCad."""

from __future__ import annotations

from fnmatch import fnmatchcase
from math import atan2, cos, hypot, isfinite, pi, radians, sin, tau
from pathlib import Path
import re


_TRIVIA = re.compile(r"(?:[\s\ufeff]+|;[^\r\n]*)*")
_TOKEN = re.compile(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s();"\ufeff]+', re.DOTALL)
_SAFE = re.compile(r'[^\s();"\ufeff]+')
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}


class _Scalar(str):
    def __new__(cls, value, raw, leading=None):
        item = super().__new__(cls, value)
        item.raw = raw
        item.leading = leading
        return item


def atom(value) -> str:
    """@brief Encode a plain KiCad atom, such as a dimension, layer ID, or keyword.
    @param value Text without syntax delimiters, or a finite numeric value.
    @return Decoded string carrying its explicit unquoted serialization.
    """
    if isinstance(value, float):
        if not isfinite(value):
            raise ValueError("KiCad dimensions must be finite.")
        value = f"{value:.9f}".rstrip("0").rstrip(".")
        if value == "-0":
            value = "0"
    else:
        value = str(value)
    if not _SAFE.fullmatch(value):
        raise ValueError("Use a quoted KiCad string for values containing whitespace or delimiters.")
    return _Scalar(value, value)


def quoted(value) -> str:
    """@brief Encode a KiCad quoted string, including identifiers that require quotes.
    @param value Text to escape.
    @return Decoded string carrying its explicit quoted serialization.
    """
    value = str(value)
    escapes = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r", "\t": "\\t"}
    escaped = "".join(escapes.get(character, character) for character in value)
    return _Scalar(value, f'"{escaped}"')


def _parsed_scalar(raw, leading):
    if raw.startswith('"'):
        value = re.sub(r"\\(.)", lambda match: _ESCAPES.get(match[1], match[0]), raw[1:-1], flags=re.DOTALL)
    else:
        value = raw
    return _Scalar(value, raw, leading)


class Node:
    """@brief A mutable expression with scalar/string and child-node items.
    @param tag First atom following the opening parenthesis.
    @param items Initial scalar values and nested nodes in document order.
    """

    def __init__(self, tag: str, items=()):
        self.tag = tag
        self.items = list(items)
        self.leading = None
        self._before_tag = ""
        self._closing = ""
        self._suffix = ""
        self._original = ()

    def get(self, tag: str) -> Node | None:
        """@brief Find the first direct child with the supplied tag."""
        return next((child for child in self.items if isinstance(child, Node) and child.tag == tag), None)

    def all(self, tag: str) -> list[Node]:
        """@brief Return the direct children with the supplied tag in document order."""
        return [child for child in self.items if isinstance(child, Node) and child.tag == tag]

    def value(self, index: int = 0, default=None):
        """@brief Return a decoded positional scalar, or the supplied default for a non-scalar."""
        try:
            item = self.items[index]
        except IndexError:
            return default
        return default if isinstance(item, Node) else str(item)

    def number(self, index: int = 0, default: float = 0.0) -> float:
        """@brief Return a finite positional number, or the supplied default."""
        try:
            value = float(self.value(index))
        except (TypeError, ValueError):
            return default
        return value if isfinite(value) else default

    @property
    def identity(self) -> str:
        """@brief Return the UUID stored in a current or legacy KiCad expression."""
        node = self.get("uuid") or self.get("tstamp") or self.get("id")
        return node.value(default="") if node else ""

    def set(self, tag: str, *values) -> Node:
        """@brief Replace a direct field's contents or append the field when it is absent.
        @param tag Field name.
        @param values Scalars or child nodes to store in the field.
        @return The existing or newly created field.
        """
        child = self.get(tag)
        if child is None:
            child = Node(tag, values)
            self.items.append(child)
        else:
            child.items[:] = values
        return child

    def dump(self) -> str:
        """@brief Serialize the document and retain untouched whitespace and raw atom spelling."""
        output = [self.leading or ""]
        self._write(output)
        output.append(self._suffix)
        return "".join(output)

    def _write(self, output):
        output.extend(("(", self._before_tag, _raw(self.tag),))
        for index, item in enumerate(self.items):
            leading = getattr(item, "leading", None)
            if leading is None and index < len(self._original):
                leading = getattr(self._original[index], "leading", None)
            output.append(leading if leading is not None else " ")
            if isinstance(item, Node):
                item._write(output)
            else:
                original = self._original[index] if index < len(self._original) else None
                if not isinstance(item, _Scalar) and isinstance(original, _Scalar) and original.raw.startswith('"'):
                    output.append(quoted(item).raw)
                else:
                    output.append(_raw(item))
        output.extend((self._closing, ")"))


def _raw(value):
    if isinstance(value, _Scalar):
        return value.raw
    return (atom(value) if _SAFE.fullmatch(str(value)) else quoted(value)).raw


def parse(text: str) -> Node:
    """@brief Parse one S-expression with lossless text and editable nodes.
    @param text Unicode source, including an optional BOM and CRLF line endings.
    @return Root expression. Invalid or overly nested documents raise ValueError.
    """
    stack, root = [], None
    position = 0
    while position < len(text):
        whitespace = _TRIVIA.match(text, position)
        leading = whitespace[0]
        position = whitespace.end()
        if position == len(text):
            if root is not None:
                root._suffix = leading
            break
        token = _TOKEN.match(text, position)
        if token is None:
            raise ValueError(f"Invalid KiCad expression near character {position + 1}.")
        raw = token[0]
        position = token.end()
        if raw == "(":
            if root is not None and not stack:
                raise ValueError("A KiCad document must contain one root expression.")
            if len(stack) >= 128:
                raise ValueError("KiCad expression nesting exceeds 128 levels.")
            parent = Node("")
            parent.leading = leading
            if stack:
                if not stack[-1].tag:
                    raise ValueError("Each KiCad expression must begin with a field name.")
                stack[-1].items.append(parent)
            else:
                root = parent
            stack.append(parent)
        elif not stack:
            raise ValueError("Unexpected token outside the KiCad root expression.")
        elif raw == ")":
            parent = stack.pop()
            if not parent.tag:
                raise ValueError("Empty KiCad expression.")
            parent._closing = leading
            parent._original = tuple(parent.items)
        elif not stack[-1].tag:
            stack[-1].tag = _parsed_scalar(raw, None)
            stack[-1]._before_tag = leading
        else:
            stack[-1].items.append(_parsed_scalar(raw, leading))
    if root is None or stack:
        raise ValueError("Incomplete KiCad board expression.")
    return root


def load_board(path: str | Path) -> Node:
    """@brief Read a saved board from UTF-8 bytes without translating line endings.
    @param path Path to a native KiCad board file.
    @return Mutable kicad_pcb document.
    """
    node = parse(Path(path).read_bytes().decode("utf-8"))
    if node.tag != "kicad_pcb":
        raise ValueError("Select a KiCad PCB document.")
    return node


def point(node: Node | None) -> tuple[float, float]:
    """@brief Read an X/Y pair in board millimeters from a coordinate field."""
    return (node.number(), node.number(1)) if node else (0.0, 0.0)


def indexed_nodes(owner, *, prefix="board"):
    """@brief Identify direct child records, including older properties that omit a UUID."""
    counts = {}
    for node in owner.items:
        if not isinstance(node, Node):
            continue
        index = counts.get(node.tag, 0)
        counts[node.tag] = index + 1
        yield node.identity or f"{prefix}/{node.tag}/{index}", node


def _get_value(node, tag, default=""):
    child = node.get(tag) if node else None
    return child.value(default=default) if child else default


def _number(node, tag, default=0.0):
    child = node.get(tag) if node else None
    return child.number(default=default) if child else default


def _scalars(node):
    return tuple(str(item) for item in node.items if not isinstance(item, Node)) if node else ()


def board_layers(root: Node) -> list[str]:
    """@brief Return enabled standard layer names in their file order."""
    table = root.get("layers")
    if table is None:
        return ["F.Cu", "B.Cu", "Edge.Cuts"]
    return [layer.value() for layer in table.items if isinstance(layer, Node) and layer.value()]


def copper_layers(layers) -> list[str]:
    """@brief Order copper names by physical layer position from front to back."""
    def position(layer):
        if layer == "F.Cu":
            return 0
        if layer == "B.Cu":
            return 100
        index = re.match(r"In(\d+)\.Cu", layer)
        return int(index[1]) if index else 99

    return sorted((layer for layer in layers if layer.endswith(".Cu")), key=position)


def net_table(root: Node) -> dict[str, str]:
    """@brief Map numeric net tokens to names in files that use an explicit net table."""
    pairs = ((row.value(), row.value(1)) for row in root.all("net"))
    return {number: name for number, name in pairs if number is not None and name is not None}


def net_of(root: Node, item: Node, *, nets: dict[str, str] | None = None) -> str:
    """@brief Resolve an item's numeric legacy net or its modern direct net name.
    @param root Board document that owns the numeric net table.
    @param item Pad, segment, via, or zone holding a net field.
    @param nets Optional precomputed numeric net lookup.
    @return Assigned net name, or an empty string.
    """
    net = item.get("net")
    label = _get_value(item, "net_name")
    if net is None:
        return label
    if net.value(1) is not None:
        return net.value(1)
    value = net.value(default="")
    token = net.items[0] if net.items else None
    if isinstance(token, _Scalar) and token.raw.startswith('"'):
        return value
    if value.lstrip("-").isdigit():
        return (net_table(root) if nets is None else nets).get(value, label)
    return value or label


def is_locked(node: Node) -> bool:
    """@brief Detect either a current Boolean lock field or a legacy bare lock token."""
    field = node.get("locked")
    return (field.value(default="yes") not in ("no", "false", "0")) if field else "locked" in node.items


def locked_ids(root: Node) -> set[str]:
    """@brief Return members covered by a native group lock, including nested groups."""
    groups = {group.identity: group for group in root.all("group") if group.identity}
    pending = [identity for identity, group in groups.items() if is_locked(group)]
    locked = set(pending)
    while pending:
        for identity in _scalars(groups[pending.pop()].get("members")):
            if identity not in locked:
                locked.add(identity)
                if identity in groups:
                    pending.append(identity)
    return locked


def _rotate(coordinates, angle):
    theta = radians(angle)
    x, y = coordinates
    return round(x * cos(theta) + y * sin(theta), 9), round(-x * sin(theta) + y * cos(theta), 9)


def footprint_point(footprint: Node, coordinates: tuple[float, float]) -> tuple[float, float]:
    """@brief Transform footprint-local X/Y into board coordinates using the saved KiCad angle."""
    placement = footprint.get("at")
    px, py = point(placement)
    x, y = _rotate(coordinates, placement.number(2) if placement else 0.0)
    return round(px + x, 9), round(py + y, 9)


def arc_geometry(start, mid, end):
    """@brief Find the center, radius, start angle and signed sweep of a three-point arc.
    @param start First point in a Y-down board coordinate system.
    @param mid Interior arc point.
    @param end Final point.
    @return Arc geometry, or None for a degenerate arc.
    """
    x, y = start
    bx, by = mid[0] - x, mid[1] - y
    cx, cy = end[0] - x, end[1] - y
    determinant = 2 * (bx * cy - by * cx)
    if abs(determinant) < 1e-12:
        return None
    b_squared, c_squared = bx * bx + by * by, cx * cx + cy * cy
    ox = (cy * b_squared - by * c_squared) / determinant
    oy = (bx * c_squared - cx * b_squared) / determinant
    first = atan2(-oy, -ox)
    middle = (atan2(by - oy, bx - ox) - first) % tau
    last = (atan2(cy - oy, cx - ox) - first) % tau
    sweep = last if middle <= last else last - tau
    return (x + ox, y + oy), hypot(ox, oy), first, sweep


def _shape_points(field):
    return [point(child) for child in field.all("xy")] if field else []


def _graphic(node, footprint=None):
    kind = node.tag.partition("_")[2]
    if kind not in ("line", "rect", "circle", "arc", "poly", "curve"):
        return None
    if kind in ("poly", "curve"):
        coordinates = _shape_points(node.get("pts"))
    elif kind == "circle":
        coordinates = [point(node.get(tag)) for tag in ("center", "end")]
    elif kind == "arc":
        first, last = point(node.get("start")), point(node.get("end"))
        if middle := node.get("mid"):
            coordinates = [first, point(middle), last]
        else:
            # Legacy graphics store the center, the start point and a sweep angle.
            angle = _number(node, "angle")
            px, py = last[0] - first[0], last[1] - first[1]
            coordinates = []
            for step in (0, angle / 2, angle):
                dx, dy = _rotate((px, py), step)
                coordinates.append((first[0] + dx, first[1] + dy))
    else:
        coordinates = [point(node.get("start")), point(node.get("end"))]
    if len(coordinates) < 2:
        return None
    if footprint is not None:
        if kind == "rect":
            (left, top), (right, bottom) = coordinates
            coordinates = [(left, top), (right, top), (right, bottom), (left, bottom)]
            kind = "poly"
        coordinates = [footprint_point(footprint, coordinate) for coordinate in coordinates]
    stroke = node.get("stroke")
    fill = node.get("fill")
    fill_type = fill.value(default=_get_value(fill, "type")) if fill else ""
    result = {
        "kind": kind, "points": coordinates, "layer": _get_value(node, "layer"),
        "width": _number(stroke, "width") if stroke else _number(node, "width"),
        "uuid": node.identity, "fill": fill_type in ("yes", "solid"),
    }
    if footprint is not None:
        result["footprint_uuid"] = footprint.identity
    return result


def _shape_bounds(kind, coordinates, margin=0.0):
    if kind == "circle":
        center, edge = coordinates
        radius = hypot(edge[0] - center[0], edge[1] - center[1])
        coordinates = [(center[0] - radius, center[1] - radius), (center[0] + radius, center[1] + radius)]
    elif kind == "arc" and (geometry := arc_geometry(*coordinates)):
        center, radius, first, sweep = geometry
        candidates = [*coordinates]
        for angle in (0.0, pi / 2, pi, 3 * pi / 2):
            along = (angle - first) % tau if sweep > 0 else (first - angle) % tau
            if along <= abs(sweep) + 1e-9:
                candidates.append((center[0] + radius * cos(angle), center[1] + radius * sin(angle)))
        coordinates = candidates
    x, y = zip(*coordinates)
    return min(x) - margin, min(y) - margin, max(x) + margin, max(y) + margin


def _union(bounds):
    if not bounds:
        return []
    return [min(item[0] for item in bounds), min(item[1] for item in bounds),
            max(item[2] for item in bounds), max(item[3] for item in bounds)]


def rectangular_outline(edges):
    """@brief Identify a single axis-aligned rectangle represented by a shape or connected sides.
    @param edges Board Edge.Cuts shapes from the native model.
    @return Dictionary of the rectangle origin and size, or None.
    """
    if len(edges) == 1 and edges[0]["kind"] in ("rect", "poly"):
        shape = edges[0]
        x1, y1, x2, y2 = _shape_bounds(shape["kind"], shape["points"])
        if shape["kind"] == "poly":
            polygon = shape["points"]
            if len(polygon) not in (4, 5) or (len(polygon) == 5 and polygon[-1] != polygon[0]):
                return None
            lines = [{"kind": "line", "points": [polygon[index - 1], polygon[index]]} for index in range(4)]
            return rectangular_outline(lines)
    elif len(edges) == 4 and all(shape["kind"] == "line" for shape in edges):
        sides = {frozenset(shape["points"]) for shape in edges}
        vertices = set().union(*sides)
        if len(vertices) != 4:
            return None
        x1, y1, x2, y2 = _shape_bounds("poly", vertices)
        corners = ((x1, y1), (x2, y1), (x2, y2), (x1, y2))
        if sides != {frozenset((corners[index - 1], corner)) for index, corner in enumerate(corners)}:
            return None
    else:
        return None
    if x1 < x2 and y1 < y2:
        return {"x": x1, "y": y1, "width": x2 - x1, "height": y2 - y1}
    return None


def board_outline(root: Node):
    """@brief Inspect the main rectangular Edge.Cuts outline without extracting the full board."""
    edges = [shape for child in root.items if isinstance(child, Node)
             and child.tag.startswith("gr_") and _get_value(child, "layer") == "Edge.Cuts"
             if (shape := _graphic(child))]
    return rectangular_outline(edges)


def footprint_property(footprint: Node, name: str) -> str:
    """@brief Read a footprint property, including legacy reference and value texts."""
    for field in footprint.all("property"):
        if field.value() == name:
            return field.value(1, "")
    for field in footprint.all("fp_text"):
        if field.value() == name.lower():
            return field.value(1, "")
    return ""


def _match_layers(layers, patterns):
    return tuple(layer for layer in layers if any(
        (layer in ("F.Cu", "B.Cu") if pattern == "F&B.Cu" else fnmatchcase(layer, pattern))
        for pattern in patterns
    ))


def _drill(node):
    if node is None:
        return (0.0, 0.0)
    index = 1 if node.value() == "oval" else 0
    width = node.number(index)
    return width, node.number(index + 1, width)


def _pads(footprint, layers, nets, reference):
    for pad in footprint.all("pad"):
        location = pad.get("at")
        x, y = footprint_point(footprint, point(location))
        patterns = _scalars(pad.get("layers"))
        if not patterns:
            patterns = (_get_value(pad, "layer"),)
        number, kind, shape = (pad.value(index, "") for index in range(3))
        yield {
            "uuid": pad.identity, "footprint_uuid": footprint.identity, "reference": reference,
            "number": number, "label": f"{reference} pad {number}",
            "net": net_of(footprint, pad, nets=nets),
            "x": x, "y": y, "angle": location.number(2) if location else 0.0,
            "size": point(pad.get("size")), "drill": _drill(pad.get("drill")), "shape": shape,
            "kind": kind, "round": shape in ("circle", "oval", "roundrect"),
            "roundrect_ratio": _number(pad, "roundrect_rratio", .25),
            "complex_stack": pad.get("padstack") is not None,
            "layers": () if kind == "np_thru_hole" else _match_layers(layers, patterns),
            "plot_layers": patterns,
        }


def _pad_bounds(pad):
    width, height = pad["size"]
    if not width or not height:
        width, height = pad["drill"]
    x, y = pad["x"], pad["y"]
    if pad["shape"] == "circle":
        return x - width / 2, y - height / 2, x + width / 2, y + height / 2
    corners = [_rotate((dx, dy), pad["angle"]) for dx in (-width / 2, width / 2) for dy in (-height / 2, height / 2)]
    return _shape_bounds("poly", [(x + dx, y + dy) for dx, dy in corners])


def footprint_geometry(footprint: Node, *, layers=(), nets=None, groups_locked=(), include_fabrication=False):
    """@brief Inspect a placed footprint, its pads and its layer artwork.
    @param footprint Native footprint expression.
    @param layers Enabled copper layer names to match against pad layer patterns.
    @param nets Optional numeric net name lookup from the board.
    @param groups_locked IDs covered by a group lock.
    @param include_fabrication Include fabrication-layer artwork in the placement bounds.
    @return Placement row, absolute pad rows and absolute graphic rows.
    """
    position = footprint.get("at")
    x, y = point(position)
    layer = _get_value(footprint, "layer", "F.Cu")
    reference = footprint_property(footprint, "Reference") or footprint.value(default="")
    pads = list(_pads(footprint, layers, nets or {}, reference))
    graphics = [shape for child in footprint.items if isinstance(child, Node) and child.tag.startswith("fp_")
                if (shape := _graphic(child, footprint))]
    bounds = [_pad_bounds(pad) for pad in pads]
    bounds.extend(_shape_bounds(shape["kind"], shape["points"], shape["width"] / 2)
                  for shape in graphics if include_fabrication or not shape["layer"].endswith(".Fab"))
    part = {
        "id": footprint_property(footprint, "SimuLab Component ID"), "uuid": footprint.identity,
        "reference": reference, "value": footprint_property(footprint, "Value"),
        "x": x, "y": y, "angle": position.number(2) if position else 0.0,
        "locked": is_locked(footprint), "group_locked": footprint.identity in groups_locked,
        "layer": layer, "side": "back" if layer == "B.Cu" else "front",
        "bounds": _union(bounds) or [x, y, x, y],
    }
    return part, pads, graphics


def _text(node, footprint=None):
    effects = node.get("effects")
    if _get_value(node, "hide") == "yes" or _get_value(effects, "hide") == "yes":
        return None
    if "hide" in node.items or (effects and "hide" in effects.items):
        return None
    field = node.get("at")
    x, y = point(field)
    angle = field.number(2) if field else 0.0
    if footprint is not None:
        x, y = footprint_point(footprint, (x, y))
    font = effects.get("font") if effects else None
    value = node.value(1 if node.tag in ("property", "fp_text") else 0, "")
    if value in ("${REFERENCE}", "REF**") and footprint is not None:
        value = footprint_property(footprint, "Reference")
    elif value == "${VALUE}" and footprint is not None:
        value = footprint_property(footprint, "Value")
    return {
        "text": value, "x": x, "y": y, "angle": angle,
        "size": point(font.get("size")) if font else (1.0, 1.0),
        "thickness": _number(font, "thickness", .15) if font else .15,
        "layer": _get_value(node, "layer"),
        "justify": _scalars(effects.get("justify")) if effects else (),
        "footprint_uuid": footprint.identity if footprint is not None else "",
    }


def _track_rows(root, nets, layers, locked):
    tracks, arcs, vias = [], [], []
    for item in root.items:
        if not isinstance(item, Node) or item.tag not in ("segment", "arc", "via"):
            continue
        common = {
            "uuid": item.identity, "net": net_of(root, item, nets=nets),
            "locked": is_locked(item) or item.identity in locked,
        }
        if item.tag == "via":
            x, y = point(item.get("at"))
            pair = _scalars(item.get("layers"))
            if len(pair) == 2 and pair[0] in layers and pair[1] in layers:
                first, last = sorted(layers.index(layer) for layer in pair)
                span = tuple(layers[first:last + 1])
            else:
                span = pair
            vias.append({**common, "x": x, "y": y, "size": _number(item, "size"),
                         "drill": _number(item, "drill"), "layers": span, "layer_pair": pair,
                         "kind": _get_value(item, "type") or ("blind" if "blind" in item.items else "through")})
        else:
            layer = _get_value(item, "layer")
            common.update({
                "layer": layer, "layers": (layer,), "width": _number(item, "width"),
                "start": point(item.get("start")), "end": point(item.get("end")),
            })
            if item.tag == "arc":
                arcs.append({**common, "mid": point(item.get("mid"))})
            else:
                tracks.append(common)
    return tracks, arcs, vias


MANAGED_COPPER_ZONE_NAME = "SimuLab copper pour"


def is_managed_zone(zone: Node) -> bool:
    """@brief Identify copper zones whose fill belongs to the native PCB editor."""
    name = _get_value(zone, "name")
    connection, fill = zone.get("connect_pads"), zone.get("fill")
    return (zone.tag == "zone" and zone.get("keepout") is None
            and (name == MANAGED_COPPER_ZONE_NAME or name.startswith(MANAGED_COPPER_ZONE_NAME + " "))
            and connection is not None and connection.value() == "yes"
            and fill is not None and fill.value() == "yes" and fill.get("mode") is None)


def _zone_rows(root, nets, layers, locked):
    zones, fills = [], []
    for zone in root.all("zone"):
        net = net_of(root, zone, nets=nets)
        masks = _scalars(zone.get("layers")) or (_get_value(zone, "layer"),)
        polygons = [coordinates for node in zone.all("polygon")
                    if (coordinates := _shape_points(node.get("pts")))]
        keepout = zone.get("keepout")
        rules = {child.tag: child.value() for child in keepout.items if isinstance(child, Node)} if keepout else {}
        zones.append({
            "uuid": zone.identity, "net": net, "layers": _match_layers(layers, masks),
            "polygon": polygons[0] if polygons else [], "polygons": polygons,
            "keepout": rules, "rule_area": keepout is not None, "locked": is_locked(zone) or zone.identity in locked,
            "managed": is_managed_zone(zone),
        })
        for fill in zone.all("filled_polygon"):
            coordinates = _shape_points(fill.get("pts"))
            if len(coordinates) > 2:
                fills.append({"net": net, "layer": _get_value(fill, "layer", masks[0]), "points": coordinates,
                              "zone_uuid": zone.identity})
    return zones, fills


def inspect_board(root: Node) -> dict:
    """@brief Extract a reusable millimeter model for the viewport, edit checks and connectivity.
    @param root Parsed KiCad board.
    @return Board and editable geometry under the info and design keys.
    """
    if root.tag != "kicad_pcb":
        raise ValueError("Select a KiCad PCB document.")
    from .native_artwork import inspect_artwork_images

    layers = board_layers(root)
    copper = copper_layers(layers)
    nets = net_table(root)
    locked = locked_ids(root)
    placements, pads = [], []
    indexed = tuple(indexed_nodes(root))
    graphics = [{**shape, "selection_key": key, "locked": is_locked(child) or child.identity in locked}
                for key, child in indexed if child.tag.startswith("gr_") if (shape := _graphic(child))]
    board_texts = [{**value, "selection_key": key, "locked": is_locked(child) or child.identity in locked}
                   for key, child in indexed if child.tag == "gr_text" if (value := _text(child))]
    texts = board_texts.copy()
    board_artwork = graphics.copy()
    images = list(inspect_artwork_images(root))
    for key, footprint in indexed:
        if footprint.tag not in ("footprint", "module"):
            continue
        part, part_pads, part_graphics = footprint_geometry(
            footprint, layers=copper, nets=nets, groups_locked=locked,
        )
        placements.append(part)
        pads.extend(part_pads)
        graphics.extend(part_graphics)
        texts.extend({**value, "selection_key": text_key, "owner_key": key, "locked": (
            part["locked"] or part["group_locked"] or is_locked(node) or node.identity in locked)}
                     for text_key, node in indexed_nodes(footprint, prefix=key)
                     if node.tag in ("property", "fp_text") and (value := _text(node, footprint)) and value["text"])
    edges = [shape for shape in graphics if shape["layer"] == "Edge.Cuts"]
    tracks, arcs, vias = _track_rows(root, nets, copper, locked)
    zones, fills = _zone_rows(root, nets, copper, locked)
    rectangle = rectangular_outline(edges)
    bounds = [part["bounds"] for part in placements]
    bounds.extend(_shape_bounds("line", [track["start"], track["end"]], track["width"] / 2) for track in tracks)
    bounds.extend(_shape_bounds("arc", [track["start"], track["mid"], track["end"]], track["width"] / 2) for track in arcs)
    bounds.extend((via["x"] - via["size"] / 2, via["y"] - via["size"] / 2,
                   via["x"] + via["size"] / 2, via["y"] + via["size"] / 2) for via in vias)
    bounds.extend(_shape_bounds(shape["kind"], shape["points"], shape["width"] / 2)
                  for shape in board_artwork if shape["layer"] != "Edge.Cuts")
    for text in board_texts:
        x, y = text["x"], text["y"]
        height = max(text["size"])
        bounds.append((x - height * len(text["text"]) / 2, y - height,
                       x + height * len(text["text"]) / 2, y + height))
    for image in images:
        x, y = image["center"]
        angle = radians(image["angle"])
        width, height = image["width"], image["height"]
        half_x = (abs(cos(angle)) * width + abs(sin(angle)) * height) / 2
        half_y = (abs(sin(angle)) * width + abs(cos(angle)) * height) / 2
        bounds.append((x - half_x, y - half_y, x + half_x, y + half_y))
    layout_bounds = _union(bounds)
    edge_bounds = [_shape_bounds(shape["kind"], shape["points"]) for shape in edges]
    plot_bounds = _union(edge_bounds) or layout_bounds or [0.0, 0.0, 100.0, 80.0]
    edge_ids = {edge["uuid"] for edge in edges}
    return {
        "info": {
            "layers": layers, "copper_layers": copper, "footprints": len(placements),
            "width": plot_bounds[2] - plot_bounds[0], "height": plot_bounds[3] - plot_bounds[1],
            "footprint_locations": sorted(placements, key=lambda part: part["reference"]),
            "plot_origin": plot_bounds[:2], "plot_bounds": plot_bounds, "layout_bounds": layout_bounds,
            "managed_ids": sorted({part["id"] for part in placements if part["id"]}),
        },
        "design": {
            "pads": sorted(pads, key=lambda row: (row["reference"], row["number"], row["uuid"])),
            "tracks": sorted(tracks, key=lambda row: row["uuid"]), "arcs": arcs, "vias": vias,
            "graphics": graphics, "edges": edges, "texts": texts, "images": images, "zones": zones, "zone_fills": fills,
            "copper_layers": copper, "outline": rectangle, "locked_ids": locked,
            "outline_locked": bool(edge_ids & locked) or any(
                is_locked(child) for child in root.items if isinstance(child, Node)
                and child.tag.startswith("gr_") and _get_value(child, "layer") == "Edge.Cuts"
            ),
        },
    }
