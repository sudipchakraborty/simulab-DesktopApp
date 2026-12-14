"""@brief Check the live piezo input and its independent PCB harness terminals."""

import pytest

from simulab_desktop.core.registry import create_registry
from simulab_desktop.pcb.project import PcbProject, build_board_plan, pcb_parts

from test_runtime import Bridge, circuit, component, wire


def piezo_circuit():
    return circuit(extras=[component("piezo-pickup", "pickup"), component("resistor", "shunt", {"resistanceOhms": 1e6})],
                   wires=[wire("a0", "mcu", "A0", "pickup", "POS"),
                          wire("return", "mcu", "GND", "pickup", "NEG"),
                          wire("positive-shunt", "pickup", "POS", "shunt", "1"),
                          wire("negative-shunt", "pickup", "NEG", "shunt", "2")])


def test_live_piezo_pulse_quiets_and_keeps_the_loaded_avr_session():
    registry = create_registry()
    project = registry.engine_project(piezo_circuit())
    with pytest.raises(ValueError, match="knockVoltage"):
        registry.engine_project(circuit(extras=[component("piezo-pickup", "bad", {"knockVoltage": 5})]))
    bridge = Bridge()
    try:
        idle = bridge.load(project=project)
        assert idle["type"] == "snapshot", idle
        assert not idle["projection"]["components"]["pickup"]["values"]["active"]
        assert bridge.command("device", componentId="pickup", properties={"knock": False})["code"] == "INVALID_DEVICE"
        triggered = bridge.command("device", componentId="pickup", properties={"knock": True})
        assert triggered["type"] == "snapshot", triggered
        pulse = bridge.command("run", cycles=1600)
        peak = pulse["projection"]["components"]["pickup"]["values"]
        assert peak["active"] and 1.15 < peak["voltageV"] <= 1.25
        settled = bridge.command("run", cycles=70_000)
        assert settled["session"] == idle["session"]
        assert settled["snapshot"]["timeMicros"] > 3000
        assert settled["projection"]["components"]["pickup"]["values"] == {"active": False, "voltageV": None}
    finally:
        bridge.close()


def test_piezo_pcb_assigns_numbered_harness_pads_to_the_two_nets():
    circuit = piezo_circuit()
    registry = create_registry()
    row = next(part for part in pcb_parts(circuit, registry) if part["id"] == "pickup")
    assert row["catalog_mounting"] == "connector"
    binding = row["catalog_binding"]
    assert binding.pins == {"POS": ("1",), "NEG": ("2",)}
    project = PcbProject("Piezo pickup", bindings={"pickup": binding})
    parts = {part["id"]: part for part in build_board_plan(circuit, registry, project)["parts"]}
    harness = parts["pickup"]
    assert "_1x02_P5.08mm_Horizontal" in harness["footprint"]
    assert harness["pads"] == parts["shunt"]["pads"]
    assert harness["pads"]["1"] != harness["pads"]["2"]
