"""Native menu, editor controls, schematic properties and support workflows."""

import json
from zipfile import ZipFile

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QToolBar

from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.main_window import MainWindow
from simulab_desktop.ui.panels import InspectorPanel
from simulab_desktop.ui.support_dialog import SupportDialog
from simulab_desktop.ui.theme import apply_theme, canvas_colors


def test_theme_wiring_menu_and_wire_routing_restore(qtbot, qapp, tmp_path):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    try:
        menubar = window.menuBar()
        workspace_action = next(action for action in menubar.actions() if action.text() == "&Workspace")
        workspace = workspace_action.menu()
        wiring = next(action for action in workspace.actions() if action.text() == "Wiring")
        theme = window.findChild(QMenu, "theme-menu")
        assert [action.text() for action in theme.actions()] == [
            "Dark", "Dark with White Canvas", "Dark with White Page", "Light", "High Contrast",
        ]
        pages = set()
        for action in theme.actions():
            action.trigger()
            assert action.isChecked()
            pages.add((canvas_colors()["page"], canvas_colors()["outside"]))
            qtbot.waitUntil(lambda: menubar.rect().contains(menubar.actionGeometry(workspace_action)))
        assert len(pages) == 5 and qapp.property("simulabTheme") == "contrast"

        menu = wiring.menu()
        assert not menu.isVisible()
        qtbot.mouseClick(menubar, Qt.MouseButton.LeftButton, pos=menubar.actionGeometry(workspace_action).center())
        qtbot.waitUntil(workspace.isVisible)
        workspace.setActiveAction(wiring)
        qtbot.keyClick(workspace, Qt.Key.Key_Right)
        qtbot.waitUntil(menu.isVisible)
        ground = next(action for action in menu.actions() if action.data() == "power-ground")
        qtbot.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(ground).center())
        canvas = window.view.viewport()
        qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=canvas.rect().center())
        port, = window.project["components"]
        assert port["kind"] == "power-ground" and port["properties"]["netName"] == "GND"
        assert not menu.isVisible()
        next(action for action in window.route_group.actions() if "45" in action.text()).trigger()
        assert window.scene.wire_routing == "diagonal"
        legacy_toolbar = QToolBar("Component shortcuts", window)
        legacy_toolbar.setObjectName("component-shortcuts")
        legacy_toolbar.addAction("LEDs")
        window.addToolBar(Qt.ToolBarArea.TopToolBarArea, legacy_toolbar)
        window.dirty = False
        window.close()
        settings_path = tmp_path / "settings.json"
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        settings.update(connectionToolsGeometry="", connectionToolsVisible=True)
        settings_path.write_text(json.dumps(settings), encoding="utf-8")

        restored = MainWindow(registry, data_dir=tmp_path, restore=True)
        qtbot.addWidget(restored)
        restored.show()
        assert restored.theme_actions["contrast"].isChecked()
        assert restored.scene.wire_routing == "diagonal"
        assert restored.findChild(QToolBar, "component-shortcuts") is None
        assert not restored.findChild(QMenu, "connection-tools").isVisible()
        assert restored.centralWidget().geometry().top() == restored.menuBar().geometry().bottom() + 1
        restored.dirty = False
        restored.close()
        saved = json.loads(settings_path.read_text(encoding="utf-8"))
        assert "connectionToolsGeometry" not in saved and "connectionToolsVisible" not in saved
    finally:
        window.dirty = False
        window.close()
        apply_theme(qapp)


def test_dark_white_canvas_refreshes_the_circuit_and_restores(qtbot, qapp, tmp_path):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    try:
        window.place_component("resistor", 380, 220)
        window.place_component("resistor", 740, 220)
        first, second = window.scene.parts.values()
        window.scene.connect_pins(first.pins["2"].endpoint, second.pins["1"].endpoint)
        wire, = window.scene.wires.values()
        dark_wire = wire.pen().color()
        dark_controls = qapp.palette()

        window.theme_actions["dark-white-canvas"].trigger()

        warm_page = QColor(canvas_colors()["page"])
        assert warm_page == QColor(canvas_colors()["outside"])
        assert 230 <= warm_page.blue() < warm_page.red() < 255
        assert qapp.palette() == dark_controls
        assert window.component_preview.image.backgroundBrush().color() == warm_page
        assert wire.pen().color().lightness() < dark_wire.lightness()
        window.dirty = False
        window.close()

        restored = MainWindow(registry, data_dir=tmp_path, restore=True)
        qtbot.addWidget(restored)
        try:
            assert restored.theme_actions["dark-white-canvas"].isChecked()
            assert QColor(canvas_colors()["page"]) == warm_page
        finally:
            restored.close()
    finally:
        window.dirty = False
        window.close()
        apply_theme(qapp)


