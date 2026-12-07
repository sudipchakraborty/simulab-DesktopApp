"""Exercise native sheet management and a real AVR circuit linked by named ports."""

from copy import deepcopy

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLineEdit, QPushButton

from simulab_desktop.components import SYMBOL_UNITS_PER_MM
from simulab_desktop.core.registry import create_registry
from simulab_desktop.paths import resource_path
from simulab_desktop.ui.editor_grid import LengthSpinBox


def _configure_sheet(window, qtbot, button_name, name, width, height):
    accepted = []

    def fill_dialog():
        dialog = QApplication.activeModalWidget()
        try:
            assert dialog.objectName() == "sheet-settings-dialog"
            dialog.findChild(QLineEdit, "sheet-name").setText(name)
            dialog.findChild(LengthSpinBox, "sheet-width").set_value_mm(width / SYMBOL_UNITS_PER_MM)
            dialog.findChild(LengthSpinBox, "sheet-height").set_value_mm(height / SYMBOL_UNITS_PER_MM)
            buttons = dialog.findChild(QDialogButtonBox)
            qtbot.mouseClick(buttons.button(QDialogButtonBox.StandardButton.Ok), Qt.MouseButton.LeftButton)
            accepted.append(True)
        finally:
            if dialog is not None and dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(25, fill_dialog)
    qtbot.mouseClick(window.findChild(QPushButton, button_name), Qt.MouseButton.LeftButton)
    assert accepted


def _click_sheet(window, qtbot, index):
    tabs = window.sheet_controls.tabs
    qtbot.mouseClick(tabs, Qt.MouseButton.LeftButton, pos=tabs.tabRect(index).center())
    assert window.scene.sheet_id == tabs.tabData(index)


def _place_port(window, qtbot, kind, name, x, y):
    assert kind in window.library.visible_kinds()
    window.place_component(kind, x, y)
    port_id, = window.scene.selected_components()
    window.inspector.fields["netName"].setText(name)
    qtbot.mouseClick(window.inspector.apply_button, Qt.MouseButton.LeftButton)
    assert window.scene.parts[port_id].component["properties"]["netName"] == name
    return port_id, "P"


def _wire(window, source, destination):
    def endpoint(part_pin):
        component, pin = part_pin
        return {"componentId": component, "pinId": pin}

    previous_count = len(window.project["wires"])
    window.scene.connect_pins(endpoint(source), endpoint(destination))
    assert len(window.project["wires"]) == previous_count + 1


def test_named_ports_link_a_real_avr_circuit_across_saved_sheets(qtbot, tmp_path):
    from simulab_desktop.ui.main_window import MainWindow

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    try:
        example = resource_path("examples", "uno-blink.json")
        assert window.open_path(example, example=True, confirm=False)
        _configure_sheet(window, qtbot, "add-sheet", "Indicators", 1600, 1000)
        indicators = window.scene.sheet_id
        assert window.sheet_controls.tabs.tabText(1) == "Indicators"
        assert not window.scene.parts

        project = deepcopy(window.project)
        for part in project["components"]:
            if part["id"] in {"resistor-1", "led-1"}:
                part["sheetId"] = indicators
        project["wires"] = [wire for wire in project["wires"] if wire["id"] not in {"wire-1", "wire-3"}]
        window.commit_project(project)
        assert set(window.scene.parts) == {"resistor-1", "led-1"}
        assert set(window.scene.wires) == {"wire-2"}
        blink_input = _place_port(window, qtbot, "input-port", "Blink", 240, 90)
        return_indicator = _place_port(window, qtbot, "bidirectional-port", "Return", 940, 245)
        _wire(window, blink_input, ("resistor-1", "1"))
        _wire(window, ("led-1", "K"), return_indicator)

        _click_sheet(window, qtbot, 0)
        assert set(window.scene.parts) == {"uno-1", "switch-1"}
        blink_output = _place_port(window, qtbot, "output-port", "Blink", 560, 100)
        return_controller = _place_port(window, qtbot, "bidirectional-port", "Return", 560, 220)
        _wire(window, ("uno-1", "D13"), blink_output)
        _wire(window, ("uno-1", "GND"), return_controller)

        workspace = tmp_path / "cross-sheet.simulab.json"
        assert window.save_to(workspace)
        saved = deepcopy(window.project)
        assert window.open_path(workspace, confirm=False)
        assert window.project == saved
        _click_sheet(window, qtbot, 1)
        assert window.scene.sheet_id == indicators

        window.set_speed("realtime")
        window.load_reference()
        qtbot.waitUntil(lambda: window.runtime_state in {"ready", "error"}, timeout=10000)
        assert window.runtime_state == "ready", window.output.log.toPlainText()
        window.start_loaded()
        qtbot.waitUntil(lambda: window.scene.parts["led-1"].lit is True, timeout=10000)
        window.pause_simulation()
        qtbot.waitUntil(lambda: window.runtime_state == "paused", timeout=3000)
        session = window.runtime.session
        led_state = window.scene.parts["led-1"].lit
        assert led_state is not None

        _click_sheet(window, qtbot, 0)
        assert "led-1" not in window.scene.parts
        _click_sheet(window, qtbot, 1)
        assert window.scene.parts["led-1"].lit is led_state
        _configure_sheet(window, qtbot, "sheet-settings", "Outputs", 1800, 1150)
        assert window.sheet_controls.tabs.tabText(1) == "Outputs"
        sheet = next(sheet for sheet in window.project["sheets"] if sheet["id"] == indicators)
        assert (sheet["width"], sheet["height"]) == (1800, 1150)
        assert window.runtime.session == session and window.runtime_state == "paused"
    finally:
        window.dirty = False
        window.close()
