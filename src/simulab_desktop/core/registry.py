"""@brief Parameter-initialized component definitions and explicitly loaded plugins."""
from __future__ import annotations

from copy import deepcopy
import importlib.util
import json
import math
from pathlib import Path
import re
import sys
from typing import Iterable
from uuid import uuid4

from .capacitors import CAPACITOR_MODEL, capacitor_aliases
from .inline_tools import VOLTAGE_PROBE_KIND, inline_tool_definitions, project_inline_tools
from .native_parts import DEFINITIONS, NATIVE_KINDS, RESISTOR_PRESETS, add_native_electrical_branches
from .physics_parameters import LED_DEFAULTS
from .ports import flatten_named_ports, port_definitions
from .sheets import flatten_sheet_positions
from .simulation_exclusion import EXCLUDE_FROM_SIMULATION, simulation_circuit
from .variants import VARIANT_CATEGORIES, portable_variants, project_runtime_variants, variant_definitions


RESOURCES = Path(__file__).resolve().parents[1] / "resources"


class ComponentRegistry:
    """@brief Own independent catalogue data; executable plugins are explicitly trusted inputs.

    @param catalogue_path JSON mapping portable kind IDs to component definitions.
    """

    def __init__(self, catalogue_path: str | Path, *, additional_definitions: dict | None = None):
        self.catalogue_path = Path(catalogue_path)
        raw = json.loads(self.catalogue_path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict) or not raw:
            raise ValueError("Component catalogue must be a nonempty object")
        self._definitions: dict[str, dict] = {}
        for kind, definition in raw.items():
            self.register(kind, definition)
        for kind, definition in (additional_definitions or {}).items():
            self.register(kind, definition)
        self._builtins = frozenset(self._definitions)
        self._stock_definitions = deepcopy(self._definitions)
        self._editable_definitions: set[str] = set()
        self.loaded_plugins: list[str] = []

    @property
    def definitions(self) -> dict[str, dict]:
        """@brief Return isolated definitions so one UI cannot mutate another host's registry."""
        return deepcopy(self._definitions)

    @property
    def builtin_definitions(self) -> dict[str, dict]:
        """@brief Return detached definitions for original bundled model kinds."""
        return {kind: deepcopy(definition) for kind, definition in self._stock_definitions.items() if kind in self._builtins}

    @property
    def stock_definitions(self) -> dict[str, dict]:
        """@brief Return original catalog entries including bundled layouts and presets."""
        return deepcopy(self._stock_definitions)

    def register(self, kind: str, definition: dict) -> None:
        """@brief Register one independent definition; duplicate kinds never silently override.

        @param kind Stable plugin type used in saved documents.
        @param definition Pins/defaults and optional upstream engineKind model alias.
        """
        if isinstance(kind, str) and kind in self._definitions:
            raise ValueError(f"Component kind already registered: {kind}")
        self._definitions[kind] = self._prepare_definition(kind, definition)

    def install_component_design(self, kind: str, definition: dict, *, replace: bool = False,
                                 stock_override: bool = False) -> None:
        """@brief Register a data-only editor design or replace an editor-owned definition.

        @param kind Stable component type used in saved projects.
        @param definition Validated editor definition for a modeled or schematic/PCB-only component.
        @param replace Allow replacement only for a previously registered editor definition.
        @param stock_override Require the original bundled definition's electrical and pad identity.
        """
        self._definitions[kind] = self.prepare_component_design(kind, definition, replace=replace,
                                                                stock_override=stock_override)
        self._editable_definitions.add(kind)

    def prepare_component_design(self, kind: str, definition: dict, *, replace: bool = False,
                                 stock_override: bool = False) -> dict:
        """@brief Validate a detached editor definition before writing its library file.
        @param kind Target catalog ID.
        @param definition Candidate instance and pin metadata.
        @param replace Whether this library already owns the installed editor definition.
        @param stock_override Require a compatible definition for a bundled catalog ID.
        @return Validated definition independent of the installed catalog.
        """
        item = self._prepare_definition(kind, definition)
        model = item.get("engineKind")
        if stock_override:
            stock = self._stock_definitions.get(kind)
            if stock is None or kind == "junction" or kind not in self._definitions:
                raise ValueError(f"Component '{kind}' is not a bundled model that can be updated.")
            expected = stock.get("engineKind", kind)
            if item.get("engineKind", kind) != expected or expected not in self._builtins or item.get("schematicOnly"):
                raise ValueError("The electrical model cannot change for a bundled component.")
            if _model_pin_bindings(item) != _model_pin_bindings(stock):
                raise ValueError("A bundled component must keep its original pin IDs and PCB pad mappings.")
            if kind in self._editable_definitions and not replace:
                raise ValueError(f"Component kind already registered: {kind}")
            if "engineKind" not in stock:
                item.pop("engineKind", None)
            return item
        if item.get("schematicOnly") is True:
            if model is not None or item["defaultProperties"] or not isinstance(item.get("symbol"), dict):
                raise ValueError(f"Invalid schematic-only definition for '{kind}'.")
        else:
            if not isinstance(model, str) or model not in self._builtins or model == "junction":
                raise ValueError(f"Unknown electrical model for component '{kind}'.")
            model_pins = {pin["id"]: pin["electricalType"] for pin in self._stock_definitions[model]["pins"]}
            targets = [(pin.get("enginePinId", pin["id"]), pin["electricalType"]) for pin in item["pins"]
                       if pin.get("schematicOnly") is not True]
            if (any(not isinstance(target, str) or model_pins.get(target) != electrical_type
                    for target, electrical_type in targets) or {target for target, _ in targets} != model_pins.keys()):
                raise ValueError(f"Pins for component '{kind}' do not match its electrical model.")
        if kind in self._definitions:
            if not replace or kind not in self._editable_definitions or kind in self._stock_definitions:
                raise ValueError(f"Component kind already registered: {kind}")
            previous = self._definitions[kind]
            if previous.get("engineKind") != model or previous.get("schematicOnly") != item.get("schematicOnly"):
                raise ValueError("The electrical model cannot change for a saved component.")
        return item

    @staticmethod
    def _prepare_definition(kind: str, definition: dict) -> dict:
        if not isinstance(kind, str) or not re.fullmatch(r"[\w.-]{1,100}", kind, re.ASCII):
            raise ValueError("Invalid component kind identifier")
        if not isinstance(definition, dict):
            raise ValueError(f"Invalid definition for {kind}")
        pins = definition.get("pins")
        if not isinstance(pins, list) or len(pins) > 200:
            raise ValueError(f"Invalid pins for {kind}")
        seen = set()
        for pin in pins:
            if not isinstance(pin, dict) or not isinstance(pin.get("id"), str) or not re.fullmatch(r"[\w.-]{1,100}", pin["id"], re.ASCII):
                raise ValueError(f"Invalid pin identifier for {kind}")
            if pin["id"] in seen:
                raise ValueError(f"Duplicate pin identifier for {kind}")
            if "schematicOnly" in pin and type(pin["schematicOnly"]) is not bool:
                raise ValueError(f"Invalid schematic-only pin flag for {kind}")
            if pin.get("schematicOnly") is True and (
                {"enginePinId", "padNumber", "padNumbers"} & pin.keys()
                or pin.get("electricalType", "passive") != "passive"
            ):
                raise ValueError(f"A schematic-only pin cannot supply a model or pad mapping for {kind}")
            seen.add(pin["id"])
        defaults = definition.get("defaultProperties", {})
        if not isinstance(defaults, dict):
            raise ValueError(f"Invalid default properties for {kind}")
        from .designators import designator_prefix

        item = deepcopy(definition)
        item.setdefault("name", kind)
        item.setdefault("description", "")
        item.setdefault("category", "Module")
        if prefix := designator_prefix({**item, "kind": kind}):
            item["designatorPrefix"] = prefix
        item["defaultProperties"] = deepcopy(defaults)
        for pin in item["pins"]:
            pin.setdefault("label", pin["id"])
            pin.setdefault("electricalType", "passive")
        return item

    def get(self, kind: str) -> dict:
        """@brief Return a definition copy or report a missing local component."""
        if kind not in self._definitions:
            raise ValueError(f"Unknown component kind '{kind}'; add its component design or plugin to the local catalog")
        return deepcopy(self._definitions[kind])

    def pins(self, kind: str) -> list[dict]:
        """@brief Return all schematic terminals for a registered kind."""
        return self.get(kind)["pins"]

    def category(self, kind: str) -> str:
        """@brief Return the host-independent palette category."""
        return self.get(kind)["category"]

    def create(self, kind: str, x: float = 0, y: float = 0) -> dict:
        """@brief Instantiate fresh identity and copied defaults at bounded scene coordinates."""
        definition = self.get(kind)
        for coordinate in (x, y):
            if isinstance(coordinate, bool) or not isinstance(coordinate, (int, float)) or abs(coordinate) > 100000 or not math.isfinite(coordinate):
                raise ValueError("Component coordinate must be finite and within +/-100000")
        return {"id": str(uuid4()), "kind": kind, "label": definition["name"],
                "position": {"x": x, "y": y}, "rotation": 0,
                "properties": deepcopy(definition["defaultProperties"])}

    def load_plugins(self, paths: Iterable[str | Path]) -> list[str]:
        """@brief Execute explicit local .py plugins exporting register(registry).

        @param paths Files or directories; a directory loads its immediate .py children.
        @return Loaded absolute paths. Failed plugin registrations roll back atomically.
        """
        loaded = []
        for supplied in paths:
            path = Path(supplied).expanduser().resolve()
            if not path.exists():
                raise ValueError(f"Plugin path does not exist: {path}")
            files = sorted(path.glob("*.py")) if path.is_dir() else [path]
            for file in files:
                if file.name.startswith("_"):
                    continue
                if file.suffix.lower() != ".py":
                    raise ValueError(f"Component plugin must be a .py file: {file}")
                if str(file) in self.loaded_plugins:
                    continue
                spec = importlib.util.spec_from_file_location(f"simulab_component_{uuid4().hex}", file)
                if spec is None or spec.loader is None:
                    raise ValueError(f"Cannot load plugin: {file}")
                module = importlib.util.module_from_spec(spec)
                before = deepcopy(self._definitions)
                editable_before = set(self._editable_definitions)
                try:
                    sys.modules[spec.name] = module
                    spec.loader.exec_module(module)
                    callback = getattr(module, "register", None)
                    if not callable(callback):
                        raise ValueError("Plugin must export register(registry)")
                    callback(self)
                except Exception as error:
                    self._definitions = before
                    self._editable_definitions = editable_before
                    sys.modules.pop(spec.name, None)
                    raise ValueError(f"Plugin {file.name} failed: {error}") from error
                self.loaded_plugins.append(str(file))
                loaded.append(str(file))
        return loaded

    def browser_project(self, project: dict, *, arrange_sheets: bool = True) -> dict:
        """@brief Project native sheet and port data onto the browser's single circuit schema.

        @param project Valid circuit, which may contain multiple sheets and named ports.
        @param arrange_sheets Translate drawings side by side for visual export.
        @return Detached circuit with plain junctions and rotations snapped to browser quarter turns.
        """
        mapped, _ = self._flattened_project(project, arrange_sheets)
        project_inline_tools(mapped)
        for part in mapped["components"]:
            definition = self._definitions[part["kind"]]
            if definition.get("schematicOnly") is True or any("enginePinId" in pin for pin in definition["pins"]):
                raise ValueError(f"Browser export cannot represent the KiCad symbol '{definition['name']}'. Save a SimuLab workspace.")
            if any(pin.get("schematicOnly") is True for pin in definition["pins"]):
                raise ValueError(f"Browser export cannot represent the schematic-only pins on '{definition['name']}'. Save a SimuLab workspace.")
        portable_variants(mapped, self.get)
        for part in mapped["components"]:
            kind = self._definitions[part["kind"]].get("engineKind", part["kind"])
            if kind in NATIVE_KINDS:
                raise ValueError(f"Browser export cannot represent {self.get(kind)['name']}. Save it in a SimuLab workspace.")
            if kind in RESISTOR_PRESETS:
                part["kind"] = "resistor"
            if kind == "led":
                properties = part["properties"]
                if any(properties.get(key, value) != value for key, value in LED_DEFAULTS.items()):
                    raise ValueError("Custom LED electrical parameters require SimuLab Desktop. Save a SimuLab workspace.")
                for key in LED_DEFAULTS:
                    properties.pop(key, None)
        return mapped

    def _flattened_project(self, project: dict, arrange_sheets: bool, *, for_simulation=False) -> tuple[dict, dict[str, float]]:
        from .documents import parse_project
        from .schematic_geometry import strip_schematic_geometry

        mapped = parse_project(json.dumps(project, allow_nan=False), self)
        if for_simulation:
            mapped = simulation_circuit(mapped, self.pins)
        else:
            for component in mapped["components"]:
                component["properties"].pop(EXCLUDE_FROM_SIMULATION, None)
        strip_schematic_geometry(mapped)
        if arrange_sheets:
            flatten_sheet_positions(mapped)
        rails = flatten_named_ports(mapped)
        mapped.pop("sheets", None)
        for component in mapped["components"]:
            component.pop("sheetId", None)
            # The browser and bundled engine accept only quarter turns. Native files retain the exact angle.
            component["rotation"] = ((component["rotation"] + 45) // 90 * 90) % 360
        return mapped, rails

    def engine_project(self, project: dict) -> dict:
        """@brief Prepare physical connectivity and custom aliases for genuine upstream execution.

        @param project Validated circuit from the host, including any native layout and port data.
        @return Deep copy using upstream kinds. Missing models or incompatible pins raise ValueError.
        """
        mapped, rails = self._flattened_project(project, False, for_simulation=True)
        probes = project_inline_tools(mapped)
        project_runtime_variants(mapped)
        if rails:
            mapped.setdefault("desktopDevices", []).extend(
                {"id": identity, "kind": "named-power-rail", "voltage": voltage} for identity, voltage in rails.items()
            )
        if probes:
            mapped.setdefault("desktopDevices", []).extend(
                {"id": identity, "kind": VOLTAGE_PROBE_KIND} for identity in probes
            )
        pin_aliases = {}
        for component in mapped["components"]:
            kind = component["kind"]
            if kind in self._builtins:
                if kind in RESISTOR_PRESETS:
                    component["kind"] = "resistor"
                continue
            definition = self._definitions[kind]
            if definition.get("schematicOnly") is True:
                raise ValueError(f"'{definition['name']}' is a KiCad symbol for schematic and PCB design and has no simulation model.")
            alias = definition.get("engineKind")
            if not isinstance(alias, str) or alias not in self._builtins:
                raise ValueError(f"Component '{kind}' has no supported execution model; configure engineKind")
            pin_map = {p["id"]: p.get("enginePinId", p["id"]) for p in definition["pins"]
                       if p.get("schematicOnly") is not True}
            model_pins = {p["id"] for p in self._stock_definitions[alias]["pins"]}
            if any(not isinstance(target, str) for target in pin_map.values()) or set(pin_map.values()) != model_pins:
                raise ValueError(f"Component '{kind}' pins do not match engineKind '{alias}'")
            if any(source != target for source, target in pin_map.items()):
                pin_aliases[component["id"]] = pin_map
            component["kind"] = "resistor" if alias in RESISTOR_PRESETS else alias
        if pin_aliases:
            # The model sees both module connectors as the same electrical terminal.
            # Rewriting a pair can make an explicit wire redundant in the engine graph.
            wires, seen = [], set()
            for wire in mapped["wires"]:
                for end in (wire["from"], wire["to"]):
                    pins = pin_aliases.get(end["componentId"])
                    if pins is not None:
                        end["pinId"] = pins[end["pinId"]]
                endpoints = frozenset((end["componentId"], end["pinId"]) for end in (wire["from"], wire["to"]))
                if len(endpoints) == 2 and endpoints not in seen:
                    seen.add(endpoints)
                    wires.append(wire)
            mapped["wires"] = wires
        add_native_electrical_branches(mapped)
        mapped["schemaVersion"] = "1.4.0"
        return mapped


def _model_pin_bindings(definition: dict) -> dict:
    return {pin["id"]: (pin["electricalType"], pin.get("enginePinId", pin["id"]),
                        tuple(pin.get("padNumbers", (pin.get("padNumber", pin["id"]),))))
            for pin in definition["pins"] if pin.get("schematicOnly") is not True}


def create_registry(plugin_paths: Iterable[str | Path] = ()) -> ComponentRegistry:
    """@brief Load installed resources and caller-selected plugins; no project-root assumptions."""
    from ..components.zs042 import DS3231_MODULE_KIND, ds3231_module_definition

    registry = ComponentRegistry(RESOURCES / "catalog.json", additional_definitions=DEFINITIONS)
    registry.register(DS3231_MODULE_KIND, ds3231_module_definition(registry.get("ds3231")))
    registry._definitions["led"]["defaultProperties"].update(LED_DEFAULTS)
    registry._definitions["dc-motor"]["defaultProperties"]["windingInductanceH"] = 0
    nano = registry._definitions["nano"]
    nano["description"] = "ATmega328P at 16 MHz with eight ADC inputs. A6 and A7 are analog inputs only."
    for pin in nano["pins"]:
        if pin["id"] in {"A6", "A7"}:
            pin["electricalType"] = "analog-input"
    for kind, category in VARIANT_CATEGORIES.items():
        registry._definitions[kind]["category"] = category
    for kind, definition in variant_definitions(registry.get).items():
        registry.register(kind, definition)
    for kind, definition in capacitor_aliases(registry.get(CAPACITOR_MODEL)).items():
        registry.register(kind, definition)
    for kind, definition in port_definitions().items():
        registry.register(kind, definition)
    for kind, definition in inline_tool_definitions().items():
        registry.register(kind, definition)
    registry._stock_definitions = deepcopy(registry._definitions)
    registry.load_plugins(plugin_paths)
    return registry
