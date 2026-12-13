"""Exercise per-controller firmware on independently wired native circuits."""

import pytest
from PySide6.QtCore import QPointF, QTimer, Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu

from simulab_desktop.core import editing
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.simulation_exclusion import EXCLUDE_FROM_SIMULATION
from simulab_desktop.paths import resource_path
from simulab_desktop.ui.main_window import MainWindow


def _connect(project, registry, source, source_pin, destination, destination_pin):
    return editing.connect(project, {"componentId": source["id"], "pinId": source_pin},
                           {"componentId": destination["id"], "pinId": destination_pin}, registry)


def test_controller_islands_reject_implicit_shared_nets_and_keep_independent_wires():
    from simulab_desktop.core.controller_islands import ControllerIslands

    registry = create_registry()
    first, second = registry.create("uno"), registry.create("nano")
    left_port, right_port = registry.create("input-port"), registry.create("output-port")
    first_led, second_led = registry.create("led"), registry.create("led")
    left_port["properties"]["netName"] = "A"
    right_port["properties"]["netName"] = "B"
    project = {"schemaVersion": "1.4.0", "name": "Controller islands", "wires": [],
               "components": [first, second, left_port, right_port, first_led, second_led]}
    project = _connect(project, registry, first, "D13", first_led, "A")
    project = _connect(project, registry, first, "GND", left_port, "P")
    project = _connect(project, registry, second, "D12", second_led, "A")
    project = _connect(project, registry, second, "GND", right_port, "P")
    targets = {first["id"]: "uno", second["id"]: "nano"}

    islands = ControllerIslands(project, targets)
    result = islands.project_for(first["id"])
    assert {part["id"] for part in result["components"]} == {first["id"], first_led["id"], left_port["id"]}
    assert len(result["wires"]) == 2

    next(part for part in project["components"] if part["id"] == right_port["id"])["properties"]["netName"] = "A"
    with pytest.raises(ValueError, match="electrically separate"):
        ControllerIslands(project, targets).project_for(first["id"])


def test_controller_islands_ignore_an_excluded_component_between_controllers():
    from simulab_desktop.core.controller_islands import ControllerIslands

    registry = create_registry()
    first, second, resistor = (registry.create(kind) for kind in ("uno", "nano", "resistor"))
    project = {"schemaVersion": "1.4.0", "name": "Controller islands", "wires": [],
               "components": [first, second, resistor]}
    project = _connect(project, registry, first, "D2", resistor, "1")
    project = _connect(project, registry, second, "D2", resistor, "2")
    targets = {first["id"]: "uno", second["id"]: "nano"}
    with pytest.raises(ValueError, match="electrically separate"):
        ControllerIslands(project, targets).project_for(first["id"])

    project["components"][-1]["properties"][EXCLUDE_FROM_SIMULATION] = True
    islands = ControllerIslands(project, targets)
    for board in (first, second):
        result = islands.project_for(board["id"])
        assert [part["id"] for part in result["components"]] == [board["id"]]
        assert not result["wires"]
    assert len(project["wires"]) == 2


