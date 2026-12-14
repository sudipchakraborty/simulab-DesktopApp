"""Meaningful native interaction checks; no browser or web server required."""

import json
from copy import deepcopy

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QLineEdit, QMenu,
                               QMessageBox, QPushButton, QSplitter, QToolBar)


def test_simulation_controls_below_canvas_and_floating_code_editor(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.core.documents import load_document
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.main_window import MainWindow

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    try:
        controls = window.findChild(QToolBar, "simulation-toolbar")
        assert controls is not None
        panel = window.centralWidget()
        assert controls.parentWidget() is panel and window.view.parentWidget() is panel
        assert controls.geometry().top() > window.view.geometry().bottom()
        top = window.findChild(QToolBar, "workspace-toolbar")
        command_labels = {"Build", "▶ Run code", "▶ Start image", "Ⅱ Pause", "■ Stop", "↻ Reset"}
        assert {action.text() for action in controls.actions()} == command_labels
        assert top is None
        simulation = next(action.menu() for action in window.menuBar().actions() if action.text() == "&Simulation")
        profiles = next(action.menu() for action in simulation.actions() if action.text() == "Compiler target")
        assert next(action for action in profiles.actions() if action.text() == "Arduino Uno").isChecked()

        floating = window.findChild(QDialog, "code-editor-window")
        assert floating.isWindow() and floating.isVisible() and window.code.window() is floating
        assert window.inspector.apply_button.window() is window
        editor = window.code.editors["sketch.ino"]
        editor.appendPlainText("// saved from the floating window")
        floating.activateWindow()
        editor.setFocus()
        qtbot.waitUntil(lambda: QApplication.activeWindow() is floating and editor.hasFocus(), timeout=2000)
        target = tmp_path / "floating.sml"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(target), ""))
        qtbot.keyClick(editor, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
        assert "saved from the floating window" in load_document(target, window.registry)["files"][0]["content"]

        floating.close()
        assert not floating.isVisible() and not window.code_action.isChecked()
        window.code_action.trigger()
        assert floating.isVisible() and window.code_action.isChecked()
        assert "saved from the floating window" in editor.toPlainText()
        floating.move(window.screen().availableGeometry().topLeft() + QPoint(80, 110))
        floating.resize(610, 480)
        geometry = floating.geometry()
        floating.close()
    finally:
        window.dirty = False
        window.close()

    restored = MainWindow(create_registry(), data_dir=tmp_path, restore=True)
    qtbot.addWidget(restored)
    restored.show()
    try:
        floating = restored.findChild(QDialog, "code-editor-window")
        assert floating.isWindow() and not floating.isVisible()
        restored.code_action.trigger()
        assert floating.isVisible()
        assert floating.geometry() == geometry
    finally:
        restored.dirty = False
        restored.close()
    assert not floating.isVisible()


def test_service_menu_footprint_editor_uses_selected_component_and_saves_pads(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.main_window import MainWindow

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    editor = None
    try:
        window.place_component("led")
        original_circuit = deepcopy(window.project)
        menu = window.findChild(QMenu, "service-menu")
        assert menu is not None and menu.title().replace("&", "") == "Service"
        actions = {entry.text(): entry for entry in menu.actions()}
        action, pcb_design = actions["Model Development"], actions["PCB Design"]
        assert actions["3D simulation"].objectName() == "simulation3dAction"
        assert action.text() == "Model Development" and action.menu() is None
        assert pcb_design.text() == "PCB Design" and pcb_design.menu() is None
        tools = window.findChild(QMenu, "tools-menu")
        assert tools is not None
        tools_titles = [item.text() for item in tools.actions()]
        assert "PCB Design" not in tools_titles
        assert "Model Development" not in tools_titles
        assert {"Model Development", "PCB Design"}.isdisjoint(
            item.text() for item in window.simulation_toolbar.actions()
        )
        menu_bar = window.menuBar()
        qtbot.mouseClick(menu_bar, Qt.MouseButton.LeftButton, pos=menu_bar.actionGeometry(menu.menuAction()).center())
        qtbot.waitUntil(menu.isVisible)
        qtbot.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())

        editor = window.findChild(QDialog, "componentEditor")
        assert editor.isVisible()
        components = editor.findChild(QComboBox, "footprintComponent")
        assert components.currentData() == "led"
        assert components.findData("resistor") >= 0
        assert components.findData("junction") >= 0
        assert components.findData("serial-monitor") >= 0
        assert not editor.isModal()

        new = editor.findChild(QPushButton, "newFootprint")
        qtbot.waitUntil(new.isEnabled, timeout=20000)
        qtbot.mouseClick(new, Qt.MouseButton.LeftButton)
        editor.findChild(QLineEdit, "footprintName").setText("LED_Test")
        add = editor.findChild(QPushButton, "addFootprintPad")
        qtbot.mouseClick(add, Qt.MouseButton.LeftButton)
        pin = editor.findChild(QComboBox, "footprintPadPin")
        pin.setCurrentIndex(pin.findData("A"))
        qtbot.mouseClick(add, Qt.MouseButton.LeftButton)
        pin.setCurrentIndex(pin.findData("K"))
        editor.findChild(QDoubleSpinBox, "footprintPadX").setValue(2.54)

        project = tmp_path / "footprints" / "LED_Test.simulab-footprint.json"
        module = tmp_path / "footprints" / "LED_Test.kicad_mod"
        filenames = iter((project, module))
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(next(filenames)), ""))
        for name in ("saveFootprint", "exportFootprint"):
            qtbot.mouseClick(editor.findChild(QPushButton, name), Qt.MouseButton.LeftButton)

        from simulab_desktop.footprints import load_footprint

        footprint = load_footprint(project)
        assert footprint.component_kind == "led"
        assert [(pad.number, pad.pin_id, pad.x) for pad in footprint.pads] == [("1", "A", 0), ("2", "K", 2.54)]
        assert '(footprint "LED_Test"' in module.read_text(encoding="utf-8")
        assert window.project == original_circuit

        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(project), ""))
        qtbot.mouseClick(editor.findChild(QPushButton, "openFootprint"), Qt.MouseButton.LeftButton)
        assert components.currentData() == "led"
        assert editor.findChild(QLineEdit, "footprintName").text() == "LED_Test"
        action.trigger()
        assert window.findChildren(QDialog, "componentEditor") == [editor]
    finally:
        if editor is not None:
            editor.hide()
        window.hide()


