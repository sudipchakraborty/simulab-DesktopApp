"""Exercise the added catalog through native UI, real circuit solving and compiled AVR SPI."""

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest
from PySide6.QtCore import QPointF, QTimer, Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu

from simulab_desktop.core.documents import new_workspace, parse_project
from simulab_desktop.core.editing import add_component, connect
from simulab_desktop.core.registry import create_registry
from simulab_desktop.paths import resource_path
from simulab_desktop.ui.main_window import MainWindow
from test_runtime import Bridge, circuit, component, wire


def test_reusable_logic_models():
    result = subprocess.run([shutil.which("node") or "node", "--test", str(Path(__file__).with_name("native_parts_models.mjs"))],
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


def test_native_catalog_round_trip_and_compatible_resistor_export():
    registry = create_registry()
    design = new_workspace(registry)["circuit"]
    resistor = registry.create("resistor-1000")
    design = add_component(design, resistor, registry)
    assert registry.browser_project(design)["components"][0]["properties"]["resistanceOhms"] == 1000
    assert registry.browser_project(design)["components"][0]["kind"] == "resistor"
    keypad = registry.create("keypad-4x4")
    keypad["properties"]["keys"] = "5, D, 5"
    design = add_component(design, keypad, registry)
    assert parse_project(json.dumps(design), registry)["components"][1]["properties"]["keys"] == "5D"
    with pytest.raises(ValueError, match="Browser export cannot represent"):
        registry.browser_project(design)
    assert registry.engine_project(design)["components"][1]["kind"] == "keypad-4x4"


def test_lm35_feeds_real_dc_meter():
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    for kind, identity, values in [
        ("dc-supply", "supply", {"voltage": 5}), ("lm35", "sensor", {"temperatureC": 42}),
        ("voltmeter", "meter", {}),
    ]:
        part = registry.create(kind)
        part["id"] = identity
        part["properties"].update(values)
        project = add_component(project, part, registry)
    for a, ap, b, bp in [
        ("supply", "POS", "sensor", "VCC"), ("supply", "NEG", "sensor", "GND"),
        ("sensor", "OUT", "meter", "POS"), ("supply", "NEG", "meter", "NEG"),
    ]:
        project = connect(project, {"componentId": a, "pinId": ap}, {"componentId": b, "pinId": bp}, registry)
    bridge = Bridge()
    try:
        reply = bridge.command("solve-dc", project=registry.engine_project(project))
        assert reply["type"] == "dc-snapshot", reply
        assert reply["projection"]["components"]["meter"]["values"]["voltageV"] == pytest.approx(0.42)
    finally:
        bridge.close()


def _avr_tool(name):
    path = shutil.which(name)
    if path:
        return path
    arduino_data = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Arduino15"
    paths = sorted(arduino_data.glob(f"packages/arduino/tools/avr-gcc/*/bin/{name}.exe"))
    if paths:
        return str(paths[-1])
    pytest.skip("The real AVR GCC toolchain is required to compile this firmware fixture.")


@pytest.mark.parametrize("complete_bus", [True, False])
def test_real_atmega328p_uses_hardware_spi_to_write_and_read_sd_block(tmp_path, complete_bus):
    elf = tmp_path / "sd.elf"
    image = tmp_path / "sd.hex"
    subprocess.run([_avr_tool("avr-gcc"), "-mmcu=atmega328p", "-Os", str(Path(__file__).with_name("sd_spi_firmware.c")),
                    "-o", str(elf)], check=True, timeout=20)
    subprocess.run([_avr_tool("avr-objcopy"), "-O", "ihex", "-R", ".eeprom", str(elf), str(image)],
                   check=True, timeout=20)
    wiring = [("5V", "VCC"), ("GND", "GND"), ("D10", "CS"), ("D11", "MOSI"), ("D13", "SCK")]
    if complete_bus:
        wiring.append(("D12", "MISO"))
    project = circuit(extras=[component("microsd-module", "card")],
                      wires=[wire(f"w{i}", "mcu", board_pin, "card", pin)
                             for i, (board_pin, pin) in enumerate(wiring)])
    bridge = Bridge()
    try:
        loaded = bridge.command("load", target="uno", project=project, hex=image.read_text("ascii"))
        assert loaded["type"] == "snapshot", loaded
        assert loaded["capabilities"]["spi"] is True
        reply = bridge.command("run", cycles=250_000)
        assert reply["type"] == "snapshot", reply
        gpio = reply["snapshot"]["gpio"]
        assert gpio["D7"] == 1 and gpio["D6"] == 0 and gpio["D2"] == 0 and gpio["D1"] == 0
        assert gpio["D0"] == (0 if complete_bus else 1), gpio
        state = reply["projection"]["components"]["card"]["values"]
        assert state["blocksRead"] == state["blocksWritten"] == int(complete_bus)
        monitor = reply["projection"]["busMonitor"]
        assert 0 < len(monitor["spi"]) <= 128
        assert all(byte["accepted"] for byte in monitor["spi"])
        assert any(byte["tx"] == 255 and byte["rx"] == 0x92 for byte in monitor["spi"]) is complete_bus
        if complete_bus:
            assert monitor["dropped"]["spi"] > 0
        else:
            assert all(byte["rx"] == 255 for byte in monitor["spi"])
        refreshed = bridge.command("snapshot")
        assert refreshed["projection"]["busMonitor"]["spi"] == []
    finally:
        bridge.close()


def test_controller_menu_loads_real_hex_and_keypad_stays_live(qtbot, tmp_path, monkeypatch):
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    try:
        window.place_component("uno", 250, 180)
        board = next(item for item in window.scene.parts.values() if item.component["kind"] == "uno")
        window.place_component("keypad-4x4", 540, 180)
        keypad = next(item for item in window.scene.parts.values() if item.component["kind"] == "keypad-4x4")
        used = []
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (
            used.append(args[3]) or str(resource_path("firmware", "blink-uart.hex")), ""))
        position = window.view.mapFromScene(board.mapToScene(QPointF(80, 62)))
        def activate_firmware_item():
            menu = QApplication.activePopupWidget()
            if isinstance(menu, QMenu):
                action = next(a for a in menu.actions() if a.text() == "Load Intel HEX firmware…")
                action.trigger()
                menu.close()
        QTimer.singleShot(120, activate_firmware_item)
        qtbot.mouseClick(window.view.viewport(), Qt.MouseButton.RightButton, pos=position)
        qtbot.waitUntil(lambda: window.runtime_state == "ready", timeout=5000)
        assert used == ["Intel HEX (*.hex)"]
        window.start_loaded()
        qtbot.waitUntil(lambda: window.runtime_state == "running", timeout=5000)
        session = window.runtime.session
        position = window.view.mapFromScene(keypad.mapToScene(QPointF(58, 63)))
        qtbot.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton, pos=position)
        qtbot.waitUntil(lambda: keypad.state.get("values", {}).get("keys") == "1", timeout=5000)
        assert window.runtime.session == session
    finally:
        window.dirty = False
        window.close()
