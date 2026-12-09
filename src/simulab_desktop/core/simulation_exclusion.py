"""@brief Read a schematic's per-component simulation exclusions."""


EXCLUDE_FROM_SIMULATION = "excludeFromSimulation"


def is_excluded_from_simulation(component: dict) -> bool:
    """@brief Check the component's simulation participation, defaulting to included."""
    return component["properties"].get(EXCLUDE_FROM_SIMULATION) is True


def simulation_circuit(project: dict) -> dict:
    """@brief View the active circuit with excluded parts and their incident wires omitted.
    @param project Validated schematic with explicit wire endpoints.
    @return Read-only circuit view without native exclusion flags, sharing untouched records.
    """
    excluded, components = set(), []
    for part in project["components"]:
        if is_excluded_from_simulation(part):
            excluded.add(part["id"])
            continue
        properties = part["properties"]
        if EXCLUDE_FROM_SIMULATION in properties:
            properties = dict(properties)
            properties.pop(EXCLUDE_FROM_SIMULATION)
            part = {**part, "properties": properties}
        components.append(part)
    wires = project["wires"]
    if excluded:
        wires = [wire for wire in wires if wire["from"]["componentId"] not in excluded
                 and wire["to"]["componentId"] not in excluded]
    return {**project, "components": components, "wires": wires}