def test_component_and_footprint_share_a_resizable_window_and_keep_both_drafts(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.main_window import MainWindow

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)

    def close_test_window(app):
        app.dirty = False
        dialog = app.findChild(QDialog, "componentEditor")
        if dialog is not None:
            dialog.hide()

    qtbot.addWidget(window, before_close_func=close_test_window)
    window.show()
    window.place_component("resistor")
    menu = window.findChild(QMenu, "service-menu")
    action = next(action for action in menu.actions() if action.text() == "Model Development")
    action.trigger()
    editor = window.findChild(QDialog, "componentEditor")
    assert editor is not None and editor.isVisible() and not editor.isModal()
    assert editor.windowFlags() & Qt.WindowType.WindowMinimizeButtonHint
    assert editor.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint
    split = editor.findChild(QSplitter, "componentFootprintSplitter")
    assert split.orientation() == Qt.Orientation.Horizontal and split.count() == 2
    component = split.widget(0).findChild(QComboBox, "componentDesignModel")
    footprint = split.widget(1).findChild(QComboBox, "footprintComponent")
    assert component.currentData() == footprint.currentData() == "resistor"
    new = editor.findChild(QPushButton, "newFootprint")
    qtbot.waitUntil(new.isEnabled, timeout=20000)
    qtbot.mouseClick(new, Qt.MouseButton.LeftButton)
    left_name = split.widget(0).findChild(QLineEdit, "componentDesignName")
    right_name = split.widget(1).findChild(QLineEdit, "footprintName")
    left_name.setText("Component draft")
    right_name.setText("Footprint draft")

    editor.showMaximized()
    qtbot.waitUntil(editor.isMaximized)
    editor.showMinimized()
    qtbot.waitUntil(editor.isMinimized)
    assert window.isVisible() and not window.isMinimized()
    action.trigger()
    qtbot.waitUntil(lambda: editor.isVisible() and not editor.isMinimized())
    action.trigger()
    assert window.findChildren(QDialog, "componentEditor") == [editor]
    assert left_name.text() == "Component draft" and right_name.text() == "Footprint draft"

    answers = iter((QMessageBox.StandardButton.Discard, QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Discard, QMessageBox.StandardButton.Discard))
    seen = []

    def answer(_parent, title, *_args):
        seen.append(title)
        return next(answers)

    monkeypatch.setattr(QMessageBox, "question", answer)
    try:
        assert not editor.close()
        assert seen == ["Unsaved component", "Unsaved footprint"]
        assert editor.isVisible() and left_name.text() == "Component draft" and right_name.text() == "Footprint draft"
        assert editor.close()
        assert len(seen) == 4
    finally:
        window.dirty = False
        window.close()


