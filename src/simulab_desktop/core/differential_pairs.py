"""@brief Paired schematic net labels and matching PCB net names."""

from copy import deepcopy

from .ports import (MAX_PORT_NAME_LENGTH, NET_LABEL_KIND, PORT_SYMBOL_SCALE, PORT_TEXT_SCALE,
                    port_display_scale, port_net_name)
from .sheets import project_sheets


DIFFERENTIAL_PAIR_COMMAND = "differential-pair"
_LABEL_SPACING = 80  # Allow room for each symbol and the captions above and below it.
_SUFFIXES = ("_P", "_N")


def differential_pair_names(prefix: str) -> tuple[str, str]:
    """@brief Return conventional positive and negative names for a pair.
    @param prefix Common case-sensitive signal name, without either suffix.
    @return Positive and negative names in placement order.
    @exception ValueError The prefix is blank or cannot fit in a net label.
    """
    name = prefix.strip() if isinstance(prefix, str) else ""
    if not name or not name.isprintable() or len(name) > MAX_PORT_NAME_LENGTH - 2:
        raise ValueError(f"Enter a printable pair name from 1 to {MAX_PORT_NAME_LENGTH - 2} characters.")
    return name + "_P", name + "_N"


def place_differential_pair(project: dict, registry, prefix: str, x: float, y: float, *,
                            sheet_id: str | None = None) -> tuple[dict, tuple[str, str]]:
    """@brief Add two independent, editable net labels in one schematic edit.
    @param project Valid circuit that remains unchanged.
    @param registry Host catalogue supplying the native net label definition.
    @param prefix Case-sensitive name shared by the positive and negative signals.
    @param x Horizontal placement coordinate in schematic units.
    @param y Vertical placement coordinate for the positive label.
    @param sheet_id Sheet receiving both labels, or the first sheet when omitted.
    @return Detached circuit and the positive and negative component IDs in placement order.
    """
    names = differential_pair_names(prefix)
    sheets = project_sheets(project)
    active = sheet_id if sheet_id is not None else sheets[0]["id"]
    if active not in {sheet["id"] for sheet in sheets}:
        raise ValueError("Choose an existing sheet for the differential pair labels.")
    positive = registry.create(NET_LABEL_KIND, x, y)
    label_scale = max(port_display_scale(positive, PORT_SYMBOL_SCALE), port_display_scale(positive, PORT_TEXT_SCALE))
    negative = registry.create(NET_LABEL_KIND, x, y + round(_LABEL_SPACING * label_scale))
    for part, name in zip((positive, negative), names):
        part["properties"]["netName"] = name
        if "sheets" in project:
            part["sheetId"] = active
    updated = deepcopy(project)
    updated["schemaVersion"] = "1.4.0"
    updated["components"].extend((positive, negative))
    return updated, (positive["id"], negative["id"])


def differential_pair_board_names(nets, components, routable_ids) -> dict[str, str]:
    """@brief Recover paired names on distinct, retained nets with physical endpoints.
    @param nets Logical net groups of the validated schematic.
    @param components Components keyed by stable schematic IDs.
    @param routable_ids Logical net IDs with at least two retained mapped pads.
    @return Explicit PCB names by logical net ID. Unpaired names are omitted.
    @exception ValueError Multiple paired names would label the same physical net.
    """
    by_name = {}
    for net in nets:
        if net["id"] not in routable_ids:
            continue
        for end in net["endpoints"]:
            component = components[end["componentId"]]
            if component["kind"] == NET_LABEL_KIND:
                name = port_net_name(component)
                if len(name) > 2 and name.endswith(_SUFFIXES):
                    by_name[name] = net["id"]

    names = {}
    for positive, net_id in by_name.items():
        negative = positive[:-2] + "_N"
        if positive.endswith("_P") and negative in by_name:
            for identity, name in ((net_id, positive), (by_name[negative], negative)):
                previous = names.setdefault(identity, name)
                if previous != name:
                    raise ValueError(f"Differential pair labels {previous} and {name} share the same net. "
                                     "Keep pair members on separate electrical connections.")
    return names
