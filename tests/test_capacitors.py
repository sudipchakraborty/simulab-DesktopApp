"""@brief Exercise the capacitor catalogue, stock symbols, and steady-state model."""

import json

import pytest

from simulab_desktop.core.component_captions import component_captions
from simulab_desktop.core.documents import new_workspace, parse_project
from simulab_desktop.core.editing import add_component, connect
from simulab_desktop.core.registry import create_registry
from simulab_desktop.pcb.project import PcbProject, build_board_plan, pcb_parts
from simulab_desktop.ui.canvas import CircuitScene
from simulab_desktop.ui.component_shortcuts import component_categories
from test_runtime import Bridge


def test_capacitor_library_and_actual_symbol_terminals(qtbot):
    registry = create_registry()
    entries = component_categories(registry)["Capacitors"]
    assert len(entries) == 7
    assert len({json.dumps(definition["symbol"]["artwork"]) for _, definition in entries}) == 6
    scene = CircuitScene(registry)
    parts = [registry.create(kind, index * 100, 40) for index, (kind, _) in enumerate(entries)]
    scene.set_project({**new_workspace(registry)["circuit"], "components": parts})
    for part in parts:
        item = scene.parts[part["id"]]
        first, second = item.pins["1"], item.pins["2"]
        assert first.pos().x() == second.pos().x()
        assert first.pos().y() < second.pos().y()
        if part["kind"].startswith("capacitor-electrolytic"):
            assert (first.definition["label"], second.definition["label"]) == ("+", "−")


def test_capacitance_roundtrip_and_verified_package_pad_maps():
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    ceramic = registry.create("capacitor-104")
    polarized = registry.create("capacitor-electrolytic")
    assert ceramic["properties"]["capacitanceNf"] == 100
    assert component_captions(ceramic, registry.get(ceramic["kind"]))[1] == "100 nF"
    for part in [ceramic, polarized]:
        project = add_component(project, part, registry)
    plan = build_board_plan(project, registry, PcbProject("Capacitors"))
    positions = {row["kind"]: row for row in plan["parts"]}
    assert positions[ceramic["kind"]]["label"] == "100 nF"
    assert positions[polarized["kind"]]["label"] == "10 µF"
    rows = {row["kind"]: row for row in pcb_parts(project, registry)}
    assert rows[polarized["kind"]]["suggested"].pins == {"1": ("1",), "2": ("2",)}
    ceramic["properties"]["capacitanceNf"] = 47.25
    project["components"][0] = ceramic
    assert parse_project(json.dumps(project), registry) == project
    assert pcb_parts(project, registry)[0]["suggested"] is None
    with pytest.raises(ValueError, match="Browser export cannot represent"):
        registry.browser_project(project)
    ceramic["properties"]["capacitanceNf"] = -1
    with pytest.raises(ValueError, match="Capacitance"):
        parse_project(json.dumps(project), registry)


def test_capacitor_is_an_open_circuit_and_does_not_disable_other_dc_branches():
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    for identity, kind in {"supply": "dc-supply", "ceramic": "capacitor-104", "bleed": "resistor",
                           "led": "led-green", "load": "resistor"}.items():
        part = registry.create(kind)
        part["id"] = identity
        if identity == "supply":
            part["properties"]["voltage"] = 5
        project = add_component(project, part, registry)
    for a, ap, b, bp in [("supply", "POS", "ceramic", "1"), ("ceramic", "2", "bleed", "1"),
                        ("bleed", "2", "supply", "NEG"), ("supply", "POS", "load", "1"),
                        ("load", "2", "led", "A"), ("led", "K", "supply", "NEG")]:
        project = connect(project, {"componentId": a, "pinId": ap}, {"componentId": b, "pinId": bp}, registry)
    engine = registry.engine_project(project)
    assert next(part for part in engine["components"] if part["id"] == "ceramic")["kind"] == "capacitor"
    bridge = Bridge()
    try:
        reply = bridge.command("solve-dc", project=engine)
        assert reply["type"] == "dc-snapshot", reply
        projection = reply["projection"]
        values = projection["components"]["ceramic"]["values"]
        assert values["voltageV"] == pytest.approx(5)
        assert values["currentA"] == 0
        assert projection["ledStates"]["led"] is True
    finally:
        bridge.close()
