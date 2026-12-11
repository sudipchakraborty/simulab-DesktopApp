"""Exercise right-click sheet management without moving parts between sheets."""

from copy import deepcopy

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QInputDialog, QMenu, QMessageBox

from simulab_desktop.core.editing import connect
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.sheets import component_sheet_id, project_sheets
from simulab_desktop.ui.main_window import MainWindow


def test_sheet_tab_context_edits_keep_membership_and_undo_deletion(qtbot, tmp_path, monkeypatch):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()

    def configure_project():
        project = deepcopy(window.project)
        project["sheets"] = [
            {"id": "sheet-1", "name": "First", "width": 1200, "height": 800},
            {"id": "sheet-2", "name": "Second", "width": 1600, "height": 1000},
        ]
        project["components"] = []
        project["wires"] = []
        for index, sheet_name in enumerate((None, "sheet-2")):
            source, target = registry.create("resistor"), registry.create("led")
            source["id"], target["id"] = f"resistor-{index}", f"led-{index}"
            if sheet_name:
                source["sheetId"] = target["sheetId"] = sheet_name
            project["components"].extend((source, target))
            project = connect(project, {"componentId": source["id"], "pinId": "1"},
                              {"componentId": target["id"], "pinId": "A"}, registry)
        window.commit_project(project)

    def right_click(index, chosen=None):
        actions = {}

        class MenuObserver(QObject):
            def eventFilter(self, menu, event):
                if (isinstance(menu, QMenu) and menu.objectName() == "sheet-tab-menu" and
                        event.type() == QEvent.Type.Show):
                    choices = {action.text(): action for action in menu.actions()}
                    actions.update({text: action.isEnabled() for text, action in choices.items()})

                    def finish():
                        menu.close()
                        if chosen in choices and choices[chosen].isEnabled():
                            choices[chosen].trigger()

                    QTimer.singleShot(0, finish)
                return False

        observer = MenuObserver()
        app = QApplication.instance()
        app.installEventFilter(observer)
        tabs = window.sheet_controls.tabs
        position = tabs.tabRect(index).center()
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, position, tabs.mapToGlobal(position))
        try:
            QApplication.sendEvent(tabs, event)
        finally:
            app.removeEventFilter(observer)
        return actions

    def order():
        return [sheet["id"] for sheet in project_sheets(window.project)]

    def authored_circuit(project):
        circuit = deepcopy(project)
        for sheet in circuit["sheets"]:
            title = sheet.get("titleBlock", {})
            title.pop("date", None)
            title.pop("revision", None)
            if not title:
                sheet.pop("titleBlock", None)
        return circuit

    answered = QMessageBox.StandardButton.No
    confirmations = []

    def confirm(_parent, _title, prompt, *_buttons):
        confirmations.append(prompt)
        return answered

    def rename(_parent, _title, _label, *, text):
        assert text == "First"
        return "Drive circuits", True

    monkeypatch.setattr(QMessageBox, "question", confirm)
    monkeypatch.setattr(QInputDialog, "getText", rename)
    try:
        configure_project()
        window._show_sheet("sheet-2")
        assert right_click(0, "Rename") == {"Rename": True, "Delete": True, "Move Left": False, "Move Right": True}
        assert window.sheet_controls.tabs.tabText(0) == "Drive circuits"
        assert window.scene.sheet_id == "sheet-2"
        renamed = deepcopy(window.project)

        right_click(0, "Move Right")
        assert order() == ["sheet-2", "sheet-1"]
        assert window.scene.sheet_id == "sheet-2"
        assert set(window.scene.parts) == {"resistor-1", "led-1"}
        assert {component["id"]: component_sheet_id(component, window.project)
                for component in window.project["components"]} == {
                    "resistor-0": "sheet-1", "led-0": "sheet-1",
                    "resistor-1": "sheet-2", "led-1": "sheet-2",
                }
        assert window.project["wires"] == renamed["wires"]
        window.undo()
        assert authored_circuit(window.project) == authored_circuit(renamed)
        window.redo()
        right_click(1, "Move Left")
        assert order() == ["sheet-1", "sheet-2"]
        window.undo()
        window.undo()
        assert authored_circuit(window.project) == authored_circuit(renamed)

        window._show_sheet("sheet-1")
        original = deepcopy(window.project)
        right_click(0, "Delete")
        assert window.project == original
        assert "Drive circuits" in confirmations[-1]
        answered = QMessageBox.StandardButton.Yes
        right_click(0, "Delete")
        assert order() == ["sheet-2"]
        assert window.scene.sheet_id == "sheet-2"
        assert set(window.scene.parts) == {"resistor-1", "led-1"}
        assert window.project["wires"] == original["wires"][1:]
        assert right_click(0) == {"Rename": True, "Delete": False, "Move Left": False, "Move Right": False}
        window.undo()
        assert authored_circuit(window.project) == authored_circuit(original)
        window.redo()
        assert order() == ["sheet-2"]
    finally:
        window.dirty = False
        window.close()
