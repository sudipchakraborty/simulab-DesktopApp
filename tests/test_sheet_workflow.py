"""Exercise native sheet management and a real AVR circuit linked by named ports."""

from copy import deepcopy
from datetime import date

from PySide6.QtCore import QRect, QRectF, QTimer, Qt
from PySide6.QtGui import QAction, QImage, QPainter
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLineEdit, QPushButton

from simulab_desktop.components import SYMBOL_UNITS_PER_MM
from simulab_desktop.core import editing
from simulab_desktop.core.documents import new_workspace, save_document
from simulab_desktop.core.registry import create_registry
from simulab_desktop.paths import resource_path
from simulab_desktop.ui.editor_grid import LengthSpinBox


def _configure_sheet(window, qtbot, button_name, name, width, height):
    accepted = []

    def fill_dialog():
        dialog = QApplication.activeModalWidget()
        try:
            assert dialog.objectName() == "sheet-settings-dialog"
            assert dialog.findChild(QLineEdit, "sheet-title-date").isReadOnly()
            assert dialog.findChild(QLineEdit, "sheet-title-revision").isReadOnly()
            dialog.findChild(QLineEdit, "sheet-name").setText(name)
            width_field = dialog.findChild(LengthSpinBox, "sheet-width")
            height_field = dialog.findChild(LengthSpinBox, "sheet-height")
            assert width_field.isVisible() and height_field.isVisible()
            width_field.set_value_mm(width / SYMBOL_UNITS_PER_MM)
            height_field.set_value_mm(height / SYMBOL_UNITS_PER_MM)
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
        assert window.project["sheets"][1]["titleBlock"] == {"date": date.today().isoformat(), "revision": "0"}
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
        paper_size = panel.form.paper_size
        assert paper_size.itemText(paper_size.findData("A4")) == "A4 (210 × 297 mm)"
        assert paper_size.itemText(paper_size.findData("A3")) == "A3 (297 × 420 mm)"
        custom_button = panel.findChild(QPushButton, "sheet-edit-custom-size")
        assert custom_button.isVisible()
        paper_size.setCurrentIndex(paper_size.findData("A4"))
        assert custom_button.isHidden()
        assert panel.form.width_field.isHidden() and panel.form.height_field.isHidden()
        assert panel.form.width_field.value_mm() == 297
        assert panel.form.height_field.value_mm() == 210
        panel.form.orientation.setCurrentText("Portrait")
        assert panel.form.width_field.value_mm() == 210
        assert panel.form.height_field.value_mm() == 297
        panel.form.title_fields["project"].setText("Pump control")
        panel.form.title_fields["author"].setText("A. Gupta")
        panel.form.show_title_block.setChecked(False)
        qtbot.keyClick(panel.form.title_fields["author"], Qt.Key.Key_Return)

        sheet, = window.project["sheets"]
        assert sheet["paperSize"] == "A4" and sheet["orientation"] == "portrait"
        assert (sheet["width"], sheet["height"]) == (210 * SYMBOL_UNITS_PER_MM, 297 * SYMBOL_UNITS_PER_MM)
        assert sheet["titleBlock"] == {"project": "Pump control", "author": "A. Gupta",
                                       "date": date.today().isoformat(), "revision": "2"}
        assert sheet["showTitleBlock"] is False
        window.undo()
        assert paper_size.currentData() == "Custom"
        assert panel.form.width_field.isHidden() and panel.form.height_field.isHidden()
        assert custom_button.isVisible()
        assert panel.form.show_title_block.isChecked()
        window.redo()
        assert panel.form.title_fields["author"].text() == "A. Gupta"
        assert not panel.form.show_title_block.isChecked()
        workspace = tmp_path / "standard-paper.simulab.json"
        assert window.save_to(workspace)
        assert window.open_path(workspace, confirm=False)
        assert paper_size.currentData() == "A4" and paper_size.currentText() == "A4 (210 × 297 mm)"
        assert panel.form.orientation.currentData() == "portrait"
    finally:
        window.dirty = False
        window.close()


