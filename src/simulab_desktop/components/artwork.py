"""@brief Portable drawing primitives for schematic symbols."""

from dataclasses import dataclass, replace
import re


_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
_KINDS = ("line", "rectangle", "ellipse", "polygon", "polyline", "text")
SYMBOL_PATH_MAX_POINTS = 24
SYMBOL_TEXT_MAX_LENGTH = 80
SYMBOL_FONT_FAMILY_MAX_LENGTH = 128
DEFAULT_SYMBOL_TEXT_FONT_FAMILY = "sans-serif"
SYMBOL_ARTWORK_MAX = 128
SYMBOL_ARTWORK_COORDINATE_MIN, SYMBOL_ARTWORK_COORDINATE_MAX = -4096.0, 4096.0
SYMBOL_STROKE_MIN = 0.5
SYMBOL_STROKE_MAX = 8
DEFAULT_SYMBOL_BODY_BOUNDS = (0.0, 0.0, 1.0, 1.0)
SYMBOL_BOX_KINDS = ("rectangle", "ellipse", "text")


@dataclass(frozen=True)
class SymbolPrimitive:
    """@brief One ordered, scalable stroke or filled shape in a schematic symbol.

    @param kind Line, rectangle, ellipse, polygon, polyline, or text. Bounded
        shapes use opposite corners of a box and paths use their vertices.
    @param points Coordinates in fractions of the original symbol frame.
        0..1 addresses the frame, and coordinates beyond it address the surrounding canvas.
    @param stroke Stroke color in #RRGGBB, or empty to inherit the symbol outline.
    @param fill Fill color in #RRGGBB, or empty for a transparent shape.
    @param width Stroke width in scene units.
    @param channel Optional LED, R, G, or B runtime highlight for modeled light artwork.
    @param text Single-line character content when kind is text.
    @param font_family Font family name for text, or empty to use the default.
    """

    kind: str
    points: tuple[tuple[float, float], ...]
    stroke: str = ""
    fill: str = ""
    width: float = 1.8
    channel: str = ""
    text: str = ""
    font_family: str = ""

    def __post_init__(self):
        if self.kind not in _KINDS:
            raise ValueError("Choose a supported symbol drawing shape.")
        if not isinstance(self.points, tuple):
            raise ValueError("Artwork points must be an ordered tuple.")
        if self.kind in ("polygon", "polyline"):
            minimum = 3 if self.kind == "polygon" else 2
            if not minimum <= len(self.points) <= SYMBOL_PATH_MAX_POINTS:
                raise ValueError(f"A {self.kind} must have {minimum}..{SYMBOL_PATH_MAX_POINTS} points.")
        elif len(self.points) != 2:
            raise ValueError("Artwork lines and bounded shapes must have two points.")
        for point in self.points:
            if not isinstance(point, tuple) or len(point) != 2 or any(
                type(value) not in (float, int) or not SYMBOL_ARTWORK_COORDINATE_MIN <= value <= SYMBOL_ARTWORK_COORDINATE_MAX
                for value in point
            ):
                raise ValueError("Artwork coordinates must be finite numbers within the symbol drawing limits.")
        for color in (self.stroke, self.fill):
            if not isinstance(color, str) or (color and not _COLOR.fullmatch(color)):
                raise ValueError("Artwork colors must use #RRGGBB or be empty.")
        if type(self.width) not in (float, int) or not SYMBOL_STROKE_MIN <= self.width <= SYMBOL_STROKE_MAX:
            raise ValueError(f"Artwork stroke width must be {SYMBOL_STROKE_MIN:g}..{SYMBOL_STROKE_MAX:g} scene units.")
        if self.channel not in ("", "LED", "R", "G", "B"):
            raise ValueError("Artwork channel must be LED, R, G, B, or empty.")
        if not isinstance(self.text, str) or (
            self.kind == "text" and (not self.text.strip()
                                     or len(self.text) > SYMBOL_TEXT_MAX_LENGTH or not self.text.isprintable())
        ) or (self.kind != "text" and self.text):
            raise ValueError(f"Artwork text must contain 1..{SYMBOL_TEXT_MAX_LENGTH} printable characters.")
        validate_symbol_font_family(self.font_family)
        if self.font_family and self.kind != "text":
            raise ValueError("A font family can only be assigned to artwork text.")


