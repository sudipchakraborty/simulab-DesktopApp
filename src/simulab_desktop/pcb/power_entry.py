"""@brief Project implicit Desktop supply rails onto physical power-entry pads."""

from collections import defaultdict

from ..core.netlist import endpoint_key
from ..core.ports import implicit_rail_voltage
from ..footprints.catalog import footprint_catalog


def add_power_entries(nets, components, definitions, parts, mappings):
    """@brief Attach a stock terminal block to an implicit supply and its explicit return.
    @param nets Logical net groups, including named supply symbols.
    @param components Simulation components keyed by stable identity.
    @param definitions Simulation terminal definitions, keyed by component identity.
    @param parts Physical board parts to append generated connectors to.
    @param mappings Resolved simulator-pin to physical-pad mappings.
    @return Supplemental pad memberships by net identity and board build diagnostics.
    """
    terminals = {(identity, pin["id"]): pin["electricalType"]
                 for identity, definition in definitions.items() for pin in definition["pins"]}
    implicit = {}
    physical_terminals = {}
    for net in nets:
        endpoints = [endpoint_key(endpoint) for endpoint in net["endpoints"]]
        voltages = {voltage for identity, _ in endpoints
                    if (voltage := implicit_rail_voltage(components[identity])) is not None}
        if len(voltages) > 1:
            labels = ", ".join("GND" if value == 0 else f"{value}V" for value in sorted(voltages))
            raise ValueError(f"Conflicting nominal power symbols share one PCB net: {labels}.")
        if not voltages:
            continue
        mapped = [(identity, pin) for identity, pin in endpoints if mappings.get(identity, {}).get(pin)]
        if not mapped:
            continue
        voltage, = voltages
        implicit[voltage] = net["id"]
        physical_terminals[voltage] = mapped

    supplemental = defaultdict(list)
    warnings = []
    return_net = implicit.get(0)
    profile = footprint_catalog()["dc-supply"]
    return_connectors = {identity for identity, _ in physical_terminals.get(0, ())
                         if parts[identity]["kind"].startswith(("terminal-", "relimate-"))}
    driving_types = {"output", "bidirectional", "analog"}
    for voltage, net in sorted(implicit.items()):
        if voltage == 0:
            continue
        power_terminals = physical_terminals[voltage]
        if any(terminals[identity, pin] == "power" or identity in return_connectors
               for identity, pin in power_terminals):
            continue
        if return_net is None:
            warnings.append(f"The {voltage}V rail has no mapped GND return for a physical power input.")
            continue
        if any(terminals[identity, pin] in driving_types
               for identity, pin in (*power_terminals, *physical_terminals[0])):
            warnings.append(f"The {voltage}V or GND net connects to a signal pin that may drive it. "
                            "Choose an explicit power entry if this is an external supply.")
            continue
        key = identity = f"simulab-power-entry-{voltage}v"
        suffix = 2
        while identity in components or identity in parts:
            identity = f"{key}-{suffix}"
            suffix += 1
        positive = profile.pins["POS"]
        ground = profile.pins["NEG"]
        parts[identity] = {
            "id": identity, "label": f"{voltage}V power input", "kind": "dc-supply",
            "reference_prefix": "J", "footprint": profile.board_source,
            "pads": {}, "mapped_pads": sorted((*positive, *ground)),
        }
        supplemental[net].extend((identity, pad) for pad in positive)
        supplemental[return_net].extend((identity, pad) for pad in ground)
        warnings.append(
            f"Added an external {voltage}V input terminal block. "
            f"Pad {', '.join(positive)} is {voltage}V and pad {', '.join(ground)} is GND."
        )
    return supplemental, warnings
