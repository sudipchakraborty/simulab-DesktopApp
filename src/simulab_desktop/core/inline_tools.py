"""@brief Native inline wiring symbols and projection onto passive junctions."""

from math import isfinite


SHORT_LINK_KIND = "short-link"
VOLTAGE_PROBE_KIND = "voltage-probe"
_INLINE_TERMINALS = {SHORT_LINK_KIND: ("1", "2"), VOLTAGE_PROBE_KIND: ("P",)}
INLINE_TOOL_KINDS = frozenset(_INLINE_TERMINALS)


def inline_tool_definitions() -> dict[str, dict]:
    """@brief Build fresh catalogue entries for permanently shorted links and voltage probes.
    @return Schematic symbol definitions with electrical terminals and no package requirements.
    """
    def line(*points):
        return {"kind": "polyline", "points": points, "width": 2.4}

    return {
        SHORT_LINK_KIND: {
            "name": "Short",
            "category": "Connection",
            "description": "Permanently joins terminals 1 and 2 as one electrical net.",
            "kicadOnBoard": False,
            "pins": [{"id": pin, "side": side, "electricalType": "passive"}
                     for pin, side in zip(_INLINE_TERMINALS[SHORT_LINK_KIND], ("left", "right"))],
            "internalNets": [_INLINE_TERMINALS[SHORT_LINK_KIND]],
            "defaultProperties": {},
            "symbol": {
                "shape": "none", "width": 64, "height": 40, "leadLength": 0,
                "artwork": [line((0, .5), (1, .5)), line((.2, .34), (.8, .34)), line((.2, .66), (.8, .66))],
            },
        },
        VOLTAGE_PROBE_KIND: {
            "name": "Voltage Probe",
            "category": "Instruments",
            "description": "Reads the solved voltage at one terminal relative to simulation ground without loading the net.",
            "kicadOnBoard": False,
            "pins": [{"id": _INLINE_TERMINALS[VOLTAGE_PROBE_KIND][0], "label": "Probe", "side": "bottom",
                      "electricalType": "analog-input"}],
            "defaultProperties": {},
            "symbol": {
                "shape": "none", "width": 90, "height": 54, "leadLength": 0,
                "artwork": [line((.5, 1), (.5, .78), (.68, .48), (.32, .48), (.5, .78))],
            },
        },
    }


def inline_terminal_aliases(components) -> dict[tuple[str, str], tuple[str, str]]:
    """@brief Resolve each inline tool terminal to its common engine junction.
    @param components Placed components with stable IDs and native kinds.
    @return Original (component, pin) to projected (component, pin) mapping.
    """
    return {(part["id"], pin): (part["id"], "J") for part in components
            for pin in _INLINE_TERMINALS.get(part["kind"], ())}


def project_inline_tools(project: dict) -> list[str]:
    """@brief Collapse ideal ties and probes to passive junctions on a detached circuit.
    @param project Validated document to rewrite for a browser or simulation consumer.
    @return Placed voltage probe IDs for optional live measurement.
    """
    components = project["components"]
    aliases = inline_terminal_aliases(components)
    if not aliases:
        return []
    probes = []
    for part in components:
        kind = part["kind"]
        if kind in INLINE_TOOL_KINDS:
            if kind == VOLTAGE_PROBE_KIND:
                probes.append(part["id"])
            part.update(kind="junction", properties={})
    retained, seen = [], set()
    for wire in project["wires"]:
        for field in ("from", "to"):
            endpoint = wire[field]
            target = aliases.get((endpoint["componentId"], endpoint["pinId"]))
            if target is not None:
                endpoint["componentId"], endpoint["pinId"] = target
        edges = frozenset((wire[field]["componentId"], wire[field]["pinId"]) for field in ("from", "to"))
        if len(edges) == 2 and edges not in seen:
            seen.add(edges)
            retained.append(wire)
    project["wires"] = retained
    return probes


def format_probe_voltage(voltage) -> str:
    """@brief Format a solved voltage or show an unresolved reading.
    @param voltage Numeric observation in volts, or None for a floating or conflicting net.
    @return Display string with the unit.
    """
    if type(voltage) in (int, float) and isfinite(voltage):
        return f"{voltage:.4g} V"
    return "— V"
