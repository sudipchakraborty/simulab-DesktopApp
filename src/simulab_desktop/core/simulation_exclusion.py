"""@brief Project the schematic parts and terminals available for simulation."""

from collections.abc import Callable, Iterable


EXCLUDE_FROM_SIMULATION = "excludeFromSimulation"


def is_excluded_from_simulation(component: dict) -> bool:
    """@brief Check the component's simulation participation, defaulting to included."""
    return component["properties"].get(EXCLUDE_FROM_SIMULATION) is True


def simulation_circuit(project: dict, pins: Callable[[str], Iterable[dict]] | None = None) -> dict:
    """@brief View the active circuit with excluded parts and schematic-only endpoints omitted.
    @param project Validated schematic with explicit wire endpoints.
    @param pins Optional catalogue lookup for the terminal definitions of each component kind.
    @return Read-only circuit view without native exclusion flags, sharing untouched records.
    """
    excluded, components = set(), []
    schematic_only = {}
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
        if pins is not None and part["kind"] not in schematic_only:
            schematic_only[part["kind"]] = {pin["id"] for pin in pins(part["kind"]) if pin.get("schematicOnly") is True}
    excluded_pins = {(part["id"], pin_id) for part in components for pin_id in schematic_only.get(part["kind"], ())}
    wires = project["wires"]
    if excluded or excluded_pins:
        wires = [wire for wire in wires if all(
            end["componentId"] not in excluded and (end["componentId"], end["pinId"]) not in excluded_pins
            for end in (wire["from"], wire["to"])
        )]
    return {**project, "components": components, "wires": wires}
