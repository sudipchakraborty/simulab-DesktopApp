"""Verify native Space rotation, settings and wire attachments."""

import json

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QSpinBox

from simulab_desktop.core.documents import parse_document, serialize_document
from simulab_desktop.core.editing import connect
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.main_window import MainWindow


def test_space_rotates_a_clicked_part_and_saves_the_global_step(qtbot, tmp_path):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    window.show()
    window.code_window.hide()
    window.place_component("resistor-rectangle", 220, 160)
    window.place_component("resistor-rectangle", 470, 270)
    first, second = window.project["components"]
    start = {"componentId": first["id"], "pinId": "2"}
    end = {"componentId": second["id"], "pinId": "1"}
    window.commit_project(connect(window.project, start, end, registry))
    window.view.fit_circuit()
    view, scene = window.view, window.scene
    part = scene.parts[first["id"]]
    select = view.mapFromScene(part.mapToScene(part.transformOriginPoint()))
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=select)
    assert scene.selected_components() == [first["id"]]
    for angle in (90, 180, 270, 0):
        qtbot.keyClick(view, Qt.Key.Key_Space)
        assert window.project["components"][0]["rotation"] == angle
    original_pin = scene.pin_position(start)

    settings = next(action.menu() for action in window.menuBar().actions() if action.text() == "&Edit")
    configure = next(action for action in settings.actions() if action.text() == "Global parameters…")

    def change_step():
        dialog = QApplication.activeModalWidget()
        dialog.findChild(QSpinBox).setValue(45)
        dialog.accept()

    QTimer.singleShot(0, change_step)
    configure.trigger()
    qtbot.keyClick(view, Qt.Key.Key_Space)
    edited = window.project["components"][0]
    assert edited["rotation"] == 45
    assert window.inspector.fields["rotation"].value() == 45
    assert window.project["components"][1]["rotation"] == 0
    assert scene.pin_position(start) != original_pin
    wire, = scene.wires.values()
    assert wire._route[0] == scene.pin_position(start).toTuple()
    assert wire.wire["from"] == start and wire.wire["to"] == end

    reopened = parse_document(serialize_document(window.document, registry), registry)
    assert reopened["circuit"]["components"][0]["rotation"] == 45
    assert registry.browser_project(window.project)["components"][0]["rotation"] == 90
    assert registry.engine_project(window.project)["components"][0]["rotation"] == 90
    preferences = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert preferences["schematicRotationStep"] == 45
    window.undo()
    assert window.project["components"][0]["rotation"] == 0

    scene.select_components([first["id"], second["id"]])
    qtbot.keyClick(view, Qt.Key.Key_Space)
    assert [part["rotation"] for part in window.project["components"]] == [45, 45]

    restored = MainWindow(create_registry(), data_dir=tmp_path, restore=True)
    qtbot.addWidget(restored, before_close_func=lambda widget: setattr(widget, "dirty", False))
    assert restored.editor_preferences.rotation_step == 45
    restored.editor_preferences.set_rotation_step(90)
