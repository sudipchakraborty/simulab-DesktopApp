"""@brief Read KiCad symbol libraries and convert selected units into editable drawing data."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
import math
import os
from pathlib import Path
import re

from .artwork import (SYMBOL_ARTWORK_MAX, SYMBOL_PATH_MAX_POINTS, SYMBOL_STROKE_MAX,
                      SYMBOL_STROKE_MIN, SYMBOL_TEXT_MAX_LENGTH, SymbolPrimitive, validate_symbol_font_family)
from .design import SYMBOL_DIMENSION_MAX, SYMBOL_DIMENSION_MIN, SYMBOL_UNITS_PER_MM


_LIBRARY_LIMIT = 32 * 1024 * 1024
_TOKEN = re.compile(r';[^\n\r]*|\(|\)|"(?:[^"\\]|\\.)*"|[^\s();"\\]+')
_ESCAPE = re.compile(r'\\(["\\nrt])')
_ESCAPES = {'"': '"', '\\': '\\', 'n': '\n', 'r': '\r', 't': '\t'}
_UNIT_SUFFIX = re.compile(r"_(\d+)_(\d+)$")
_SYMBOL_ENV = re.compile(r"KICAD(\d+)_SYMBOL_DIR$")
_STACK_TOKEN = re.compile(r"\\(?:\\|\[|\]|,|-)|.")
_RANGE_MEMBER = re.compile(r"(.*?)([0-9]+)$")
_PIN_DIRECTIONS = {0: ("left", 1, 0), 90: ("bottom", 0, 1), 180: ("right", -1, 0), 270: ("top", 0, -1)}
_ITEMS = {"rectangle", "circle", "arc", "polyline", "polygon", "bezier", "text", "text_box", "image"}
_PIN_LIMIT = 200
_UNIT_LIMIT = 200
_PHYSICAL_PIN_LIMIT = 512
_STACK_LIMIT = 200
_DEFAULT_INK = "#a8cbd3"
_DEFAULT_FILL = "#253542"
_Point = tuple[float, float]


@dataclass(frozen=True)
class KiCadSymbolPin:
    """@brief Pin identity, drawing coordinates, and original KiCad visibility.
    @param number Original pin number and default PCB pad identifier.
    @param name Original human-readable pin caption.
    @param electrical_type KiCad pin category, independent of any executable model.
    @param side Native edge name matching the original pin orientation.
    @param edge_position Percentage along that edge for hosts using edge layout.
    @param x Original horizontal connection point in millimetres.
    @param y Original vertical connection point in millimetres, positive upwards.
    @param length Original lead length in millimetres.
    @param point Normalized external connection point with the same canvas as the artwork.
    @param inner_point Normalized other end of the pin lead.
    @param show_name Whether KiCad displays this pin name.
    @param show_number Whether KiCad displays this pin number.
    @param hidden Whether the library hides this pin's original drawing.
    @param pad_numbers Original physical pin numbers sharing this connection point.
    """

    number: str
    name: str
    electrical_type: str
    side: str
    edge_position: float
    x: float
    y: float
    length: float
    point: _Point
    inner_point: _Point
    show_name: bool
    show_number: bool
    hidden: bool
    pad_numbers: tuple[str, ...]


@dataclass(frozen=True)
class KiCadSymbol:
    """@brief One selected symbol body ready for preview or local component import.
    @param name Exact symbol name in its source library.
    @param description Symbol description resolved from the source or its base.
    @param reference Reference designator prefix declared by the symbol.
    @param footprint Optional KiCad Library:Footprint reference.
    @param width Artwork canvas width in scene units.
    @param height Artwork canvas height in scene units.
    @param artwork Normalized drawing primitives in source order.
    @param pins Electrical pin identities and exact connection geometry.
    @param unit_count Number of available KiCad units.
    @param alternate_style Whether this unit has a KiCad alternate body style.
    @param notices Supported fidelity limits and any omitted drawing data.
    @param on_board Whether the source symbol participates in board placement.
    """

    name: str
    description: str
    reference: str
    footprint: str
    width: int
    height: int
    artwork: tuple[SymbolPrimitive, ...]
    pins: tuple[KiCadSymbolPin, ...]
    unit_count: int
    alternate_style: bool
    notices: tuple[str, ...]
    on_board: bool = True


@dataclass(frozen=True)
class _SourcePin:
    pad_numbers: tuple[str, ...]
    name: str
    electrical_type: str
    side: str
    point: _Point
    inner_point: _Point
    length: float
    hidden: bool


@dataclass(frozen=True)
class _Graphic:
    kind: str
    points: tuple[_Point, ...]
    width: float
    stroke: str = ""
    fill: str = ""
    text: str = ""
    font_family: str = ""


class KiCadSymbolLibrary:
    """@brief An indexed symbol library. Geometry is converted only for selected entries."""

    def __init__(self, path: Path, symbols: dict[str, list]):
        self.path = path
        self.names = tuple(sorted(symbols, key=str.casefold))
        self._symbols = symbols

    @classmethod
    def load(cls, path: str | Path) -> KiCadSymbolLibrary:
        """@brief Read a modern KiCad symbol library without reading external assets.
        @param path Existing .kicad_sym file encoded as UTF-8.
        @return Indexed library that can open individual symbols for editing.
        """
        path = Path(path).expanduser().resolve()
        if path.suffix.lower() != ".kicad_sym":
            raise ValueError("Choose a KiCad .kicad_sym symbol library.")
        with path.open("rb") as stream:
            contents = stream.read(_LIBRARY_LIMIT + 1)
        if len(contents) > _LIBRARY_LIMIT:
            raise ValueError("The KiCad symbol library exceeds the 32 MiB import limit.")
        try:
            source = contents.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError("The KiCad symbol library must use UTF-8 text.") from error
        root = _parse(source)
        if _tag(root) != "kicad_symbol_lib":
            raise ValueError("The selected file is not a KiCad symbol library.")
        symbols = {}
        for item in _children(root, "symbol"):
            name = _atom(item, 1)
            if not name or name in symbols:
                raise ValueError("KiCad library contains an empty or duplicate symbol name.")
            symbols[name] = item
        return cls(path, symbols)

    def _inheritance(self, name: str) -> tuple[list, ...]:
        chain = []
        seen = set()
        while name:
            if name in seen:
                raise ValueError(f"KiCad symbol inheritance cycle at {name}.")
            if name not in self._symbols:
                raise ValueError(f"KiCad symbol {name} is missing from {self.path.name}.")
            seen.add(name)
            item = self._symbols[name]
            chain.append(item)
            name = _atom(_child(item, "extends"), 1)
        return tuple(reversed(chain))

    def unit_styles(self, name: str) -> tuple[tuple[int, ...], ...]:
        """@brief List body style choices for each unit without converting its geometry.
        @param name Exact entry from names.
        @return A tuple of style choices indexed by zero-based unit offset.
        """
        chain = self._inheritance(name)
        if not chain:
            raise ValueError("Choose a KiCad symbol.")
        groups = [group for item in chain for group in _subunit_items(item)]
        return _unit_styles(groups)

    def symbol(self, name: str, *, unit: int = 1, style: int = 1) -> KiCadSymbol:
        """@brief Convert one selected unit and body style without changing the library.
        @param name Exact entry from names.
        @param unit One-based KiCad unit number.
        @param style Standard style 1 or alternate style 2 where available.
        @return Editable artwork, source metadata, and exact pin geometry.
        """
        chain = self._inheritance(name)
        if not chain:
            raise ValueError("Choose a KiCad symbol.")
        properties = {}
        groups = []
        pin_names_hidden = pin_numbers_hidden = False
        on_board = True
        for item in chain:
            properties.update((_atom(prop, 1), _atom(prop, 2)) for prop in _children(item, "property"))
            names = _child(item, "pin_names")
            numbers = _child(item, "pin_numbers")
            if names:
                pin_names_hidden = _is_hidden(names)
            if numbers:
                pin_numbers_hidden = _is_hidden(numbers)
            board = _child(item, "on_board")
            if board:
                on_board = _atom(board, 1) != "no"
            groups.extend(_subunit_items(item))

        unit_styles = _unit_styles(groups)
        unit_count = len(unit_styles)
        if type(unit) is not int or not 1 <= unit <= unit_count:
            raise ValueError(f"This KiCad symbol has units 1–{unit_count}.")
        available_styles = unit_styles[unit - 1]
        alternate_style = 2 in available_styles
        if type(style) is not int or style not in available_styles:
            raise ValueError("The selected KiCad unit does not have that body style.")
        selected = [element for group_unit, group_style, items in groups if group_unit in (0, unit)
                    and group_style in (0, style) for element in items]
        notices = []
        if unit_count > 1:
            notices.append(f"Unit {unit} of {unit_count} is included. Other units are separate symbols.")
        pins = _source_pins(selected, notices)
        graphics = tuple(graphic for item in selected for graphic in _graphics(item, notices))
        if len(graphics) > SYMBOL_ARTWORK_MAX:
            raise ValueError(f"The selected symbol exceeds the {SYMBOL_ARTWORK_MAX} drawing object limit.")
        if not pins and not graphics:
            raise ValueError("The selected KiCad symbol has no supported drawing geometry or pins.")
        artwork, positions, width, height = _normalize(graphics, pins, pin_names_hidden, pin_numbers_hidden)
        return KiCadSymbol(name, properties.get("Description", properties.get("ki_description", "")),
                           properties.get("Reference", "U"), properties.get("Footprint", ""), width, height,
                           artwork, positions, unit_count, alternate_style, tuple(dict.fromkeys(notices)), on_board)


def installed_symbol_directory(*, environment: Mapping[str, str] | None = None) -> Path | None:
    """@brief Locate a readable installed KiCad symbol catalogue when available.
    @param environment Optional injected environment for embedders or tests.
    @return First supported installed symbol directory or None.
    """
    env = os.environ if environment is None else environment
    configured = sorted(((int(match[1]), env[key]) for key in env if (match := _SYMBOL_ENV.fullmatch(key))),
                        reverse=True)
    candidates = [Path(value).expanduser() for _, value in configured if value]
    if env.get("KICAD_SYMBOL_DIR"):
        candidates.append(Path(env["KICAD_SYMBOL_DIR"]).expanduser())
    for key in ("ProgramFiles", "ProgramFiles(x86)"):
        if env.get(key):
            root = Path(env[key]) / "KiCad"
            candidates.extend(path / "share" / "kicad" / "symbols" for path in sorted(
                root.glob("[0-9]*"), key=lambda item: tuple(int(part) for part in re.findall(r"\d+", item.name)),
                reverse=True))
    candidates.extend(map(Path, ("/usr/share/kicad/symbols", "/usr/local/share/kicad/symbols",
                                "/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols")))
    for candidate in candidates:
        if candidate.is_dir() and next(candidate.glob("*.kicad_sym"), None) is not None:
            return candidate.resolve()
    return None


def _parse(source: str) -> list:
    stack = []
    root = None
    previous = 0
    for match in _TOKEN.finditer(source):
        if source[previous:match.start()].strip():
            raise ValueError("Invalid token in the KiCad symbol library.")
        previous = match.end()
        token = match[0]
        if token.startswith(";"):
            continue
        if token == "(":
            node = []
            if stack:
                stack[-1].append(node)
            elif root is not None:
                raise ValueError("The KiCad library contains more than one document.")
            else:
                root = node
            stack.append(node)
            if len(stack) > 96:
                raise ValueError("KiCad symbol library nesting is too deep.")
        elif token == ")":
            if not stack:
                raise ValueError("Unexpected closing delimiter in KiCad symbol library.")
            stack.pop()
        else:
            if not stack:
                raise ValueError("Unexpected text outside the KiCad symbol library.")
            if token.startswith('"'):
                token = _ESCAPE.sub(lambda escaped: _ESCAPES[escaped[1]], token[1:-1])
            stack[-1].append(token)
    if stack or source[previous:].strip():
        raise ValueError("The KiCad symbol library is incomplete.")
    return root or []


def _tag(item) -> str:
    return _atom(item, 0) if isinstance(item, list) else ""


def _atom(item: list, index: int, fallback: str = "") -> str:
    return item[index] if index < len(item) and isinstance(item[index], str) else fallback


def _children(item: list, name: str):
    return (element for element in item[1:] if _tag(element) == name)


def _child(item: list, name: str) -> list:
    return next(_children(item, name), [])


def _subunit_items(item: list):
    yield 0, 0, (element for element in item[2:] if _tag(element) in _ITEMS | {"pin"})
    for group in _children(item, "symbol"):
        match = _UNIT_SUFFIX.search(_atom(group, 1))
        if match is None:
            raise ValueError(f"Unrecognized KiCad symbol unit {_atom(group, 1)}.")
        unit, style = int(match[1]), int(match[2])
        if unit > _UNIT_LIMIT or style not in (0, 1, 2):
            raise ValueError("KiCad symbol unit or body style exceeds the supported range.")
        yield unit, style, group[2:]


def _unit_styles(groups) -> tuple[tuple[int, ...], ...]:
    count = max((unit for unit, _, _ in groups), default=1) or 1
    alternate_units = {unit for unit, style, _ in groups if style == 2}
    return tuple((1, 2) if 0 in alternate_units or unit in alternate_units else (1,) for unit in range(1, count + 1))


def _number(item: list, index: int, fallback: float | None = None) -> float:
    token = _atom(item, index)
    if not token and fallback is not None:
        return fallback
    try:
        value = float(token)
    except ValueError as error:
        raise ValueError("KiCad geometry contains a missing or invalid coordinate.") from error
    if not math.isfinite(value) or abs(value) > 1_000_000:
        raise ValueError("KiCad geometry contains an out-of-range coordinate.")
    return value


def _point(item: list) -> _Point:
    return _number(item, 1), _number(item, 2)


def _is_hidden(item: list) -> bool:
    hide = _child(item, "hide")
    return "hide" in item or bool(hide and _atom(hide, 1, "yes") == "yes")


def _physical_pin_number(value: str) -> str:
    if not value or value != value.strip() or not value.isprintable() or len(value) > 64:
        raise ValueError("KiCad pin numbers must contain 1–64 printable characters without outer whitespace.")
    return value


def _stack_entries(source: str):
    parts = [[]]
    for match in _STACK_TOKEN.finditer(source):
        token = match[0]
        if len(token) == 2:
            parts[-1].append(token[1])
        elif token == ",":
            yield tuple("".join(part).strip() for part in parts)
            parts = [[]]
        elif token == "-":
            parts.append([])
        elif token in "[]":
            raise ValueError("Invalid KiCad pin stack bracket notation.")
        else:
            parts[-1].append(token)
    yield tuple("".join(part).strip() for part in parts)


def _pad_numbers(value: str) -> tuple[str, ...]:
    if "[" not in value and "]" not in value:
        return (_physical_pin_number(value),)
    if not value.startswith("[") or not value.endswith("]") or len(value) > 8192 or not value.isprintable():
        raise ValueError("Invalid KiCad pin stack bracket notation.")
    numbers = []
    for entry in _stack_entries(value[1:-1]):
        if len(entry) == 1:
            if entry[0]:
                numbers.append(_physical_pin_number(entry[0]))
        elif len(entry) == 2:
            start, end = (_RANGE_MEMBER.fullmatch(_physical_pin_number(part)) if part else None for part in entry)
            if start is None or end is None or start[1] != end[1]:
                raise ValueError("Invalid KiCad pin stack range.")
            first, last = int(start[2]), int(end[2])
            if last < first or last - first + len(numbers) >= _STACK_LIMIT:
                raise ValueError(f"KiCad pin stack ranges must be ascending and contain up to {_STACK_LIMIT} pads.")
            numbers.extend(f"{start[1]}{index}" for index in range(first, last + 1))
        else:
            raise ValueError("Invalid KiCad pin stack range.")
        if len(numbers) > _STACK_LIMIT:
            raise ValueError(f"A KiCad pin stack may contain up to {_STACK_LIMIT} pads.")
    if not numbers:
        raise ValueError("The KiCad pin stack does not contain any pad numbers.")
    return tuple(dict.fromkeys(numbers))


def _source_pins(items: list, notices: list[str]) -> tuple[_SourcePin, ...]:
    anchors = {}
    pin_locations = {}
    disconnected_types = {"no_connect", "unconnected"}
    for item in (element for element in items if _tag(element) == "pin"):
        numbers = _pad_numbers(_atom(_child(item, "number"), 1))
        number = numbers[0]
        at = _child(item, "at")
        point = _point(at)
        angle = _number(at, 3, 0) % 360
        if angle not in _PIN_DIRECTIONS:
            raise ValueError(f"KiCad pin {number} has an unsupported {angle:g}° orientation.")
        side, dx, dy = _PIN_DIRECTIONS[angle]
        length = _number(_child(item, "length"), 1, 0)
        if length < 0:
            raise ValueError(f"KiCad pin {number} has a negative lead length.")
        inner = (point[0] + dx * length, point[1] + dy * length)
        name = _atom(_child(item, "name"), 1)
        pin = _SourcePin(numbers, name if name != "~" else "", _atom(item, 1, "passive"),
                         side, point, inner, length, _is_hidden(item))
        if _atom(item, 2, "line") != "line" and not pin.hidden:
            notices.append("Special KiCad pin markers use plain connection lines in the drawing editor.")
        if pin.hidden and pin.electrical_type == "power_in":
            notices.append("Hidden KiCad power pins require explicit connections in SimuLab.")
        for member in numbers:
            if pin_locations.setdefault(member, point) != point:
                raise ValueError(f"KiCad pin {member} uses multiple connection points in this unit.")
        previous = anchors.get(point)
        if previous is not None:
            combined = tuple(dict.fromkeys((*previous.pad_numbers, *numbers)))
            if previous.electrical_type in disconnected_types or pin.electrical_type in disconnected_types:
                raise ValueError("Stacked KiCad unconnected pins cannot share a SimuLab connection point.")
            pin = replace(pin if previous.hidden and not pin.hidden else previous, pad_numbers=combined)
        if len(pin.pad_numbers) > 1:
            if pin.electrical_type in disconnected_types:
                raise ValueError("Stacked KiCad unconnected pins cannot share a SimuLab connection point.")
            if len(pin.pad_numbers) > _STACK_LIMIT:
                raise ValueError(f"A KiCad pin stack may contain up to {_STACK_LIMIT} pads.")
            notices.append("Connected KiCad pin stacks retain every physical pad on a shared terminal.")
        anchors[point] = pin
        if len(anchors) > _PIN_LIMIT or len(pin_locations) > _PHYSICAL_PIN_LIMIT:
            raise ValueError(f"The selected KiCad unit exceeds {_PIN_LIMIT} terminals or {_PHYSICAL_PIN_LIMIT} pads.")
    return tuple(anchors.values())


def _color(item: list) -> str:
    if not item:
        return ""
    values = [_number(item, i) for i in (1, 2, 3)]
    alpha = _number(item, 4, 1)
    if any(not 0 <= value <= 255 for value in values) or alpha <= 0:
        return ""
    return "#" + "".join(f"{round(value):02x}" for value in values)


def _arc(start: _Point, mid: _Point, end: _Point) -> tuple[_Point, ...]:
    ax, ay = mid[0] - start[0], mid[1] - start[1]
    bx, by = end[0] - start[0], end[1] - start[1]
    determinant = 2 * (ax * by - ay * bx)
    if abs(determinant) < 1e-10:
        return start, mid, end
    a2, b2 = ax * ax + ay * ay, bx * bx + by * by
    cx = start[0] + (by * a2 - ay * b2) / determinant
    cy = start[1] + (ax * b2 - bx * a2) / determinant
    radius = math.hypot(start[0] - cx, start[1] - cy)
    angles = tuple(math.atan2(point[1] - cy, point[0] - cx) for point in (start, mid, end))
    direction = 1 if (angles[1] - angles[0]) % math.tau < (angles[2] - angles[0]) % math.tau else -1
    sections = [(direction * (stop - begin)) % math.tau for begin, stop in zip(angles, angles[1:])]
    sweep = sum(sections)
    if not sweep:
        return start, mid, end
    first_count = max(1, min(SYMBOL_PATH_MAX_POINTS - 2,
                             round((SYMBOL_PATH_MAX_POINTS - 1) * sections[0] / sweep)))
    second_count = SYMBOL_PATH_MAX_POINTS - 1 - first_count
    result = [start]
    for angle, sweep, count, exact in zip(angles, sections, (first_count, second_count), (mid, end)):
        for i in range(1, count):
            parameter = angle + direction * sweep * i / count
            result.append((cx + radius * math.cos(parameter), cy + radius * math.sin(parameter)))
        result.append(exact)
    return tuple(result)


def _bezier(points: tuple[_Point, ...]) -> tuple[_Point, ...]:
    if len(points) != 4:
        raise ValueError("A KiCad Bézier curve requires four control points.")
    result = []
    for i in range(SYMBOL_PATH_MAX_POINTS):
        t = i / (SYMBOL_PATH_MAX_POINTS - 1)
        u = 1 - t
        weights = (u ** 3, 3 * u ** 2 * t, 3 * u * t ** 2, t ** 3)
        result.append(tuple(sum(weight * point[axis] for weight, point in zip(weights, points)) for axis in (0, 1)))
    return tuple(result)


def _text_items(item: list, notices: list[str]):
    effects = _child(item, "effects")
    if _is_hidden(effects) or _is_hidden(item):
        return
    at = _child(item, "at")
    x, y = _point(at)
    if _number(at, 3, 0) % 360:
        notices.append("Rotated KiCad text uses upright text in the drawing editor.")
    font = _child(effects, "font")
    family = _atom(_child(font, "face"), 1).strip()
    try:
        validate_symbol_font_family(family)
    except ValueError:
        family = ""
        notices.append("An invalid KiCad font family uses the default drawing font.")
    size = _child(font, "size")
    height = max(.01, _number(size, 1, 1.27))
    char_width = max(.01, _number(size, 2, 1.27)) * .65
    justify = _child(effects, "justify")
    lines = _atom(item, 1).splitlines()
    top = y if "top" in justify else y + (height * len(lines) if "bottom" in justify else height * len(lines) / 2)
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        if len(line) > SYMBOL_TEXT_MAX_LENGTH or not line.isprintable():
            notices.append("Long or non-printable KiCad text was shortened for the drawing editor.")
            line = "".join(character if character.isprintable() else " " for character in line)[:SYMBOL_TEXT_MAX_LENGTH]
            if not line.strip():
                continue
        width = len(line) * char_width
        left = x if "left" in justify else x - (width if "right" in justify else width / 2)
        upper = top - i * height
        yield _Graphic("text", ((left, upper), (left + width, upper - height)), 0, text=line, font_family=family)


def _graphics(item: list, notices: list[str]):
    tag = _tag(item)
    if tag == "text":
        yield from _text_items(item, notices)
        return
    if tag in ("text_box", "image"):
        notices.append("KiCad images and text boxes are not included in editable artwork.")
        return
    if tag not in _ITEMS:
        return
    pen = _child(item, "stroke")
    paint = _child(item, "fill")
    width = _number(_child(pen, "width"), 1, 0)
    stroke = _color(_child(pen, "color"))
    mode = _atom(_child(paint, "type"), 1, "none")
    fill = _color(_child(paint, "color"))
    if not fill and mode != "none":
        fill = _DEFAULT_FILL if mode == "background" else (stroke or _DEFAULT_INK)
    if _atom(_child(pen, "type"), 1, "default") not in ("default", "solid"):
        notices.append("KiCad dashed or dotted strokes use solid strokes in the drawing editor.")
    if tag == "rectangle":
        yield _Graphic("rectangle", (_point(_child(item, "start")), _point(_child(item, "end"))), width, stroke, fill)
        return
    if tag == "circle":
        x, y = _point(_child(item, "center"))
        radius = _number(_child(item, "radius"), 1)
        if radius <= 0:
            raise ValueError("KiCad circle radius must be positive.")
        yield _Graphic("ellipse", ((x-radius, y-radius), (x+radius, y+radius)), width, stroke, fill)
        return
    if tag == "arc":
        points = _arc(*(_point(_child(item, key)) for key in ("start", "mid", "end")))
        notices.append("KiCad curves are included as editable paths.")
    else:
        points = tuple(_point(point) for point in _children(_child(item, "pts"), "xy"))
        if tag == "bezier":
            points = _bezier(points)
            notices.append("KiCad curves are included as editable paths.")
    if len(points) < 2:
        raise ValueError("KiCad path is missing its vertices.")
    closed = tag == "polygon" or points[0] == points[-1]
    if len(points) > 2 and (closed or fill):
        polygon = points[:-1] if points[0] == points[-1] else points
        if 3 <= len(polygon) <= SYMBOL_PATH_MAX_POINTS:
            yield _Graphic("polygon", polygon, width, stroke, fill)
            return
        if fill:
            raise ValueError(f"A filled KiCad path exceeds the {SYMBOL_PATH_MAX_POINTS} editable point limit.")
        if points[0] != points[-1]:
            points += (points[0],)
    for start in range(0, len(points) - 1, SYMBOL_PATH_MAX_POINTS - 1):
        segment = points[start:start + SYMBOL_PATH_MAX_POINTS]
        yield _Graphic("line" if len(segment) == 2 else "polyline", segment, width, stroke)


def _normalize(graphics, pins, pin_names_hidden, pin_numbers_hidden):
    points = [point for graphic in graphics for point in graphic.points]
    points.extend(point for pin in pins for point in (pin.point, pin.inner_point))
    min_x = min(point[0] for point in points)
    max_x = max(point[0] for point in points)
    min_y = min(point[1] for point in points)
    max_y = max(point[1] for point in points)
    scale = min(SYMBOL_UNITS_PER_MM, SYMBOL_DIMENSION_MAX / max(max_x - min_x, max_y - min_y, 1))
    width = min(SYMBOL_DIMENSION_MAX, max(SYMBOL_DIMENSION_MIN, math.ceil((max_x - min_x) * scale)))
    height = min(SYMBOL_DIMENSION_MAX, max(SYMBOL_DIMENSION_MIN, math.ceil((max_y - min_y) * scale)))
    horizontal_midpoint = (max_x + min_x) / 2
    vertical_midpoint = (max_y + min_y) / 2

    def normalized(point):
        x = .5 + (point[0] - horizontal_midpoint) * scale / width
        y = .5 - (point[1] - vertical_midpoint) * scale / height
        return round(max(0, min(1, x)), 12), round(max(0, min(1, y)), 12)

    artwork = tuple(SymbolPrimitive(
        graphic.kind, tuple(normalized(point) for point in graphic.points), graphic.stroke, graphic.fill,
        min(SYMBOL_STROKE_MAX, max(SYMBOL_STROKE_MIN, graphic.width * scale)) if graphic.width else 1.8,
        text=graphic.text, font_family=graphic.font_family,
    ) for graphic in graphics)
    positions = []
    for pin in pins:
        point = normalized(pin.point)
        inner_point = normalized(pin.inner_point)
        edge_position = point[1] if pin.side in ("left", "right") else point[0]
        positions.append(KiCadSymbolPin(
            pin.pad_numbers[0], pin.name, pin.electrical_type, pin.side, min(99.99, max(.01, edge_position * 100)),
            *pin.point, pin.length, point, inner_point,
            bool(pin.name) and not (pin.hidden or pin_names_hidden), not (pin.hidden or pin_numbers_hidden), pin.hidden,
            pin.pad_numbers,
        ))
    return artwork, tuple(positions), width, height
