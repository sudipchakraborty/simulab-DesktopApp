"""@brief Verify explicit branches through the native schematic canvas."""

import json
from collections import Counter

from PySide6.QtCore import QEvent, QPointF, QRectF, QTimer, Qt
from PySide6.QtGui import QImage, QMouseEvent, QPainter
from PySide6.QtWidgets import QApplication, QMenu
import pytest

from simulab_desktop.core import editing
from simulab_desktop.core.documents import load_document, new_workspace, parse_project, save_document
from simulab_desktop.core.history import History
from simulab_desktop.core.netlist import build_nets, validate_circuit
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.schematic_geometry import nearest_wire_point, wire_points
from simulab_desktop.core.schematic_style import SCHEMATIC_STROKE_WIDTH
from simulab_desktop.ui.canvas import CircuitScene, CircuitView
from simulab_desktop.ui.editor_preferences import editor_preferences
from simulab_desktop.ui.schematic_export import paper_schematic_sheet
from simulab_desktop.ui.schematic_grid import SchematicGridSettings
from simulab_desktop.ui.theme import DARK_WHITE_PAGE, canvas_theme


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


def _ground_branch(qtbot):
    registry, scene, view, project = _make_view(qtbot)
    ground = registry.create("power-ground", 560, 510)
    ground["id"] = "ground"
    project = editing.add_component(project, ground, registry)
    scene.set_project(project)
    view.centerOn(455, 315)
    source = scene.pin_position(_pin("ground", "P"))
    target = view.mapFromScene(_midpoint(next(iter(scene.wires.values())), 2))
    attachment = scene.attachment_at(view.mapToScene(target), radius=5)
    assert isinstance(attachment, editing.WirePoint)
    assert source.x() > attachment.position[0] and source.y() > attachment.position[1]
    return registry, scene, view, project, source, target, attachment.position


def _wire_pointer_move(view, position, *, dragging=False):
    viewport = view.viewport()
    assert viewport.rect().contains(position)
    buttons = Qt.MouseButton.LeftButton if dragging else Qt.MouseButton.NoButton
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(position), QPointF(viewport.mapToGlobal(position)),
                        Qt.MouseButton.NoButton, buttons, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)


def _draft_points(scene):
    path = scene._draft.path()
    return tuple((path.elementAt(index).x, path.elementAt(index).y) for index in range(path.elementCount()))


def _ground_wire(scene):
    ground = _pin("ground", "P")
    wire, = (item for item in scene.wires.values() if ground in (item.wire["from"], item.wire["to"]))
    assert wire.wire["from"] == ground
    return wire


@pytest.mark.parametrize("dragging", [False, True], ids=["click", "drag"])
@pytest.mark.parametrize("vertical", [True, False], ids=["up-first", "left-first"])
def test_wire_branch_from_ground_uses_the_first_motion_for_its_only_elbow(qtbot, dragging, vertical):
    registry, scene, view, original, source, target, end = _ground_branch(qtbot)
    viewport = view.viewport()
    start = view.mapFromScene(source)
    initial_step = QPointF(0, -64) if vertical else QPointF(-64, 0)
    elbow = (source.x(), end[1]) if vertical else (end[0], source.y())
    expected = (source.toTuple(), elbow, end)
    edits = []
    scene.project_edited.connect(edits.append)

    begin = qtbot.mousePress if dragging else qtbot.mouseClick
    begin(viewport, Qt.MouseButton.LeftButton, pos=start)
    _wire_pointer_move(view, view.mapFromScene(source + initial_step), dragging=dragging)
    _wire_pointer_move(view, target, dragging=dragging)
    assert scene.wiring and scene.project == original
    assert _draft_points(scene) == expected

    finish = qtbot.mouseRelease if dragging else qtbot.mouseClick
    finish(viewport, Qt.MouseButton.LeftButton, pos=target)
    committed, = edits
    wire = _ground_wire(scene)
    assert wire._route == expected
    assert _linked(committed, registry, _pin("ground", "P"), _pin("a", "2"), _pin("b", "1"))
    assert not _linked(committed, registry, _pin("ground", "P"), _pin("c", "2"))
    assert original["wires"][1] in committed["wires"]
    scene.set_project(parse_project(json.dumps(committed), registry))
    assert _ground_wire(scene)._route == expected


