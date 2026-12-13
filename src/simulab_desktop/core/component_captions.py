"""@brief Resolve independent reference and value text from a schematic component."""

from .capacitors import CAPACITANCE_PROPERTY, CAPACITOR_MODEL, format_capacitance
from .ports import GROUND_PORT_KINDS, NET_FLAG_KINDS, PORT_DEFAULT_NETS, PORT_KINDS, port_net_name


def caption_defaults(kind: str) -> dict[str, bool]:
    """@brief Resolve missing caption properties when displaying a stored component.
    @param kind Registered component kind.
    @return Reference, value or net name, and terminal label visibility defaults.
    """
    if kind == "junction":
        return {}
    return {"showReference": True, "showValue": True, "showPinLabels": False}


def placement_caption_defaults(kind: str) -> dict[str, bool]:
    """@brief Set the initial caption preferences for a new placement.
    @param kind Registered component kind.
    @return Visibility overrides to store on the new instance.
    """
    if kind in GROUND_PORT_KINDS:
        return {"showReference": False, "showValue": False}
    if kind in PORT_KINDS or kind == "junction":
        # The value caption identifies the named connection or supply rail.
        return {}
    return {"showValue": False}


_MEASUREMENTS = (
    ("resistanceOhms", "Ω", 1), ("voltage", "V DC", 1), ("ratedVoltage", "V", 1),
    ("forwardVoltageV", "V", 1), ("frequencyHz", "Hz", 1), ("toneHz", "Hz", 1),
    ("clockHz", "MHz", 1_000_000), ("impedanceOhms", "Ω", 1), ("rangeV", "V range", 1),
    ("rangeA", "A range", 1), ("ratingV", "V rating", 1), ("maxCurrentA", "A", 1),
    ("temperatureC", "°C", 1), ("count", "px", 1), ("stepsPerTurn", "steps/rev", 1),
    ("speedMps", "m/s", 1),
)


def component_captions(component: dict, definition: dict) -> tuple[str, str]:
    """@brief Return draggable legend and value captions for one ordinary placed part.
    @param component Placed component instance with current label and properties.
    @param definition Host catalogue entry used for the part's name and nominal defaults.
    @return Reference caption and configured value or model name.
    """
    label = component.get("label", "").strip()
    name = definition.get("name") or label or component["kind"]
    properties = component.get("properties", {})
    designator = properties.get("designator", "").strip()
    legend = f"{designator} · {label}" if designator and label not in ("", name, designator) else designator or label or name
    kind = component["kind"]
    if kind in PORT_KINDS:
        net_name = port_net_name(component)
        # Flags and power markers show the net name. Reserve the reference for an authored label or designator.
        if (kind in NET_FLAG_KINDS or kind in PORT_DEFAULT_NETS) and not designator and label in ("", name, net_name):
            legend = ""
        return legend, net_name
    explicit = properties.get("value")
    if isinstance(explicit, str) and explicit.strip():
        return legend, explicit.strip()
    values = {**definition.get("defaultProperties", {}), **properties}
    if definition.get("engineKind", component["kind"]) == CAPACITOR_MODEL and CAPACITANCE_PROPERTY in values:
        return legend, format_capacitance(values[CAPACITANCE_PROPERTY])
    for key, suffix, scale in _MEASUREMENTS:
        number = values.get(key)
        if type(number) in (int, float):
            return legend, f"{number / scale:g} {suffix}"
    if type(values.get("address")) is int:
        return legend, f"0x{values['address']:02X}"
    for key in ("variant", "memoryVariant"):
        text = values.get(key)
        if isinstance(text, str) and text:
            return legend, text
    return legend, (definition.get("shortName") or name) if not definition.get("engineKind") else name
