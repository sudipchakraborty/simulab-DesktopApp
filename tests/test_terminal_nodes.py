"""Verify node artwork stays independent of the schematic terminal's hit geometry."""

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QImage, QMouseEvent, QPainter
from PySide6.QtWidgets import QApplication, QStyleOptionGraphicsItem

from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import CircuitScene, CircuitView, ComponentItem
from simulab_desktop.ui.theme import DARK_WHITE_PAGE, canvas_theme, no_connect_color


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
    assert image.pixelColor(17, 12).alpha() == 0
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
    pin.set_no_connect(True)
    image = _paint_terminal(part, pin)
    assert image.pixelColor(8, 8).alpha() > 0
    assert image.pixelColor(8, 12).alpha() == 0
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
                assert cross.pixelColor(8, 8).alpha() > 0 and cross.pixelColor(8, 12).alpha() == 0
