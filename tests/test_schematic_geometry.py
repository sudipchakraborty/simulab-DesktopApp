"""@brief Exercise native schematic geometry without changing electrical topology."""

from copy import deepcopy
import json

from PySide6.QtCore import QEvent, QPointF
from PySide6.QtWidgets import QGraphicsSceneMouseEvent
import pytest

from simulab_desktop.core.documents import parse_project
from simulab_desktop.core.editing import connect
from simulab_desktop.core.netlist import build_nets
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.schematic_geometry import move_wire_segment, reroute_moved_wire, routed_wire_points, wire_points
from simulab_desktop.ui.canvas import CircuitScene


def _point(point):
    return point.x(), point.y()


def _elements(path):
    return [(path.elementAt(index).x, path.elementAt(index).y) for index in range(path.elementCount())]


def _project(registry):
    return {
        "schemaVersion": "1.4.0",
        "name": "Geometry check",
        "components": [registry.create("led-green", 100, 100), registry.create("resistor", 400, 210)],
        "wires": [],
    }


def test_wire_paths_only_use_requested_segments():
    assert wire_points((20, 10), (120, 70), "straight") == ((20, 10), (120, 70))
    assert wire_points((20, 10), (120, 70), "orthogonal") == (
        (20, 10), (70, 10), (70, 70), (120, 70),
    )
    assert wire_points((20, 10), (120, 70), "diagonal") == (
        (20, 10), (40, 10), (100, 70), (120, 70),
    )
    assert wire_points((20, 10), (0, -90), "diagonal") == (
        (20, 10), (20, -30), (0, -50), (0, -90),
    )
    assert wire_points((20, 10), (30, 0), "diagonal") == ((20, 10), (30, 0))


def test_diagonal_segment_drag_keeps_exact_terminal_coordinates():
    start, end = (-206, -263), (-6, -325)
    original = wire_points(start, end, "diagonal", bias=1)
    route = move_wire_segment(original, (-37, -294), (-157, -274), "diagonal")

    assert route != original
    assert route[0] == start and route[-1] == end


def test_moving_terminal_keeps_a_single_elbow_over_repeated_drags():
    fixed = (302, 160)
    previous = (242, 340)
    bends = ((282, 160), (282, 200), (262, 200), (262, 260), (242, 260))
    for terminal in ((282, 380), (262, 400), (302, 360)):
        wire = {"routingPoints": [{"x": x, "y": y} for x, y in bends]}
        offset = terminal[0] - previous[0], terminal[1] - previous[1]
        route = reroute_moved_wire(fixed, terminal, wire, first_offset=(0, 0), second_offset=offset, grid_spacing=20)
        bends = ((terminal[0], fixed[1]),) if fixed[0] != terminal[0] else ()
        assert route == (fixed, *bends, terminal)
        previous = terminal


def test_terminal_reroute_keeps_authored_detour_beyond_the_approach():
    original = ((0, 0), (200, 0), (200, 10), (40, 10), (40, 200))
    wire = {"routingPoints": [{"x": x, "y": y} for x, y in original[1:-1]]}
    route = reroute_moved_wire((20, 20), original[-1], wire, first_offset=(20, 20), second_offset=(0, 0), grid_spacing=20)
    assert route == ((20, 20), (20, 0), *original[1:])
    offset = (20, 40)
    translated = tuple((x + offset[0], y + offset[1]) for x, y in original)
    assert reroute_moved_wire(translated[0], translated[-1], wire, first_offset=offset, second_offset=offset,
                              grid_spacing=20) == translated


def test_moving_terminal_preserves_diagonal_routing_and_native_coordinate_bounds():
    style = {"routing": "diagonal"}
    start, end = (0, 0), (64, 40)
    route = reroute_moved_wire(start, end, style, first_offset=(0, 0), second_offset=(24, 20), grid_spacing=20)
    assert (route[0], route[-1]) == (start, end)
    assert len(route) <= 3
    for a, b in zip(route, route[1:]):
        dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
        assert not (dx and dy) or dx == dy

    start, end = (200001, 0), (200001, 80)
    wire = {"routingPoints": [{"x": 200000, "y": 20}, {"x": 200000, "y": 60}]}
    assert reroute_moved_wire(start, end, wire, first_offset=(0, 0), second_offset=(20, 0), grid_spacing=20) == (
        start, end,
    )
    end = (200002, 120)
    assert reroute_moved_wire(start, end, wire, first_offset=(0, 0), second_offset=(40, 40), grid_spacing=20) == (
        routed_wire_points(start, end, wire)
    )


