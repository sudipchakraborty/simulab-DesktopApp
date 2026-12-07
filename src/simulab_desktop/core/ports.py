"""@brief Named connection symbols and lossless electrical projection onto ordinary junctions."""

from __future__ import annotations

_PORT_NAMES = {"input-port": "Input port", "output-port": "Output port", "bidirectional-port": "Bidirectional port"}
PORT_DEFAULT_NETS = {"power-5v": "5V", "power-12v": "12V", "power-ground": "GND", "power-vcc": "VCC"}
_DEFAULT_RAIL_VOLTAGES = {"power-5v": 5, "power-12v": 12, "power-ground": 0}
PORT_KINDS = frozenset((*_PORT_NAMES, *PORT_DEFAULT_NETS))
LOGICAL_CONNECTION_KINDS = PORT_KINDS | {"junction"}
PORT_PIN = "P"
MAX_PORT_NAME_LENGTH = 100


def port_definitions() -> dict[str, dict]:
    """@brief Return detached palette definitions for signal ports and named power symbols."""
    return {
        kind: {
            "name": label,
            "category": "Power" if kind in PORT_DEFAULT_NETS else "Connection",
            "description": (
                "Shares this named rail across sheets. Its default name supplies the nominal voltage in Desktop "
                "simulation when there is no direct driver on the net."
                if kind in _DEFAULT_RAIL_VOLTAGES else
                "Shares the named rail across sheets. Connect a DC supply or a controller rail to set its voltage."
                if kind in PORT_DEFAULT_NETS else
                "Wire a local pin to this port. Enter the same case-sensitive Net name on other ports to join them."
            ),
            "pins": [{"id": PORT_PIN, "label": "Net", "electricalType": "passive"}],
            "defaultProperties": {"netName": PORT_DEFAULT_NETS.get(kind, "")},
        }
        for kind, label in {**_PORT_NAMES, **PORT_DEFAULT_NETS}.items()
    }


def port_net_name(component: dict) -> str:
    """@brief Get the case-sensitive net name, ignoring leading and trailing whitespace.

    @param component Circuit instance, which may be an unrelated kind.
    @return A named port's matching key, or empty text for an unassigned/non-port instance.
    """
    if component["kind"] not in PORT_KINDS:
        return ""
    return component.get("properties", {}).get("netName", PORT_DEFAULT_NETS.get(component["kind"], "")).strip()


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


def implicit_rail_voltage(component: dict) -> int | None:
    """@brief Return the standard voltage for a power symbol using its original name.
    @param component Validated part whose current net label determines the opt-in default.
    @return Nominal voltage in volts or None for passive aliases and user-defined rail names.
    """
    kind = component["kind"]
    if kind in _DEFAULT_RAIL_VOLTAGES and port_net_name(component) == PORT_DEFAULT_NETS[kind]:
        return _DEFAULT_RAIL_VOLTAGES[kind]
    return None


def flatten_named_ports(project: dict) -> dict[str, int]:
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
