"""Verify port sizing, existing wire appearance, and stable electrical attachments."""

import json

import pytest
from PySide6.QtCore import QEvent, QPointF, QTimer, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QGraphicsSceneContextMenuEvent, QMenu

from simulab_desktop.components import SYMBOL_UNITS_PER_MM
from simulab_desktop.components.design import PIN_STROKE_MAX
from simulab_desktop.core.documents import new_workspace, parse_project
from simulab_desktop.core.editing import connect
from simulab_desktop.core.netlist import build_nets
from simulab_desktop.core.ports import (LABELED_PORT_KINDS, PORT_DEFAULT_NETS, PORT_SCALE_PROPERTIES, PORT_STROKE_SCALE,
                                        PORT_SYMBOL_SCALE, PORT_TEXT_SCALE, SUPPLY_PORT_KINDS)
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.schematic_geometry import strip_schematic_geometry
from simulab_desktop.ui import canvas
from simulab_desktop.ui.panels import InspectorPanel
from simulab_desktop.ui.port_symbols import paint_port, port_layout
from simulab_desktop.ui.schematic_export import paper_schematic_sheet
from simulab_desktop.ui.wire_appearance import WireAppearanceDialog


def _wired_port(kind, *, rotation=0):
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    port = registry.create(kind, 420, 150)
    port["rotation"] = rotation
    port["properties"].update(netName="ENABLE", flipHorizontal=bool(rotation))
    resistor = registry.create("resistor-rectangle", 120, 150)
    project["components"] = [port, resistor]
    endpoint = {"componentId": port["id"], "pinId": "P"}
    other = {"componentId": resistor["id"], "pinId": "2"}
    return registry, connect(project, endpoint, other, registry, routing="straight"), endpoint