def test_selected_wire_styles_change_once_and_survive_native_save(qapp):
    registry = create_registry()
    scene = CircuitScene(registry)
    project = _project(registry)
    led, resistor = project["components"]
    for pin_a, pin_b in (("A", "1"), ("K", "2")):
        project = connect(project, {"componentId": led["id"], "pinId": pin_a},
                          {"componentId": resistor["id"], "pinId": pin_b}, registry)
    scene.set_project(project)
    for item in scene.wires.values():
        item.setSelected(True)
    changes = []
    scene.project_edited.connect(changes.append)
    scene.set_wire_appearance(color="#776655", width=5.8)
    assert len(changes) == 1
    edited = parse_project(json.dumps(changes[0]), registry)
    assert {(wire["color"], wire["strokeWidth"]) for wire in edited["wires"]} == {("#776655", 5.8)}
    scene.clearSelection()
    assert all(item.pen().widthF() == pytest.approx(5.8) for item in scene.wires.values())
    assert build_nets(edited, registry) == build_nets(project, registry)
    for mapped in (registry.browser_project(edited), registry.engine_project(edited)):
        assert "strokeWidth" not in mapped["wires"][0]
    assert registry.browser_project(edited)["wires"][0]["color"] == "#776655"
    from simulab_desktop.ui.main_window import MainWindow

    assert MainWindow._circuit_content(edited) == MainWindow._circuit_content(project)


def test_mixed_wire_appearance_keeps_untouched_values_and_rejects_invalid_colors(qtbot):
    from simulab_desktop.ui.wire_appearance import WireAppearanceDialog

    dialog = WireAppearanceDialog([{"color": "#abc123"}, {"color": "#abc918", "strokeWidth": 6}])
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.width_field.isEnabled()
    dialog.color_field.setText("red")
    dialog.accept()
    assert dialog.isVisible() and "#RRGGBB" in dialog.error.text()
    dialog.color_field.setText("#111111")
    dialog.accept()
    assert dialog.color == "#111111" and dialog.width is None


def test_wire_profile_default_and_explicit_legacy_rgb_stay_distinct(qtbot):
    from simulab_desktop.ui.editor_preferences import editor_preferences
    from simulab_desktop.ui.theme import canvas_colors, canvas_stroke
    from simulab_desktop.ui.wire_appearance import WireAppearanceDialog

    registry = create_registry()
    scene = CircuitScene(registry)
    project = _project(registry)
    led, resistor = project["components"]
    project = connect(project, {"componentId": led["id"], "pinId": "A"},
                      {"componentId": resistor["id"], "pinId": "1"}, registry)
    scene.set_project(project)
    wire, = project["wires"]
    default_ink = editor_preferences().schematic_colors.color("wires", canvas_colors()["page"])
    dialog = WireAppearanceDialog([wire])
    qtbot.addWidget(dialog)
    assert dialog.color_field.text() == ""
    assert default_ink.name() in dialog.color_field.placeholderText()
    dialog.accept()
    assert dialog.color is None

    scene.wires[wire["id"]].setSelected(True)
    scene.set_wire_appearance(color="#5bbfa8")
    reopened = parse_project(json.dumps(scene.project), registry)
    scene.set_project(reopened)
    scene.clearSelection()
    assert scene.wires[wire["id"]].pen().color() == canvas_stroke("#5bbfa8")
    assert "wireColorOverride" not in registry.browser_project(reopened)["wires"][0]
    scene.wires[wire["id"]].setSelected(True)
    scene.set_wire_appearance(use_profile_color=True)
    scene.clearSelection()
    assert scene.wires[wire["id"]].pen().color() == default_ink


def test_new_wire_can_explicitly_use_the_legacy_default_rgb():
    from simulab_desktop.core.schematic_geometry import wire_uses_profile_color

    registry = create_registry()
    project = _project(registry)
    led, resistor = project["components"]
    colored = connect(project, {"componentId": led["id"], "pinId": "A"},
                      {"componentId": resistor["id"], "pinId": "1"}, registry, color="#5BBFA8")
    wire, = colored["wires"]
    assert not wire_uses_profile_color(wire)


def test_resetting_only_wire_color_leaves_authored_width(qtbot):
    from simulab_desktop.ui.wire_appearance import WireAppearanceDialog

    dialog = WireAppearanceDialog([{"color": "#abc123", "strokeWidth": 5.87654321}])
    qtbot.addWidget(dialog)
    dialog.restore_profile.setChecked(True)
    dialog.accept()
    assert dialog.use_profile_color and dialog.width is None