def test_component_lead_length_is_editable_in_properties(qtbot):
    from simulab_desktop.components import SYMBOL_UNITS_PER_MM
    registry = create_registry()
    inspector = InspectorPanel(registry)
    qtbot.addWidget(inspector)
    for kind in ("led-green", "resistor-rectangle", "uno", "input-port"):
        component = registry.create(kind)
        inspector.set_component(component)
        field = inspector.fields["leadLength"]
        field.set_value_mm(0)
        field.set_unit("mm")
        field.setValue(14.25 / SYMBOL_UNITS_PER_MM)
        with qtbot.waitSignal(inspector.component_edited, timeout=500) as edited:
            inspector.apply()
        assert edited.args[0]["properties"]["leadLength"] == 14.25


def test_view_preferences_and_reannotation_apply_through_main_window(qtbot, tmp_path):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    try:
        for kind, x in (("led", 210), ("led-green", 480), ("uno", 760)):
            window.place_component(kind, x, 240)
        assert [part["properties"]["designator"] for part in window.project["components"]] == ["L1", "L2", "U1"]
        selected = window.project["components"][1]
        window.scene.select_components([selected["id"]])
        window._canvas_command("duplicate")
        assert window.project["components"][-1]["properties"]["designator"] == "L3"
        window.scene.select_components([window.project["components"][0]["id"]])
        window._canvas_command("delete")
        view_menu = next(action.menu() for action in window.menuBar().actions() if action.text() == "&View")
        next(action for action in view_menu.actions() if action.text() == "Reannotate").trigger()
        assert [part["properties"]["designator"] for part in window.project["components"]] == ["L1", "U1", "L2"]
        window.undo()
        assert [part["properties"]["designator"] for part in window.project["components"]] == ["L2", "U1", "L3"]

        window.scene.select_components([selected["id"]])
        lead = window.inspector.fields["leadLength"]
        lead.setValue(2.54)
        mil = next(action for action in window.unit_group.actions() if action.data() == "mil")
        mil.trigger()
        assert lead.suffix() == " mil" and round(lead.value(), 6) == 100
        window.inspector.apply()
        assert window.project["components"][0]["properties"]["leadLength"] == 40.64
        large = next(action for action in window.cursor_group.actions() if action.data() == "large")
        large.trigger()
        assert window.editor_preferences.cursor_mode == "large"
    finally:
        window.dirty = False
        window.close()
        window.editor_preferences.set_unit("mm")
        window.editor_preferences.set_cursor_mode("arrow")


def test_support_menu_submits_report_and_user_selected_files(qtbot, tmp_path, monkeypatch):
    window = MainWindow(create_registry(), data_dir=tmp_path / "app", restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    attachment = tmp_path / "circuit.json"
    attachment.write_text("test attachment", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *_args: ([str(attachment)], ""))
    bundles = []

    def fill_form():
        dialog = window.findChild(SupportDialog, "support-report-dialog")
        try:
            assert dialog.isVisible()
            assert not dialog.submit.isEnabled()
            qtbot.mouseClick(dialog.add_file, Qt.MouseButton.LeftButton)
            assert dialog.attachments.count() == 1
            dialog.subject.setText("Report from Support menu")
            dialog.subject.setFocus()
            qtbot.keyClick(dialog.subject, Qt.Key.Key_Return)
            assert dialog.focusWidget() is dialog.description
            dialog.description.setPlainText("Steps to reproduce")
            qtbot.mouseClick(dialog.submit, Qt.MouseButton.LeftButton)
            qtbot.waitUntil(lambda: dialog.status.text().startswith("Report saved at") and dialog.submit.isEnabled(),
                            timeout=4000)
            bundles.extend(dialog.directory.glob("*.zip"))
        finally:
            dialog.done(SupportDialog.DialogCode.Rejected)

    support = next(action.menu() for action in window.menuBar().actions() if action.text().replace("&", "") == "Support")
    QTimer.singleShot(50, fill_form)
    support.actions()[0].trigger()
    bundle, = bundles
    with ZipFile(bundle) as archive:
        metadata = json.loads(archive.read("report.json"))
        assert metadata["subject"] == "Report from Support menu"
        assert metadata["description"] == "Steps to reproduce"
        name, = metadata["attachments"]
        assert archive.read(name) == attachment.read_bytes()