def test_wire_drag_keeps_direction_from_before_drag_activation(qtbot):
    _, scene, view, _, source, target, end = _ground_branch(qtbot)
    start = view.mapFromScene(source)
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    _wire_pointer_move(view, view.mapFromScene(source + QPointF(3, 0)), dragging=True)
    _wire_pointer_move(view, view.mapFromScene(source + QPointF(0, -6)), dragging=True)
    _wire_pointer_move(view, view.mapFromScene(source + QPointF(-36, -6)), dragging=True)
    _wire_pointer_move(view, target, dragging=True)

    expected = (source.toTuple(), (source.x(), end[1]), end)
    assert _draft_points(scene) == expected
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=target)
    assert _ground_wire(scene)._route == expected


def test_wire_branch_clicks_without_pointer_motion_keep_the_automatic_route(qtbot):
    _, scene, view, _, source, target, end = _ground_branch(qtbot)
    start = source.toTuple()
    bias = scene.schematic_grid.wire_bias(start, end, "orthogonal")
    expected = wire_points(start, end, "orthogonal", bias=bias)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(source))
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=target)
    wire = _ground_wire(scene)
    assert wire._route == expected
    assert "routingPoints" not in wire.wire


def test_wire_tool_preserves_the_explicit_waypoint_between_directed_legs(qtbot):
    _, scene, view, original, source, target, end = _ground_branch(qtbot)
    scene.set_schematic_grid(SchematicGridSettings(spacing=20))
    waypoint = QPointF(520, 420)
    viewport = view.viewport()
    view.begin_wiring_action("wire")
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=view.mapFromScene(source))
    _wire_pointer_move(view, view.mapFromScene(source + QPointF(0, -60)))
    _wire_pointer_move(view, view.mapFromScene(waypoint))
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=view.mapFromScene(waypoint))
    _wire_pointer_move(view, view.mapFromScene(waypoint + QPointF(0, -80)))
    _wire_pointer_move(view, target)
    expected = (source.toTuple(), (source.x(), waypoint.y()), waypoint.toTuple(), (waypoint.x(), end[1]), end)
    assert scene.project == original and _draft_points(scene) == expected
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=target)
    assert _ground_wire(scene)._route == expected