def validate_symbol_font_family(family: str) -> None:
    """@brief Validate the portable name of a requested typeface.
    @param family Font family name or an empty string for the inherited typeface.
    """
    if not isinstance(family, str) or (family and (
        len(family) > SYMBOL_FONT_FAMILY_MAX_LENGTH or not family.isprintable() or family.strip() != family
    )):
        raise ValueError(f"Font families must contain up to {SYMBOL_FONT_FAMILY_MAX_LENGTH} printable characters.")


def normalize_symbol_body(bounds) -> tuple[float, float, float, float] | None:
    """@brief Validate body bounds in the same coordinate space as symbol artwork.
    @param bounds Left, top, right and bottom coordinates relative to the symbol frame, or None.
    @return Tuple for a resized body, or None for the default rectangle.
    """
    if bounds is None:
        return None
    if (not isinstance(bounds, (tuple, list)) or len(bounds) != 4
            or any(type(value) not in (int, float) or not SYMBOL_ARTWORK_COORDINATE_MIN <= value <= SYMBOL_ARTWORK_COORDINATE_MAX
                   for value in bounds)
            or not (bounds[0] < bounds[2] and bounds[1] < bounds[3])):
        raise ValueError("Symbol body bounds must enclose an area within the symbol drawing limits.")
    return tuple(bounds) if tuple(bounds) != DEFAULT_SYMBOL_BODY_BOUNDS else None


def symbol_control_points(primitive: SymbolPrimitive) -> tuple[tuple[float, float], ...]:
    """@brief Return vertices followed by the editable midpoint of each edge or segment."""
    vertices = primitive.points
    if primitive.kind in SYMBOL_BOX_KINDS:
        (left, right), (top, bottom) = (sorted(axis) for axis in zip(*vertices, strict=True))
        vertices = (left, top), (right, top), (right, bottom), (left, bottom)
    edge_count = len(vertices) - (primitive.kind in ("line", "polyline"))
    return vertices + tuple(
        tuple((start + end) / 2 for start, end in zip(vertices[i], vertices[(i + 1) % len(vertices)], strict=True))
        for i in range(edge_count)
    )


def translate_symbol_primitive(
    primitive: SymbolPrimitive, delta: tuple[float, float], *,
    minimum: float = SYMBOL_ARTWORK_COORDINATE_MIN, maximum: float = SYMBOL_ARTWORK_COORDINATE_MAX,
) -> SymbolPrimitive:
    """@brief Move all control points together within the caller's coordinate limits.
    @param primitive Drawing object to move as a whole.
    @param delta Requested horizontal and vertical displacement.
    @param minimum Lowest permissible normalized coordinate on either axis.
    @param maximum Highest permissible normalized coordinate on either axis.
    @return A translated primitive with its dimensions and style preserved.
    """
    xs, ys = zip(*primitive.points, strict=True)
    dx, dy = (min(maximum - max(values), max(minimum - min(values), offset))
              for values, offset in zip((xs, ys), delta, strict=True))
    return replace(primitive, points=tuple((round(x + dx, 6), round(y + dy, 6)) for x, y in primitive.points))