def test_native_scene_connect_move_and_crossings(qapp):
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.core.documents import new_workspace
    from simulab_desktop.ui.canvas import CircuitScene
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    a = registry.create("uno", 0, 0)
    b = registry.create("led", 420, 0)
    project["components"] = [a, b]
    scene = CircuitScene(registry)
    scene.set_project(project)
    edits = []
    scene.project_edited.connect(edits.append)
    scene.connect_pins({"componentId": a["id"], "pinId": "D13"}, {"componentId": b["id"], "pinId": "A"})
    assert len(edits[-1]["wires"]) == 1
    before = scene.wires[edits[-1]["wires"][0]["id"]].path().boundingRect()
    item = scene.parts[b["id"]]
    item.setPos(600, 160)
    scene.commit_positions()
    after = scene.wires[edits[-1]["wires"][0]["id"]].path().boundingRect()
    assert before != after
    assert edits[-1]["components"][1]["position"] == {"x": 600.0, "y": 160.0}
    assert len(edits[-1]["wires"]) == 1


def test_native_palette_and_inspector_emit_real_changes(qtbot):
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.panels import LibraryPanel, InspectorPanel
    registry = create_registry()
    library = LibraryPanel(registry)
    qtbot.addWidget(library)
    library.search.setText("resistor")
    assert library.visible_kinds() == [
        "ldr", "resistor", "resistor-rectangle", "resistor-zigzag",
        "resistor-1000", "resistor-220", "resistor-470",
    ]
    inspector = InspectorPanel(registry)
    qtbot.addWidget(inspector)
    resistor = registry.create("resistor")
    inspector.set_component(resistor)
    changes = []
    inspector.component_edited.connect(changes.append)
    inspector.fields["resistanceOhms"].setValue(1000)
    inspector.apply()
    assert changes[-1]["properties"]["resistanceOhms"] == 1000
    inspector.set_component(registry.create("resistor-rectangle"))
    inspector.fields["resistanceOhms"].setValue(0.1)
    inspector.apply()
    assert changes[-1]["properties"]["resistanceOhms"] == 0.1
    inspector.set_component(registry.create("switch-push-to-on"))
    assert "pressed" not in inspector.fields


def test_every_component_can_be_excluded_using_the_properties_checkbox(qtbot):
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.panels import InspectorPanel

    key = "excludeFromSimulation"
    registry = create_registry()
    registry.register("schematic-example", {"name": "Schematic only", "pins": [], "schematicOnly": True})
    inspector = InspectorPanel(registry)
    qtbot.addWidget(inspector)
    edits = []
    inspector.component_edited.connect(edits.append)
    for kind in ("resistor", "uno", "voltmeter", "power-5v", "junction", "schematic-example"):
        original = registry.create(kind)
        inspector.set_component(original)
        checkbox = inspector.fields[key]
        assert checkbox.objectName() == "exclude-from-simulation"
        assert checkbox.text() == "Exclude from simulation"
        assert not checkbox.isChecked()
        assert key not in original["properties"]

        inspector.fields["label"].setText("Uncommitted label edit")
        checkbox.click()
        assert edits[-1] == {**original, "properties": {**original["properties"], key: True}}

        committed = edits[-1]
        inspector.set_component(committed)
        assert inspector.fields[key].isChecked()
        inspector.fields[key].click()
        assert edits[-1] == {**original, "properties": {**original["properties"], key: False}}

    assert len(edits) == 12
    inspector.set_component(None)
    assert key not in inspector.fields


def test_multifile_editor_preserves_source(qtbot):
    from simulab_desktop.ui.editor import CodePanel
    panel = CodePanel()
    qtbot.addWidget(panel)
    files = [{"name": "sketch.ino", "content": "#include \"x.h\"\nvoid setup() {}\nvoid loop() {}"}, {"name": "x.h", "content": "#define X 42"}]
    panel.set_files(files, "sketch.ino")
    panel.editors["x.h"].setPlainText("#define X 99")
    saved = panel.files()
    assert saved[0]["content"] == files[0]["content"]
    assert saved[1]["content"] == "#define X 99"