def test_native_geometry_roundtrips_and_is_removed_from_portable_formats():
    registry = create_registry()
    project = _project(registry)
    led, resistor = project["components"]
    led["properties"]["leadLength"] = 12.5
    a = {"componentId": led["id"], "pinId": "K"}
    b = {"componentId": resistor["id"], "pinId": "1"}
    project = connect(project, a, b, registry, routing="diagonal")
    assert parse_project(json.dumps(project), registry) == project
    for mapped in (registry.browser_project(project), registry.engine_project(project)):
        assert "leadLength" not in mapped["components"][0]["properties"]
        assert "routing" not in mapped["wires"][0]
        assert build_nets(mapped, registry) == build_nets(project, registry)
    broken = deepcopy(project)
    broken["components"][0]["properties"]["leadLength"] = -1
    with pytest.raises(ValueError, match="Lead length"):
        parse_project(json.dumps(broken), registry)
    broken = deepcopy(project)
    broken["wires"][0]["routing"] = []
    with pytest.raises(ValueError, match="Wire routing"):
        parse_project(json.dumps(broken), registry)


def test_lead_size_and_selection_routing_update_scene_in_place(qapp):
    registry = create_registry()
    scene = CircuitScene(registry)
    project = _project(registry)
    led, resistor = project["components"]
    board = registry.create("uno", 580, 200)
    project["components"].append(board)
    a = {"componentId": led["id"], "pinId": "K"}
    b = {"componentId": resistor["id"], "pinId": "1"}
    debug_pin = {"componentId": board["id"], "pinId": "DEBUG"}
    project = connect(project, a, b, registry)
    scene.set_project(project)
    a_before = scene.pin_position(a)
    debug_before = scene.pin_position(debug_pin)
    wire, = scene.wires.values()
    assert _elements(wire.path()) == list(wire_points(_point(a_before), _point(scene.pin_position(b)), "orthogonal"))
    led_item = scene.parts[led["id"]]
    edited = deepcopy(project)
    for component in edited["components"]:
        component["properties"]["leadLength"] = 24
    scene.set_project(edited)
    assert scene.parts[led["id"]] is led_item
    assert scene.pin_position(a) == a_before + QPointF(24, 0)
    assert scene.pin_position(debug_pin) == debug_before
    assert _elements(wire.path())[0] == _point(scene.pin_position(a))

    changes = []
    scene.project_edited.connect(changes.append)
    wire.setSelected(True)
    scene.set_wire_routing("diagonal")
    assert len(changes) == 1 and changes[0]["wires"][0]["routing"] == "diagonal"
    assert _elements(wire.path()) == list(wire_points(_point(scene.pin_position(a)), _point(scene.pin_position(b)), "diagonal"))
    assert build_nets(changes[0], registry) == build_nets(project, registry)
    rotated = deepcopy(changes[0])
    rotated["components"][0]["rotation"] = 90
    scene.set_project(rotated)
    rotated_a = scene.pin_position(a)
    rotated["components"][0]["properties"]["leadLength"] = 0
    scene.set_project(rotated)
    assert rotated_a == scene.pin_position(a) + QPointF(0, 24)


def test_draft_snaps_to_pin_and_a_junction_retains_the_wire_style(qapp):
    registry = create_registry()
    scene = CircuitScene(registry)
    project = _project(registry)
    led, resistor = project["components"]
    a = {"componentId": led["id"], "pinId": "K"}
    b = {"componentId": resistor["id"], "pinId": "1"}
    scene.set_project(project)
    scene.set_wire_routing("diagonal")
    scene.pin_clicked(a, scene.pin_position(a))
    event = QGraphicsSceneMouseEvent(QEvent.Type.GraphicsSceneMouseMove)
    event.setScenePos(scene.pin_position(b) + QPointF(1, 1))
    scene.mouseMoveEvent(event)
    draft = _elements(scene._draft.path())
    scene.pin_clicked(b, scene.pin_position(b))
    wire, = scene.wires.values()
    assert draft == _elements(wire.path())

    node = QPointF(*draft[1])
    double_click = QGraphicsSceneMouseEvent(QEvent.Type.GraphicsSceneMouseDoubleClick)
    double_click.setScenePos(node - QPointF(0, 0.5))
    wire.mouseDoubleClickEvent(double_click)
    junction = next(c for c in scene.project["components"] if c["kind"] == "junction")
    assert (junction["position"]["x"], junction["position"]["y"]) == _point(node)
    assert [wire["routing"] for wire in scene.project["wires"]] == ["diagonal", "diagonal"]