def _render_port(port):
    image = QImage(150, 100, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(10, 20)
        paint_port(painter, port, show_caption=False)
    finally:
        painter.end()
    return image


@pytest.mark.parametrize("kind", ["input-port", "net-flag-right", "power-5v"])
def test_port_appearance_persists_and_reaches_paper_with_fixed_pin(qtbot, kind):
    registry, project, endpoint = _wired_port(kind, rotation=90)
    scene = canvas.CircuitScene(registry)
    scene.set_project(project)
    port = scene.parts[endpoint["componentId"]]
    wire = scene.wires[project["wires"][0]["id"]]
    initial_bounds = port.boundingRect()
    initial_route = wire._route
    initial_pin = scene.pin_position(endpoint)

    inspector = InspectorPanel(registry)
    qtbot.addWidget(inspector)
    inspector.set_component(port.component)
    inspector.fields[PORT_SYMBOL_SCALE].setValue(240)
    inspector.fields[PORT_TEXT_SCALE].setValue(220)
    inspector.fields[PORT_STROKE_SCALE].setValue(350)
    edited = []
    inspector.component_edited.connect(edited.append)
    inspector.apply_button.click()
    reopened = parse_project(json.dumps({**project, "components": [edited[0], project["components"][1]]}), registry)
    expected_styles = {
        PORT_SYMBOL_SCALE: 240, PORT_TEXT_SCALE: 220, PORT_STROKE_SCALE: 350,
    }
    assert {key: reopened["components"][0]["properties"][key] for key in expected_styles} == expected_styles
    assert build_nets(reopened, registry) == build_nets(project, registry)
    scene.set_project(reopened)
    assert port.boundingRect().width() > initial_bounds.width()
    assert port.boundingRect().height() > initial_bounds.height()
    assert port.captions["valueOffset"].font().pointSizeF() == pytest.approx(19.8)
    assert scene.pin_position(endpoint) == initial_pin
    assert wire._route == initial_route

    with paper_schematic_sheet(scene, show_grid=False) as paper:
        printed = paper.parts[endpoint["componentId"]]
        assert printed.boundingRect() == port.boundingRect()
        assert printed.captions["valueOffset"].font() == port.captions["valueOffset"].font()
        assert paper.pin_position(endpoint) == initial_pin

    strip_schematic_geometry(reopened)
    assert not reopened["components"][0]["properties"].keys() & expected_styles.keys()


@pytest.mark.parametrize("kind", sorted(LABELED_PORT_KINDS | set(PORT_DEFAULT_NETS)))
def test_port_defaults_match_expanded_pins_and_keep_saved_overrides(qtbot, kind):
    registry, project, endpoint = _wired_port(kind, rotation=90)
    port = project["components"][0]
    assert not port["properties"].keys() & PORT_SCALE_PROPERTIES
    if kind in PORT_DEFAULT_NETS:
        port["properties"].update(netName=PORT_DEFAULT_NETS[kind], showValue=True)

    image = _render_port(port)
    _, _, pin_x, pin_y = port_layout(kind)
    # Sample just along the stem past the connection point to avoid crossing any of the symbol's marks.
    if kind in PORT_DEFAULT_NETS:
        sample_y = int(pin_y) + 20 - int(kind in SUPPLY_PORT_KINDS)
        stem_thickness = sum(image.pixelColor(x, sample_y).alphaF() for x in range(image.width()))
    else:
        stem_thickness = sum(image.pixelColor(12, y).alphaF() for y in range(image.height()))
    assert stem_thickness == pytest.approx(8.2, abs=.45)
    assert image.pixelColor(int(pin_x) + 10, int(pin_y) + 20).alpha()

    scene = canvas.CircuitScene(registry)
    scene.set_project(project)
    item = scene.parts[endpoint["componentId"]]
    caption = item.captions["valueOffset"]
    wire = scene.wires[project["wires"][0]["id"]]
    default_bounds = item.boundingRect()
    initial_pin = scene.pin_position(endpoint)
    initial_route = wire._route
    assert caption.font().pointSizeF() == pytest.approx(9 * 1.9)
    if kind in PORT_DEFAULT_NETS:
        assert caption.isVisible() and caption.text() == PORT_DEFAULT_NETS[kind]

    with paper_schematic_sheet(scene, show_grid=False) as paper:
        printed = paper.parts[endpoint["componentId"]]
        assert printed.boundingRect() == default_bounds
        assert printed.captions["valueOffset"].font() == caption.font()
        assert paper.pin_position(endpoint) == initial_pin

    inspector = InspectorPanel(registry)
    qtbot.addWidget(inspector)
    inspector.set_component(port)
    edits = []
    inspector.component_edited.connect(edits.append)
    assert inspector.fields[PORT_SYMBOL_SCALE].value() == inspector.fields[PORT_TEXT_SCALE].value() == 190
    stroke_scale = inspector.fields[PORT_STROKE_SCALE].value()
    expected_stroke_scale = 512.5 if kind in PORT_DEFAULT_NETS else 342
    assert stroke_scale == pytest.approx(expected_stroke_scale, abs=.5)
    inspector.apply_button.click()
    assert not edits[-1]["properties"].keys() & PORT_SCALE_PROPERTIES

    for key in PORT_SCALE_PROPERTIES:
        inspector.fields[key].setValue(100)
    inspector.apply_button.click()
    reopened = parse_project(json.dumps({**project, "components": [edits[-1], project["components"][1]]}), registry)
    scene.set_project(reopened)
    saved = reopened["components"][0]
    assert {key: saved["properties"][key] for key in PORT_SCALE_PROPERTIES} == dict.fromkeys(PORT_SCALE_PROPERTIES, 100)
    assert default_bounds.width() - 16 == pytest.approx((item.boundingRect().width() - 16) * 1.9, abs=4)
    assert default_bounds.height() - 16 == pytest.approx((item.boundingRect().height() - 16) * 1.9)
    assert caption.font().pointSizeF() == pytest.approx(9)
    assert scene.pin_position(endpoint) == initial_pin
    assert wire._route == initial_route
    assert build_nets(reopened, registry) == build_nets(project, registry)


def test_port_outline_length_and_stroke_can_be_scaled_independently(qapp):
    port = create_registry().create("output-port")

    def render(**style):
        port["properties"].update(style)
        return _render_port(port)

    default = render(portSymbolScale=100, portTextScale=100, portStrokeScale=100)
    scaled = render(portSymbolScale=250)
    thick = render(portStrokeScale=400)
    assert not default.pixelColor(70, 37).alpha() and scaled.pixelColor(70, 37).alpha()
    assert not scaled.pixelColor(30, 40).alpha() and thick.pixelColor(30, 40).alpha()
    for image in (default, scaled, thick):
        assert image.pixelColor(10, 37).alpha()


def test_wire_context_menu_can_match_maximum_component_pin_width(qtbot, monkeypatch):
    registry, project, endpoint = _wired_port("output-port")
    scene = canvas.CircuitScene(registry)
    scene.set_project(project)
    view = canvas.CircuitView(scene)
    qtbot.addWidget(view)
    wire = scene.wires[project["wires"][0]["id"]]
    start, end = (QPointF(*point) for point in wire._route)
    edited = []

    def approve_appearance():
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, WireAppearanceDialog):
            edited.append(dialog.windowTitle())
            dialog.width_field.set_value_mm(PIN_STROKE_MAX / SYMBOL_UNITS_PER_MM)
            dialog.accept()
        elif dialog is not None:
            dialog.reject()

    class CapturedWireMenu(QMenu):
        def exec(self, _position):
            action = next(action for action in self.actions() if action.text() == "Edit Wire Appearance…")
            QTimer.singleShot(0, approve_appearance)
            action.trigger()

    monkeypatch.setattr(canvas, "QMenu", CapturedWireMenu)
    event = QGraphicsSceneContextMenuEvent(QEvent.Type.GraphicsSceneContextMenu)
    event.setScenePos((start + end) / 2)
    scene.contextMenuEvent(event)
    assert edited == ["Wire Appearance"]
    assert scene.project["wires"][0]["strokeWidth"] == PIN_STROKE_MAX
    assert scene.pin_position(endpoint) == start
    assert build_nets(scene.project, registry) == build_nets(project, registry)
