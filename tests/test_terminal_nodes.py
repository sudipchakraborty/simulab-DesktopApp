"""Verify node artwork stays independent of the schematic terminal's hit geometry."""

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QImage, QMouseEvent, QPainter
from PySide6.QtWidgets import QApplication, QStyleOptionGraphicsItem

from simulab_desktop.core.editing import delete_wires
from simulab_desktop.core.history import History
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import CircuitScene, CircuitView, ComponentItem
from simulab_desktop.ui.editor_preferences import editor_preferences
from simulab_desktop.ui.theme import DARK_WHITE_PAGE, canvas_colors, canvas_theme, no_connect_color


def _paint_terminal(part, pin, *, include_body=False):
    image = QImage(24, 24, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        painter.translate(12, 12)
        style = QStyleOptionGraphicsItem()
        if include_body:
            part.paint(painter, style)
        pin.paint(painter, style)
    finally:
        painter.end()
    return image


def _terminal_is_painted(pin):
    image = _paint_terminal(pin.parentItem(), pin)
    return any(image.constBits())


@pytest.mark.parametrize("kind", ["resistor", "power-5v", "max485", "junction"])
def test_symbol_previews_render_filled_terminal_nodes(qtbot, kind):
    registry = create_registry()
    part = ComponentItem(registry.create(kind), registry.get(kind), None)
    pin = next(iter(part.pins.values()))
    image = _paint_terminal(part, pin, include_body=kind == "junction")
    assert image.pixelColor(12, 12).alpha() == 255
    assert image.pixelColor(17, 12).alpha() == (255 if kind == "junction" else 0)
    assert image.pixelColor(21, 12).alpha() == 0
    assert pin.contains(QPointF(4, 0))


@pytest.mark.parametrize("kind", ["max485", "rs485-module"])
def test_chip_leads_meet_existing_left_and_right_endpoints(qtbot, kind):
    registry = create_registry()
    part = ComponentItem(registry.create(kind), registry.get(kind), None)
    assert {pin.x() for pin in part.pins.values()} == {0, part.width}
    for pin_id, pin in part.pins.items():
        start, end, _ = part.editable_pin_lead(pin_id)
        assert end == pin.pos()
        assert start.y() == end.y()
        assert 0 < start.x() < part.width


def test_no_connect_replaces_the_node_with_an_x(qtbot):
    registry = create_registry()
    part = ComponentItem(registry.create("max485"), registry.get("max485"), None)
    pin = next(iter(part.pins.values()))
    hit_shape = pin.shape()
    pin.set_no_connect(True)
    image = _paint_terminal(part, pin)
    assert image.pixelColor(5, 5).alpha() > 0
    assert image.pixelColor(4, 12).alpha() == 0
    assert pin.boundingRect().contains(QPointF(-10, -8))
    assert pin.shape() == hit_shape
    assert pin.contains(QPointF(4, 0))


@pytest.mark.parametrize("wire_tool", [False, True], ids=["pin-clicks", "wire-tool-drag"])
def test_canvas_pin_cues_follow_the_pointer_and_clear_after_connecting(qtbot, wire_tool):
    registry = create_registry()
    resistor = registry.create("resistor", 100, 120)
    port = registry.create("input-port", 360, 130)
    scene = CircuitScene(registry)
    scene.set_project({**scene.project, "components": [resistor, port]})
    source = scene.parts[resistor["id"]].pins["2"]
    target = scene.parts[port["id"]].pins["P"]
    view = CircuitView(scene)
    qtbot.addWidget(view)
    view.resize(680, 400)
    with qtbot.waitExposed(view):
        view.show()
    view.centerOn(300, 190)
    view.setFocus()
    viewport = view.viewport()
    start = view.mapFromScene(source.scenePos())
    end = view.mapFromScene(target.scenePos())
    blank = view.mapFromScene(QPointF(240, 80))

    def move_pointer(point, buttons=Qt.MouseButton.NoButton):
        event = QMouseEvent(QEvent.Type.MouseMove, QPointF(point), QPointF(viewport.mapToGlobal(point)),
                            Qt.MouseButton.NoButton, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, event)

    if wire_tool:
        view.begin_wiring_action("wire")

    move_pointer(blank)
    assert not _terminal_is_painted(source) and not _terminal_is_painted(target)
    assert source.contains(QPointF(4, 0)) and target.contains(QPointF(4, 0))
    move_pointer(start)
    assert _terminal_is_painted(source)
    QApplication.sendEvent(viewport, QEvent(QEvent.Type.Leave))
    assert not _terminal_is_painted(source)

    if wire_tool:
        qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    else:
        qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=start)
    assert scene.wiring
    move_pointer(end, Qt.MouseButton.LeftButton if wire_tool else Qt.MouseButton.NoButton)
    assert _terminal_is_painted(target)
    if wire_tool:
        qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    else:
        qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=end)

    wire, = scene.project["wires"]
    assert wire["from"] == source.endpoint and wire["to"] == target.endpoint
    assert not scene.wiring
    assert not _terminal_is_painted(source) and not _terminal_is_painted(target)

    scene.apply_projection({"pinStates": {resistor["id"]: {"2": 1}, port["id"]: {"P": 0}}})
    move_pointer(blank)
    move_pointer(end)
    assert not _terminal_is_painted(source) and not _terminal_is_painted(target)