def test_two_real_controller_images_from_canvas_menu_run_together(qtbot, tmp_path, monkeypatch):
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    files = iter(("blink-uart.hex", "alternate-d12.hex"))
    requests = []

    def select_file(*args):
        requests.append(args[3])
        return str(resource_path("firmware", next(files))), ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", select_file)
    try:
        window.place_component("uno", 230, 130)
        window.place_component("uno", 555, 130)
        first, second = window.project["components"]
        window.view.fit_circuit()

        def choose_firmware():
            menu = QApplication.activePopupWidget()
            if isinstance(menu, QMenu):
                next(action for action in menu.actions() if action.text() == "Load Intel HEX firmware…").trigger()
                menu.close()

        for count, board in enumerate((first, second), 1):
            item = window.scene.parts[board["id"]]
            position = window.view.mapFromScene(item.mapToScene(QPointF(80, 62)))
            QTimer.singleShot(120, choose_firmware)
            qtbot.mouseClick(window.view.viewport(), Qt.MouseButton.RightButton, pos=position)
            qtbot.waitUntil(lambda: len(requests) == count, timeout=4000)
        assert requests == ["Intel HEX (*.hex)"] * 2
        qtbot.waitUntil(lambda: window.runtime_state == "ready", timeout=15000)
        window.start_loaded()
        first_id, second_id = first["id"], second["id"]

        def separate_outputs():
            outputs = window.controller_runtime.gpio_by_controller()
            primary, alternate = outputs.get(first_id, {}), outputs.get(second_id, {})
            return (primary.get("D13") in {0, 1} and primary.get("D12") not in {0, 1}
                    and alternate.get("D12") in {0, 1} and alternate.get("D13") not in {0, 1})

        qtbot.waitUntil(separate_outputs, timeout=15000)
        qtbot.waitUntil(lambda: window.state_label.text() == "2/2 controllers running", timeout=5000)
        window.pause_simulation()
        qtbot.waitUntil(lambda: window.runtime_state == "paused", timeout=5000)
        window.start_loaded()
        qtbot.waitUntil(lambda: window.state_label.text() == "2/2 controllers running", timeout=5000)
        window.stop_simulation()
        qtbot.waitUntil(lambda: window.runtime_state == "stopped", timeout=5000)
        window.reset_simulation()
        qtbot.waitUntil(lambda: window.runtime_state == "ready", timeout=5000)
        assert window.time_label.text() == "0.000 s"
        window.place_component("resistor", 890, 130)
        assert window.runtime_state == "unloaded"
        assert window.controller_runtime.labels() == {first_id: "blink-uart.hex", second_id: "alternate-d12.hex"}
        window.start_loaded()
        qtbot.waitUntil(lambda: window.state_label.text() == "2/2 controllers running", timeout=10000)
        qtbot.waitUntil(separate_outputs, timeout=10000)
    finally:
        window.dirty = False
        window.close()


@pytest.mark.parametrize("s3_kind", ["yd-esp32-s3-n16r8", "yd-esp32-s3-n16r8-grouped"],
                         ids=["original", "grouped"])
def test_avr_hex_and_s3_bin_run_with_separate_devices_and_clocks(qtbot, tmp_path, monkeypatch, s3_kind):
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    merged = tmp_path / "s3.merged.bin"
    merged.write_bytes(resource_path("firmware", "esp32s3-reference.bin").read_bytes().ljust(4 * 1024 * 1024, b"\xff"))
    selections = {
        "Intel HEX (*.hex)": resource_path("firmware", "blink-uart.hex"),
        "Merged S3 flash (*.bin)": merged,
    }
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(selections[args[3]]), ""))
    try:
        window.place_component("uno", 230, 130)
        window.place_component(s3_kind, 555, 130)
        window.place_component("serial-monitor", 555, 375)
        uno, s3, console = window.project["components"]
        assert window._controller_targets() == {uno["id"]: "uno", s3["id"]: "esp32s3"}
        window.commit_project(_connect(window.project, window.registry, s3, "CONSOLE", console, "CONSOLE"))
        window._load_controller_firmware(uno["id"])
        window._load_controller_firmware(s3["id"])
        window.start_loaded()
        qtbot.waitUntil(lambda: window.state_label.text() == "2/2 controllers running", timeout=15000)
        qtbot.waitUntil(lambda: ">>>" in window.instruments._states.get(console["id"], {}).get("log", ""),
                        timeout=25000)
        window._instrument_action(console["id"], "send", "from machine import Pin; Pin(4, Pin.OUT).value(1)")
        qtbot.waitUntil(lambda: window.controller_runtime.gpio_by_controller().get(s3["id"], {}).get("GPIO4") == 1,
                        timeout=20000)
        gpio = window.controller_runtime.gpio_by_controller()
        assert gpio[uno["id"]]["D13"] in {0, 1}
        assert "GPIO4" not in gpio[uno["id"]]
        assert "D13" not in gpio[s3["id"]]
    finally:
        window.dirty = False
        window.close()


def test_group_waits_for_all_firmware_validation_before_starting(qtbot, tmp_path, monkeypatch):
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    invalid = tmp_path / "invalid.hex"
    invalid.write_text("Not Intel HEX", encoding="ascii")
    files = iter((resource_path("firmware", "blink-uart.hex"), invalid))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(next(files)), ""))
    try:
        window.place_component("uno", 230, 130)
        window.place_component("uno", 555, 130)
        first, second = window.project["components"]
        window._load_controller_firmware(first["id"])
        window._load_controller_firmware(second["id"])
        window.start_loaded()
        qtbot.waitUntil(lambda: window.controller_runtime.states() == {first["id"]: "ready", second["id"]: "error"},
                        timeout=15000)
        assert window.controller_runtime.latest_time() == 0
        assert "Arduino Uno:" in window.output.log.toPlainText()
    finally:
        window.dirty = False
        window.close()