def test_automatic_title_block_revisions_track_only_the_edited_sheet(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.ui import main_window

    registry = create_registry()
    original = new_workspace(registry)
    original["circuit"]["sheets"] = [
        {"id": "overview", "name": "Overview", "width": 1200, "height": 800,
         "titleBlock": {"date": "2024-03-07", "revision": "2"}},
        {"id": "detail", "name": "Detail", "width": 1200, "height": 800,
         "titleBlock": {"date": "2024-03-08", "revision": "B"}},
    ]
    workspace = tmp_path / "revisions.simulab.json"
    save_document(workspace, original, registry)

    window = main_window.MainWindow(registry, data_dir=tmp_path / "profile", restore=False)
    qtbot.addWidget(window, before_close_func=lambda instance: setattr(instance, "dirty", False))
    window.show()
    window.code_window.hide()
    assert window.open_path(workspace, confirm=False)

    revise_sheets = main_window.revise_sheets
    modification_day = date(2025, 1, 12)

    def revise_on_test_date(previous, proposed, **options):
        return revise_sheets(previous, proposed, day=modification_day, **options)

    monkeypatch.setattr(main_window, "revise_sheets", revise_on_test_date)

    def stamps():
        return [sheet["titleBlock"] for sheet in window.project["sheets"]]

    overview, detail = [sheet["titleBlock"] for sheet in original["circuit"]["sheets"]]
    fields = window.sheet_properties.form.title_fields
    for key in ("date", "revision"):
        assert fields[key].isReadOnly()
        fields[key].selectAll()
        qtbot.keyClicks(fields[key], "123")
        assert fields[key].text() == overview[key]
    _click_sheet(window, qtbot, 1)
    assert fields["date"].text() == detail["date"] and fields["revision"].text() == detail["revision"]
    _click_sheet(window, qtbot, 0)
    assert stamps() == [overview, detail] and not window.dirty

    fields["author"].setText("Unsubmitted author")
    proposed = deepcopy(window.project)
    resistor = registry.create("resistor", 180, 170)
    led = registry.create("led", 300, 170)
    proposed["components"].extend((resistor, led))
    proposed = editing.connect(proposed, {"componentId": resistor["id"], "pinId": "2"},
                               {"componentId": led["id"], "pinId": "A"}, registry)
    window.commit_project(proposed)
    changed = {"date": modification_day.isoformat(), "revision": "5"}
    assert stamps() == [changed, detail]
    assert fields["date"].text() == changed["date"] and fields["revision"].text() == "5"
    assert fields["author"].text() == "Unsubmitted author"

    modification_day = date(2025, 1, 13)
    window.commit_project(deepcopy(window.project))
    assert stamps() == [changed, detail]
    window.undo()
    assert stamps() == [{"date": modification_day.isoformat(), "revision": "8"}, detail]
    assert not window.project["components"] and not window.project["wires"]
    modification_day = date(2025, 1, 14)
    window.redo()
    assert len(window.project["components"]) == 2 and len(window.project["wires"]) == 1
    expected = [{"date": modification_day.isoformat(), "revision": "11"}, detail]
    assert stamps() == expected

    assert window.save_to(workspace)
    assert window.open_path(workspace, confirm=False)
    assert stamps() == expected and not window.dirty
    assert fields["date"].text() == expected[0]["date"] and fields["revision"].text() == "11"


def test_enter_commits_typed_sheet_name_and_component_value(qtbot, tmp_path):
    from simulab_desktop.ui.main_window import MainWindow

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window, before_close_func=lambda instance: setattr(instance, "dirty", False))
    window.show()
    window.code_window.hide()
    name = window.sheet_properties.form.name
    previous_name = window.project["sheets"][0]["name"]
    name.setFocus()
    name.selectAll()
    qtbot.keyClicks(name, "Power")
    assert window.project["sheets"][0]["name"] == previous_name
    qtbot.keyClick(name, Qt.Key.Key_Enter)
    assert window.project["sheets"][0]["name"] == "Power"
    previous_height = window.project["sheets"][0]["height"]
    _configure_sheet(window, qtbot, "sheet-edit-custom-size", "Power", 85 * SYMBOL_UNITS_PER_MM, previous_height)
    sheet = window.project["sheets"][0]
    assert (sheet["width"], sheet["height"]) == (85 * SYMBOL_UNITS_PER_MM, previous_height)
    assert window.sheet_properties.form.width_field.isHidden()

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
    paper_size = dialog.form.paper_size
    assert paper_size.currentData() == "Custom"
    assert dialog.form.orientation.currentText() == "Portrait"
    assert dialog.metadata() == sheet
    paper_size.setCurrentIndex(paper_size.findData("A3"))
    assert dialog.form.width_field.isHidden() and dialog.form.height_field.isHidden()
    assert dialog.metadata()["paperSize"] == "A3"
    paper_size.setCurrentIndex(paper_size.findData("Custom"))
    assert not dialog.form.width_field.isHidden() and not dialog.form.height_field.isHidden()
    assert dialog.metadata() == sheet
    dialog.form.orientation.setCurrentText("Landscape")
    updated = dialog.metadata()
    assert (updated["width"], updated["height"]) == (1009.75, 873.25)
    assert updated["orientation"] == "landscape"