def _rendered_pixel(scene, position):
    image = QImage(16, 16, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        scene.render(painter, QRectF(0, 0, 16, 16), QRectF(position.x() - 8, position.y() - 8, 16, 16))
    finally:
        painter.end()
    return image.pixelColor(8, 8)


def test_enlarged_wire_stroke_is_consistent_in_draft_canvas_and_paper(qapp):
    registry = create_registry()
    left = registry.create("resistor", 100, 160)
    right = registry.create("resistor", 420, 160)
    scene = CircuitScene(registry)
    scene.set_project({**scene.project, "components": [left, right]})
    start, end = _pin(left["id"], "2"), _pin(right["id"], "1")
    scene.start_wire(start)
    scene.preview_wire(scene.pin_position(end))
    assert not scene._draft.path().isEmpty()
    assert scene._draft.pen().widthF() == pytest.approx(SCHEMATIC_STROKE_WIDTH)
    scene.finish_wire(end)

    wire, = scene.wires.values()
    assert wire.pen().widthF() == pytest.approx(SCHEMATIC_STROKE_WIDTH)
    assert wire.wire["from"] == start and wire.wire["to"] == end
    assert "strokeWidth" not in wire.wire
    midpoint = _midpoint(wire, 0)
    assert scene.attachment_at(midpoint + QPointF(0, 3.25), radius=1) == wire.attachment_at(midpoint)
    assert scene.attachment_at(midpoint + QPointF(0, 6), radius=1) is None
    identifier = wire.wire["id"]
    with paper_schematic_sheet(scene, show_grid=False) as paper:
        assert paper.wires[identifier].pen().widthF() == pytest.approx(SCHEMATIC_STROKE_WIDTH)

    wire.setSelected(True)
    nets = build_nets(scene.project, registry)
    scene.set_wire_appearance(width=2.2)
    assert scene.wires[identifier].pen().widthF() == pytest.approx(2.2)
    assert scene.attachment_at(midpoint + QPointF(0, 3.25), radius=1) is None
    assert build_nets(scene.project, registry) == nets
    with paper_schematic_sheet(scene, show_grid=False) as paper:
        assert paper.wires[identifier].pen().widthF() == pytest.approx(2.2)


def test_pin_click_draft_can_be_canceled_and_restarted(qtbot):
    registry, scene, view, original = _make_view(qtbot)
    wire, _ = scene.wires.values()
    position = _midpoint(wire, 1)
    events = []
    scene.project_edited.connect(events.append)
    source = view.mapFromScene(scene.pin_position(_pin("c", "1")))
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=source)
    assert scene.wiring

    def close_unexpected_menu():
        popup = QApplication.activePopupWidget()
        if isinstance(popup, QMenu):
            popup.close()

    # Let a regression fail its assertion even if a context menu enters a nested event loop.
    timer = QTimer(view)
    timer.setSingleShot(True)
    timer.timeout.connect(close_unexpected_menu)
    timer.start(0)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.RightButton, pos=view.mapFromScene(position))
    timer.stop()
    assert not scene.wiring and not events and scene.project == original

    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=source)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(position))
    assert len(events) == 1
    candidate = events[0]
    node, = [part for part in candidate["components"] if part["kind"] == "junction"]
    assert abs(node["position"]["x"] - position.x()) < 1
    assert abs(node["position"]["y"] - position.y()) < 1
    assert len(candidate["wires"]) == len(original["wires"]) + 2
    assert _linked(candidate, registry, _pin("a", "2"), _pin("b", "1"), _pin("c", "1"), _pin(node["id"], "J"))
    assert not _linked(candidate, registry, _pin("a", "2"), _pin("d", "1"))


@pytest.mark.parametrize("overlap", [False, True])
def test_drag_from_wire_to_wire_creates_two_nodes_in_one_edit(qtbot, overlap):
    registry, scene, view, original = _make_view(qtbot, second_y=160 if overlap else 380)
    first, second = scene.wires.values()
    origin = _midpoint(first, 1)
    if overlap:
        first.setSelected(True)
        origin.setY(_midpoint(second, 0).y())
    start = view.mapFromScene(origin)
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


def test_drag_existing_segment_previews_saves_and_undoes_without_changing_nets(qtbot):
    registry, scene, view, original = _make_view(qtbot)
    wire, _ = scene.wires.values()
    identifier = wire.wire["id"]
    original_route = wire._route
    source = _midpoint(wire, 0)
    target = source + QPointF(0, -55)
    start, end = view.mapFromScene(source), view.mapFromScene(target)
    history = History(original)
    edits = []
    scene.project_edited.connect(history.commit)
    scene.project_edited.connect(edits.append)

    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(view.viewport(), end)
    expected = (target.x(), target.y())
    draft = scene._draft.path()
    points = tuple((draft.elementAt(i).x, draft.elementAt(i).y) for i in range(draft.elementCount()))
    assert nearest_wire_point(expected, points) == pytest.approx(expected)
    assert points[0] == original_route[0] and points[-1] == original_route[-1]
    assert scene.project == original and not history.can_undo
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)

    edited_route = scene.wires[identifier]._route
    assert edits == [scene.project]
    assert edited_route == points
    assert scene.project["wires"][1] == original["wires"][1]
    assert build_nets(scene.project, registry) == build_nets(original, registry)
    assert history.undo() == original and not history.can_undo
    scene.set_project(parse_project(json.dumps(history.redo()), registry))
    assert scene.wires[identifier]._route == edited_route
    for projected in (registry.browser_project(scene.project), registry.engine_project(scene.project)):
        assert "routingPoints" not in projected["wires"][0]
    copied = editing.clone_components(scene.project, ("a", "b"), dx=32, dy=45)
    scene.set_project(copied)
    assert scene.wires[copied["wires"][-1]["id"]]._route == tuple((x + 32, y + 45) for x, y in edited_route)
    moved = editing.move_components(scene.project, {"a": {"x": 25, "y": 115}})
    scene.set_project(moved)
    route = scene.wires[identifier]._route
    new_pin = scene.pin_position(_pin("a", "2"))
    assert route[0] == (new_pin.x(), new_pin.y())
    assert nearest_wire_point(expected, route) == pytest.approx(expected)


