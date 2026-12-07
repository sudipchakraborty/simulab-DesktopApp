"""Verify the handoff from named simulation terminals to real footprint pads."""

from copy import deepcopy
from pathlib import Path

import pytest

from simulab_desktop.core import editing
from simulab_desktop.core.documents import load_document, new_workspace
from simulab_desktop.core.registry import create_registry
from simulab_desktop.footprints import Footprint, Pad, save_footprint
from simulab_desktop.paths import resource_path


def _circuit(registry, *parts):
    project = new_workspace(registry)["circuit"]
    for part in parts:
        project = editing.add_component(project, part, registry)
    return project


def _wire(registry, project, part_a, pin_a, part_b, pin_b):
    return editing.connect(project, {"componentId": part_a["id"], "pinId": pin_a},
                           {"componentId": part_b["id"], "pinId": pin_b}, registry)


def test_example_uses_verified_carrier_pin_map_and_stable_net_names():
    from simulab_desktop.pcb.project import PcbProject, build_board_plan

    registry = create_registry()
    circuit = load_document(resource_path("examples", "uno-blink.json"), registry)["circuit"]
    project = PcbProject("Uno carrier")
    plan = build_board_plan(circuit, registry, project)
    parts = {part["id"]: part for part in plan["parts"]}
    assert parts["uno-1"]["footprint"] == "Module:Arduino_UNO_R3"
    assert parts["uno-1"]["pads"]["28"] == parts["resistor-1"]["pads"]["1"]
    assert parts["led-1"]["pads"]["2"] == parts["resistor-1"]["pads"]["2"]
    assert parts["led-1"]["pads"]["1"] == parts["uno-1"]["pads"]["29"]
    rearranged = deepcopy(circuit)
    rearranged["wires"].reverse()
    rearranged["components"][0]["position"]["x"] += 250
    assert build_board_plan(rearranged, registry, project) == plan


def test_implicit_power_and_return_become_a_physical_connector():
    from simulab_desktop.pcb.project import PcbProject, build_board_plan

    registry = create_registry()
    power, led, resistor, ground = [
        registry.create(kind) for kind in ("power-5v", "led", "resistor", "power-ground")
    ]
    circuit = _circuit(registry, power, led, resistor, ground)
    for first, pin, second, other in ((power, "P", led, "A"), (led, "K", resistor, "1"),
                                      (resistor, "2", ground, "P")):
        circuit = _wire(registry, circuit, first, pin, second, other)
    settings = PcbProject("Indicator")
    plan = build_board_plan(circuit, registry, settings)
    parts = {part["id"]: part for part in plan["parts"]}
    connector, = [part for part in parts.values() if part["reference_prefix"] == "J"]
    assert set(parts) == {led["id"], resistor["id"], connector["id"]}
    assert connector["pads"]["1"] == parts[led["id"]]["pads"]["2"]
    assert connector["pads"]["2"] == parts[resistor["id"]]["pads"]["2"]
    assert parts[led["id"]]["pads"]["1"] == parts[resistor["id"]]["pads"]["1"]
    assert len({*connector["pads"].values(), parts[led["id"]]["pads"]["1"]}) == 3
    assert any("5V" in warning and "GND" in warning for warning in plan["warnings"])
    reordered = {**circuit, "components": list(reversed(circuit["components"]))}
    assert {part["id"]: part for part in build_board_plan(reordered, registry, settings)["parts"]} == parts

    uno = registry.create("uno")
    supplied = editing.add_component(circuit, uno, registry)
    supplied = _wire(registry, supplied, power, "P", uno, "5V")
    supplied = _wire(registry, supplied, ground, "P", uno, "GND")
    assert {part["id"] for part in build_board_plan(supplied, registry, settings)["parts"]} == {
        led["id"], resistor["id"], uno["id"],
    }

    connector_part = registry.create("relimate-2")
    externally_supplied = editing.add_component(circuit, connector_part, registry)
    externally_supplied = _wire(registry, externally_supplied, power, "P", connector_part, "1")
    externally_supplied = _wire(registry, externally_supplied, ground, "P", connector_part, "2")
    assert {part["id"] for part in build_board_plan(externally_supplied, registry, settings)["parts"]} == {
        led["id"], resistor["id"], connector_part["id"],
    }
    signal_driven = editing.add_component(circuit, uno, registry)
    signal_driven = _wire(registry, signal_driven, power, "P", uno, "D13")
    assert {part["id"] for part in build_board_plan(signal_driven, registry, settings)["parts"]} == {
        led["id"], resistor["id"], uno["id"],
    }


def test_virtual_port_does_not_bridge_physical_nets_and_junctions_do():
    from simulab_desktop.pcb.project import PcbProject, build_board_plan

    registry = create_registry()
    left, right, branch, debugger = [registry.create(kind) for kind in ("led", "resistor", "junction", "debugger")]
    project = _circuit(registry, left, right, branch, debugger)
    project = _wire(registry, project, left, "A", branch, "J")
    project = _wire(registry, project, branch, "J", right, "1")
    project = _wire(registry, project, left, "K", debugger, "DEBUG")
    project = _wire(registry, project, debugger, "DEBUG", right, "2")
    plan = build_board_plan(project, registry, PcbProject("Junction test"))
    parts = {part["id"]: part for part in plan["parts"]}
    assert set(parts) == {left["id"], right["id"]}
    assert parts[left["id"]]["pads"]["2"] == parts[right["id"]]["pads"]["1"]
    assert "1" not in parts[left["id"]]["pads"] and "2" not in parts[right["id"]]["pads"]
    assert any("virtual" in warning.lower() for warning in plan["warnings"])


