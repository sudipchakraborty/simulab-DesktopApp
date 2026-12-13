"""@brief Identify independent controller circuits for isolated MCU runtimes."""

from .ports import named_port_groups
from .simulation_exclusion import simulation_circuit


class ControllerIslands:
    """@brief Partition the included components without losing implicit wire connectivity.
    @param project Circuit with unique component IDs and valid wire endpoints.
    @param targets Mapping from controller instance ID to its supported firmware target.
    @param pins Optional catalogue lookup to exclude schematic-only terminals.
    """

    def __init__(self, project: dict, targets: dict[str, str], pins=None):
        self.project = simulation_circuit(project, pins)
        self._parts = {part["id"]: part for part in self.project["components"]}
        self.targets = {identity: target for identity, target in targets.items() if identity in self._parts}
        self._neighbors = {identity: set() for identity in self._parts}
        for wire in self.project["wires"]:
            self._join(wire["from"]["componentId"], wire["to"]["componentId"])
        for group in named_port_groups(self.project["components"]).values():
            for port in group[1:]:
                self._join(group[0], port)

    def _join(self, first: str, second: str) -> None:
        self._neighbors[first].add(second)
        self._neighbors[second].add(first)

    def project_for(self, controller_id: str) -> dict:
        """@brief Return the subcircuit owned by one controller.
        @param controller_id Stable ID of the requested controller.
        @return Project omitting all unrelated components and wires.
        @exception ValueError Unknown controller or a connected island with multiple controllers.
        """
        if controller_id not in self.targets:
            raise ValueError("Select a supported controller on the canvas.")
        members = {controller_id}
        pending = [controller_id]
        while pending:
            new = self._neighbors[pending.pop()] - members
            members.update(new)
            pending.extend(new)
        controllers = [identity for identity in self.targets if identity in members]
        if len(controllers) > 1:
            names = ", ".join(self._parts[identity]["label"] for identity in controllers)
            raise ValueError(
                f"Controllers must be electrically separate for concurrent firmware ({names}). "
                "Remove shared wiring or give their named nets distinct names."
            )
        return {
            **self.project,
            "components": [part for part in self.project["components"] if part["id"] in members],
            "wires": [wire for wire in self.project["wires"] if wire["from"]["componentId"] in members],
        }