def test_canvas_keeps_junctions_and_no_connect_marks_visible_at_rest(qtbot):
    registry = create_registry()
    resistor = registry.create("resistor", 100, 120)
    junction = registry.create("junction", 360, 130)
    scene = CircuitScene(registry)
    scene.set_project({**scene.project, "components": [resistor, junction]})
    resistor_item = scene.parts[resistor["id"]]
    junction_item = scene.parts[junction["id"]]
    terminal = resistor_item.pins["1"]
    assert scene.toggle_no_connect(terminal.endpoint)

    dot = _paint_terminal(junction_item, junction_item.pins["J"], include_body=True)
    assert dot.pixelColor(12, 12).alpha() == 255
    for theme in ("dark", DARK_WHITE_PAGE):
        with canvas_theme(theme):
            ink = no_connect_color()
            assert ink.red() > max(ink.green(), ink.blue())
            for selected in (False, True):
                resistor_item.setSelected(selected)
                cross = _paint_terminal(resistor_item, terminal)
                assert cross.pixelColor(12, 12) == ink
                assert cross.pixelColor(5, 5).alpha() > 0 and cross.pixelColor(4, 12).alpha() == 0


def test_canvas_updates_configurable_junction_dot_after_wiring_undo_and_delete(qtbot):
    registry = create_registry()
    left = registry.create("resistor", 100, 160)
    right = registry.create("resistor", 420, 160)
    above = registry.create("resistor", 260, 80)
    below = registry.create("resistor", 260, 240)
    scene = CircuitScene(registry)
    scene.set_project({**scene.project, "components": [left, right, above, below]})
    left_pin = scene.parts[left["id"]].pins["2"]
    right_pin = scene.parts[right["id"]].pins["1"]
    above_pin = scene.parts[above["id"]].pins["1"]
    below_pin = scene.parts[below["id"]].pins["1"]
    scene.connect_pins(left_pin.endpoint, right_pin.endpoint)
    wire, = scene.wires.values()
    midpoint = (left_pin.scenePos() + right_pin.scenePos()) / 2
    history = History(scene.project)
    scene.project_edited.connect(history.commit)
    scene.start_wire(above_pin.endpoint)
    scene.finish_wire(wire.attachment_at(midpoint))

    junction, = [part for part in scene.parts.values() if part.render_kind == "junction"]
    pin = junction.pins["J"]
    assert len(scene.wires) == 3
    assert not _terminal_is_painted(left_pin)

    preferences = editor_preferences()
    saved_colors = preferences.schematic_colors.settings()
    try:
        with canvas_theme(DARK_WHITE_PAGE):
            preferences.set_schematic_colors({})
            dot = _paint_terminal(junction, pin)
            red = dot.pixelColor(12, 12)
            assert red.alpha() == 255 and red.red() > max(red.green(), red.blue())
            assert dot.pixelColor(17, 12) == red

            preferences.set_schematic_colors({"junctions": "#2148b5"})
            custom_ink = preferences.schematic_colors.color("junctions", canvas_colors()["page"])
            assert custom_ink != red
            scene.connect_pins(pin.endpoint, below_pin.endpoint)
            assert len(scene.wires) == 4
            scene.select_components([junction.component["id"]])
            assert _paint_terminal(junction, pin).pixelColor(12, 12) == custom_ink

            scene.clearSelection()
            scene.set_project(history.undo())
            assert len(scene.wires) == 3
            assert _paint_terminal(junction, pin).pixelColor(12, 12) == custom_ink
            branch, = [wire for wire in scene.project["wires"] if above_pin.endpoint in (wire["from"], wire["to"])]
            scene.set_project(delete_wires(scene.project, branch["id"]))
            assert len(scene.wires) == 2
            assert not _terminal_is_painted(pin)
            scene.show_connection_cue(pin.endpoint)
            assert _terminal_is_painted(pin)
            scene.show_connection_cue()
            assert not _terminal_is_painted(pin)
    finally:
        preferences.set_schematic_colors(saved_colors)


def test_canvas_counts_wires_by_pin_identity_at_overlapping_terminals(qtbot):
    registry = create_registry()
    hub = registry.create("resistor", 100, 160)
    overlapping = registry.create("resistor", 100, 160)
    branches = [registry.create("resistor", 300, y) for y in (80, 160, 240, 320)]
    scene = CircuitScene(registry)
    scene.set_project({**scene.project, "components": [hub, overlapping, *branches]})
    hub_pin = scene.parts[hub["id"]].pins["2"]
    overlapping_pin = scene.parts[overlapping["id"]].pins["2"]
    targets = [scene.parts[part["id"]].pins["1"].endpoint for part in branches]
    assert hub_pin.scenePos() == overlapping_pin.scenePos()

    scene.connect_pins(hub_pin.endpoint, targets[0])
    scene.connect_pins(targets[1], hub_pin.endpoint)
    scene.connect_pins(overlapping_pin.endpoint, targets[2])
    assert len(scene.wires) == 3
    assert not _terminal_is_painted(hub_pin)
    assert not _terminal_is_painted(overlapping_pin)

    scene.connect_pins(hub_pin.endpoint, targets[3])
    assert len(scene.wires) == 4
    with canvas_theme("dark"):
        ink = editor_preferences().schematic_colors.color("junctions", canvas_colors()["page"])
        assert _paint_terminal(hub_pin.parentItem(), hub_pin).pixelColor(12, 12) == ink
    assert not _terminal_is_painted(overlapping_pin)
