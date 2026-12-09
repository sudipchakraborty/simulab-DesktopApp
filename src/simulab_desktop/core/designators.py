"""@brief Project-wide schematic references independent of Qt and PCB package assignments."""

from collections import Counter
import re

from .inline_tools import VOLTAGE_PROBE_KIND
from .ports import LOGICAL_CONNECTION_KINDS


_PREFIX = re.compile(r"[A-Z]{1,8}")
_REFERENCE = re.compile(r"([A-Z]{1,8})([0-9]{1,9})")
_BY_KIND = {
    "dc-supply": "J", "test-pin": "TP", "ir-emitter": "D", "ir-detector": "D", "buzzer": "BZ",
    "led": "L", "rgb-led-common-cathode": "L", "ws2812": "L", "resistor": "R",
    "lcd1602": "DS", "lcd1604": "DS", "keypad-4x4": "SW", "speaker": "LS", "i2s-speaker": "LS",
    "i2s-microphone": "MIC", "electromagnetic-switch": "K",
}
_BY_CATEGORY = {
    "actuator": "M", "capacitors": "C", "connectors": "J", "diodes": "D", "displays": "DS",
    "inductors": "L", "instrument": "X", "instruments": "X", "leds": "L", "mechanical": "H",
    "meter": "X", "microcontroller": "U", "relays": "K", "resistors": "R", "switches": "SW",
    "transistors": "Q",
}


def normalize_designator_prefix(value: str) -> str:
    """@brief Normalize an editor prefix such as `u?` to bare uppercase letters.
    @param value Prefix with an optional unassigned question mark.
    @return A validated prefix suitable for schematic and KiCad references.
    """
    if isinstance(value, str):
        prefix = value.strip().upper().removesuffix("?")
        if _PREFIX.fullmatch(prefix):
            return prefix
    raise ValueError("Designator prefix must contain 1–8 letters, with an optional trailing question mark.")


def designator_prefix(definition: dict) -> str | None:
    """@brief Find the definition's explicit prefix or a conventional default.
    @param definition Catalog definition containing its part kind and category.
    @return A prefix, or None for a schematic connection without a part reference.
    """
    kind = definition.get("kind", "")
    if kind in LOGICAL_CONNECTION_KINDS or kind == VOLTAGE_PROBE_KIND:
        return None
    prefix = definition.get("designatorPrefix") or definition.get("kicadReference")
    if prefix:
        return normalize_designator_prefix(prefix)
    model = definition.get("engineKind", kind)
    category = definition.get("category", "").casefold()
    return _BY_KIND.get(kind) or _BY_KIND.get(model) or _BY_CATEGORY.get(category, "U")


def _reference_parts(value):
    if isinstance(value, str) and (match := _REFERENCE.fullmatch(value.strip().upper())):
        prefix, digits = match.groups()
        if int(digits):
            return prefix, int(digits)
    return None


def valid_designator(value) -> bool:
    """@brief Check whether a value names an annotated component such as L12."""
    return _reference_parts(value) is not None


def _component_prefix(component, registry):
    kind = component["kind"]
    return designator_prefix({**registry.get(kind), "kind": kind})


def next_designator(project: dict, component: dict, registry) -> str | None:
    """@brief Allocate the first unused number without changing the project or existing marks.
    @param project Circuit containing the references on every sheet.
    @param component New or duplicated component instance.
    @param registry Registry supplying its schematic prefix.
    @return New reference or None for a junction or named port.
    """
    prefix = _component_prefix(component, registry)
    if prefix is None:
        return None
    used = {parts[1] for part in project["components"]
            if (parts := _reference_parts(part.get("properties", {}).get("designator"))) and parts[0] == prefix}
    index = 1
    while index in used:
        index += 1
    return f"{prefix}{index}"


def reannotate_designators(project: dict, registry) -> int:
    """@brief Reissue consecutive references in sheet, vertical and horizontal order.
    @param project Circuit to annotate in place. Includes all sheets.
    @param registry Registry supplying default prefixes for unannotated parts.
    @return Count of changed component references.
    """
    sheets = {sheet["id"]: index for index, sheet in enumerate(project.get("sheets", ()))}
    counts = Counter()
    changed = 0
    parts = sorted(project["components"], key=lambda part: (
        sheets.get(part.get("sheetId"), 0), part["position"]["y"], part["position"]["x"], part["id"],
    ))
    for part in parts:
        prefix = _component_prefix(part, registry)
        properties = part["properties"]
        current = properties.get("designator")
        if prefix is None:
            if "designator" in properties:
                del properties["designator"]
                changed += 1
            continue
        if existing := _reference_parts(current):
            prefix = existing[0]
        counts[prefix] += 1
        reference = f"{prefix}{counts[prefix]}"
        if reference != current:
            properties["designator"] = reference
            changed += 1
    return changed
