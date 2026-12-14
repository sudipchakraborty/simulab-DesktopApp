"""Exercise compact signal symbols and their actual schematic attachments."""

import json
import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QStyleOptionGraphicsItem
import pytest

from simulab_desktop.core.documents import new_workspace, parse_project
from simulab_desktop.core.editing import connect
from simulab_desktop.core.netlist import build_nets
from simulab_desktop.core.ports import PORT_DEFAULT_NETS, PORT_SCALE_DEFAULT, PORT_SCALE_PROPERTIES, SUPPLY_PORT_KINDS
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import CircuitScene, CircuitView
from simulab_desktop.ui.port_symbols import paint_port


@pytest.mark.parametrize(("kind", "stem"), [("power-ground", 6), ("power-earth", 12), ("power-analog-ground", 12)])
def test_ground_stem_is_half_its_previous_length(qtbot, kind, stem):
    ground = create_registry().create(kind)
    ground["properties"].update(dict.fromkeys(PORT_SCALE_PROPERTIES, PORT_SCALE_DEFAULT))
    image = QImage(352, 176, QImage.Format.Format_ARGB32)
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

    assert all(ink_at(42, y) for y in range(stem + 1))
    assert not ink_at(38, 0)
    if kind != "power-earth":
        assert all(not ink_at(38, y) for y in range(1, stem))
    assert ink_at(30, stem) and ink_at(54, stem)
    if kind == "power-ground":
        assert not ink_at(42, stem + 1)
        for y, half_width in ((stem, 14), (stem + 5, 9), (stem + 10, 4)):
            assert ink_at(42 - half_width + 1, y) and ink_at(42 + half_width - 1, y)
            assert not ink_at(42 + half_width + 2, y)


@pytest.mark.parametrize(("rotation", "vertical_flip"), [(0, False), (90, False), (37, True)])
def test_reopened_power_wires_keep_their_terminal_anchors(qapp, rotation, vertical_flip):
    registry = create_registry()
    scene = CircuitScene(registry)
    for kind in PORT_DEFAULT_NETS:
        port = registry.create(kind, 100, 120)
        port["rotation"] = rotation
        port["properties"].update(flipHorizontal=True, flipVertical=vertical_flip)
        resistor = registry.create("resistor", 400, 300)
        project = new_workspace(registry)["circuit"]
        project["components"] = [port, resistor]
        terminal = {"componentId": port["id"], "pinId": "P"}
        project = connect(project, terminal, {"componentId": resistor["id"], "pinId": "1"}, registry)
        scene.set_project(parse_project(json.dumps(project), registry))

        # The original 84 × 62 symbol frame defines the rotation and flip pivot.
        stem_offset = 31 if kind in SUPPLY_PORT_KINDS else -31
        offset = -stem_offset if vertical_flip else stem_offset
        radians = math.radians(rotation)
        x, y = 142 - offset * math.sin(radians), 151 + offset * math.cos(radians)
        pin = scene.pin_position(terminal)
        assert (pin.x(), pin.y()) == pytest.approx((x, y)), kind
        assert scene.attachment_at(QPointF(x, y)) == terminal, kind
        assert scene.wires[project["wires"][0]["id"]]._route[0] == pytest.approx((x, y)), kind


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
