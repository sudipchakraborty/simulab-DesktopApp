"""Exercise draggable schematic captions and reversible hardware orientation."""

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtWidgets import QGraphicsSceneContextMenuEvent, QMenu

from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui import canvas as canvas_module
from simulab_desktop.ui.canvas import CircuitScene, CircuitView
from simulab_desktop.ui.main_window import MainWindow


@pytest.fixture
def canvas(qtbot):
    registry = create_registry()
    resistor = registry.create("resistor-rectangle", 240, 160)
    resistor["properties"].update(designator="R1", resistanceOhms=220)
    board = registry.create("uno", 580, 180)
    project = {"schemaVersion": "1.4.0", "name": "Caption geometry", "components": [resistor, board], "wires": []}
    scene = CircuitScene(registry)
    scene.set_project(project)
    view = CircuitView(scene)
    qtbot.addWidget(view)
    view.resize(850, 500)
    view.show()
    view.fit_circuit()
    return scene, view, resistor, board, project


@pytest.mark.parametrize(("kind", "field"), [("resistor-rectangle", "legendOffset"), ("uno", "valueOffset")])
def test_caption_drag_keeps_other_caption_body_and_pins_stable(canvas, qtbot, kind, field):
    scene, view, resistor, board, _ = canvas
    component = resistor if kind == "resistor-rectangle" else board
    item = scene.parts[component["id"]]
    legend, value = item.captions["legendOffset"], item.captions["valueOffset"]
    assert legend.text() and value.text()
    if kind == "resistor-rectangle":
        assert legend.text() == "R1" and value.text() == "220 Ω"
    dragged, other = (legend, value) if field == "legendOffset" else (value, legend)
    initial_other = other.scenePos()
    initial_body = item.pos()
    pins = {pin_id: pin.scenePos() for pin_id, pin in item.pins.items()}
    start = view.mapFromScene(dragged.mapToScene(dragged.boundingRect().center()))
    end = start + QPoint(46, 30)
    with qtbot.waitSignal(scene.caption_moved) as moved:
        qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
        qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    dx, dy = (view.mapToScene(end) - view.mapToScene(start)).toTuple()
    assert moved.args[0:2] == [component["id"], field]
    assert moved.args[2] == pytest.approx({"x": dx, "y": dy})
    assert other.scenePos() == initial_other
    assert item.pos() == initial_body
    assert {pin_id: pin.scenePos() for pin_id, pin in item.pins.items()} == pins


def test_captions_remain_upright_after_rotation_and_flips(canvas):
    scene, _, resistor, _, project = canvas
    identifier = resistor["id"]
    resistor["rotation"] = 90
    scene.set_project(project)
    original_other_end = scene.parts[identifier].pins["2"].scenePos()
    resistor["properties"].update(flipHorizontal=True, legendOffsetX=12, legendOffsetY=-4)
    scene.set_project(project)
    item = scene.parts[identifier]
    assert item.rotation() == 90
    assert item.pins["1"].endpoint == {"componentId": identifier, "pinId": "1"}
    assert item.pins["1"].scenePos() == original_other_end
    for caption in item.captions.values():
        assert caption.mapToScene(QPointF(1, 0)) - caption.mapToScene(QPointF()) == QPointF(1, 0)
        assert caption.mapToScene(QPointF(0, 1)) - caption.mapToScene(QPointF()) == QPointF(0, 1)


def test_component_context_menu_exposes_both_rotations_and_flips(canvas, monkeypatch):
    scene, _, resistor, board, _ = canvas
    identifiers = {resistor["id"], board["id"]}
    scene.select_components(identifiers)
    commands = []
    scene.command_requested.connect(commands.append)

    class CapturedMenu(QMenu):
        def exec(self, _position):
            actions = {action.text(): action for action in self.actions()}
            for label in ("Rotate 90°", "Rotate 90° Counterclockwise", "Flip Horizontal", "Vertical Flip"):
                actions[label].trigger()

    monkeypatch.setattr(canvas_module, "QMenu", CapturedMenu)
    part = scene.parts[resistor["id"]]
    event = QGraphicsSceneContextMenuEvent(QEvent.Type.GraphicsSceneContextMenu)
    event.setScenePos(part.mapToScene(QPointF(70, 42)))
    scene.contextMenuEvent(event)
    assert commands == ["rotate", "rotate_ccw", "flip_horizontal", "flip_vertical"]
    assert set(scene.selected_components()) == identifiers


def test_main_window_commits_and_undoes_an_individual_caption_drag(qtbot, tmp_path):
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    try:
        window.place_component("resistor-rectangle", 240, 160)
        component = window.project["components"][0]
        identifier = component["id"]
        window.view.fit_circuit()
        caption = window.scene.parts[identifier].captions["valueOffset"]
        original = caption.scenePos()
        start = window.view.mapFromScene(caption.mapToScene(caption.boundingRect().center()))
        stop = start + QPoint(38, 25)
        delta = window.view.mapToScene(stop) - window.view.mapToScene(start)
        viewport = window.view.viewport()
        qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
        qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=stop)

        changed = window.project["components"][0]
        assert changed["properties"]["valueOffsetX"] == pytest.approx(delta.x())
        assert changed["properties"]["valueOffsetY"] == pytest.approx(delta.y())
        assert changed["position"] == component["position"]
        assert (caption.scenePos() - original).toTuple() == pytest.approx(delta.toTuple())
        window.undo()
        assert window.project["components"][0] == component
        assert caption.scenePos() == original
    finally:
        window.dirty = False
        window.close()
