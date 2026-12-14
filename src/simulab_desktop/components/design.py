"""@brief Data-only component symbols and settings for existing electrical models."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import re

from ..core.designators import designator_prefix, normalize_designator_prefix
from ..core.physics_parameters import (
    ILLUMINANCE_BOUNDS, ILLUMINANCE_PROPERTY, LED_DEFAULTS, PHOTORESISTOR_KIND, validate_model_led_parameters,
)
from ..core.schematic_geometry import LEAD_LENGTH_MAX, LEAD_LENGTH_MIN, symbol_body_height, symbol_pin_origin
from ..core.units import SYMBOL_UNITS_PER_MM
from .artwork import (
    SymbolPrimitive, decode_symbol_artwork, encode_symbol_artwork, normalize_symbol_body, validate_symbol_font_family,
)


PIN_SIDES = ("left", "right", "top", "bottom")
_OUTWARD = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}
SYMBOL_DIMENSION_MIN = 40
SYMBOL_DIMENSION_MAX = 2048
DEFAULT_SYMBOL_OUTLINE = "#425a6b"
PIN_APPEARANCE_KEY = "drawnPinAppearance"
PIN_STROKE_MIN, PIN_STROKE_MAX = 0.5, 12.0
PIN_TEXT_MIN, PIN_TEXT_MAX = 4.0, 72.0
PIN_TEXT_DEFAULT_SIZE = 8.0
DEFAULT_PIN_FONT_FAMILY = "Consolas"
PIN_CAPTION_GAP_MAX = 1000.0
PIN_CAPTION_OFFSET_LIMIT = 4 * SYMBOL_DIMENSION_MAX
PIN_POSITION_MIN, PIN_POSITION_MAX = -4.0, 5.0
PIN_NUMBER_MAX_LENGTH = 48
SYMBOL_PIN_LIMIT = 200
_KIND = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_DEVICE = re.compile(r"con|prn|aux|nul|com[0-9]|lpt[0-9]")
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
_EPOCH = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,3})?)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d))?",
    re.ASCII,
)
_MODEL_BOUNDS = {
    "ds3231": {"address": (8, 119)},
    "dc-motor": {
        "ratedVoltage": (.1, 48), "ratedRpm": (1, 100000), "resistance": (.01, 100000),
        "inertia": (1e-9, 100), "load": (0, 100), "windingInductanceH": (0, 1),
    },
    "relay": {"delayUs": (0, 1e6)},
    "ws2812": {"count": (1, 256), "brightness": (0, 1)},
    PHOTORESISTOR_KIND: {ILLUMINANCE_PROPERTY: ILLUMINANCE_BOUNDS},
}
_INTEGER_PROPERTIES = {"ds3231": "address", "ws2812": "count"}
_FIXED_PROPERTIES = {
    "uno": ("clockHz",),
    "nano": ("clockHz",),
    "mega2560": ("clockHz",),
    "yd-esp32-s3": ("boardRevision",),
    "h-bridge": ("maxCurrentA",),
    "relay": ("ratingA",),
}
_SYMBOL_APPEARANCE = {
    "outline_color": ("outlineColor", "", "Outline color"),
    "body_outline_color": ("bodyOutlineColor", "", "Body line color"),
    "lead_color": ("leadColor", "", "Terminal color"),
    "text_color": ("textColor", "", "Label color"),
    "outline_width": ("outlineWidth", 1.2, "Outline width"),
    "lead_width": ("leadWidth", 1.8, "Terminal width"),
    "lead_length": ("leadLength", 0.0, "Lead length"),
}


def normalize_symbol_origin(origin: object) -> tuple[float, float] | None:
    """@brief Validate the optional drawing datum without altering symbol geometry.
    @param origin Coordinate pair normalized to the drawing width and height.
    @return The explicit datum or None for the top-left drawing origin.
    """
    if origin is None:
        return None
    if not isinstance(origin, (list, tuple)) or len(origin) != 2 or any(
        type(axis) not in (int, float) or not PIN_POSITION_MIN <= axis <= PIN_POSITION_MAX for axis in origin
    ):
        raise ValueError("Drawing origin must be a coordinate pair within the supported symbol drawing area.")
    return tuple(origin) if tuple(origin) != (0, 0) else None


def component_kind_from_name(name: str) -> str:
    """@brief Derive a Windows-safe component ID candidate from a display name.
    @param name Component display name, which may contain Unicode.
    @return Lowercase registry-compatible ID before collision resolution.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-") or "component"
    if not slug[0].isalpha() or _DEVICE.fullmatch(slug):
        slug = f"part-{slug}"
    return slug[:64].rstrip("-")


