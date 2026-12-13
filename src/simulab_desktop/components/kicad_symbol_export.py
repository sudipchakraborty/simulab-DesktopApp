"""@brief Write an editable KiCad copy of the authored SimuLab symbol."""

from collections import Counter
from math import cos, pi, sin
import json

from ..core.schematic_geometry import symbol_body_height, symbol_pin_body_start, symbol_pin_origin
from .artwork import SYMBOL_PATH_MAX_POINTS, SymbolPrimitive
from .design import DEFAULT_SYMBOL_OUTLINE, SYMBOL_UNITS_PER_MM


_DIRECTIONS = {"left": (-1, 0, 0), "bottom": (0, 1, 90), "right": (1, 0, 180), "top": (0, -1, 270)}
_ANGLES_BY_INWARD = {(-dx, -dy): angle for dx, dy, angle in _DIRECTIONS.values()}
_PIN_TYPES = {"input", "output", "bidirectional", "tri_state", "passive", "free", "unspecified", "power_in",
              "power_out", "open_collector", "open_emitter", "no_connect"}
_PIN_TYPE_ALIAS = {"power": "power_in", "ground": "power_in", "analog-input": "input", "digital-input": "input",
                   "analog-output": "output", "digital-output": "output", "digital": "bidirectional"}


def _quoted(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _dimension(value: float) -> str:
    return format(round(value, 9) or 0, ".9f").rstrip("0").rstrip(".")


def _xy(point) -> str:
    return " ".join(_dimension(value) for value in point)


def _rgb(color: str) -> str:
    rgb = " ".join(str(int(color[index:index + 2], 16)) for index in (1, 3, 5))
    return f"(color {rgb} 1)"


def _local_point(point, width, height):
    x, y = point
    return (x - width / 2) / SYMBOL_UNITS_PER_MM, (height / 2 - y) / SYMBOL_UNITS_PER_MM


def _graphic(primitive: SymbolPrimitive, width: int, height: int, outline: str) -> str:
    points = [_local_point((x * width, y * height), width, height) for x, y in primitive.points]
    stroke_width = _dimension(primitive.width / SYMBOL_UNITS_PER_MM)
    stroke = f"(stroke (width {stroke_width}) (type default) {_rgb(primitive.stroke or outline)})"
    paint = f"(fill (type color) {_rgb(primitive.fill)})" if primitive.fill else "(fill (type none))"
    if primitive.kind == "rectangle":
        return f"(rectangle (start {_xy(points[0])}) (end {_xy(points[1])}) {stroke} {paint})"
    if primitive.kind == "text":
        (x1, y1), (x2, y2) = points
        anchor = min(x1, x2), max(y1, y2)
        font_width = max(.05, abs(x2 - x1) / (.6 * len(primitive.text)))
        font_height = max(.05, abs(y2 - y1))
        face = f"(face {_quoted(primitive.font_family)}) " if primitive.font_family else ""
        return (f'(text {_quoted(primitive.text)} (at {_xy(anchor)} 0) '
                f'(effects (font {face}(size {_xy((font_width, font_height))})) (justify left top)))')
    if primitive.kind == "ellipse":
        (x1, y1), (x2, y2) = points
        rx, ry = abs(x2 - x1) / 2, abs(y2 - y1) / 2
        center = (x1 + x2) / 2, (y1 + y2) / 2
        if abs(rx - ry) < 1e-7 and rx > 0:
            return f"(circle (center {_xy(center)}) (radius {_dimension(rx)}) {stroke} {paint})"
        step = 2 * pi / SYMBOL_PATH_MAX_POINTS
        points = [(center[0] + rx * cos(index * step), center[1] + ry * sin(index * step))
                  for index in range(SYMBOL_PATH_MAX_POINTS)]
    if primitive.kind in ("polygon", "ellipse"):
        points.append(points[0])
    vertices = " ".join(f"(xy {_xy(point)})" for point in points)
    return f"(polyline (pts {vertices}) {stroke} {paint})"


def symbol_pin_numbers(pin) -> tuple[str, ...]:
    """@brief Return the stable source numbers written to the KiCad edit copy.
    @param pin Native pin design, possibly with existing KiCad package metadata.
    @return Existing physical numbers or the stable simulator terminal ID.
    """
    return pin.kicad.numbers if pin.kicad else (pin.pin_id,)


def _encoded_number(numbers):
    if len(numbers) == 1:
        return numbers[0]
    escaped = ["".join(("\\" if char in "\\[],-" else "") + char for char in number) for number in numbers]
    return f"[{','.join(escaped)}]"


def _pins(design, definition, width, height):
    rows = Counter()
    pins = [pin for pin in design.pins if not pin.schematic_only]
    counts = Counter(pin.side for pin in pins)
    electrical = {pin["id"]: pin["electricalType"] for pin in definition["pins"]}
    freeform = design.shape == "none" and not design.body_pin_layout
    body = None
    if design.body_bounds is not None and not freeform:
        left, top, right, bottom = design.body_bounds
        body = (left * width, top * height, right * width, bottom * height)
    for pin in pins:
        side = pin.side
        dx, dy, angle = _DIRECTIONS[side]
        if pin.kicad and pin.kicad.point is not None:
            point = pin.kicad.point[0] * width, pin.kicad.point[1] * height
            inner = pin.kicad.inner_point[0] * width, pin.kicad.inner_point[1] * height
        else:
            point = symbol_pin_origin(
                side, rows[side], counts[side], width, height,
                evenly_spaced=freeform or bool(design.height), edge_position=pin.edge_position,
            )
            inner = (symbol_pin_body_start(point, (dx, dy), body, lead_length=design.lead_length)
                     if body is not None else point)
        rows[side] += 1
        connection = point[0] + design.lead_length * dx, point[1] + design.lead_length * dy
        if pin.lead_length is not None:
            inner = connection[0] - pin.lead_length * dx, connection[1] - pin.lead_length * dy
        length = ((connection[0] - inner[0]) * dx + (connection[1] - inner[1]) * dy) / SYMBOL_UNITS_PER_MM
        if length < -1e-6 or abs((connection[0] - inner[0]) * dy - (connection[1] - inner[1]) * dx) > 1e-6:
            raise ValueError(f"Pin {pin.pin_id} has a lead incompatible with KiCad's four pin directions.")
        if pin.drawn_position is not None:
            connection = pin.drawn_position[0] * width, pin.drawn_position[1] * height
        if pin.appearance is not None and pin.appearance.direction is not None:
            angle = _ANGLES_BY_INWARD[pin.appearance.direction]
        pin_type = electrical[pin.pin_id]
        pin_type = pin_type if pin_type in _PIN_TYPES else _PIN_TYPE_ALIAS.get(pin_type, "passive")
        number = _encoded_number(symbol_pin_numbers(pin))
        location = _xy(_local_point(connection, width, height))
        hidden = "hide " if pin.appearance is not None and pin.appearance.placed is False else ""
        yield (f"(pin {pin_type} line (at {location} {angle}) (length {_dimension(max(0, length))}) "
               f"{hidden}(name {_quoted(pin.label)} (effects (font (size 1.0 1.0)))) "
               f"(number {_quoted(number)} (effects (font (size 0.9 0.9)))))")


def encode_kicad_symbol(design, definition: dict, name: str) -> str:
    """@brief Encode a stand-alone KiCad symbol library from an existing editor draft.
    @param design Native component appearance including current terminal positions.
    @param definition Validated electrical definition backing the draft.
    @param name Assigned symbol name within this staged library.
    @return KiCad symbol-library text containing one editable entry.
    """
    counts = Counter(pin.side for pin in design.pins if not pin.schematic_only)
    width, height = design.width, symbol_body_height(design.height, max(counts["left"], counts["right"]))
    outline = design.outline_color or DEFAULT_SYMBOL_OUTLINE
    artwork = list(design.artwork)
    if design.shape != "none":
        left, top, right, bottom = design.body_bounds or (0, 0, 1, 1)
        artwork.insert(0, SymbolPrimitive("rectangle", ((left, top), (right, bottom)), design.body_outline_color or outline,
                                         design.body_color, design.outline_width))
    elements = [*(_graphic(primitive, width, height, outline) for primitive in artwork), *_pins(design, definition, width, height)]
    reference = definition.get("designatorPrefix") or design.kicad_reference or "U"
    properties = [("Reference", reference), ("Value", design.name), ("Footprint", design.kicad_footprint),
                  ("Datasheet", ""), ("Description", design.description)]
    lines = ["(kicad_symbol_lib", "  (version 20231120)", "  (generator simulab_desktop)",
             f"  (symbol {_quoted(name)}", "    (pin_names (offset 0.7))", "    (in_bom yes)",
             f"    (on_board {'yes' if design.kicad_on_board else 'no'})"]
    lines.extend(f"    (property {_quoted(key)} {_quoted(value)} (at 0 0 0) (effects (font (size 1 1)) hide))"
                 for key, value in properties)
    lines.append(f"    (symbol {_quoted(name + '_1_1')}")
    lines.extend(f"      {element}" for element in elements)
    lines.extend(("    )", "  )", ")", ""))
    return "\n".join(lines)
