"""@brief Native component definitions, property bounds and electrical branch projection."""

from datetime import datetime
import json
from pathlib import Path
import re

from .physics_parameters import ILLUMINANCE_BOUNDS, ILLUMINANCE_PROPERTY, validate_model_led_parameters
from .variants import _alloc_id


CATALOG_PATH = Path(__file__).resolve().parents[1] / "resources" / "desktop-catalog.json"
DEFINITIONS = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
RESISTOR_PRESETS = frozenset({"resistor-220", "resistor-470", "resistor-1000"})
NATIVE_KINDS = frozenset(DEFINITIONS) - RESISTOR_PRESETS
KEYPAD_KEYS = "123A456B789C*0#D"
PIEZO_PICKUP_KIND = "piezo-pickup"

_BOUNDS = {
    "temperatureC": (0, 150),
    "impedanceOhms": (1, 1000),
    "amplitude": (0, 1),
    "toneHz": (20, 20000),
    "resistanceOhms": (1e-6, 1e12),
    "wiperPercent": (0, 100),
    "knockVoltage": (0.05, 4.9),
    "accelerationXG": (-3, 3),
    "accelerationYG": (-3, 3),
    "accelerationZG": (-3, 3),
    "distanceCm": (3, 300),
    ILLUMINANCE_PROPERTY: ILLUMINANCE_BOUNDS,
}


def canonical_keys(keys: str) -> str:
    """@brief Accept the visible key labels and remove duplicate closed contacts."""
    if not isinstance(keys, str):
        raise ValueError("Keys must use 0–9, A–D, * or #.")
    keys = keys.upper().replace(" ", "").replace(",", "")
    if len(keys) > 16 or any(key not in KEYPAD_KEYS for key in keys):
        raise ValueError("Keys must use 0–9, A–D, * or #.")
    return "".join(dict.fromkeys(keys))


def validate_native_properties(kind: str, properties: dict) -> None:
    """@brief Fill missing model defaults and validate native component parameters."""
    definition = DEFINITIONS[kind]
    for field, default in definition["defaultProperties"].items():
        value = properties.setdefault(field, default)
        if field in _BOUNDS:
            minimum, maximum = (-40, 125) if kind == "tmp36" and field == "temperatureC" else _BOUNDS[field]
            if kind == "memsic-2125" and field.startswith("acceleration"):
                minimum, maximum = -2, 2
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not minimum <= value <= maximum:
                raise ValueError(f"{field} must be between {minimum:g} and {maximum:g}.")
        elif field == "keys":
            properties[field] = canonical_keys(value)
        elif field == "epoch":
            if not isinstance(value, str) or not re.fullmatch(r"20\d\d-\d\d-\d\dT\d\d:\d\d:\d\dZ", value):
                raise ValueError("RTC epoch must use UTC YYYY-MM-DDTHH:MM:SSZ in 2000–2099.")
            datetime.fromisoformat(value[:-1] + "+00:00")
    validate_model_led_parameters(properties, definition, kind=kind)


def add_native_electrical_branches(project: dict) -> None:
    """@brief Project pull-ups and loads onto the existing circuit solver using resistors."""
    parts, wires = project["components"], project["wires"]
    additions = [part for part in parts if part["kind"] in {"pcf8574t", "speaker", "potentiometer", "opto-4n35"}]
    if not additions:
        return
    part_id = _alloc_id("native-branch", {part["id"] for part in parts})
    wire_id = _alloc_id("native-link", {wire["id"] for wire in wires})
    bound_pins = {(wire[end]["componentId"], wire[end]["pinId"]) for wire in wires for end in ("from", "to")}

    def resistor(part, first, second, ohms, *, load=False, wiper_end=None):
        identity = part_id()
        properties = {"resistanceOhms": ohms}
        if load:
            properties["nativeLoadOwner"] = part["id"]
        if wiper_end is not None:
            properties.update(nativeWiperOwner=part["id"], nativeWiperEnd=wiper_end)
        parts.append({**part, "id": identity, "kind": "resistor", "properties": properties})
        for number, pin in enumerate((first, second), 1):
            wires.append({"id": wire_id(), "from": {"componentId": identity, "pinId": str(number)},
                          "to": {"componentId": part["id"], "pinId": pin}, "color": "#606060", "label": ""})

    for part in additions:
        if part["kind"] == "potentiometer":
            total = part["properties"]["resistanceOhms"]
            fraction = part["properties"]["wiperPercent"] / 100
            resistor(part, "1", "2", max(1e-6, total * fraction), wiper_end=1)
            resistor(part, "2", "3", max(1e-6, total * (1 - fraction)), wiper_end=3)
        elif part["kind"] == "speaker":
            if all((part["id"], pin) in bound_pins for pin in ("POS", "NEG")):
                resistor(part, "POS", "NEG", part["properties"]["impedanceOhms"], load=True)
        elif part["kind"] == "opto-4n35":
            if all((part["id"], pin) in bound_pins for pin in ("A", "K")):
                # The optocoupler uses this equivalent LED load for its switching threshold.
                resistor(part, "A", "K", 100)
        else:
            for pin in (f"P{index}" for index in range(8)):
                if (part["id"], pin) in bound_pins:
                    resistor(part, pin, "VCC", 100_000)
    if len(parts) > 1_000 or len(wires) > 5_000:
        raise ValueError("Native pull-ups or loads exceed the circuit engine size limits.")