@dataclass(frozen=True)
class KiCadPinPresentation:
    """@brief Imported pad identity and exact symbol-terminal presentation.

    @param numbers Original KiCad pin numbers used to suggest physical pads, including a connected pin stack.
    @param electrical_type KiCad terminal type recorded for inspection.
    @param point Connection point normalized to the artwork bounds, or None for edge layout.
    @param inner_point Inside end of the pin lead, or None for edge layout.
    @param show_name Whether to display the pin name on the symbol.
    @param show_number Whether to display the KiCad number on the symbol.
    """

    numbers: tuple[str, ...]
    electrical_type: str
    point: tuple[float, float] | None
    inner_point: tuple[float, float] | None
    show_name: bool
    show_number: bool


@dataclass(frozen=True)
class PinAppearance:
    """@brief Optional lead and caption styling for an authored symbol terminal.

    @param stroke Lead color in #RRGGBB notation or empty to inherit the symbol color.
    @param width Lead width in scene units or None to inherit the symbol width.
    @param label_size Name font size in points or None for the standard size.
    @param number_size Number font size in points or None for the standard size.
    @param number Cosmetic caption number, None for the pad number, or empty to omit it.
    @param show_name Name visibility or None to inherit the original presentation.
    @param show_number Number visibility or None to inherit the original presentation.
    @param text_color Caption color in #RRGGBB notation or empty to inherit the symbol color.
    @param lead_gap Distance in scene units from the inner lead end to the first visible caption.
    @param name_gap Distance in scene units between the number and name captions.
    @param number_offset Displacement from the automatic number position in local scene units.
    @param name_offset Displacement from the automatic name position in local scene units.
    @param number_font_family Font family for the number, or empty to inherit the default.
    @param name_font_family Font family for the name, or empty to inherit the default.
    @param direction Optional cardinal direction from the wiring endpoint toward the inner lead in local scene axes.
    @param placed Whether to draw the terminal, or None for the default placed state.
    """

    stroke: str = ""
    width: float | None = None
    label_size: float | None = None
    number_size: float | None = None
    number: str | None = None
    show_name: bool | None = None
    show_number: bool | None = None
    text_color: str = ""
    lead_gap: float | None = None
    name_gap: float | None = None
    number_offset: tuple[float, float] | None = None
    name_offset: tuple[float, float] | None = None
    number_font_family: str = ""
    name_font_family: str = ""
    direction: tuple[int, int] | None = None
    placed: bool | None = None

    def __post_init__(self):
        for color, name in ((self.stroke, "Pin lead color"), (self.text_color, "Pin text color")):
            if not isinstance(color, str) or (color and not _COLOR.fullmatch(color)):
                raise ValueError(f"{name} must be in #RRGGBB notation.")
        for value, lower, upper, name in (
            (self.width, PIN_STROKE_MIN, PIN_STROKE_MAX, "Pin stroke width"),
            (self.label_size, PIN_TEXT_MIN, PIN_TEXT_MAX, "Pin name font size"),
            (self.number_size, PIN_TEXT_MIN, PIN_TEXT_MAX, "Pin number font size"),
            (self.lead_gap, 0, PIN_CAPTION_GAP_MAX, "Pin lead to number gap"),
            (self.name_gap, 0, PIN_CAPTION_GAP_MAX, "Pin number to name gap"),
        ):
            if value is not None and (type(value) not in (int, float) or not lower <= value <= upper):
                raise ValueError(f"{name} must be {lower:g}–{upper:g}.")
        if self.number is not None:
            _text(self.number, "Displayed pin number", PIN_NUMBER_MAX_LENGTH, empty=True)
        for visibility in (self.show_name, self.show_number):
            if visibility is not None and type(visibility) is not bool:
                raise ValueError("Pin caption visibility must be a boolean.")
        if self.placed is not None and type(self.placed) is not bool:
            raise ValueError("Pin placement visibility must be a boolean.")
        validate_symbol_font_family(self.number_font_family)
        validate_symbol_font_family(self.name_font_family)
        if self.direction is not None:
            direction = self.direction
            if (not isinstance(direction, (list, tuple)) or len(direction) != 2
                    or any(type(axis) is not int for axis in direction)
                    or sum(abs(axis) for axis in direction) != 1):
                raise ValueError("Pin direction must be a cardinal unit vector.")
            object.__setattr__(self, "direction", tuple(direction))
        for field in ("number_offset", "name_offset"):
            offset = getattr(self, field)
            if offset is None:
                continue
            if not isinstance(offset, (list, tuple)) or len(offset) != 2 or any(
                type(axis) not in (int, float) or not -PIN_CAPTION_OFFSET_LIMIT <= axis <= PIN_CAPTION_OFFSET_LIMIT
                for axis in offset
            ):
                raise ValueError(f"Pin caption offsets require two coordinates within ±{PIN_CAPTION_OFFSET_LIMIT}.")
            object.__setattr__(self, field, tuple(offset) if tuple(offset) != (0, 0) else None)

    def overrides(self) -> dict:
        """@brief Encode only explicit values for the registry and saved component library."""
        values = asdict(self)
        inherited_if_empty = ("stroke", "text_color", "number_font_family", "name_font_family")
        return {key: value for key, value in values.items()
                if value is not None and (key not in inherited_if_empty or value)}


