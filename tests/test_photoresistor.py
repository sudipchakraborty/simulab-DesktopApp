"""Verify the photoresistor in both desktop solver entry points."""

from dataclasses import replace
import json

import pytest

from simulab_desktop.components import component_definition, make_component_design
from simulab_desktop.core.documents import parse_project
from simulab_desktop.core.registry import create_registry
from test_dc_runtime import _circuit, bridge
from test_runtime import circuit, component, wire


def test_invalid_photoresistor_illuminance_is_rejected_in_authored_and_placed_parts():
    registry = create_registry()
    model = registry.get("ldr")
    draft = make_component_design("test-ldr", "ldr", model)
    with pytest.raises(ValueError, match="illuminanceLux"):
        component_definition(replace(draft, properties={"illuminanceLux": 100_001}), model)

    instance = registry.create("ldr")
    instance["properties"]["illuminanceLux"] = -1
    project = {"schemaVersion": "1.4.0", "name": "LDR test", "components": [instance], "wires": []}
    with pytest.raises(ValueError, match="illuminanceLux"):
        parse_project(json.dumps(project), registry)


def test_photoresistor_sets_the_boardless_divider_voltage(bridge):
    definition = create_registry().get("ldr")
    assert definition["category"] == "Optoelectronics"
    assert [pin["id"] for pin in definition["pins"]] == ["1", "2"]
    project = _circuit(
        {"supply": "dc-supply", "fixed": "resistor", "sensor": "ldr"},
        [("supply", "POS", "fixed", "1"), ("fixed", "2", "sensor", "1"),
         ("sensor", "2", "supply", "NEG")],
        {"supply": {"voltage": 5}, "fixed": {"resistanceOhms": 10_000}},
    )
    sensor = next(part for part in project["components"] if part["id"] == "sensor")
    for lux, resistance in ((0, 1_000_000), (100, 10_000), (100_000, 100)):
        sensor["properties"]["illuminanceLux"] = lux
        reply = bridge.command("solve-dc", project=project)
        assert reply["type"] == "dc-snapshot", reply
        values = reply["projection"]["components"]["sensor"]["values"]
        expected_voltage = 5 * resistance / (10_000 + resistance)
        assert values["illuminanceLux"] == lux
        assert values["resistanceOhms"] == pytest.approx(resistance)
        assert values["voltageV"] == pytest.approx(expected_voltage)
        assert values["currentA"] == pytest.approx(expected_voltage / resistance)


def test_photoresistor_live_light_changes_reach_real_avr_firmware(bridge):
    project = circuit(extras=[component("resistor", "fixed", {"resistanceOhms": 10_000}),
                              component("ldr", "sensor", {"illuminanceLux": 0})], wires=[
        wire("power", "mcu", "5V", "fixed", "1"),
        wire("divider", "fixed", "2", "sensor", "1"),
        wire("input", "sensor", "1", "mcu", "D2"),
        wire("return", "sensor", "2", "mcu", "GND"),
    ])
    loaded = bridge.load(fixture="input-mirror.hex", project=project)
    assert loaded["type"] == "snapshot", loaded
    dark = bridge.command("run", cycles=20_000)
    assert dark["snapshot"]["gpio"]["D11"] == 1
    invalid = bridge.command("device", componentId="sensor", properties={"illuminanceLux": -1})
    assert invalid["type"] == "error" and invalid["code"] == "INVALID_DEVICE"
    changed = bridge.command("device", componentId="sensor", properties={"illuminanceLux": 100_000})
    assert changed["type"] == "snapshot", changed
    assert changed["snapshot"]["cycles"] == dark["snapshot"]["cycles"]
    bright = bridge.command("run", cycles=20_000)
    assert bright["snapshot"]["gpio"]["D11"] == 0
    assert bright["projection"]["components"]["sensor"]["values"]["resistanceOhms"] == 100


def test_photoresistor_illuminance_is_editable_and_undoable_while_running(qtbot, tmp_path):
    from PySide6.QtCore import Qt

    from simulab_desktop.core.editing import connect
    from simulab_desktop.ui.main_window import MainWindow

    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    try:
        window.library.search.setText("photoresistor")
        row = window.library._rows["ldr"]
        assert not row.isHidden() and row.parent().text(0) == "OPTOELECTRONICS"
        window.place_component("ldr", 450, 220)
        window.place_component("dc-supply", 120, 150)
        sensor, supply = window.project["components"]
        project = connect(window.project, {"componentId": supply["id"], "pinId": "POS"},
                          {"componentId": sensor["id"], "pinId": "1"}, registry)
        project = connect(project, {"componentId": sensor["id"], "pinId": "2"},
                          {"componentId": supply["id"], "pinId": "NEG"}, registry)
        window.commit_project(project)
        window.scene.select_components([sensor["id"]])
        window.docks["inspector"].show()
        field = window.inspector.fields["illuminanceLux"]
        assert window.inspector.form.labelForField(field).text() == "Illuminance (lux)"
        assert (field.minimum(), field.value(), field.maximum()) == (0, 100, 100_000)
        window.run_action.trigger()
        qtbot.waitUntil(lambda: window.runtime_owner == "bench" and window.runtime_state == "running", timeout=8000)
        qtbot.waitUntil(lambda: "Effective resistance: 10,000 Ω" in window.inspector.live.toPlainText(), timeout=4000)
        session = window.runtime.session
        field.setValue(0)
        qtbot.mouseClick(window.inspector.apply_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: "Effective resistance: 1,000,000 Ω" in window.inspector.live.toPlainText(), timeout=4000)
        assert window.project["components"][0]["properties"]["illuminanceLux"] == 0
        window.undo()
        qtbot.waitUntil(lambda: "Effective resistance: 10,000 Ω" in window.inspector.live.toPlainText(), timeout=4000)
        assert window.project["components"][0]["properties"]["illuminanceLux"] == 100
        assert window.runtime.session == session and window.runtime_state == "running"
    finally:
        window.dirty = False
        window.close()