def move_symbol_control_point(
    primitive: SymbolPrimitive, index: int, point: tuple[float, float], *,
    minimum: float = SYMBOL_ARTWORK_COORDINATE_MIN, maximum: float = SYMBOL_ARTWORK_COORDINATE_MAX,
) -> SymbolPrimitive:
    """@brief Move a vertex, resize a box edge, or translate both vertices of a segment.
    @param primitive Shape to edit without mutating the source.
    @param index Index into symbol_control_points.
    @param point New normalized handle position.
    @param minimum Lowest permissible normalized coordinate on either axis.
    @param maximum Highest permissible normalized coordinate on either axis.
    @return Shape with updated geometry.
    """
    point = tuple(max(minimum, min(maximum, coordinate)) for coordinate in point)
    if primitive.kind not in SYMBOL_BOX_KINDS:
        points = list(primitive.points)
        if index < len(points):
            points[index] = point
        else:
            start = index - len(points)
            end = (start + 1) % len(points)
            midpoint = symbol_control_points(primitive)[index]
            delta = tuple(min(maximum - max(a, b), max(minimum - min(a, b), target - old))
                          for a, b, target, old in zip(points[start], points[end], point, midpoint, strict=True))
            for vertex in (start, end):
                points[vertex] = tuple(round(value + change, 6)
                                       for value, change in zip(points[vertex], delta, strict=True))
        return replace(primitive, points=tuple(points))

    handles = symbol_control_points(primitive)
    if index < 4:
        opposite = handles[(index + 2) % 4]
        (left, right), (top, bottom) = (sorted(axis) for axis in zip(point, opposite, strict=True))
    else:
        left, top = handles[0]
        right, bottom = handles[2]
        if index == 4:
            top, bottom = sorted((point[1], bottom))
        elif index == 5:
            left, right = sorted((left, point[0]))
        elif index == 6:
            top, bottom = sorted((top, point[1]))
        else:
            left, right = sorted((point[0], right))
    if left == right or top == bottom:
        return primitive
    return replace(primitive, points=((left, top), (right, bottom)))


def decode_symbol_artwork(data: object) -> tuple[SymbolPrimitive, ...]:
    """@brief Decode detached drawing data from a registry or library document.

    @param data Ordered list of primitive records with normalized point pairs.
    @return Immutable drawing primitives.
    """
    if not isinstance(data, list) or len(data) > SYMBOL_ARTWORK_MAX:
        raise ValueError(f"Symbol artwork must be a list of up to {SYMBOL_ARTWORK_MAX} shapes.")
    artwork = []
    for record in data:
        if not isinstance(record, dict) or not {"kind", "points"} <= record.keys() <= {
            "kind", "points", "stroke", "fill", "width", "channel", "text", "font_family",
        }:
            raise ValueError("Invalid artwork fields.")
        points = record["points"]
        if not isinstance(points, list) or len(points) > SYMBOL_PATH_MAX_POINTS or any(
            not isinstance(point, list) or len(point) != 2 for point in points
        ):
            raise ValueError("Invalid artwork points.")
        artwork.append(SymbolPrimitive(**{**record, "points": tuple(tuple(point) for point in points)}))
    return tuple(artwork)


def encode_symbol_artwork(artwork: tuple[SymbolPrimitive, ...]) -> list[dict]:
    """@brief Return drawing data suitable for JSON persistence or renderer use.

    @param artwork Ordered drawing primitives.
    @return Detached shape records and point lists.
    """
    if not isinstance(artwork, tuple) or len(artwork) > SYMBOL_ARTWORK_MAX or any(
        not isinstance(primitive, SymbolPrimitive) for primitive in artwork
    ):
        raise ValueError(f"Symbol artwork must contain up to {SYMBOL_ARTWORK_MAX} drawing primitives.")
    records = []
    for primitive in artwork:
        record = {
            "kind": primitive.kind, "points": [list(point) for point in primitive.points],
            "stroke": primitive.stroke, "fill": primitive.fill, "width": primitive.width,
        }
        if primitive.channel:
            record["channel"] = primitive.channel
        if primitive.kind == "text":
            record["text"] = primitive.text
            if primitive.font_family:
                record["font_family"] = primitive.font_family
        records.append(record)
    return records