def test_window_roundtrip_history_and_source_ownership(qtbot, tmp_path):
    from simulab_desktop.core.documents import load_document
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.main_window import MainWindow
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.place_component("uno")
    window.place_component("resistor")
    assert len(window.project["components"]) == 2
    window.undo()
    assert len(window.project["components"]) == 1
    window.redo()
    assert len(window.project["components"]) == 2
    window.code.editors["sketch.ino"].setPlainText("void setup() {}\nvoid loop() {}\n// saved native source")
    destination = tmp_path / "native.sml"
    window.save_to(destination)
    document = load_document(destination, window.registry)
    assert "saved native source" in document["files"][0]["content"]
    assert "token" not in json.dumps(document).lower()
    assert document["circuit"]["schemaVersion"] == "1.4.0"
    window.runtime_owner = "manual"
    window.code.editors["sketch.ino"].appendPlainText("// manual image stays independent")
    assert window.runtime_owner == "manual"
    window.dirty = False
    window.close()


def test_placing_controller_preserves_custom_source_and_selects_target(qtbot, tmp_path):
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.main_window import MainWindow
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    source = "// custom S3 source\nvoid setup(){}\nvoid loop(){}"
    window.code.editors["sketch.ino"].setPlainText(source)
    window.place_component("yd-esp32-s3")
    assert window.document["board"] == "esp32s3" and window.profile_actions["esp32s3"].isChecked()
    assert window.code.files()[0]["content"] == source
    window.dirty = False
    window.close()


def test_removing_source_file_prunes_its_breakpoints(qtbot, tmp_path):
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.main_window import MainWindow
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    document = deepcopy(window.document)
    document["files"].append({"name": "x.h", "content": "#define X 1"})
    document["breakpoints"] = {"x.h": [1]}
    window._set_document(document, dirty=False)
    window.code._remove_file(1)
    assert "x.h" not in window.document["breakpoints"]
    window.save_to(tmp_path / "removed-source.sml")
    window.dirty = False
    window.close()


def test_unknown_led_projection_clears_previous_high(qapp):
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.core.documents import new_workspace
    from simulab_desktop.ui.canvas import CircuitScene
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    led = registry.create("led")
    project["components"].append(led)
    scene = CircuitScene(registry)
    scene.set_project(project)
    scene.apply_projection({"ledStates": {led["id"]: True}})
    assert scene.parts[led["id"]].lit is True
    scene.apply_projection({"ledStates": {led["id"]: None}})
    assert scene.parts[led["id"]].lit is None


def test_native_junction_pin_matches_requested_split_position(qapp):
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.core.documents import new_workspace
    from simulab_desktop.core.editing import connect
    from simulab_desktop.ui.canvas import CircuitScene
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    a, b = registry.create("resistor"), registry.create("led", 400, 0)
    project["components"] = [a, b]
    project = connect(project, {"componentId": a["id"], "pinId": "2"}, {"componentId": b["id"], "pinId": "A"}, registry)
    scene = CircuitScene(registry)
    scene.set_project(project)
    scene.split_wire(project["wires"][0]["id"], 100, 100)
    junction = next(c for c in scene.project["components"] if c["kind"] == "junction")
    assert scene.pin_position({"componentId": junction["id"], "pinId": "J"}) == QPointF(100, 100)


def test_avr_onboard_indicator_uses_actual_d13_projection(qapp):
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.core.documents import new_workspace
    from simulab_desktop.ui.canvas import CircuitScene
    registry = create_registry()
    project = new_workspace(registry, "uno")["circuit"]
    board = project["components"][0]
    scene = CircuitScene(registry)
    scene.set_project(project)
    scene.apply_projection({"pinStates": {board["id"]: {"D13": 1}}})
    assert scene.parts[board["id"]].lit is True


def test_missing_engine_keeps_error_status_visible(qtbot, tmp_path):
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.main_window import MainWindow
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.place_component("uno")
    window.runtime.node = None
    window.load_reference()
    assert window.runtime_state == "error"
    assert window.state_label.text() == "Execution error"
    window.dirty = False
    window.close()


def test_controller_plugin_alias_selects_and_renders_real_target(qtbot, tmp_path):
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.main_window import MainWindow
    registry = create_registry()
    definition = registry.get("nano")
    definition["engineKind"] = "nano"
    definition["name"] = "Reusable Nano module"
    registry.register("plugin.nano", definition)
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.place_component("plugin.nano")
    assert window._target() == "nano"
    assert window.document["board"] == "nano" and window.profile_actions["nano"].isChecked()
    part = next(iter(window.scene.parts.values()))
    assert part.render_kind == "nano"
    window.dirty = False
    window.close()
