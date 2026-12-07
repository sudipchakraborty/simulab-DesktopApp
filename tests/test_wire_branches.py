"""@brief Verify explicit branches through the native schematic canvas."""

import json

from PySide6.QtCore import QPointF, QTimer, Qt
from PySide6.QtWidgets import QApplication, QMenu
import pytest

from simulab_desktop.core import editing
from simulab_desktop.core.documents import new_workspace, parse_project
from simulab_desktop.core.history import History
from simulab_desktop.core.netlist import build_nets
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.schematic_geometry import nearest_wire_point
from simulab_desktop.ui.canvas import CircuitScene, CircuitView


def _pin(part, pin):
    return {"componentId": part, "pinId": pin}


def _make_view(qtbot, *, routing="orthogonal", second_y=380):
    registry = create_registry()
    scene = CircuitScene(registry)
    project = new_workspace(registry)["circuit"]
    for identifier, x, y in [("a", 60, 80), ("b", 530, 240), ("c", 140, second_y), ("d", 670, second_y)]:
        part = registry.create("resistor", x, y)
        part["id"] = identifier
        project = editing.add_component(project, part, registry)
    project = editing.connect(project, _pin("a", "2"), _pin("b", "1"), registry, routing=routing)
    project = editing.connect(project, _pin("c", "2"), _pin("d", "1"), registry, routing="straight")
    scene.set_project(project)
    view = CircuitView(scene)
    view.resize(950, 650)
    qtbot.addWidget(view)
    view.show()
    view.centerOn(455, 315)
    return registry, scene, view, project


def _midpoint(wire, segment):
    start, end = wire._route[segment:segment + 2]
    return QPointF((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)


def _linked(project, registry, *pins):
    return any(all(pin in net["endpoints"] for pin in pins) for net in build_nets(project, registry))


def test_pin_click_then_bent_wire_creates_one_edit(qtbot):
    registry, scene, view, original = _make_view(qtbot)
    wire, _ = scene.wires.values()
    position = _midpoint(wire, 1)
    events = []
    scene.project_edited.connect(events.append)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(scene.pin_position(_pin("c", "1"))))
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(position))
    assert len(events) == 1
    candidate = events[0]
    node, = [part for part in candidate["components"] if part["kind"] == "junction"]
    assert abs(node["position"]["x"] - position.x()) < 1
    assert abs(node["position"]["y"] - position.y()) < 1
    assert len(candidate["wires"]) == len(original["wires"]) + 2
    assert _linked(candidate, registry, _pin("a", "2"), _pin("b", "1"), _pin("c", "1"), _pin(node["id"], "J"))
    assert not _linked(candidate, registry, _pin("a", "2"), _pin("d", "1"))


def test_drag_from_wire_to_wire_creates_two_nodes_in_one_edit(qtbot):
    registry, scene, view, original = _make_view(qtbot)
    first, second = scene.wires.values()
    start = view.mapFromScene(_midpoint(first, 1))
    end = view.mapFromScene(_midpoint(second, 0))
    events = []
    scene.project_edited.connect(events.append)
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(view.viewport(), end)
    assert scene.project == original
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    assert len(events) == 1
    candidate = events[0]
    nodes = [part for part in candidate["components"] if part["kind"] == "junction"]
    assert len(nodes) == 2
    assert len(candidate["wires"]) == len(original["wires"]) + 3
    assert _linked(candidate, registry, _pin("a", "2"), _pin("b", "1"), _pin("c", "2"), _pin("d", "1"))


def test_drag_from_wire_to_device_pin(qtbot):
    registry, scene, view, original = _make_view(qtbot)
    wire, _ = scene.wires.values()
    start = view.mapFromScene(_midpoint(wire, 1))
    device_pin = _pin("c", "1")
    target = view.mapFromScene(scene.pin_position(device_pin))
    events = []
    scene.project_edited.connect(events.append)

    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(view.viewport(), target)
    assert scene.project == original
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=target)

    candidate, = events
    assert sum(part["kind"] == "junction" for part in candidate["components"]) == 1
    assert _linked(candidate, registry, _pin("a", "2"), _pin("b", "1"), device_pin)
    assert not _linked(candidate, registry, device_pin, _pin("c", "2"))