@pytest.mark.parametrize("align", [False, True], ids=["elbow", "straight"])
def test_moving_ground_reflows_short_steps_and_keeps_its_junction(qtbot, tmp_path, align):
    registry = create_registry()
    workspace = new_workspace(registry)
    project = workspace["circuit"]
    for identifier, kind, x, y in (("tap", "junction", 302, 160), ("ground", "power-ground", 200, 340),
                                     ("a", "resistor", 460, 110), ("b", "resistor", 100, 40)):
        part = registry.create(kind, x, y)
        part["id"] = identifier
        project = editing.add_component(project, part, registry)
    tap, ground = _pin("tap", "J"), _pin("ground", "P")
    project = editing.connect(project, tap, ground, registry)
    wire_id = project["wires"][0]["id"]
    staircase = ((302, 160), (282, 160), (282, 200), (262, 200), (262, 260), (242, 260), (242, 340))
    project = editing.set_wire_route(project, wire_id, staircase, registry)
    project = editing.connect(project, tap, _pin("a", "1"), registry)
    original = editing.connect(project, tap, _pin("b", "2"), registry)

    scene = CircuitScene(registry)
    scene.set_schematic_grid(SchematicGridSettings(spacing=20))
    scene.set_project(original)
    view = CircuitView(scene)
    view.resize(760, 580)
    qtbot.addWidget(view)
    with qtbot.waitExposed(view):
        view.show()
    view.centerOn(360, 280)
    viewport = view.viewport()
    wire = scene.wires[wire_id]
    assert wire._route == staircase
    nets = build_nets(original, registry)
    history = History(original)
    edits = []
    scene.project_edited.connect(history.commit)
    scene.project_edited.connect(edits.append)

    symbol = scene.parts["ground"]
    body = symbol.mapToScene(QPointF(51, 13))
    press = view.mapFromScene(body)
    drop = view.mapFromScene(body + QPointF(59 if align else 39, 38))
    expected_pin = (302 if align else 282, 380)
    expected = ((302, 160), expected_pin) if align else ((302, 160), (282, 160), expected_pin)

    def drag():
        qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=press)
        move = QMouseEvent(QEvent.Type.MouseMove, QPointF(drop), QPointF(viewport.mapToGlobal(drop)),
                           Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, move)
        assert scene.pin_position(ground).toTuple() == expected_pin
        assert wire._route == expected
        assert scene.project == original and not edits

    drag()
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=drop)
    assert wire._route == staircase and scene.project == original and not edits

    drag()
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=drop)
    committed, = edits
    assert scene.wires[wire_id]._route == expected
    assert committed["wires"][0]["from"] == tap and committed["wires"][0]["to"] == ground
    assert committed["wires"][1:] == original["wires"][1:]
    assert build_nets(committed, registry) == nets

    scene.set_project(history.undo())
    assert scene.project == original and scene.wires[wire_id]._route == staircase
    path = tmp_path / "moved-ground.sml"
    save_document(path, {**workspace, "circuit": history.redo()}, registry)
    scene.set_project(load_document(path, registry)["circuit"])
    assert scene.wires[wire_id]._route == expected


