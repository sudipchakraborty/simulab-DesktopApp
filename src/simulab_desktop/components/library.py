"""@brief Store data-only component designs and install them in a caller-owned registry."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, fields, replace
import json
import os
from pathlib import Path
import tempfile

from ..core.capacitors import CAPACITOR_VARIANT_KINDS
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
    "schematic_only", "schematic_number",
}
_PIN_APPEARANCE_FIELDS = {field.name for field in fields(PinAppearance)}
_KICAD_PIN_FIELDS = {field.name for field in fields(KiCadPinPresentation)}
# These layouts share the real modeled terminal identities, while carrying their own
# drawing dimensions, pad numbering, and carrier footprint.
_CARRIER_TEMPLATES = (N16R8_KIND, GROUPED_N16R8_KIND)
_EDITABLE_SYMBOL_ALIASES = CAPACITOR_VARIANT_KINDS | {
    "resistor-rectangle", "resistor-zigzag", "switch-spst", "switch-toggle", "relay-spdt",
}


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


def _decode_design(raw: bytes) -> tuple[ComponentDesign, bool]:
    try:
        envelope = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("Invalid component design JSON.") from error
    if not isinstance(envelope, dict) or not {"schemaVersion", "design"} <= envelope.keys() <= {
        "schemaVersion", "design", "stockOverride"
    }:
        raise ValueError("Invalid component design document.")
    if type(envelope["schemaVersion"]) is not int or envelope["schemaVersion"] != 1:
        raise ValueError("Unsupported component design schema version.")
    stock_override = envelope.get("stockOverride", False)
    if type(stock_override) is not bool:
        raise ValueError("Invalid bundled component override flag.")

    data = envelope["design"]
    if not isinstance(data, dict) or not _DESIGN_FIELDS - _OPTIONAL_APPEARANCE <= data.keys() <= _DESIGN_FIELDS:
        raise ValueError("Invalid component design fields.")
    pins = data["pins"]
    if not isinstance(pins, list) or len(pins) > 200:
        raise ValueError("Invalid component pin list.")
    design = ComponentDesign(**{
        **data,
        "pins": tuple(_decode_pin(pin) for pin in pins),
        "artwork": decode_symbol_artwork(data.get("artwork", [])),
        "body_bounds": normalize_symbol_body(data.get("body_bounds")),
        "drawing_origin": normalize_symbol_origin(data.get("drawing_origin")),
    })
    return design, stock_override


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
        catalog = registry.stock_definitions
        self._carrier_templates = {kind: definition for kind in _CARRIER_TEMPLATES
                                   if (definition := catalog.get(kind)) is not None
                                   and definition.get("engineKind") in self._models}
        presets = {f"led-{color}" for color in LED_COLORS} | {MAGNETIC_SWITCH}
        eligible = self._models.keys() | self._carrier_templates.keys() | presets | _EDITABLE_SYMBOL_ALIASES
        self._stock_templates = {kind: definition for kind, definition in catalog.items()
                                 if kind in eligible and definition.get("engineKind", kind) in self._models}
        self._designs: dict[str, ComponentDesign] = {}
        self._saved_contents: dict[str, bytes] = {}
        self._stock_overrides: set[str] = set()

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
    def bundled_catalog(self) -> dict[str, dict]:
        """@brief Return the bundled data-only definitions before applying local overrides."""
        return self._registry.stock_definitions

    def portable_design_files(self) -> dict[str, bytes]:
        """@brief Return a detached snapshot of the saved files currently installed in the catalog."""
        return {f"{kind}{_FILE_SUFFIX}": contents for kind, contents in self._saved_contents.items()}

    @contextmanager
    def portable_import(self, files: dict[str, bytes]):
        """@brief Validate incoming designs while holding the component library's write lock.
        @param files Canonical component filenames and complete document bytes.
        @return Context yielding normalized definitions for validation of linked assets.
        The caller publishes the files while the context is open. Definitions enter the
        live catalog only when publication succeeds.
        """
        if not files:
            yield {}
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        with _library_write_lock(self.directory):
            pending = []
            definitions = {}
            for name, raw in files.items():
                if len(raw) > _MAX_BYTES:
                    raise ValueError(f"Component design file '{name}' is too large.")
                design, stock_override = _decode_design(raw)
                if name != f"{design.kind}{_FILE_SUFFIX}":
                    raise ValueError("The component ID must match its library filename.")
                previous = self._saved_contents.get(design.kind)
                if previous is not None and previous != raw:
                    raise ValueError(f"Component '{design.kind}' conflicts with a saved library design.")
                definition = self._definition(design, stock_override=stock_override)
                definition = self._registry.prepare_component_design(
                    design.kind, definition, replace=previous is not None, stock_override=stock_override,
                )
                definitions[design.kind] = definition
                if previous is None:
                    pending.append((design, definition, raw, stock_override))
            yield definitions
            for design, definition, raw, stock_override in pending:
                self._install(design, definition, raw, stock_override=stock_override)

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
    def bundled_override_kinds(self) -> frozenset[str]:
        """@brief Return the modeled stock entries eligible for a same-ID local save."""
        return frozenset(self._stock_templates)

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

    @property
    def recovery_path(self) -> Path:
        """@brief Return the local snapshot path for work without a saved library entry."""
        return self.directory / "recovery" / "symbol-draft.json"

    def save_recovery(self, design: ComponentDesign) -> None:
        """@brief Checkpoint a draft without installing it as a library component."""
        raw = (json.dumps({"schemaVersion": 1, "design": asdict(design)}, ensure_ascii=False,
                          allow_nan=False) + "\n").encode("utf-8")
        if len(raw) > _MAX_BYTES:
            raise ValueError("Component recovery draft is too large.")
        path = self.recovery_path
        path.parent.mkdir(parents=True, exist_ok=True)
        with _library_write_lock(path.parent):
            try:
                if _read_bytes(path) == raw:
                    return
            except (FileNotFoundError, ValueError):
                pass
            _write_atomic(path, raw)

    def load_recovery(self) -> ComponentDesign:
        """@brief Return the last component draft for a user-initiated recovery."""
        design, _ = _decode_design(_read_bytes(self.recovery_path))
        return design

    def _definition(self, design: ComponentDesign, *, stock_override: bool) -> dict:
        models = {**self._models, **self._carrier_templates}
        if not isinstance(design.model, str) or (design.model and design.model not in models):
            raise ValueError("Select an existing electrical model.")
        if stock_override:
            template = self._stock_templates.get(design.kind)
            if template is None:
                raise ValueError("Only a bundled editable component can be saved in place.")
            expected_model = design.kind if design.kind in models else template.get("engineKind")
            if expected_model != design.model:
                raise ValueError("The electrical model cannot change for a bundled component.")
        else:
            template = models.get(design.model)
        definition = component_definition(design, template)
        if not stock_override and design.model in self._carrier_templates:
            definition["footprintCatalogKind"] = design.model
        original = self._designs.get(design.kind)
        if original and original.model != design.model:
            raise ValueError("The electrical model cannot change for a saved component.")
        if not original and not stock_override and any(kind.casefold() == design.kind for kind in self._registry.definitions):
            raise ValueError(f"A component with ID '{design.kind}' is already registered.")
        if not design.model:
            if original and ({pin.pin_id: pin.kicad.numbers for pin in original.pins if not pin.schematic_only}
                             != {pin.pin_id: pin.kicad.numbers for pin in design.pins if not pin.schematic_only}):
                raise ValueError("An existing KiCad symbol must retain its pin IDs and numbers.")
            return definition

        # Validate against the same model rules used when opening and editing circuits.
        part = self._registry.create(design.model)
        part["properties"] = definition["defaultProperties"]
        project = {"schemaVersion": "1.4.0", "name": "Component validation", "components": [part], "wires": []}
        parse_project(json.dumps(project, allow_nan=False), self._registry)
        return definition

    def _install(self, design: ComponentDesign, definition: dict, raw: bytes, *, stock_override: bool) -> None:
        self._registry.install_component_design(design.kind, definition, replace=design.kind in self._designs,
                                                stock_override=stock_override)
        self._designs[design.kind] = deepcopy(design)
        self._saved_contents[design.kind] = raw
        if stock_override:
            self._stock_overrides.add(design.kind)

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
                design, stock_override = _decode_design(raw)
                if path.name != f"{design.kind}{_FILE_SUFFIX}":
                    raise ValueError("The component ID must match its library filename.")
                if design.kind in self._stock_overrides and not stock_override:
                    raise ValueError("The bundled component override flag is missing.")
                definition = self._definition(design, stock_override=stock_override)
                self._install(design, definition, raw, stock_override=stock_override)
            except (OSError, ValueError) as error:
                notices.append(f"Could not load {path.name}: {error}")
        return notices

    def save(self, design: ComponentDesign, *, update_stock: bool = False) -> None:
        """@brief Validate and persist the design before updating the palette registry.

        @param design New component or edited definition with the same ID and model.
        @param update_stock Explicitly save a local definition under an eligible bundled ID.
        """
        if design.designator_prefix:
            design = replace(design, designator_prefix=normalize_designator_prefix(design.designator_prefix))
        stock_override = update_stock or design.kind in self._stock_overrides
        definition = self._definition(design, stock_override=stock_override)
        self._registry.prepare_component_design(design.kind, definition, replace=design.kind in self._designs,
                                                stock_override=stock_override)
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
            if not pin["schematic_only"]:
                del pin["schematic_only"]
                del pin["schematic_number"]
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
        envelope = {"schemaVersion": 1, "design": data}
        if stock_override:
            envelope["stockOverride"] = True
        raw = (json.dumps(envelope, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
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
            self._install(design, definition, raw, stock_override=stock_override)