def test_oscilloscope_is_omitted_without_removing_physical_net():
    from simulab_desktop.core.bench import scope_lab
    from simulab_desktop.pcb.project import PcbProject, build_board_plan

    registry = create_registry()
    components, wires = scope_lab(registry)
    source, top, bottom, scope = components
    circuit = _circuit(registry, *components)
    circuit["wires"] = wires
    plan = build_board_plan(circuit, registry, PcbProject("Bench example"))
    parts = {part["id"]: part for part in plan["parts"]}
    assert set(parts) == {top["id"], bottom["id"]}
    assert parts[top["id"]]["pads"]["2"] == parts[bottom["id"]]["pads"]["1"]
    assert all(any(part["label"] in warning for warning in plan["warnings"]) for part in (source, scope))


def test_native_footprint_maps_pins_and_rejects_other_component_kinds(tmp_path):
    from simulab_desktop.pcb.project import FootprintBinding, PcbProject, build_board_plan

    registry = create_registry()
    led, resistor = [registry.create(kind) for kind in ("led", "resistor")]
    circuit = _circuit(registry, led, resistor)
    circuit = _wire(registry, circuit, led, "A", resistor, "1")
    path = tmp_path / "custom.simulab-footprint.json"
    save_footprint(path, Footprint("Custom LED", "led", (Pad(number="7", pin_id="A"), Pad(number="8", pin_id="K", x=3))))
    plan = build_board_plan(circuit, registry, PcbProject("Custom", bindings={led["id"]: FootprintBinding(str(path))}))
    part = next(part for part in plan["parts"] if part["id"] == led["id"])
    assert part["footprint"] == str(path)
    assert set(part["mapped_pads"]) == {"7", "8"}
    assert set(part["pads"]) == {"7"}
    with pytest.raises(ValueError, match="component kind"):
        build_board_plan(circuit, registry, PcbProject("Wrong", bindings={resistor["id"]: FootprintBinding(str(path))}))


def test_explicit_empty_or_incomplete_binding_cannot_fall_back_to_suggestion():
    from simulab_desktop.pcb.project import FootprintBinding, PcbProject, build_board_plan, pcb_parts

    registry = create_registry()
    led, resistor = [registry.create(kind) for kind in ("led", "resistor")]
    circuit = _wire(registry, _circuit(registry, led, resistor), led, "A", resistor, "1")
    row = next(row for row in pcb_parts(circuit, registry) if row["id"] == led["id"])
    assert row["suggested"].pins["A"] == ("2",)
    assert row["pins"] == [{"id": "A", "label": "A", "used": True}, {"id": "K", "label": "K", "used": False}]
    with pytest.raises(ValueError, match="footprint"):
        build_board_plan(circuit, registry, PcbProject("Must assign", bindings={led["id"]: FootprintBinding()}))
    with pytest.raises(ValueError, match="A"):
        build_board_plan(circuit, registry, PcbProject("Must map", bindings={
            led["id"]: FootprintBinding("LED_THT:LED_D5.0mm", {"K": ("1",)}),
        }))


def test_excluded_series_instrument_never_becomes_a_route(tmp_path):
    from simulab_desktop.pcb.project import PcbProject, build_board_plan

    registry = create_registry()
    first, second, meter = [registry.create(kind) for kind in ("resistor", "resistor", "ammeter")]
    circuit = _wire(registry, _circuit(registry, first, second, meter), first, "1", meter, "POS")
    circuit = _wire(registry, circuit, meter, "NEG", second, "2")
    plan = build_board_plan(circuit, registry, PcbProject("Measurement"))
    assert len(plan["parts"]) == 2
    assert all(not part["pads"] for part in plan["parts"])
    assert any("ammeter" in warning.lower() for warning in plan["warnings"])


def test_pcb_project_roundtrips_assignments_and_keeps_last_valid_write(tmp_path):
    from simulab_desktop.pcb.project import FootprintBinding, PcbProject, board_path_for, load_pcb_project, save_pcb_project

    path = tmp_path / "Panel 1.simulab-pcb.json"
    project = PcbProject("Panel 1", width=42.5, height=19, bindings={
        "uno-1": FootprintBinding("Module:Arduino_UNO_R3", {"GND": ("6", "7", "29")}),
        "ammeter-1": FootprintBinding(excluded=True),
    })
    save_pcb_project(path, project)
    assert load_pcb_project(path) == project
    assert board_path_for(path) == Path(tmp_path / "Panel 1.kicad_pcb")
    with pytest.raises(ValueError, match="width"):
        save_pcb_project(path, PcbProject("Broken", width=float("nan")))
    assert load_pcb_project(path) == project


def test_pcb_project_guards_stale_settings_and_concurrent_updates(tmp_path):
    from simulab_desktop.pcb.project import (
        PcbProject, load_pcb_project_snapshot, pcb_project_revision, pcb_project_write, save_pcb_project,
    )

    path = tmp_path / "Panel.simulab-pcb.json"
    assert pcb_project_revision(path) is None
    with pcb_project_write(path, None):
        original_revision = save_pcb_project(path, PcbProject("Original"))
    original, first_reader = load_pcb_project_snapshot(path)
    assert first_reader == original_revision == pcb_project_revision(path)
    assert original.name == "Original"

    with pcb_project_write(path, original_revision):
        with pytest.raises(ValueError, match="another"):
            with pcb_project_write(path, first_reader):
                pytest.fail("An overlapping writer acquired the same manifest lock")
        latest = save_pcb_project(path, PcbProject("New board settings"))
    assert latest != original_revision
    with pytest.raises(ValueError, match="[Rr]eopen"):
        with pcb_project_write(path, first_reader):
            pytest.fail("A stale editor can overwrite the newer board settings")
    assert load_pcb_project_snapshot(path) == (PcbProject("New board settings"), latest)