@dataclass(frozen=True)
class PinDesign:
    """@brief Store the editable geometry and stable identity of a symbol terminal.

    @param pin_id Stable pin ID for schematic connections.
    @param label Display text on the component.
    @param side Symbol edge, either left, right, top, or bottom.
    @param edge_position Optional percent from the top or left of the symbol edge.
    @param kicad Original pin and lead presentation for KiCad imports.
    @param model_pin_id Optional model terminal shared by multiple visible module terminals.
    @param lead_length Optional drawn lead length in scene units, keeping the terminal fixed.
    @param drawn_position Optional free terminal position normalized to the symbol bounds.
    @param appearance Optional cosmetic lead and pin caption overrides.
    @param schematic_only Whether the terminal has no simulation model or PCB pad mapping.
    @param schematic_number Stable display number assigned to a schematic-only terminal.
    """

    pin_id: str
    label: str
    side: str
    edge_position: float | None = None
    kicad: KiCadPinPresentation | None = None
    model_pin_id: str = ""
    lead_length: float | None = None
    drawn_position: tuple[float, float] | None = None
    appearance: PinAppearance | None = None
    schematic_only: bool = False
    schematic_number: str = ""


@dataclass(frozen=True)
class ComponentDesign:
    """@brief One reusable component symbol with optional simulated behavior.

    @param kind Stable ID used in project JSON.
    @param model ID of a simulation model or compatible catalog template, empty for an unmodeled KiCad import.
    @param name Default label for a new instance.
    @param pins Ordered model pin presentations.
    @param properties Model property defaults for new instances.
    @param category Group for the component palette.
    @param description Short component description.
    @param width Symbol width in scene units.
    @param body_color RGB color in #RRGGBB notation.
    @param shape Symbol body style, rounded, rectangle, or none for a bare drawing.
    @param outline_color Optional RGB outline color. Empty uses the original style.
    @param lead_color Optional RGB pin lead and terminal accent color.
    @param text_color Optional RGB component and pin label color.
    @param outline_width Outline stroke width in scene units.
    @param lead_width Terminal lead stroke width in scene units.
    @param lead_length Default visible terminal extension in scene units.
    @param height Symbol height in scene units, or zero to fit automatically.
    @param artwork Ordered drawing primitives within the symbol canvas.
    @param body_bounds Optional normalized outer rectangle for the generated body and its attached leads.
    @param drawing_origin Optional normalized position for the drawing editor's coordinate datum.
    @param kicad_footprint Optional footprint identifier declared by an imported symbol.
    @param kicad_reference Optional imported PCB reference prefix.
    @param kicad_on_board Whether an imported symbol is eligible for a physical footprint.
    @param kicad_origin Fingerprint of the local library source, unit and body style for repeat imports.
    @param replace_model_glyph Whether a native model glyph was made editable as artwork.
    @param designator_prefix Optional schematic designator override such as L or U.
    @param body_outline_color Optional override for the body border. Empty uses the inherited outline.
    @param body_pin_layout Use the generated body's pin layout when the body is removed.
    """

    kind: str
    model: str
    name: str
    pins: tuple[PinDesign, ...]
    properties: dict
    category: str = "Custom"
    description: str = ""
    width: int = 220
    body_color: str = "#1d2c3a"
    shape: str = "rounded"
    outline_color: str = ""
    lead_color: str = ""
    text_color: str = ""
    outline_width: float = 1.2
    lead_width: float = 1.8
    lead_length: float = 0.0
    height: int = 0
    artwork: tuple[SymbolPrimitive, ...] = ()
    kicad_footprint: str = ""
    kicad_reference: str = ""
    kicad_on_board: bool = True
    kicad_origin: str = ""
    body_bounds: tuple[float, float, float, float] | None = None
    replace_model_glyph: bool = False
    designator_prefix: str = ""
    body_outline_color: str = ""
    drawing_origin: tuple[float, float] | None = None
    body_pin_layout: bool = False


