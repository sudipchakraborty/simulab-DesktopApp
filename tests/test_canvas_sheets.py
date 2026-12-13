from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtWidgets import QMenu

from simulab_desktop.core.documents import new_workspace
from simulab_desktop.core.editing import connect
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import CircuitScene, CircuitView


def test_right_drag_moves_view_and_right_click_keeps_context_menu(qtbot, qapp):
    registry = create_registry()
    scene = CircuitScene(registry)
    project = new_workspace(registry, "uno")["circuit"]
    scene.set_project(project)
    part = scene.parts[project["components"][0]["id"]]
    position = part.pos()
    view = CircuitView(scene)
    view.resize(600, 420)
    qtbot.addWidget(view)
    view.show()
    view.centerOn(part.sceneBoundingRect().center())
    center = view.viewport().rect().center()
    before = view.mapToScene(center)
    menu_actions = []

    class MenuObserver(QObject):
        def eventFilter(self, widget, event):
            if isinstance(widget, QMenu) and event.type() == QEvent.Type.Show:
                menu_actions.extend(action.text() for action in widget.actions())
                QTimer.singleShot(0, widget.close)
            return False

    observer = MenuObserver()
    qapp.installEventFilter(observer)
    try:
        qtbot.mousePress(view.viewport(), Qt.MouseButton.RightButton, pos=center)
        qtbot.mouseMove(view.viewport(), center + QPoint(80, 55))
        qtbot.mouseRelease(view.viewport(), Qt.MouseButton.RightButton, pos=center + QPoint(80, 55))

        assert view.mapToScene(center) == before - QPointF(80, 55)
        assert part.pos() == position
        assert not menu_actions
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.RightButton, pos=view.mapFromScene(part.sceneBoundingRect().center()))
    finally:
        qapp.removeEventFilter(observer)

    assert "Load reference firmware…" in menu_actions
    assert part.isSelected()


def test_active_sheet_limits_graphics_and_preserves_hidden_circuit_edits(qtbot):
    registry = create_registry()
    project = new_workspace(registry, "uno")["circuit"]
    project["sheets"] = [
        {"id": "sheet-1", "name": "Controller", "width": 1200, "height": 800},
        {"id": "sheet-2", "name": "Indicators", "width": 1600, "height": 900},
    ]
    board = project["components"][0]
    led, resistor = registry.create("led", 300, 200), registry.create("resistor", 500, 100)
    for part in (led, resistor):
        part["sheetId"] = "sheet-2"
    project["components"].extend((led, resistor))
    project = connect(project, {"componentId": resistor["id"], "pinId": "1"}, {"componentId": led["id"], "pinId": "A"}, registry)
    scene = CircuitScene(registry)
    view = CircuitView(scene)
    view.resize(640, 420)
    qtbot.addWidget(view)
    view.show()
    scene.set_project(project)
    project = scene.project
    scene.apply_projection({"ledStates": {led["id"]: True}})
    assert set(scene.parts) == {board["id"]}
    assert not scene.wires
    scene.parts[board["id"]].setSelected(True)
    edits = []
    scene.project_edited.connect(edits.append)

    scene.set_sheet("sheet-2")

    assert scene.project == project
    assert scene.sheet_id == "sheet-2"
    assert set(scene.parts) == {led["id"], resistor["id"]}
    assert set(scene.wires) == {project["wires"][0]["id"]}
    assert not scene.selected_components()
    assert scene.parts[led["id"]].lit is True
    assert not edits
    view.fit_sheet()
    assert view.mapToScene(view.viewport().rect()).boundingRect().contains(QRectF(0, 0, 1600, 900))

    scene.parts[led["id"]].setPos(424, 276)
    scene.commit_positions()
    assert edits[-1]["components"][0] == project["components"][0]
    assert edits[-1]["components"][1]["position"] == {"x": 424.0, "y": 276.0}
    original_wire, = project["wires"]
    moved_wire, = edits[-1]["wires"]
    assert moved_wire["routingPoints"]
    assert {key: value for key, value in moved_wire.items() if key != "routingPoints"} == original_wire
    assert scene.sheet_id == "sheet-2"
