"""Exercise compact signal symbols and their actual schematic attachments."""

import json

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QStyleOptionGraphicsItem
import pytest

from simulab_desktop.core.documents import new_workspace, parse_project
from simulab_desktop.core.editing import connect
from simulab_desktop.core.netlist import build_nets
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import CircuitScene, CircuitView
from simulab_desktop.ui.port_symbols import paint_port


def test_ground_draws_a_half_length_stem_from_its_existing_terminal(qtbot):
    registry = create_registry()
    ground = registry.create("power-ground", 100, 120)
    scene = CircuitScene(registry)
    scene.set_project({**scene.project, "components": [ground]})
    pin, = scene.parts[ground["id"]].pins.values()
    assert pin.pos() == QPointF(42, 0)
    assert scene.attachment_at(QPointF(142, 120)) == pin.endpoint

    image = QImage(352, 112, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        painter.scale(4, 4)
        painter.translate(2, 2)
        paint_port(painter, ground, show_caption=False)
    finally:
        painter.end()

    def ink_at(x, y):
        return image.pixelColor((x + 2) * 4, (y + 2) * 4).alpha() > 0

    assert all(ink_at(42, y) for y in range(13))
    assert not any(ink_at(38, y) for y in range(12))
    assert not ink_at(42, 13)
    for y, half_width in ((12, 14), (17, 9), (22, 4)):
        assert ink_at(42 - half_width + 1, y) and ink_at(42 + half_width - 1, y)
        assert not ink_at(42 + half_width + 2, y)


@pytest.mark.parametrize(("kind", "rotation", "drag"), [
    ("input-port", 0, False), ("output-port", 90, True), ("bidirectional-port", 270, True),
])
def test_signal_port_wires_at_its_hidden_terminal(qtbot, kind, rotation, drag):
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    connector = registry.create(kind, 400, 150)
    connector["rotation"] = rotation
    resistor = registry.create("resistor", 170, 320)
    project["components"] = [connector, resistor]
    scene = CircuitScene(registry)
    scene.set_project(project)
    view = CircuitView(scene)
    view.resize(780, 520)
    qtbot.addWidget(view)
    view.show()
    view.centerOn(375, 250)

    item = scene.parts[connector["id"]]
    assert item.width <= 56
    assert item.captions["valueOffset"].text() == ""
    pin, = item.pins.values()
    assert pin.pos() == QPointF(0, 17)
    assert scene.attachment_at(pin.scenePos()) == pin.endpoint
    assert scene.attachment_at(item.mapToScene(QPointF(164, 17))) is None

    image = QImage(32, 32, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        painter.translate(16, 16)
        pin.paint(painter, QStyleOptionGraphicsItem())
    finally:
        painter.end()
    assert not any(image.constBits())
    assert scene.attachment_at(pin.mapToScene(QPointF(4, 0))) == pin.endpoint

    start = view.mapFromScene(pin.scenePos())
    goal_pin = scene.parts[resistor["id"]].pins["2"]
    end = view.mapFromScene(goal_pin.scenePos())
    assert view.viewport().rect().contains(start) and view.viewport().rect().contains(end)
    if drag:
        qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
        qtbot.mouseMove(view.viewport(), end)
        qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    else:
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    wire, = scene.project["wires"]
    assert wire["from"] == pin.endpoint
    assert wire["to"] == goal_pin.endpoint


def test_reopened_input_port_keeps_a_legacy_manual_wire_connected_and_editable(qtbot):
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    connector = registry.create("input-port", 400, 100)
    connector["properties"]["netName"] = "ENABLE"
    resistor = registry.create("resistor", 615, 300)
    project["components"] = [connector, resistor]
    port_end = {"componentId": connector["id"], "pinId": "P"}
    resistor_end = {"componentId": resistor["id"], "pinId": "1"}
    project = connect(project, port_end, resistor_end, registry, routing="orthogonal")
    wire, = project["wires"]
    wire["routingPoints"] = [{"x": 580, "y": 117}, {"x": 580, "y": 320}]
    reopened = parse_project(json.dumps(project), registry)

    scene = CircuitScene(registry)
    scene.set_project(reopened)
    view = CircuitView(scene)
    view.resize(840, 580)
    qtbot.addWidget(view)
    view.show()
    view.centerOn(450, 260)
    assert scene.project == reopened
    item = scene.wires[wire["id"]]
    assert item._route[0] == (400, 117)
    assert item._route[1:-1] == ((580, 117), (580, 320))
    caption = scene.parts[connector["id"]].captions["valueOffset"]
    assert caption.isVisible() and caption.text() == "ENABLE"

    start = view.mapFromScene(QPointF(580, 210))
    end = view.mapFromScene(QPointF(540, 210))
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(view.viewport(), end)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    edited, = scene.project["wires"]
    assert edited["id"] == wire["id"]
    assert edited["routingPoints"] != wire["routingPoints"]
    assert build_nets(scene.project, registry) == build_nets(reopened, registry)