def make_component_design(kind: str, model: str, model_definition: dict) -> ComponentDesign:
    """@brief Seed an editable symbol from a host-supplied model definition.

    @param kind Proposed custom ID, which may remain blank while drafting.
    @param model Existing electrical model ID.
    @param model_definition Detached model schema from the registry.
    @return A new draft with copied defaults and independent pin presentations.
    """
    pins = model_definition["pins"]
    midpoint = (sum(pin.get("schematicOnly") is not True for pin in pins) + 1) // 2
    symbol = model_definition.get("symbol", {})
    default_width = 240 if model_definition.get("category") == "Microcontroller" else 220
    return ComponentDesign(
        kind=kind,
        model=model,
        name=model_definition["name"],
        pins=tuple(
            PinDesign(
                pin["id"],
                pin.get("displayLabel", pin.get("label", pin["id"])),
                pin.get("side", "left" if index < midpoint else "right"),
                pin.get("edgePosition"),
                lead_length=pin.get("drawnLeadLength"),
                drawn_position=pin.get("drawnPinPosition"),
                appearance=PinAppearance(**pin[PIN_APPEARANCE_KEY]) if PIN_APPEARANCE_KEY in pin else None,
                schematic_only=pin.get("schematicOnly") is True,
                schematic_number=pin.get("symbolPinNumber", ""),
            )
            for index, pin in enumerate(pins)
        ),
        properties=deepcopy(model_definition.get("defaultProperties", {})),
        width=symbol.get("width", default_width),
        height=symbol.get("height", 0),
        body_color=symbol.get("bodyColor", "#1d2c3a"),
        shape=symbol.get("shape", "rounded"),
        artwork=decode_symbol_artwork(symbol.get("artwork", [])),
        body_bounds=normalize_symbol_body(symbol.get("bodyBounds")),
        drawing_origin=normalize_symbol_origin(symbol.get("drawingOrigin")),
        body_pin_layout=symbol.get("bodyPinLayout", False),
        replace_model_glyph=symbol.get("replaceModelGlyph", False),
        **{attribute: symbol.get(key, default) for attribute, (key, default, _) in _SYMBOL_APPEARANCE.items()},
    )


def editable_model_properties(model: str, model_definition: dict) -> set[str]:
    """@brief Identify model defaults that an instance can actually configure.

    @param model Built-in electrical model ID.
    @param model_definition Model catalogue entry.
    @return Editable property names, with fixed runtime metadata excluded.
    """
    engine = model_definition.get("engineKind", model)
    return model_definition.get("defaultProperties", {}).keys() - _FIXED_PROPERTIES.get(engine, ())


def _text(value: str, label: str, max_length: int, *, empty: bool = False):
    if not isinstance(value, str) or len(value) > max_length:
        raise ValueError(f"{label} must be text of at most {max_length} characters.")
    if (value and not value.isprintable()) or (not empty and not value.strip()):
        raise ValueError(f"{label} must be one line of printable text.")


