"""Exercise an editor-authored circuit component through the real desktop runtime."""

from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialog, QDoubleSpinBox, QLineEdit, QMenu, QPushButton, QTableWidget

from simulab_desktop.components import SYMBOL_UNITS_PER_MM
from simulab_desktop.core.registry import create_registry
from simulab_desktop.paths import resource_path


def test_design_place_wire_run_and_reopen_custom_led(qtbot, tmp_path):
    from simulab_desktop.ui.main_window import MainWindow

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    editor = None
    try:
        menu = window.findChild(QMenu, "service-menu")
        assert menu is not None
        action = next((action for action in menu.actions() if action.text() == "Model Development"), None)
        assert action is not None and action.isVisible() and action.isEnabled()
        action.trigger()
        editor = window.findChild(QDialog, "componentEditor")
        assert editor is not None and editor.isVisible() and not editor.isModal()

        model = editor.findChild(QComboBox, "componentDesignModel")
        model.setCurrentIndex(model.findData("led"))
        editor.findChild(QLineEdit, "componentDesignName").setText("Panel Indicator")
        editor.findChild(QLineEdit, "componentDesignKind").setText("panel-indicator")
        width = editor.findChild(QDoubleSpinBox, "componentDesignWidth")
        width.setValue(280 / SYMBOL_UNITS_PER_MM)
        table = editor.findChild(QTableWidget, "componentDesignPins")
        anode = next(row for row in range(table.rowCount()) if table.item(row, 0).text() == "A")
        table.item(anode, 1).setText("Signal")
        side = table.cellWidget(anode, 2)
        side.setCurrentIndex(side.findData("right"))
        save = editor.findChild(QPushButton, "saveComponentDesign")
        new_footprint = editor.findChild(QPushButton, "newFootprint")
        qtbot.waitUntil(new_footprint.isEnabled, timeout=20000)
        qtbot.mouseClick(new_footprint, Qt.MouseButton.LeftButton)
        footprint_name = editor.findChild(QLineEdit, "footprintName")
        footprint_name.setText("Footprint draft")
        qtbot.mouseClick(save, Qt.MouseButton.LeftButton)
        assert "panel-indicator" in window.library.visible_kinds()
        assert editor.findChild(QComboBox, "footprintComponent").findData("panel-indicator") >= 0
        assert footprint_name.text() == "Footprint draft"

        window.open_path(resource_path("examples", "uno-blink.json"), example=True, confirm=False)
        window.place_component("panel-indicator", 860, 250)
        project = deepcopy(window.project)
        custom = next(part for part in project["components"] if part["kind"] == "panel-indicator")
        identity = custom["id"]
        project["components"] = [part for part in project["components"] if part["id"] != "led-1"]
        for wire in project["wires"]:
            for endpoint in (wire["from"], wire["to"]):
                if endpoint["componentId"] == "led-1":
                    endpoint["componentId"] = identity
        window.commit_project(project)
        committed = deepcopy(window.project)
        item = window.scene.parts[identity]
        assert item.width == 280
        assert item.pins["A"].pos().x() == 280
        assert "Signal" in item.pins["A"].toolTip()

        window.load_reference()
        qtbot.waitUntil(lambda: window.runtime_state == "ready", timeout=10000)
        window.start_loaded()
        qtbot.waitUntil(lambda: window.scene.parts[identity].lit is True, timeout=10000)
        window.pause_simulation()
        qtbot.waitUntil(lambda: window.runtime_state == "paused", timeout=3000)
        session = window.runtime.session

        width.setValue(310 / SYMBOL_UNITS_PER_MM)
        table.setCurrentCell(anode, 1)
        editor.findChild(QDoubleSpinBox, "componentDesignPinPosition").setValue(75)
        qtbot.mouseClick(save, Qt.MouseButton.LeftButton)
        updated_item = window.scene.parts[identity]
        assert updated_item.pins["A"].pos().toTuple() == (310, updated_item.height * .75)
        assert window.runtime.session == session and window.runtime_state == "paused"
        assert window.project == committed

        workspace = tmp_path / "panel.simulab.json"
        assert window.save_to(workspace)
        reopened = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
        qtbot.addWidget(reopened)
        assert reopened.open_path(workspace, confirm=False)
        assert reopened.scene.parts[identity].width == 310
        assert reopened.scene.parts[identity].pins["A"].pos() == updated_item.pins["A"].pos()
        assert "panel-indicator" in reopened.library.visible_kinds()
    finally:
        if editor is not None:
            editor.hide()
        window.dirty = False
        window.close()