def test_sheet_properties_edit_inset_and_toggle_border_on_one_sheet(qtbot, tmp_path):
    from simulab_desktop.ui.main_window import MainWindow

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window, before_close_func=lambda instance: setattr(instance, "dirty", False))
    window.show()
    window.code_window.hide()
    _configure_sheet(window, qtbot, "add-sheet", "Second", 1600, 1000)
    form = window.sheet_properties.form
    assert form.show_border.isChecked()
    assert form.border_inset.value_mm() == 3
    form.border_inset.setFocus()
    form.border_inset.selectAll()
    qtbot.keyClicks(form.border_inset, "6.5")
    qtbot.keyClick(form.border_inset, Qt.Key.Key_Return)
    form.show_border.click()
    first, second = window.project["sheets"]
    assert "showBorder" not in first and "borderInsetMm" not in first
    assert second["showBorder"] is False and second["borderInsetMm"] == 6.5
    assert form.show_title_block.isChecked()
    window.undo()
    assert form.show_border.isChecked() and form.border_inset.value_mm() == 6.5
    window.redo()
    saved = tmp_path / "border.simulab.json"
    assert window.save_to(saved)
    assert window.open_path(saved, confirm=False)
    _click_sheet(window, qtbot, 0)
    assert form.show_border.isChecked() and form.border_inset.value_mm() == 3
    _click_sheet(window, qtbot, 1)
    assert not form.show_border.isChecked() and form.border_inset.value_mm() == 6.5


def test_sheet_border_renders_at_configured_inset_independently_of_title_block(qtbot):
    from PySide6.QtGui import QColor

    from simulab_desktop.ui.canvas import CircuitScene
    from simulab_desktop.ui.theme import canvas_colors

    registry = create_registry()
    scene = CircuitScene(registry)
    project = new_workspace(registry)["circuit"]
    sheet = {"id": "sheet-1", "name": "Controller", "width": 1200, "height": 800, "borderInsetMm": 5}
    project["sheets"] = [sheet]

    def render():
        scene.set_project(project)
        image = QImage(1200, 800, QImage.Format.Format_ARGB32_Premultiplied)
        painter = QPainter(image)
        rectangle = QRectF(0, 0, 1200, 800)
        scene.render(painter, rectangle, rectangle)
        painter.end()
        return image

    frame = QColor(canvas_colors()["frame"])
    inset = 5 * SYMBOL_UNITS_PER_MM
    shown = render()
    assert shown.pixelColor(200, inset) == frame
    assert shown.pixelColor(inset, 200) == frame
    sheet["borderInsetMm"] = 9
    moved = render()
    assert moved.pixelColor(200, inset) != frame
    assert moved.pixelColor(200, 9 * SYMBOL_UNITS_PER_MM) == frame
    sheet["borderInsetMm"] = 0
    at_edge = render()
    assert at_edge.pixelColor(200, 0) == frame
    assert at_edge.pixelColor(200, 3 * SYMBOL_UNITS_PER_MM) != frame
    sheet["showBorder"] = False
    hidden = render()
    assert hidden.pixelColor(200, 0) != frame
    sheet["showTitleBlock"] = False
    no_title = render()
    assert hidden.copy(QRect(0, 0, 600, 400)) == no_title.copy(QRect(0, 0, 600, 400))
    assert hidden.copy(QRect(600, 400, 600, 400)) != no_title.copy(QRect(600, 400, 600, 400))


def test_title_block_visibility_changes_only_lower_right_sheet(qtbot):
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