def _typed_defaults(model: str, values: dict, model_definition: dict) -> dict:
    defaults = model_definition.get("defaultProperties", {})
    optional = LED_DEFAULTS.keys() if model == "led" else set()
    if not isinstance(values, dict) or values.keys() - defaults.keys() or defaults.keys() - values.keys() - optional:
        raise ValueError("Component properties must match the chosen model's fields.")
    normalized = {}
    for key, value in values.items():
        expected = defaults[key]
        if type(expected) in (int, float):
            if type(value) not in (int, float) or not -1e12 <= value <= 1e12:
                raise ValueError(f"{key} must be a finite number within ±1e12.")
            if key == _INTEGER_PROPERTIES.get(model) and int(value) != value:
                raise ValueError(f"{key} must be a whole number.")
        elif type(expected) is str:
            _text(value, key, 1000, empty=True)
        elif type(expected) is not bool or type(value) is not bool:
            raise ValueError(f"{key} must be a boolean.")
        if key in _FIXED_PROPERTIES.get(model, ()) and value != expected:
            raise ValueError(f"{key} is fixed by the bundled model.")
        normalized[key] = value

    for key, (minimum, maximum) in _MODEL_BOUNDS.get(model, {}).items():
        if key in normalized and not minimum <= normalized[key] <= maximum:
            raise ValueError(f"{key} must be {minimum:g}..{maximum:g}.")
    if model == "resistor" and normalized.get("resistanceOhms", 220) <= 0:
        raise ValueError("resistanceOhms must be positive.")
    validate_model_led_parameters(normalized, model_definition, kind=model)
    if model == "mux4067" and normalized.get("variant", "HC") not in ("HC", "B"):
        raise ValueError("variant must be HC or B.")
    if model == "ds3231" and "epoch" in normalized:
        try:
            if not _EPOCH.fullmatch(normalized["epoch"]):
                raise ValueError
            epoch = datetime.fromisoformat(normalized["epoch"])
            if epoch.tzinfo is not None:
                epoch = epoch.astimezone(timezone.utc)
            if not 2000 <= epoch.year < 2200:
                raise ValueError
        except (ValueError, OverflowError):
            raise ValueError("epoch must be a calendar date or a date-time with an explicit time zone in 2000..2199 UTC.") from None
    return normalized


def _check_pin_positions(design, definitions):
    counts = Counter(pin.side for pin in design.pins if not pin.schematic_only)
    rows = Counter()
    height = symbol_body_height(design.height, max(counts["left"], counts["right"]))
    positions = {}
    for pin, definition in zip(design.pins, definitions, strict=True):
        if pin.drawn_position is not None:
            x, y = pin.drawn_position[0] * design.width, pin.drawn_position[1] * height
        elif pin.kicad is not None and pin.kicad.point is not None:
            x, y = pin.kicad.point[0] * design.width, pin.kicad.point[1] * height
        else:
            x, y = symbol_pin_origin(
                pin.side, rows[pin.side], counts[pin.side], design.width, height,
                evenly_spaced=bool(design.height) or (design.shape == "none" and not design.body_pin_layout),
                edge_position=pin.edge_position,
            )
        if pin.drawn_position is None and not definition.get("electricalType", "").startswith("virtual"):
            dx, dy = _OUTWARD[pin.side]
            x += dx * design.lead_length
            y += dy * design.lead_length
        point = round(x, 8), round(y, 8)
        if point in positions:
            raise ValueError(f"Pins {positions[point]} and {pin.pin_id} occupy the same position.")
        positions[point] = pin.pin_id
        if not pin.schematic_only:
            rows[pin.side] += 1


