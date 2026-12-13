"""@brief Store data-only component designs and install them in a caller-owned registry."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, fields, replace
import json
import os
from pathlib import Path
import tempfile

from ..core.documents import parse_project
from ..core.designators import normalize_designator_prefix
from ..core.registry import ComponentRegistry
from ..core.variants import GROUPED_N16R8_KIND, LED_COLORS, MAGNETIC_SWITCH, N16R8_KIND
from .artwork import decode_symbol_artwork, normalize_symbol_body
from .design import ComponentDesign, KiCadPinPresentation, PinAppearance, PinDesign, component_definition, normalize_symbol_origin


_FILE_SUFFIX = ".simulab-component.json"
_MAX_BYTES = 128_000
_DESIGN_FIELDS = {field.name for field in fields(ComponentDesign)}
_OPTIONAL_APPEARANCE = {
    "outline_color", "lead_color", "text_color", "outline_width", "lead_width", "lead_length", "height", "artwork",
    "kicad_footprint", "kicad_reference", "kicad_on_board", "kicad_origin", "body_bounds", "replace_model_glyph",
    "designator_prefix", "body_outline_color", "drawing_origin", "body_pin_layout",
}
_PIN_FIELDS = {field.name for field in fields(PinDesign)}
_REQUIRED_PIN_FIELDS = _PIN_FIELDS - {
    "edge_position", "kicad", "model_pin_id", "lead_length", "drawn_position", "appearance",
}
_PIN_APPEARANCE_FIELDS = {field.name for field in fields(PinAppearance)}
_KICAD_PIN_FIELDS = {field.name for field in fields(KiCadPinPresentation)}
# These layouts share the real modeled terminal identities, while carrying their own
# drawing dimensions, pad numbering, and carrier footprint.
_CARRIER_TEMPLATES = (N16R8_KIND, GROUPED_N16R8_KIND)


def _read_bytes(path: Path) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError("Component design file is too large.")
    return raw


def _decode_pin(pin: dict) -> PinDesign:
    if not isinstance(pin, dict) or not (_REQUIRED_PIN_FIELDS <= pin.keys() <= _PIN_FIELDS):
        raise ValueError("Invalid component pin fields.")
    if (position := pin.get("drawn_position")) is not None:
        if not isinstance(position, list):
            raise ValueError("A drawn pin position must be a coordinate pair.")
        pin = {**pin, "drawn_position": tuple(position)}
    if (appearance := pin.get("appearance")) is not None:
        if not isinstance(appearance, dict) or not appearance.keys() <= _PIN_APPEARANCE_FIELDS:
            raise ValueError("Invalid pin appearance fields.")
        pin = {**pin, "appearance": PinAppearance(**appearance)}
    imported = pin.get("kicad")
    if imported is None:
        return PinDesign(**pin)
    if not isinstance(imported, dict) or imported.keys() != _KICAD_PIN_FIELDS:
        raise ValueError("Invalid KiCad pin metadata.")
    numbers = imported["numbers"]
    if not isinstance(numbers, list):
        raise ValueError("KiCad pin numbers must be a list.")
    positions = {}
    for field in ("point", "inner_point"):
        point = imported[field]
        if point is not None and not isinstance(point, list):
            raise ValueError("KiCad pin points must be coordinate pairs.")
        positions[field] = None if point is None else tuple(point)
    return PinDesign(**{**pin, "kicad": KiCadPinPresentation(**{**imported, "numbers": tuple(numbers), **positions})})


def _decode_design(raw: bytes) -> ComponentDesign:
    try:
        envelope = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("Invalid component design JSON.") from error
    if not isinstance(envelope, dict) or set(envelope) != {"schemaVersion", "design"}:
        raise ValueError("Invalid component design document.")
    if type(envelope["schemaVersion"]) is not int or envelope["schemaVersion"] != 1:
        raise ValueError("Unsupported component design schema version.")

    data = envelope["design"]
    if not isinstance(data, dict) or not _DESIGN_FIELDS - _OPTIONAL_APPEARANCE <= data.keys() <= _DESIGN_FIELDS:
        raise ValueError("Invalid component design fields.")
    pins = data["pins"]
    if not isinstance(pins, list) or len(pins) > 200:
        raise ValueError("Invalid component pin list.")
    return ComponentDesign(**{
        **data,
        "pins": tuple(_decode_pin(pin) for pin in pins),
        "artwork": decode_symbol_artwork(data.get("artwork", [])),
        "body_bounds": normalize_symbol_body(data.get("body_bounds")),
        "drawing_origin": normalize_symbol_origin(data.get("drawing_origin")),
    })


def _write_atomic(path: Path, contents: bytes) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@contextmanager
def _library_write_lock(directory: Path):
    """Block concurrent writes without leaving a stale lock after process exit."""
    with (directory / ".write.lock").open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError("Another editor is saving to this component library. Try again.") from error
        yield


class ComponentLibrary:
    """@brief Versioned local library with explicit paths and no GUI dependencies.

    @param directory Directory for editor-authored component files.
    @param registry Host registry into which validated definitions are loaded.
    """

    def __init__(self, directory: str | Path, registry: ComponentRegistry):
        self.directory = Path(directory)
        self._registry = registry
        self._models = {kind: definition for kind, definition in registry.builtin_definitions.items() if kind != "junction"}
        catalog = registry.definitions
        self._carrier_templates = {kind: definition for kind in _CARRIER_TEMPLATES
                                   if (definition := catalog.get(kind)) is not None
                                   and definition.get("engineKind") in self._models}
        self._designs: dict[str, ComponentDesign] = {}
        self._saved_contents: dict[str, bytes] = {}

    @property
    def models(self) -> dict[str, dict]:
        """@brief Return detached electrical templates available to component authors."""
        return deepcopy(self._models)

    @property
    def authoring_models(self) -> dict[str, dict]:
        """@brief Include verified alternate layouts backed by a trusted base model.
        @return Detached models and template layouts for authoring local copies.
        """
        return deepcopy({**self._models, **self._carrier_templates})

    @property
    def catalog(self) -> dict[str, dict]:
        """@brief Return the current host catalog, including variants, plugins, and local designs.
        @return Detached definitions with the same IDs used for schematic placement.
        """
        return self._registry.definitions

    @property
    def led_presets(self) -> dict[str, dict]:
        """@brief Return the available desktop LED templates with their modeled light colors."""
        candidates = self._registry.definitions
        return {kind: candidates[kind] for color in LED_COLORS if (kind := f"led-{color}") in candidates}

    @property
    def stock_presets(self) -> dict[str, dict]:
        """@brief Return stock variants with their own editable symbol or footprint selection."""
        presets = self.led_presets
        if reed := self._registry.definitions.get(MAGNETIC_SWITCH):
            presets[MAGNETIC_SWITCH] = reed
        return presets

    @property
    def designs(self) -> dict[str, ComponentDesign]:
        """@brief Return detached local designs that are active in the registry."""
        return deepcopy(self._designs)

    @property
    def registered_kinds(self) -> tuple[str, ...]:
        """@brief Return IDs currently in use by library files, built-ins and plugins."""
        return tuple(self._registry.definitions)

    def available_kind(self, base: str) -> str:
        """@brief Choose a draft ID that is unused by the current catalog.
        @param base Valid component ID from which to derive a new ID.
        @return A fresh base ID or one with an incrementing numeric suffix.
        """
        occupied = {kind.casefold() for kind in self._registry.definitions}
        kind, suffix = base, 2
        while kind.casefold() in occupied or (self.directory / f"{kind}{_FILE_SUFFIX}").exists():
            number = f"-{suffix}"
            kind = base[:64 - len(number)].rstrip("-") + number
            suffix += 1
        return kind

    def _definition(self, design: ComponentDesign) -> dict:
        models = {**self._models, **self._carrier_templates}
        if not isinstance(design.model, str) or (design.model and design.model not in models):
            raise ValueError("Select an existing electrical model.")
        definition = component_definition(design, models.get(design.model))
        if design.model in self._carrier_templates:
            definition["footprintCatalogKind"] = design.model
        original = self._designs.get(design.kind)
        if original and original.model != design.model:
            raise ValueError("The electrical model cannot change for a saved component.")
        if not original and any(kind.casefold() == design.kind for kind in self._registry.definitions):
            raise ValueError(f"A component with ID '{design.kind}' is already registered.")
        if not design.model:
            if original and ({pin.pin_id: pin.kicad.numbers for pin in original.pins}
                             != {pin.pin_id: pin.kicad.numbers for pin in design.pins}):
                raise ValueError("An existing KiCad symbol must retain its pin IDs and numbers.")
            return definition

        # Validate against the same model rules used when opening and editing circuits.
        part = self._registry.create(design.model)
        part["properties"] = definition["defaultProperties"]
        project = {"schemaVersion": "1.4.0", "name": "Component validation", "components": [part], "wires": []}
        parse_project(json.dumps(project, allow_nan=False), self._registry)
        return definition

    def _install(self, design: ComponentDesign, definition: dict, raw: bytes) -> None:
        self._registry.install_component_design(design.kind, definition, replace=design.kind in self._designs)
        self._designs[design.kind] = deepcopy(design)
        self._saved_contents[design.kind] = raw

    def load(self) -> list[str]:
        """@brief Load editor definitions before opening workspaces that reference them.

        @return Messages for invalid files. Other designs remain available.
        """
        try:
            paths = sorted(self.directory.glob("*" + _FILE_SUFFIX))
        except OSError as error:
            return [f"Could not read component library: {error}"]
        notices = []
        for path in paths:
            try:
                raw = _read_bytes(path)
                design = _decode_design(raw)
                if path.name != f"{design.kind}{_FILE_SUFFIX}":
                    raise ValueError("The component ID must match its library filename.")
                self._install(design, self._definition(design), raw)
            except (OSError, ValueError) as error:
                notices.append(f"Could not load {path.name}: {error}")
        return notices

    def save(self, design: ComponentDesign) -> None:
        """@brief Validate and persist the design before updating the palette registry.

        @param design New component or edited definition with the same ID and model.
        """
        if design.designator_prefix:
            design = replace(design, designator_prefix=normalize_designator_prefix(design.designator_prefix))
        definition = self._definition(design)
        data = asdict(design)
        for pin, design_pin in zip(data["pins"], design.pins):
            if pin["edge_position"] is None:
                del pin["edge_position"]
            if pin["kicad"] is None:
                del pin["kicad"]
            if not pin["model_pin_id"]:
                del pin["model_pin_id"]
            if pin["lead_length"] is None:
                del pin["lead_length"]
            if pin["drawn_position"] is None:
                del pin["drawn_position"]
            appearance = design_pin.appearance.overrides() if design_pin.appearance is not None else {}
            if appearance:
                pin["appearance"] = appearance
            else:
                del pin["appearance"]
        for field in ("kicad_footprint", "kicad_reference", "kicad_origin", "designator_prefix", "body_outline_color",
                      "body_pin_layout"):
            if not data[field]:
                del data[field]
        if data["kicad_on_board"]:
            del data["kicad_on_board"]
        if not data["replace_model_glyph"]:
            del data["replace_model_glyph"]
        if (body_bounds := normalize_symbol_body(design.body_bounds)) is None:
            del data["body_bounds"]
        else:
            data["body_bounds"] = body_bounds
        symbol = definition["symbol"]
        if "drawingOrigin" in symbol:
            data["drawing_origin"] = symbol["drawingOrigin"]
        else:
            del data["drawing_origin"]
        for field in ("height", "artwork"):
            if field in symbol:
                data[field] = symbol[field]
            else:
                data.pop(field)
        raw = (json.dumps({"schemaVersion": 1, "design": data}, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
        if len(raw) > _MAX_BYTES:
            raise ValueError("Component design is too large.")

        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{design.kind}{_FILE_SUFFIX}"
        with _library_write_lock(self.directory):
            previous = self._saved_contents.get(design.kind)
            try:
                current = _read_bytes(path)
            except FileNotFoundError:
                current = None
            if current != previous:
                if previous is None:
                    raise ValueError(f"A component file for '{design.kind}' already exists in another editor.")
                raise ValueError(f"Component '{design.kind}' changed on disk. Reload the library before saving.")
            _write_atomic(path, raw)
            self._install(design, definition, raw)
