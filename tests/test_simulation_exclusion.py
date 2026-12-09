"""Verify that simulation exclusions preserve the underlying schematic."""

from copy import deepcopy
import json

import pytest

from simulab_desktop.core.documents import load_document, new_workspace, parse_project, save_document
from simulab_desktop.core.editing import connect
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.simulation_exclusion import EXCLUDE_FROM_SIMULATION, simulation_circuit
from simulab_desktop.pcb.project import PcbProject, build_board_plan


FLAG = EXCLUDE_FROM_SIMULATION


def _schematic():
    registry = create_registry()
    workspace = new_workspace(registry)
    junction, led, resistor = (registry.create(kind) for kind in ("junction", "led", "resistor"))
    workspace["circuit"]["components"] = [junction, led, resistor]
    for part, pin in ((led, "A"), (resistor, "1")):
        workspace["circuit"] = connect(
            workspace["circuit"], {"componentId": junction["id"], "pinId": "J"},
            {"componentId": part["id"], "pinId": pin}, registry,
        )
    return registry, workspace


def test_simulation_drops_only_excluded_parts_and_their_terminal_wires(tmp_path):
    registry, workspace = _schematic()
    schematic = workspace["circuit"]
    junction, led, resistor = schematic["components"]
    led["properties"][FLAG] = True
    resistor["properties"][FLAG] = False
    initial = deepcopy(workspace)

    payload = registry.engine_project(schematic)
    assert [component["id"] for component in payload["components"]] == [junction["id"], resistor["id"]]
    assert [wire["id"] for wire in payload["wires"]] == [schematic["wires"][1]["id"]]
    assert all(FLAG not in component["properties"] for component in payload["components"])
    assert workspace == initial

    path = tmp_path / "exclusion.simulab.json"
    save_document(path, workspace, registry)
    assert load_document(path, registry) == workspace

    portable = registry.browser_project(schematic)
    assert [component["id"] for component in portable["components"]] == [junction["id"], led["id"], resistor["id"]]
    assert portable["wires"] == schematic["wires"]
    assert all(FLAG not in component["properties"] for component in portable["components"])
    plan = build_board_plan(schematic, registry, PcbProject("Excluded LED"))
    assert {part["id"] for part in plan["parts"]} == {led["id"], resistor["id"]}


def test_excluded_schematic_only_component_can_share_a_simulation_design():
    registry = create_registry()
    registry.register("schematic-only-part", {"schematicOnly": True, "pins": []})
    project = new_workspace(registry)["circuit"]
    part = registry.create("schematic-only-part")
    project["components"] = [part]
    with pytest.raises(ValueError, match="no simulation model"):
        registry.engine_project(project)

    part["properties"][FLAG] = True
    assert not registry.engine_project(project)["components"]


def test_explicit_false_and_unset_have_the_same_simulation_circuit():
    registry, workspace = _schematic()
    schematic = workspace["circuit"]
    explicit = deepcopy(schematic)
    explicit["components"][1]["properties"][FLAG] = False

    assert simulation_circuit(explicit) == simulation_circuit(schematic)
    assert registry.engine_project(explicit) == registry.engine_project(schematic)
    assert explicit["components"][1]["properties"][FLAG] is False


def test_excluding_a_named_power_symbol_removes_its_engine_supply():
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    power, resistor = (registry.create(kind) for kind in ("power-5v", "resistor"))
    project["components"] = [power, resistor]
    project = connect(project, {"componentId": power["id"], "pinId": "P"},
                      {"componentId": resistor["id"], "pinId": "1"}, registry)
    enabled = registry.engine_project(project)
    assert any(device["kind"] == "named-power-rail" for device in enabled["desktopDevices"])

    power, resistor = project["components"]
    power["properties"][FLAG] = True
    excluded = registry.engine_project(project)
    assert not excluded.get("desktopDevices")
    assert excluded["components"] == [resistor]
    assert not excluded["wires"]


@pytest.mark.parametrize("kind", ["power-5v", "uno", "resistor"])
def test_exclusion_requires_a_boolean(kind):
    registry = create_registry()
    part = registry.create(kind)
    part["properties"][FLAG] = "false"
    project = new_workspace(registry)["circuit"]
    project["components"] = [part]

    with pytest.raises(ValueError, match="Exclude from simulation must be boolean"):
        parse_project(json.dumps(project), registry)
