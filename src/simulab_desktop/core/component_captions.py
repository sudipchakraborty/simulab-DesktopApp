"""@brief Resolve independent reference and value text from a schematic component."""

from .ports import PORT_KINDS, port_net_name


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
    if component["kind"] in PORT_KINDS:
        return legend, port_net_name(component) or name
    explicit = properties.get("value")
    if isinstance(explicit, str) and explicit.strip():
        return legend, explicit.strip()
    values = {**definition.get("defaultProperties", {}), **properties}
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
