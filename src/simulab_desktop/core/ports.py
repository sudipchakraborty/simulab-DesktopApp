"""@brief Named connection symbols and lossless electrical projection onto ordinary junctions."""

from __future__ import annotations

from .inline_tools import SHORT_LINK_KIND
from .schematic_style import ENLARGED_SYMBOL_PERCENT, SCHEMATIC_STROKE_WIDTH
from .sheets import component_sheet_id

NET_LABEL_KIND = "net-label"
_PORT_NAMES = {"input-port": "Input port", "output-port": "Output port", "bidirectional-port": "Bidirectional port"}
_NET_MARKER_NAMES = {
    "net-flag-right": "Net flag (right)",
    "net-flag-left": "Net flag (left)",
    "net-flag-bidirectional": "Net flag (bidirectional)",
    NET_LABEL_KIND: "Net label",
}
_PASSIVE_GROUND_NAMES = {"power-earth": "Protective earth (PE)", "power-analog-ground": "Analog ground (AGND)"}
PORT_DEFAULT_NETS = {"power-3v3": "3.3V", "power-5v": "5V", "power-12v": "12V",
                     "power-ground": "GND", "power-earth": "PE", "power-analog-ground": "AGND", "power-vcc": "VCC"}
_DEFAULT_RAIL_VOLTAGES = {"power-3v3": 3.3, "power-5v": 5, "power-12v": 12, "power-ground": 0}
SIGNAL_PORT_KINDS = frozenset(_PORT_NAMES)
NET_MARKER_KINDS = frozenset(_NET_MARKER_NAMES)
NET_FLAG_KINDS = NET_MARKER_KINDS - {NET_LABEL_KIND}
NET_FLAG_WIDTH = "netFlagWidth"
NET_FLAG_MIN_WIDTH = 44
NET_FLAG_MAX_WIDTH = 1600
PORT_SYMBOL_SCALE = "portSymbolScale"
PORT_TEXT_SCALE = "portTextScale"
PORT_STROKE_SCALE = "portStrokeScale"
PORT_SCALE_PROPERTIES = frozenset({PORT_SYMBOL_SCALE, PORT_TEXT_SCALE, PORT_STROKE_SCALE})
PORT_SCALE_DEFAULT = 100
PORT_SCALE_MIN = 25
PORT_SCALE_MAX = 600
LABELED_PORT_STROKE_WIDTH = 2.4
POWER_PORT_STROKE_WIDTH = 1.6
LABELED_PORT_KINDS = SIGNAL_PORT_KINDS | NET_MARKER_KINDS
GROUND_PORT_KINDS = frozenset(("power-ground", *_PASSIVE_GROUND_NAMES))
SUPPLY_PORT_KINDS = frozenset(PORT_DEFAULT_NETS) - GROUND_PORT_KINDS
PORT_KINDS = LABELED_PORT_KINDS | frozenset(PORT_DEFAULT_NETS)
LOGICAL_CONNECTION_KINDS = PORT_KINDS | {"junction", SHORT_LINK_KIND}
PORT_PIN = "P"
MAX_PORT_NAME_LENGTH = 100


def port_definitions() -> dict[str, dict]:
    """@brief Return detached catalog definitions for the named connection symbols."""
    return {
        kind: {
            "name": label,
            "category": "Power" if kind in PORT_DEFAULT_NETS else "Connection",
            "description": (
                "Shares this named rail across sheets. Its default name supplies the nominal voltage in Desktop "
                "simulation when there is no direct driver on the net."
                if kind in _DEFAULT_RAIL_VOLTAGES else
                "Shares a passive named ground across sheets. Wire it to the intended electrical reference."
                if kind in _PASSIVE_GROUND_NAMES else
                "Shares the named rail across sheets. Connect a DC supply or a controller rail to set its voltage."
                if kind in PORT_DEFAULT_NETS else
                "Wire a local pin to this sheet connector. Enter the same case-sensitive Net name on other "
                "connectors to join them across sheets."
            ),
            "pins": [{"id": PORT_PIN, "label": "Net", "electricalType": "passive"}],
            "defaultProperties": {"netName": PORT_DEFAULT_NETS.get(kind, "")},
        }
        for kind, label in {**_PORT_NAMES, **_NET_MARKER_NAMES, **PORT_DEFAULT_NETS, **_PASSIVE_GROUND_NAMES}.items()
    }


def port_net_name(component: dict) -> str:
    """@brief Get the case-sensitive net name, ignoring leading and trailing whitespace.

    @param component Circuit instance, which may be an unrelated kind.
    @return A named port's matching key, or empty text for an unassigned/non-port instance.
    """
    if component["kind"] not in PORT_KINDS:
        return ""
    return component.get("properties", {}).get("netName", PORT_DEFAULT_NETS.get(component["kind"], "")).strip()


def _base_port_stroke_width(kind: str) -> float:
    return LABELED_PORT_STROKE_WIDTH if kind in LABELED_PORT_KINDS else POWER_PORT_STROKE_WIDTH