def _kicad_pin_definition(pin: PinDesign) -> dict:
    imported = pin.kicad
    if not isinstance(imported, KiCadPinPresentation):
        raise ValueError("Each imported pin must retain its KiCad pin metadata.")
    if not isinstance(imported.numbers, tuple) or not 1 <= len(imported.numbers) <= 200:
        raise ValueError("An imported terminal must contain one or more KiCad pin numbers.")
    for number in imported.numbers:
        _text(number, "KiCad pin number", 64)
    _text(imported.electrical_type, "KiCad pin type", 48)
    if type(imported.show_name) is not bool or type(imported.show_number) is not bool:
        raise ValueError("KiCad pin label visibility must be boolean.")
    if (imported.point is None) != (imported.inner_point is None):
        raise ValueError("Both ends of an imported pin lead are required.")
    if imported.point is not None and any(
        not isinstance(point, tuple) or len(point) != 2
        or any(type(value) not in (float, int) or not 0 <= value <= 1 for value in point)
        for point in (imported.point, imported.inner_point)
    ):
        raise ValueError("KiCad pin endpoints must lie inside the symbol bounds.")
    return {"id": pin.pin_id, "label": pin.label, "electricalType": imported.electrical_type,
            "padNumber": imported.numbers[0], "padNumbers": imported.numbers,
            "pinPoint": imported.point, "pinInnerPoint": imported.inner_point,
            "showPinName": imported.show_name, "showPinNumber": imported.show_number}


def _apply_pin_drawing(pin: PinDesign, definition: dict) -> dict:
    _text(pin.label, "Pin label", 48)
    if pin.side not in PIN_SIDES:
        raise ValueError("Pin side must be left, right, top, or bottom.")
    definition = {**definition, "displayLabel": pin.label, "side": pin.side}
    for key in ("edgePosition", "drawnLeadLength", "drawnPinPosition", PIN_APPEARANCE_KEY):
        definition.pop(key, None)
    if pin.edge_position is not None:
        if type(pin.edge_position) not in (int, float) or not .01 <= pin.edge_position <= 99.99:
            raise ValueError(f"Position of pin {pin.pin_id} must be Auto or 0.01–99.99%.")
        definition["edgePosition"] = pin.edge_position
    if pin.lead_length is not None:
        if type(pin.lead_length) not in (int, float) or not LEAD_LENGTH_MIN <= pin.lead_length <= LEAD_LENGTH_MAX:
            raise ValueError(f"Lead length of pin {pin.pin_id} must be {LEAD_LENGTH_MIN:g}–{LEAD_LENGTH_MAX:g}.")
        definition["drawnLeadLength"] = pin.lead_length
    if pin.drawn_position is not None:
        point = pin.drawn_position
        if not isinstance(point, tuple) or len(point) != 2 or any(
            type(value) not in (int, float) or not PIN_POSITION_MIN <= value <= PIN_POSITION_MAX for value in point
        ):
            raise ValueError(f"Position of pin {pin.pin_id} is outside the supported symbol drawing area.")
        definition["drawnPinPosition"] = point
    if pin.appearance is not None:
        if not isinstance(pin.appearance, PinAppearance):
            raise ValueError("Invalid pin appearance.")
        if appearance := pin.appearance.overrides():
            definition[PIN_APPEARANCE_KEY] = appearance
    return definition


def authored_pin_definition(pin: PinDesign) -> dict:
    """@brief Render an independent terminal without assigning a model pin or PCB pad.
    @param pin Schematic-only terminal with an explicit position and stable number.
    @return A detached pin definition for the authoring preview and the component registry.
    """
    if (pin.schematic_only is not True or pin.kicad is not None or pin.model_pin_id != ""
            or pin.drawn_position is None or pin.edge_position is not None):
        raise ValueError("A schematic-only terminal requires a drawn position and no model or KiCad mapping.")
    if not isinstance(pin.pin_id, str) or not re.fullmatch(r"[\w.-]{1,100}", pin.pin_id, re.ASCII):
        raise ValueError("Symbol pin IDs must be valid and unique.")
    _text(pin.schematic_number, "Symbol pin number", PIN_NUMBER_MAX_LENGTH)
    return _apply_pin_drawing(pin, {
        "id": pin.pin_id, "label": pin.label, "electricalType": "passive", "schematicOnly": True,
        "symbolPinNumber": pin.schematic_number, "showPinNumber": True,
    })


