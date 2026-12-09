"""Exercise native sheet management and a real AVR circuit linked by named ports."""

from copy import deepcopy

from PySide6.QtCore import QRect, QRectF, QTimer, Qt
from PySide6.QtGui import QAction, QImage, QPainter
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
    if button_name is None:
        next(action for action in window.findChildren(QAction) if action.text() == "Sheet settings…").trigger()
    else:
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
        _configure_sheet(window, qtbot, None, "Outputs", 1800, 1150)
        assert window.sheet_controls.tabs.tabText(1) == "Outputs"
        sheet = next(sheet for sheet in window.project["sheets"] if sheet["id"] == indicators)
        assert (sheet["width"], sheet["height"]) == (1800, 1150)
        assert window.runtime.session == session and window.runtime_state == "paused"
        window._move_sheet(indicators, -1)
        assert window.sheet_controls.tabs.tabText(0) == "Outputs"
        assert set(window.scene.parts) == {"resistor-1", "led-1", blink_input[0], return_indicator[0]}
        assert window.runtime.session == session and window.runtime_state == "paused"
    finally:
        window.dirty = False
        window.close()


def test_blank_canvas_inspector_applies_standard_sizes_and_title_block(qtbot, tmp_path):
    from PySide6.QtCore import QPointF

    from simulab_desktop.ui.main_window import MainWindow

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    try:
        assert not window.sheet_controls.findChild(QPushButton, "sheet-settings")
        window.place_component("resistor", 260, 200)
        assert window.inspector.isVisible()
        window.view.fit_sheet()
        blank = window.view.mapFromScene(QPointF(80, 60))
        qtbot.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton, pos=blank)
        assert not window.scene.selected_components()
        panel = window.sheet_properties
        assert panel.isVisible() and not window.inspector.isVisible()
        assert all(button.text() != "Apply sheet settings" for button in panel.findChildren(QPushButton))
        panel.form.paper_size.setCurrentText("A4")
        panel.form.orientation.setCurrentText("Portrait")
        assert panel.form.width_field.value_mm() == 210
        assert panel.form.height_field.value_mm() == 297
        assert panel.form.width_field.isReadOnly()
        panel.form.title_fields["project"].setText("Pump control")
        panel.form.title_fields["author"].setText("A. Gupta")
        panel.form.show_title_block.setChecked(False)
        qtbot.keyClick(panel.form.title_fields["author"], Qt.Key.Key_Return)

        sheet, = window.project["sheets"]
        assert sheet["paperSize"] == "A4" and sheet["orientation"] == "portrait"
        assert (sheet["width"], sheet["height"]) == (210 * SYMBOL_UNITS_PER_MM, 297 * SYMBOL_UNITS_PER_MM)
        assert sheet["titleBlock"] == {"project": "Pump control", "author": "A. Gupta"}
        assert sheet["showTitleBlock"] is False
        window.undo()
        assert panel.form.paper_size.currentText() == "Custom"
        assert panel.form.show_title_block.isChecked()
        window.redo()
        assert panel.form.title_fields["author"].text() == "A. Gupta"
        assert not panel.form.show_title_block.isChecked()
    finally:
        window.dirty = False
        window.close()


def test_enter_commits_typed_sheet_dimension_and_component_value(qtbot, tmp_path):
    from simulab_desktop.ui.main_window import MainWindow

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window, before_close_func=lambda instance: setattr(instance, "dirty", False))
    window.show()
    window.code_window.hide()
    width = window.sheet_properties.form.width_field
    width.setFocus()
    width.selectAll()
    qtbot.keyClicks(width, "85")
    assert "sheets" not in window.project
    qtbot.keyClick(width, Qt.Key.Key_Enter)
    assert window.project["sheets"][0]["width"] == 85 * SYMBOL_UNITS_PER_MM

    window.place_component("resistor", 320, 200)
    field = window.inspector.fields["resistanceOhms"]
    field.setFocus()
    field.selectAll()
    qtbot.keyClicks(field, "330")
    assert window.project["components"][0]["properties"]["resistanceOhms"] != 330
    qtbot.keyClick(field, Qt.Key.Key_Return)
    assert window.project["components"][0]["properties"]["resistanceOhms"] == 330
    window.undo()
    assert window.project["components"][0]["properties"]["resistanceOhms"] != 330


def test_custom_page_orientation_retains_saved_measurements(qtbot):
    from simulab_desktop.ui.sheet_controls import SheetSettings

    sheet = {"id": "old", "name": "Legacy", "width": 873.25, "height": 1009.75}
    dialog = SheetSettings(sheet)
    qtbot.addWidget(dialog)
    assert dialog.form.paper_size.currentText() == "Custom"
    assert dialog.form.orientation.currentText() == "Portrait"
    assert dialog.metadata() == sheet
    dialog.form.orientation.setCurrentText("Landscape")
    updated = dialog.metadata()
    assert (updated["width"], updated["height"]) == (1009.75, 873.25)
    assert updated["orientation"] == "landscape"


def test_title_block_visibility_changes_only_lower_right_sheet(qtbot):
    from simulab_desktop.core.documents import new_workspace
    from simulab_desktop.ui.canvas import CircuitScene

    registry = create_registry()
    scene = CircuitScene(registry)
    project = new_workspace(registry)["circuit"]
    sheet = {"id": "sheet-1", "name": "Controller", "width": 1200, "height": 800,
             "titleBlock": {"project": "Pump Controls", "date": "2026-12-08"}}
    project["sheets"] = [sheet]

    def render():
        scene.set_project(project)
        image = QImage(1200, 800, QImage.Format.Format_ARGB32_Premultiplied)
        painter = QPainter(image)
        rectangle = QRectF(0, 0, 1200, 800)
        scene.render(painter, rectangle, rectangle)
        painter.end()
        return image

    shown = render()
    sheet["showTitleBlock"] = False
    hidden = render()
    assert shown.copy(QRect(0, 0, 630, 595)) == hidden.copy(QRect(0, 0, 630, 595))
    assert shown.copy(QRect(630, 595, 570, 205)) != hidden.copy(QRect(630, 595, 570, 205))