def port_default_percent(kind: str, property_name: str) -> int:
    """@brief Return the default appearance percentage for a port property.
    @param kind Registered component kind.
    @param property_name Stable symbol, text, or stroke scale property.
    @return The default percentage used by the renderer and inspector.
    """
    if kind in PORT_KINDS:
        if property_name in (PORT_SYMBOL_SCALE, PORT_TEXT_SCALE):
            return ENLARGED_SYMBOL_PERCENT
        if property_name == PORT_STROKE_SCALE:
            return round(SCHEMATIC_STROKE_WIDTH / _base_port_stroke_width(kind) * PORT_SCALE_DEFAULT)
    return PORT_SCALE_DEFAULT


def port_display_percent(component: dict, property_name: str) -> int:
    """@brief Resolve a port appearance percentage, including saved overrides.
    @param component Schematic instance with optional validated appearance properties.
    @param property_name Stable symbol, text, or stroke scale property.
    @return The saved percentage or the current default for this port kind.
    """
    return component.get("properties", {}).get(property_name, port_default_percent(component["kind"], property_name))


def port_display_scale(component: dict, property_name: str) -> float:
    """@brief Convert a port's effective appearance percentage to a drawing multiplier.
    @param component Schematic instance with optional validated appearance properties.
    @param property_name Stable symbol, text, or stroke scale property.
    @return The effective value as a multiplier of the base artwork.
    """
    return port_display_percent(component, property_name) / PORT_SCALE_DEFAULT


def port_stroke_width(component: dict) -> float:
    """@brief Resolve a port's visible line weight in schematic units.
    @param component Placed port with optional appearance overrides.
    @return Stroke width independent of symbol size or orientation.
    """
    return _base_port_stroke_width(component["kind"]) * port_display_scale(component, PORT_STROKE_SCALE)


def named_port_groups(components: list[dict]) -> dict[str, list[str]]:
    """@brief Group assigned port instances by their shared net name.

    @param components Validated circuit instances in document order.
    @return Net names and IDs of matching ports in that order.
    """
    groups: dict[str, list[str]] = {}
    for component in components:
        name = port_net_name(component)
        if name:
            groups.setdefault(name, []).append(component["id"])
    return groups


def port_sheet_links(project: dict) -> dict[str, dict[str, list[str]]]:
    """@brief Index named port IDs by net name and sheet for schematic navigation.

    @param project Validated circuit with local named connection symbols.
    @return Port IDs in document order for each named net on each sheet.
    """
    links: dict[str, dict[str, list[str]]] = {}
    for component in project["components"]:
        name = port_net_name(component)
        if name:
            sheet_id = component_sheet_id(component, project)
            links.setdefault(name, {}).setdefault(sheet_id, []).append(component["id"])
    return links


def implicit_rail_voltage(component: dict) -> float | None:
    """@brief Return the standard voltage for a power symbol using its original name.
    @param component Validated part whose current net label determines the opt-in default.
    @return Nominal voltage in volts or None for passive aliases and user-defined rail names.
    """
    kind = component["kind"]
    if kind in _DEFAULT_RAIL_VOLTAGES and port_net_name(component) == PORT_DEFAULT_NETS[kind]:
        return _DEFAULT_RAIL_VOLTAGES[kind]
    return None


def flatten_named_ports(project: dict) -> dict[str, float]:
    """@brief Translate port groups into explicit common junction endpoints on the portable circuit.

    @param project A detached, validated circuit to rewrite for the existing engine or browser.
    @return Nominal Desktop voltages keyed by the surviving junction IDs.
    """
    components = project["components"]
    representatives = {identity: group[0] for group in named_port_groups(components).values()
                       for identity in group}
    port_ids = {component["id"] for component in components if component["kind"] in PORT_KINDS}
    if not port_ids:
        return {}

    rails = {representatives.get(component["id"], component["id"]): voltage for component in components
             if (voltage := implicit_rail_voltage(component)) is not None}
    flattened_components = []
    for component in components:
        identity = component["id"]
        if identity in port_ids:
            if representatives.get(identity, identity) != identity:
                continue
            name = port_net_name(component)
            component.update(kind="junction", label=name or component["label"], properties={})
        flattened_components.append(component)

    wires = []
    pairs = set()
    for wire in project["wires"]:
        for endpoint in (wire["from"], wire["to"]):
            identity = endpoint["componentId"]
            if identity in port_ids:
                endpoint["componentId"] = representatives.get(identity, identity)
                endpoint["pinId"] = "J"
        start, end = ((endpoint["componentId"], endpoint["pinId"])
                      for endpoint in (wire["from"], wire["to"]))
        pair = frozenset((start, end))
        if start != end and pair not in pairs:
            pairs.add(pair)
            wires.append(wire)
    project["components"] = flattened_components
    project["wires"] = wires
    return rails
