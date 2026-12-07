"""Native gestures for schematic component placement and manual switches."""

import pytest

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import CircuitScene, CircuitView


@pytest.fixture
def schematic_view(qtbot):
    registry = create_registry()
    scene = CircuitScene(registry)
    view = CircuitView(scene)
    view.resize(650, 400)
    qtbot.addWidget(view)
    view.show()
    view.centerOn(320, 240)
    return registry, scene, view


def test_toolbar_placement_uses_clicked_coordinates_and_cancel(schematic_view, qtbot):
    _, scene, view = schematic_view
    requested = []
    scene.request_place.connect(lambda *args: requested.append(args))
    center = view.viewport().rect().center()
    point = view.mapToScene(center)

    view.begin_component_placement("led")
    assert view.cursor().shape() == Qt.CursorShape.CrossCursor
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=center)
    assert requested == [("led", point.x(), point.y())]
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=center)
    assert len(requested) == 1
    assert view.cursor().shape() != Qt.CursorShape.CrossCursor

    view.begin_component_placement("resistor")
    qtbot.keyPress(view, Qt.Key.Key_Space)
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=center)
    qtbot.mouseMove(view.viewport(), center + QPoint(45, 35))
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=center + QPoint(45, 35))
    qtbot.keyRelease(view, Qt.Key.Key_Space)
    assert view.cursor().shape() == Qt.CursorShape.CrossCursor
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=center)
    assert len(requested) == 1
    assert view.cursor().shape() != Qt.CursorShape.CrossCursor


def test_schematic_toggle_and_momentary_actuator_dispatch_real_mouse_events(schematic_view, qtbot):
    registry, scene, view = schematic_view
    push = registry.create("switch-push-to-on", 100, 170)
    toggle = registry.create("switch-dpdt", 370, 170)
    scene.set_project({**scene.project, "components": [push, toggle]})
    view.fit_circuit()
    toggled = []
    scene.device_toggled.connect(lambda *args: toggled.append(args))
    toggle_item = scene.parts[toggle["id"]]
    push_item = scene.parts[push["id"]]

    com1 = toggle_item.pins["COM1"].pos()
    no1, nc1 = (toggle_item.pins[pin].pos() for pin in ("NO1", "NC1"))
    com2 = toggle_item.pins["COM2"].pos()
    assert com1.x() < no1.x() == nc1.x()
    assert no1.y() < com1.y() < nc1.y() < com2.y()
    title = view.mapFromScene(toggle_item.mapToScene(QPointF(toggle_item.width / 2, 12)))
    qtbot.mouseDClick(view.viewport(), Qt.MouseButton.LeftButton, pos=title)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=title)
    assert toggled == [(toggle["id"], True)]

    scene.apply_projection({"components": {toggle["id"]: {"values": {"pressed": True}}}})
    assert toggle_item.component["properties"]["pressed"] is False
    qtbot.mouseDClick(view.viewport(), Qt.MouseButton.LeftButton, pos=title)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=title)
    assert toggled[-1] == (toggle["id"], False)

    cap = view.mapFromScene(push_item.actuator.sceneBoundingRect().center())
    original = push_item.pos()
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=cap)
    assert toggled[-1] == (push["id"], True)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=cap)
    assert toggled[-2:] == [(push["id"], True), (push["id"], False)]
    assert push_item.pos() == original


def test_rendered_led_pixels_follow_live_projection(schematic_view, qtbot):
    registry, scene, _ = schematic_view
    led = registry.create("led-blue", 20, 20)
    pixel = registry.create("ws2812", 220, 20)
    scene.set_project({**scene.project, "components": [led, pixel]})
    scene.apply_projection({
        "ledStates": {led["id"]: True},
        "components": {pixel["id"]: {"values": {"colors": "#27ae60"}}},
    })
    backing = QImage(440, 155, QImage.Format.Format_RGB32)
    backing.fill(Qt.GlobalColor.black)
    painter = QPainter(backing)
    try:
        bounds = QRectF(backing.rect())
        scene.render(painter, bounds, bounds)
    finally:
        painter.end()
    diode = scene.parts[led["id"]]
    addressable = scene.parts[pixel["id"]]
    diode_center = diode.mapToScene(QPointF(diode.width / 2, diode.schematic.pins["A"][1])).toPoint()
    assert backing.pixelColor(diode_center) == QColor(led["properties"]["color"])
    midpoint_y = sum(addressable.schematic.pins[pin][1] for pin in ("VDD", "DIN")) / 2
    assert backing.pixelColor(addressable.mapToScene(QPointF(addressable.width / 2, midpoint_y)).toPoint()) == QColor("#27ae60")

    scene.apply_projection({"components": {pixel["id"]: {"values": {"colors": "#000000"}}}})
    painter = QPainter(backing)
    try:
        scene.render(painter, bounds, bounds)
    finally:
        painter.end()
    assert backing.pixelColor(diode_center) == QColor("#585858")
    assert backing.pixelColor(addressable.mapToScene(QPointF(addressable.width / 2, midpoint_y)).toPoint()) == QColor("#585858")


def test_ir_emitter_indicator_follows_the_genuine_emitting_state(schematic_view):
    registry, scene, _ = schematic_view
    emitter = registry.create("ir-emitter", 20, 20)
    scene.set_project({**scene.project, "components": [emitter]})
    item = scene.parts[emitter["id"]]
    sample = item.mapToScene(QPointF(item.width / 2, 85)).toPoint()
    image = QImage(220, 150, QImage.Format.Format_RGB32)
    bounds = QRectF(image.rect())
    for values, color in (({}, "#585858"), ({"powered": True, "emitting": False}, "#585858"),
                          ({"powered": True, "emitting": True}, "#fa786f")):
        scene.apply_projection({"components": {emitter["id"]: {"values": values}}})
        painter = QPainter(image)
        try:
            scene.render(painter, bounds, bounds)
        finally:
            painter.end()
        assert image.pixelColor(sample) == QColor(color)


def test_stock_leds_use_compact_schematics_with_their_original_electrical_terminals(schematic_view):
    registry, scene, _ = schematic_view
    singles = ("led", "led-red", "led-blue", "led-green", "led-orange")
    shared = {
        "rgb-led-common-cathode": {"R", "G", "B", "K"},
        "led-bicolor-antiparallel": {"1", "2"},
        "led-bicolor-common-cathode": {"G", "R", "K"},
        "led-bicolor-common-anode": {"A", "G", "R"},
    }
    parts = [registry.create(kind, x * 180, 40) for x, kind in enumerate((*singles, *shared, "ws2812"))]
    scene.set_project({**scene.project, "components": parts})
    projected = {part["id"]: part["kind"] for part in registry.engine_project(scene.project)["components"]}
    for part in parts:
        kind = part["kind"]
        item = scene.parts[part["id"]]
        if kind in singles:
            assert item.schematic is not None and item.width <= 132 and item.height <= 86
            assert set(item.pins) == {"A", "K"}
            assert projected[part["id"]] == "led"
        elif kind in shared:
            assert item._bodyless and item.width <= 192 and item.height <= 120
            assert set(item.pins) == shared[kind]
            assert len(item.captions["valueOffset"].text()) <= 16
            assert projected[part["id"]] == kind
        else:
            assert item.schematic is not None and item.width <= 150 and item.height <= 93
            assert set(item.pins) == {"VDD", "GND", "DIN", "DOUT"}
            assert projected[part["id"]] == "ws2812"