def test_group_drag_translates_manual_wires_and_their_junction(qtbot):
    registry, scene, view, project = _make_view(qtbot)
    wire, _ = scene.wires.values()
    identifier = wire.wire["id"]
    start, end = wire._route[0], wire._route[-1]
    bend_y = start[1] + 34
    route = (start, (start[0], bend_y), (end[0], bend_y), end)
    scene.set_project(editing.set_wire_route(project, identifier, route, registry))
    scene.insert_junction(editing.WirePoint(identifier, (start[0] + 80, bend_y), route))
    junction, = [part for part in scene.project["components"] if part["kind"] == "junction"]
    scene.select_components(("a", "b", junction["id"]))
    original = scene.project
    manual = {key: item._route for key, item in scene.wires.items() if "routingPoints" in item.wire}
    assert len(manual) == 2
    events = []
    scene.project_edited.connect(events.append)
    part = scene.parts["a"]
    body = part.mapToScene(QPointF(part.width / 2, part.height / 2))
    offset = QPointF(100, 120)
    press, drop = view.mapFromScene(body), view.mapFromScene(body + QPointF(92, 115))
    expected = {key: tuple((x + offset.x(), y + offset.y()) for x, y in points) for key, points in manual.items()}

    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=press)
    qtbot.mouseMove(view.viewport(), drop)

    assert not events and scene.project == original
    pos = junction["position"]
    assert scene.parts[junction["id"]].pos() == QPointF(pos["x"], pos["y"]) + offset
    assert {key: scene.wires[key]._route for key in manual} == expected
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=drop)

    committed, = events
    assert build_nets(committed, registry) == build_nets(original, registry)
    scene.set_project(parse_project(json.dumps(committed), registry))
    assert {key: scene.wires[key]._route for key in manual} == expected


def test_escape_cancels_moving_a_straight_wire_and_branching_retains_saved_bends(qtbot):
    registry, scene, view, original = _make_view(qtbot)
    _, wire = scene.wires.values()
    original_route = wire._route
    original_id = wire.wire["id"]
    source = _midpoint(wire, 0)
    target = source + QPointF(0, 60)
    start, end = view.mapFromScene(source), view.mapFromScene(target)
    edits = []
    scene.project_edited.connect(edits.append)

    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(view.viewport(), end)
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    assert not edits and not scene.wiring and scene._draft.path().isEmpty()
    assert wire._route == original_route and wire.opacity() == 1

    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(view.viewport(), end)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    assert len(edits) == 1
    manual_route = scene.wires[original_id]._route
    assert len(manual_route) == 4
    qtbot.mouseDClick(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    node, = [part for part in scene.project["components"] if part["kind"] == "junction"]
    assert _linked(scene.project, registry, _pin("c", "2"), _pin(node["id"], "J"), _pin("d", "1"))
    sections = [item._route for item in scene.wires.values() if _pin(node["id"], "J") in (item.wire["from"], item.wire["to"])]
    first, second = sections
    assert first[0] == manual_route[0] and second[-1] == manual_route[-1]
    assert first[1] == manual_route[1] and second[-2] == manual_route[-2]


def test_reverse_wire_can_be_rerouted_beyond_sheet_border(qtbot):
    _, scene, view, project = _make_view(qtbot, second_y=140)
    wire = project["wires"][1]
    wire["from"], wire["to"] = wire["to"], wire["from"]
    scene.set_project(project)
    view.centerOn(455, 160)
    item = scene.wires[wire["id"]]
    source = _midpoint(item, 0)
    target = QPointF(source.x(), -40)
    assert item._route[0][0] > item._route[-1][0]
    start, end = view.mapFromScene(source), view.mapFromScene(target)
    assert view.viewport().rect().contains(start) and view.viewport().rect().contains(end)

    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(view.viewport(), end)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)

    route = scene.wires[wire["id"]]._route
    assert len(route) == 4 and route[1][1] == route[2][1] == -40
    assert scene.sheet_fit_bounds().top() < -40
    updated = scene.project["wires"][1]
    assert updated["from"] == wire["from"] and updated["to"] == wire["to"]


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
    with canvas_theme(DARK_WHITE_PAGE):
        dot_ink = editor_preferences().schematic_colors.color("junctions", "#ffffff")
        assert _rendered_pixel(scene, cross) != dot_ink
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
    with canvas_theme(DARK_WHITE_PAGE):
        assert _rendered_pixel(scene, cross) == dot_ink


