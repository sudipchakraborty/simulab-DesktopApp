"""@brief Resolve the editable properties shared by a symbol drawing selection."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from math import isclose

from ..components.artwork import SYMBOL_STROKE_MAX, SYMBOL_STROKE_MIN, SYMBOL_TEXT_MAX_LENGTH, SymbolPrimitive
from ..components.design import (PIN_CAPTION_GAP_MAX, PIN_STROKE_MAX, PIN_STROKE_MIN, PIN_TEXT_DEFAULT_SIZE,
                                 PIN_TEXT_MAX, PIN_TEXT_MIN, PinAppearance)
from ..core.schematic_geometry import LEAD_LENGTH_MAX, LEAD_LENGTH_MIN
from ..core.units import SYMBOL_UNITS_PER_MM
from .bulk_properties import MIXED, BulkField
from .symbol_shape_dimensions import shape_dimensions


@dataclass(frozen=True)
class BulkPin:
    """@brief Pin data supplied by the current editor draft and preview.

    @param label Current pin name.
    @param appearance Current overrides for the lead and its captions.
    @param length Displayed lead length in scene units.
    @param length_overridden Whether the lead length is explicitly set.
    """

    label: str
    appearance: PinAppearance
    length: float
    length_overridden: bool


@dataclass(frozen=True)
class BulkShape:
    """@brief Artwork and its resize limits inside the symbol frame.

    @param shape Visible drawing primitive.
    @param coordinate_limits Minimum and maximum normalized positions for its points.
    @param is_body Whether the primitive represents the generated symbol body.
    """

    shape: SymbolPrimitive
    coordinate_limits: tuple[float, float]
    is_body: bool = False


_VISIBILITY = (("Inherit", None), ("Show", True), ("Hide", False))
_DIMENSION_LABELS = {"width": "Width", "height": "Height", "length": "Length", "text_size": "Text height"}


def _equal(left, right) -> bool:
    if type(left) in (int, float) and type(right) in (int, float):
        return isclose(left, right, rel_tol=0, abs_tol=1e-8)
    return left == right


def _common(values):
    first, *rest = values
    return first if all(_equal(first, value) for value in rest) else MIXED


def _length_field(key, label, value, minimum, maximum, **options):
    mm = value if value is MIXED or value is None else value / SYMBOL_UNITS_PER_MM
    return BulkField(key, label, "length", mm, minimum / SYMBOL_UNITS_PER_MM, maximum / SYMBOL_UNITS_PER_MM, **options)


def _pin_fields(pins: tuple[BulkPin, ...], pin_width: float, *, with_shapes: bool) -> tuple[BulkField, ...]:
    appearances = tuple(pin.appearance for pin in pins)

    def appearance_value(key):
        return _common(getattr(style, key) for style in appearances)

    def reset_label(key):
        return "Reset" if any(getattr(style, key) not in (None, "") for style in appearances) else ""

    lead_width = _common(style.width if style.width is not None else pin_width for style in appearances)
    length = _common(pin.length for pin in pins)
    width_label = "Stroke width" if with_shapes else "Lead width"
    color_label = "Stroke color" if with_shapes else "Lead color"
    return (
        _length_field("stroke_width", width_label, lead_width, PIN_STROKE_MIN, PIN_STROKE_MAX,
                      reset_label=reset_label("width")),
        _length_field("lead_length", "Lead length", length, LEAD_LENGTH_MIN, LEAD_LENGTH_MAX,
                      reset_label="Reset" if any(pin.length_overridden for pin in pins) else ""),
        BulkField("stroke_color", color_label, "color", appearance_value("stroke"),
                  reset_label="Reset", reset_value=""),
        BulkField("pin_name", "Pin name", "text", _common(pin.label for pin in pins)),
        BulkField("text_color", "Text color", "color", appearance_value("text_color"),
                  reset_label="Reset", reset_value=""),
        *(
            BulkField(key, label, "font", appearance_value(key), reset_label=reset_label(key), reset_value="")
            for key, label in (("name_font_family", "Name font"), ("number_font_family", "Number font"))
        ),
        *(
            BulkField(key, label, "points", _common(getattr(style, key) or PIN_TEXT_DEFAULT_SIZE for style in appearances),
                      PIN_TEXT_MIN, PIN_TEXT_MAX, reset_label=reset_label(key))
            for key, label in (("label_size", "Name size"), ("number_size", "Number size"))
        ),
        *(
            _length_field(key, label, appearance_value(key), 0, PIN_CAPTION_GAP_MAX,
                          reset_label=reset_label(key), default_label="Automatic")
            for key, label in (("lead_gap", "Lead to number gap"), ("name_gap", "Number to name gap"))
        ),
        *(
            BulkField(key, label, "choice", appearance_value(key), choices=_VISIBILITY)
            for key, label in (("show_name", "Name visibility"), ("show_number", "Number visibility"))
        ),
        *(
            BulkField(field_key, label, "action", None, reset_label="Reset")
            for style_key, field_key, label in (
                ("name_offset", "name_offset", "Name position"),
                ("number_offset", "number_offset", "Number position"),
                ("number", "display_number", "Displayed numbers"),
            )
            if any(getattr(style, style_key) is not None for style in appearances)
        ),
    )


def _shape_fields(item: BulkShape, frame: tuple[float, float], channels) -> tuple[BulkField, ...]:
    shape = item.shape
    if shape.kind == "text":
        styling = [BulkField("text_color", "Text color", "color", shape.stroke, reset_label="Reset", reset_value=""),
                   BulkField("font_family", "Font family", "font", shape.font_family,
                             reset_label="Reset", reset_value=""),
                   BulkField("text", "Text", "text", shape.text, max_length=SYMBOL_TEXT_MAX_LENGTH)]
    else:
        styling = [_length_field("stroke_width", "Stroke width", shape.width, SYMBOL_STROKE_MIN, SYMBOL_STROKE_MAX),
                   BulkField("stroke_color", "Stroke color", "color", shape.stroke,
                             reset_label="Reset", reset_value="")]
        if shape.kind not in ("line", "polyline"):
            reset_label = "Reset" if item.is_body else "Clear"
            styling.append(BulkField("fill", "Fill", "color", shape.fill, default_label="Transparent",
                                     reset_label=reset_label, reset_value=""))
    if channels and not item.is_body:
        styling.append(BulkField("channel", "LED channel", "choice", shape.channel, choices=(("None", ""), *channels)))
    dimensions = shape_dimensions(shape, *frame, coordinate_limits=item.coordinate_limits)
    return (*styling, *(
        _length_field(key, _DIMENSION_LABELS[key], value, min(.01, value), maximum)
        for key, (value, maximum) in dimensions.items() if maximum > 0
    ))


def symbol_bulk_fields(shapes: Iterable[BulkShape], pins: Iterable[BulkPin], frame: tuple[float, float], *,
                       pin_width: float, channels: tuple[tuple[str, str], ...] = ()) -> tuple[BulkField, ...]:
    """@brief Derive a form for the operations supported by every selected object.

    @param shapes Selected drawing primitives and their coordinate limits.
    @param pins Selected pins with draft appearances and current lead lengths.
    @param frame Symbol coordinate frame width and height in scene units.
    @param pin_width Inherited terminal lead width in scene units.
    @param channels Available LED channels as display label and stored key pairs.
    @return Ordered shared fields, using MIXED for differing values and intersecting numeric bounds.
    """
    shapes, pins = tuple(shapes), tuple(pins)
    groups = [_shape_fields(shape, frame, channels) for shape in shapes]
    if pins:
        groups.insert(0, _pin_fields(pins, pin_width, with_shapes=bool(shapes)))
    if not groups:
        return ()
    indexed = [{field.key: field for field in group} for group in groups]
    shared = []
    for key, field in indexed[0].items():
        if not all(key in group for group in indexed):
            continue
        matches = tuple(group[key] for group in indexed)
        minimum = max(item.minimum for item in matches)
        maximum = min(item.maximum for item in matches)
        if minimum <= maximum:
            shared.append(replace(field, value=_common(item.value for item in matches), minimum=minimum,
                                  maximum=maximum, reset_label=_shared_reset_label(matches)))
    return tuple(shared)


def _shared_reset_label(fields: tuple[BulkField, ...]) -> str:
    if any(not field.reset_label for field in fields):
        return ""
    first = fields[0].reset_label
    return first if all(field.reset_label == first for field in fields) else "Reset"