@pytest.mark.parametrize("routing", ["orthogonal", "diagonal"])
def test_double_click_junction_keeps_bends_and_reuses_node(qtbot, routing):
    registry, scene, view, original = _make_view(qtbot, routing=routing)
    wire, _ = scene.wires.values()
    old_route = wire._route
    original_id = wire.wire["id"]
    middle = view.mapFromScene(_midpoint(wire, 1))
    history = History(original)
    scene.project_edited.connect(history.commit)

    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=middle)
    assert scene.selected_wires() == [original_id]
    assert not history.can_undo
    qtbot.mouseDClick(view.viewport(), Qt.MouseButton.LeftButton, pos=middle)
    node, = [part for part in scene.project["components"] if part["kind"] == "junction"]
    node_pin = _pin(node["id"], "J")
    sections = [wire for wire in scene.wires.values() if node_pin in (wire.wire["from"], wire.wire["to"])]
    assert len(sections) == 2
    for section in sections:
        for index in range(len(section._route) - 1):
            middle_point = _midpoint(section, index)
            coords = middle_point.x(), middle_point.y()
            assert nearest_wire_point(coords, old_route) == pytest.approx(coords)
    assert parse_project(json.dumps(scene.project), registry) == scene.project
    assert any("routingBias" in wire for wire in scene.project["wires"])
    for portable in (registry.browser_project(scene.project), registry.engine_project(scene.project)):
        assert all("routingBias" not in wire for wire in portable["wires"])

    junction_only = scene.project
    assert history.undo() == original
    assert not history.can_undo
    assert history.redo() == junction_only
    node_position = view.mapFromScene(scene.pin_position(node_pin))
    pin_position = view.mapFromScene(scene.pin_position(_pin("c", "1")))
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=node_position)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=pin_position)
    assert [part for part in scene.project["components"] if part["kind"] == "junction"] == [node]
    assert _linked(scene.project, registry, _pin("a", "2"), _pin("c", "1"))
    assert history.undo() == junction_only


def test_context_branch_explicitly_joins_two_crossing_wires(qtbot):
    registry, scene, view, original = _make_view(qtbot, second_y=160)
    vertical, horizontal = scene.wires.values()
    cross = QPointF(_midpoint(vertical, 1).x(), _midpoint(horizontal, 0).y())
    location = view.mapFromScene(cross)
    assert not _linked(original, registry, _pin("a", "2"), _pin("d", "1"))
    events = []
    scene.project_edited.connect(events.append)
    seen = []

    def choose_branch():
        for menu in QApplication.topLevelWidgets():
            if isinstance(menu, QMenu) and menu.isVisible():
                seen.extend(action.text() for action in menu.actions())
                branch = next((action for action in menu.actions() if action.text() == "Start branch here"), None)
                if branch is not None:
                    branch.trigger()
                menu.close()

    QTimer.singleShot(0, choose_branch)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.RightButton, pos=location)
    assert "Add junction here" in seen
    assert scene.wiring and not events

    qtbot.keyClick(view, Qt.Key.Key_Escape)
    assert not scene.wiring and not events
    QTimer.singleShot(0, choose_branch)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.RightButton, pos=location)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=location)

    candidate, = events
    node, = [part for part in candidate["components"] if part["kind"] == "junction"]
    assert node["position"] == {"x": cross.x(), "y": cross.y()}
    assert len(candidate["wires"]) == len(original["wires"]) + 2
    assert _linked(candidate, registry, _pin("a", "2"), _pin("b", "1"), _pin("c", "2"), _pin("d", "1"))