def test_junction_tool_inserts_on_wire_or_requests_standalone_placement(qtbot):
    registry, scene, view, original = _make_view(qtbot)
    first = next(iter(scene.wires.values()))
    position = _midpoint(first, 1)
    edits, requests = [], []
    scene.project_edited.connect(edits.append)
    scene.request_place.connect(lambda *notice: requests.append(notice))

    view.begin_wiring_action("junction")
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(position))
    edited, = edits
    node, = [part for part in edited["components"] if part["kind"] == "junction"]
    assert node["position"] == {"x": position.x(), "y": position.y()}
    assert not requests and len(edited["wires"]) == len(original["wires"]) + 1
    assert _linked(edited, registry, _pin("a", "2"), _pin("b", "1"), _pin(node["id"], "J"))

    view.begin_wiring_action("junction")
    blank = QPointF(410, 470)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(blank))
    assert requests == [("junction", blank.x(), blank.y())]


def test_no_connect_tool_marks_real_pins_and_wiring_clears_the_marker(qtbot):
    registry, scene, view, original = _make_view(qtbot)
    free = _pin("c", "1")
    used = _pin("c", "2")
    pin = scene.parts["c"].pins["1"]
    history = History(original)
    scene.project_edited.connect(history.commit)

    def click(endpoint):
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(scene.pin_position(endpoint)))

    view.begin_wiring_action("no-connect")
    click(used)
    assert scene.project == original and not history.can_undo
    click(free)
    marked = scene.project
    component = next(part for part in marked["components"] if part["id"] == "c")
    assert component["noConnectPins"] == ["1"]
    assert "No Connect" in pin.toolTip()
    assert build_nets(marked, registry) == build_nets(original, registry)
    def warnings(circuit):
        return Counter((issue["severity"], issue["message"]) for issue in validate_circuit(circuit, registry))

    assert warnings(original) - warnings(marked) == {("warning", "Resistor.1 is unconnected."): 1}
    assert history.undo() == original
    assert parse_project(json.dumps(history.redo()), registry) == marked
    assert registry.browser_project(marked) == registry.browser_project(original)
    assert registry.engine_project(marked) == registry.engine_project(original)

    moved = editing.move_components(marked, {"c": {"x": 170, "y": 420}})
    next(part for part in moved["components"] if part["id"] == "c")["rotation"] = 90
    scene.set_project(moved)
    assert scene.parts["c"].pins["1"] is pin and "No Connect" in pin.toolTip()
    view.begin_wiring_action("no-connect")
    click(free)
    assert "No Connect" not in pin.toolTip()
    view.begin_wiring_action("no-connect")
    click(free)
    click(free)
    click(_pin("b", "2"))
    assert _linked(scene.project, registry, free, _pin("b", "2"))
    assert "No Connect" not in pin.toolTip()

    view.begin_wiring_action("no-connect")
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    click(_pin("d", "2"))
    assert scene.wiring


@pytest.mark.parametrize("markers", [["unknown"], ["2"], ["1", "1"], "1"])
def test_no_connect_parser_rejects_invalid_duplicate_and_already_wired_pins(qtbot, markers):
    registry, _, _, project = _make_view(qtbot)
    project["components"][0]["noConnectPins"] = markers
    with pytest.raises(ValueError, match="No Connect"):
        parse_project(json.dumps(project), registry)