def component_definition(design: ComponentDesign, model_definition: dict | None) -> dict:
    """@brief Build a detached registry definition for a modeled or imported symbol.

    @param design Complete design to validate.
    @param model_definition Trusted model or template schema, or None for a schematic and PCB symbol from KiCad.
    @return Definition with renderer metadata and a model binding when execution is available.
    """
    if not isinstance(design.kind, str) or not _KIND.fullmatch(design.kind) or _DEVICE.fullmatch(design.kind):
        raise ValueError("Component ID must start with a lowercase letter and use at most 64 lowercase letters, digits, hyphens or underscores.")
    _text(design.name, "Component name", 80)
    _text(design.category, "Category", 40)
    _text(design.description, "Description", 500, empty=True)
    if not isinstance(design.designator_prefix, str):
        raise ValueError("Designator prefix must be text.")
    explicit_prefix = normalize_designator_prefix(design.designator_prefix) if design.designator_prefix else ""
    if type(design.width) is not int or not SYMBOL_DIMENSION_MIN <= design.width <= SYMBOL_DIMENSION_MAX:
        raise ValueError(f"Symbol width must be {SYMBOL_DIMENSION_MIN}..{SYMBOL_DIMENSION_MAX}.")
    if type(design.height) is not int or (
        design.height != 0 and not SYMBOL_DIMENSION_MIN <= design.height <= SYMBOL_DIMENSION_MAX
    ):
        raise ValueError(f"Symbol height must be zero (automatic) or {SYMBOL_DIMENSION_MIN}..{SYMBOL_DIMENSION_MAX}.")
    if not isinstance(design.body_color, str) or not _COLOR.fullmatch(design.body_color):
        raise ValueError("Body color must be in #RRGGBB notation.")
    if design.shape not in ("rounded", "rectangle", "none"):
        raise ValueError("Choose a rounded, rectangular, or hidden symbol body.")
    symbol = {"width": design.width, "bodyColor": design.body_color, "shape": design.shape}
    if type(design.body_pin_layout) is not bool:
        raise ValueError("Body pin layout must be boolean.")
    if design.body_pin_layout:
        symbol["bodyPinLayout"] = True
    if type(design.replace_model_glyph) is not bool:
        raise ValueError("Model glyph replacement must be boolean.")
    if design.replace_model_glyph:
        symbol["replaceModelGlyph"] = True
    if (body_bounds := normalize_symbol_body(design.body_bounds)) is not None:
        symbol["bodyBounds"] = body_bounds
    if (origin := normalize_symbol_origin(design.drawing_origin)) is not None:
        symbol["drawingOrigin"] = origin
    if design.height:
        symbol["height"] = design.height
    artwork = encode_symbol_artwork(design.artwork)
    if artwork:
        symbol["artwork"] = artwork
    for attribute, (key, default, label) in _SYMBOL_APPEARANCE.items():
        value = getattr(design, attribute)
        if isinstance(default, str):
            if not isinstance(value, str) or (value and not _COLOR.fullmatch(value)):
                raise ValueError(f"{label} must use #RRGGBB or be empty for the default color.")
        else:
            minimum, maximum = (LEAD_LENGTH_MIN, LEAD_LENGTH_MAX) if key == "leadLength" else (0.5, 8)
            if type(value) not in (int, float) or not minimum <= value <= maximum:
                raise ValueError(f"{label} must be {minimum:g}..{maximum:g}.")
        if value != default:
            symbol[key] = value

    imported = model_definition is None
    if imported and (design.model != "" or design.properties != {}):
        raise ValueError("An imported KiCad symbol cannot supply simulation properties.")
    model_pins = {} if imported else {pin["id"]: pin for pin in model_definition["pins"]}
    if not isinstance(design.pins, tuple) or len(design.pins) > SYMBOL_PIN_LIMIT:
        raise ValueError(f"A symbol can contain up to {SYMBOL_PIN_LIMIT} pins.")
    pins, seen, model_groups = [], set(), {}
    for pin in design.pins:
        if (not isinstance(pin, PinDesign) or not isinstance(pin.pin_id, str)
                or not re.fullmatch(r"[\w.-]{1,100}", pin.pin_id, re.ASCII) or pin.pin_id in seen):
            raise ValueError("Symbol pin IDs must be valid and unique.")
        seen.add(pin.pin_id)
        if type(pin.schematic_only) is not bool:
            raise ValueError("Schematic-only pin participation must be boolean.")
        if pin.schematic_only:
            pins.append(authored_pin_definition(pin))
            continue
        if pin.schematic_number != "":
            raise ValueError("Only a schematic-only terminal can have a schematic pin number.")
        target = pin.model_pin_id or pin.pin_id
        if not isinstance(pin.model_pin_id, str) or (pin.model_pin_id and (imported or pin.kicad is None)):
            raise ValueError("Only a modeled KiCad terminal can redirect a model pin.")
        if not imported and target not in model_pins:
            raise ValueError("Every terminal must use a pin from the selected model.")
        native_pin = {} if imported else deepcopy(model_pins[target])
        if imported or pin.kicad is not None:
            presentation = _kicad_pin_definition(pin)
            if not imported:
                # A drawing import may move a terminal but never changes its electrical type.
                presentation.pop("electricalType")
            native_pin.update(presentation)
        if not imported:
            native_pin["id"] = pin.pin_id
            model_groups.setdefault(target, []).append(pin.pin_id)
            if target != pin.pin_id:
                native_pin["enginePinId"] = target
        pins.append(_apply_pin_drawing(pin, native_pin))
    numbers = {number.casefold() for pin in pins if pin.get("schematicOnly") is not True
               for number in pin.get("padNumbers", (pin.get("padNumber", pin["id"]),))}
    for pin in pins:
        if pin.get("schematicOnly") is True:
            number = pin["symbolPinNumber"].casefold()
            if number in numbers:
                raise ValueError(f"Symbol pin number {pin['symbolPinNumber']} is already in use.")
            numbers.add(number)
    if imported or any(pin.kicad is not None or pin.edge_position is not None or pin.drawn_position is not None
                       for pin in design.pins):
        _check_pin_positions(design, pins)
    if not imported and model_groups.keys() != model_pins.keys():
        raise ValueError("The design must include every model pin.")

    result = {
        "kind": design.kind,
        "name": design.name,
        "description": design.description,
        "category": design.category,
        "pins": pins,
        "symbol": symbol,
        "designatorPrefix": explicit_prefix or design.kicad_reference or designator_prefix(
            model_definition or {"kind": design.kind, "category": design.category}),
    }
    if imported or any(pin.kicad is not None for pin in design.pins):
        _text(design.kicad_footprint, "KiCad footprint", 512, empty=True)
        if not isinstance(design.kicad_origin, str) or not re.fullmatch(r"(?:[0-9a-f]{64})?", design.kicad_origin):
            raise ValueError("Invalid KiCad library source identity.")
        pad_numbers = [number for pin in pins for number in pin.get("padNumbers", ())]
        if len(set(pad_numbers)) != len(pad_numbers):
            raise ValueError("Imported KiCad pin numbers must be unique.")
        if type(design.kicad_on_board) is not bool:
            raise ValueError("KiCad board eligibility must be boolean.")
        if not isinstance(design.kicad_reference, str) or not re.fullmatch(r"[A-Z]{0,8}", design.kicad_reference):
            raise ValueError("The KiCad reference prefix must contain up to eight letters.")
        result.update(kicadFootprint=design.kicad_footprint, kicadReference=design.kicad_reference,
                      kicadOnBoard=design.kicad_on_board)
    elif design.kicad_footprint or design.kicad_reference or design.kicad_origin or design.kicad_on_board is not True:
        raise ValueError("KiCad source metadata requires an imported symbol.")
    if imported:
        return {**result, "schematicOnly": True, "defaultProperties": {}}
    if any(pin.model_pin_id for pin in design.pins):
        ties = [group for group in model_groups.values() if len(group) > 1]
        for existing in model_definition.get("internalNets", ()):
            targets = existing.get("pinIds", ()) if isinstance(existing, dict) else existing
            ties.append([pin for target in targets for pin in model_groups[target]])
        if ties:
            result["internalNets"] = ties
    engine = model_definition.get("engineKind", design.model)
    return {**deepcopy(model_definition), **result, "engineKind": engine,
            "defaultProperties": _typed_defaults(engine, design.properties, model_definition)}
