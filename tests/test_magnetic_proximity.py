"""Exercise the magnet control through Hardware and the real electrical runtime."""

from PySide6.QtCore import Qt

from simulab_desktop.core.editing import connect
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.main_window import MainWindow
from test_runtime import Bridge, circuit, wire


def test_reed_switch_changes_live_current_as_the_magnet_moves(qtbot, tmp_path):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    try:
        supply = registry.create("power-5v", 100, 180)
        reed = registry.create("magnetic-proximity-switch", 250, 180)
        resistor = registry.create("resistor", 430, 180)
        led = registry.create("led-red", 610, 180)
        ground = registry.create("power-ground", 780, 180)
        project = {**window.project, "components": [supply, reed, resistor, led, ground]}
        for first, first_pin, second, second_pin in (
            (supply, "P", reed, "1"), (reed, "2", resistor, "1"),
            (resistor, "2", led, "A"), (led, "K", ground, "P"),
        ):
            project = connect(project, {"componentId": first["id"], "pinId": first_pin},
                              {"componentId": second["id"], "pinId": second_pin}, registry)
        window.commit_project(project)
        window.scene.select_components([reed["id"]])
        magnet = window.inspector.fields["pressed"]
        assert window.inspector.form.labelForField(magnet).text() == "Magnet near switch"
        assert not magnet.isChecked()
        window.run_action.trigger()
        qtbot.waitUntil(lambda: window.runtime_owner == "bench" and window.runtime_state == "running", timeout=5000)
        lamp = window.scene.parts[led["id"]]
        assert lamp.lit is not True

        window.view.fit_circuit()
        switch = window.scene.parts[reed["id"]]
        position = window.view.mapFromScene(switch.sceneBoundingRect().center())
        qtbot.mouseDClick(window.view.viewport(), Qt.MouseButton.LeftButton, pos=position)
        qtbot.waitUntil(lambda: lamp.lit is True, timeout=3000)
        assert switch.state["values"]["pressed"] is True
        session = window.runtime.session
        qtbot.mouseDClick(window.view.viewport(), Qt.MouseButton.LeftButton, pos=position)
        qtbot.waitUntil(lambda: lamp.lit is not True, timeout=3000)
        assert switch.state["values"]["pressed"] is False
        assert window.runtime.session == session
    finally:
        window.dirty = False
        window.close()


def test_reed_switch_drives_firmware_input_and_preserves_the_saved_contact():
    registry = create_registry()
    reed = registry.create("magnetic-proximity-switch")
    project = circuit(extras=[reed], wires=[
        wire("signal", "mcu", "D2", reed["id"], "1"),
        wire("return", "mcu", "GND", reed["id"], "2"),
    ])
    assert registry.browser_project(project)["components"][1]["kind"] == "switch"
    runtime = Bridge()
    try:
        loaded = runtime.load(fixture="input-mirror.hex", project=registry.engine_project(project))
        assert loaded["type"] == "snapshot", loaded
        for magnet_near, output in ((False, 1), (True, 0), (False, 1)):
            reply = runtime.command("device", componentId=reed["id"], properties={"pressed": magnet_near})
            assert reply["projection"]["components"][reed["id"]]["values"]["pressed"] is magnet_near
            running = runtime.command("run", cycles=2000)
            assert running["snapshot"]["gpio"]["D11"] == output
        assert reed["properties"]["pressed"] is False
    finally:
        runtime.close()


def test_model_development_opens_the_selected_reed_and_its_footprint(qtbot, tmp_path):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    try:
        window.scene.request_place.emit("magnetic-proximity-switch", 100, 150)
        reed, = window.project["components"]
        window.scene.select_components([reed["id"]])
        window._open_component_workspace()
        workspace = window._component_workspace
        assert workspace.component.selected_kind == reed["kind"]
        assert workspace.footprint_pane.component_kind == reed["kind"]
        assert reed["properties"]["designator"] == "SW1"
    finally:
        window.dirty = False
        window.close()
