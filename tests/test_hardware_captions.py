"""Exercise draggable schematic captions and reversible hardware orientation."""

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QGraphicsSceneContextMenuEvent, QMenu

from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.documents import parse_document, serialize_document
from simulab_desktop.ui import canvas as canvas_module
from simulab_desktop.ui import component_symbols
from simulab_desktop.ui.canvas import CircuitScene, CircuitView, ComponentItem
from simulab_desktop.ui.main_window import MainWindow
from simulab_desktop.ui.port_symbols import supply_bar


@pytest.fixture
def canvas(qtbot):
    registry = create_registry()
    resistor = registry.create("resistor-rectangle", 240, 160)
    resistor["properties"].update(designator="R1", resistanceOhms=220, showValue=True)
    board = registry.create("uno", 580, 180)
    board["properties"]["showValue"] = True
    project = {"schemaVersion": "1.4.0", "name": "Caption geometry", "components": [resistor, board], "wires": []}
    scene = CircuitScene(registry)
    scene.set_project(project)
    view = CircuitView(scene)
    qtbot.addWidget(view)
    view.resize(850, 500)
    view.show()
    view.fit_circuit()
    return scene, view, resistor, board, project


@pytest.mark.parametrize(("kind", "field"), [("resistor-rectangle", "legendOffset"), ("uno", "valueOffset")])
def test_caption_drag_keeps_other_caption_body_and_pins_stable(canvas, qtbot, kind, field):
    scene, view, resistor, board, _ = canvas
    component = resistor if kind == "resistor-rectangle" else board
    item = scene.parts[component["id"]]
    legend, value = item.captions["legendOffset"], item.captions["valueOffset"]
    assert legend.text() and value.text()
    if kind == "resistor-rectangle":
        assert legend.text() == "R1" and value.text() == "220 Ω"
    dragged, other = (legend, value) if field == "legendOffset" else (value, legend)
    initial_other = other.scenePos()
    initial_body = item.pos()
    pins = {pin_id: pin.scenePos() for pin_id, pin in item.pins.items()}
    start = view.mapFromScene(dragged.mapToScene(dragged.boundingRect().center()))
    end = start + QPoint(46, 30)
    with qtbot.waitSignal(scene.caption_moved) as moved:
        qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
        qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    dx, dy = (view.mapToScene(end) - view.mapToScene(start)).toTuple()
    assert moved.args[0:2] == [component["id"], field]
    assert moved.args[2] == pytest.approx({"x": dx, "y": dy})
    assert other.scenePos() == initial_other
    assert item.pos() == initial_body
    assert {pin_id: pin.scenePos() for pin_id, pin in item.pins.items()} == pins


def test_captions_remain_upright_after_rotation_and_flips(canvas):
    scene, _, resistor, _, project = canvas
    identifier = resistor["id"]
    resistor["rotation"] = 90
    scene.set_project(project)
    original_other_end = scene.parts[identifier].pins["2"].scenePos()
    resistor["properties"].update(flipHorizontal=True, legendOffsetX=12, legendOffsetY=-4)
    scene.set_project(project)
    item = scene.parts[identifier]
    assert item.rotation() == 90
    assert item.pins["1"].endpoint == {"componentId": identifier, "pinId": "1"}
    assert item.pins["1"].scenePos() == original_other_end
    for caption in item.captions.values():
        assert caption.mapToScene(QPointF(1, 0)) - caption.mapToScene(QPointF()) == QPointF(1, 0)
        assert caption.mapToScene(QPointF(0, 1)) - caption.mapToScene(QPointF()) == QPointF(0, 1)


def test_component_context_menu_exposes_both_rotations_and_flips(canvas, monkeypatch):
    scene, _, resistor, board, _ = canvas
    identifiers = {resistor["id"], board["id"]}
    scene.select_components(identifiers)
    commands = []
    scene.command_requested.connect(commands.append)

    class CapturedMenu(QMenu):
        def exec(self, _position):
            actions = {action.text(): action for action in self.actions()}
            for label in ("Rotate 90°", "Rotate 90° Counterclockwise", "Flip Horizontal", "Vertical Flip"):
                actions[label].trigger()

    monkeypatch.setattr(canvas_module, "QMenu", CapturedMenu)
    part = scene.parts[resistor["id"]]
    event = QGraphicsSceneContextMenuEvent(QEvent.Type.GraphicsSceneContextMenu)
    event.setScenePos(part.mapToScene(QPointF(70, 42)))
    scene.contextMenuEvent(event)
    assert commands == ["rotate", "rotate_ccw", "flip_horizontal", "flip_vertical"]
    assert set(scene.selected_components()) == identifiers


def test_main_window_commits_and_undoes_an_individual_caption_drag(qtbot, tmp_path):
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    try:
        window.place_component("resistor-rectangle", 240, 160)
        window.inspector.fields["showValue"].setChecked(True)
        window.inspector.apply()
        component = window.project["components"][0]
        identifier = component["id"]
        window.view.fit_circuit()
        caption = window.scene.parts[identifier].captions["valueOffset"]
        original = caption.scenePos()
        start = window.view.mapFromScene(caption.mapToScene(caption.boundingRect().center()))
        stop = start + QPoint(38, 25)
        delta = window.view.mapToScene(stop) - window.view.mapToScene(start)
        viewport = window.view.viewport()
        qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
        qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=stop)

        changed = window.project["components"][0]
        assert changed["properties"]["valueOffsetX"] == pytest.approx(delta.x())
        assert changed["properties"]["valueOffsetY"] == pytest.approx(delta.y())
        assert changed["position"] == component["position"]
        assert (caption.scenePos() - original).toTuple() == pytest.approx(delta.toTuple())
        window.undo()
        assert window.project["components"][0] == component
        assert caption.scenePos() == original
    finally:
        window.dirty = False
        window.close()


def test_component_labels_default_visible_and_round_trip_without_changing_circuit(qtbot, tmp_path, monkeypatch):
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window, before_close_func=lambda app: setattr(app, "dirty", False))
    window.place_component("led-orange", 210, 160)
    window.place_component("power-ground", 450, 160)
    window.place_component("uno", 600, 160)
    led, ground, board = [window.scene.parts[part["id"]] for part in window.project["components"]]
    baseline = window._circuit_content(window.project)
    window.scene.caption_moved.emit(led.component["id"], "valueOffset", {"x": 5000, "y": 4000})
    assert led.captions["legendOffset"].isVisible()
    assert led.captions["valueOffset"].isVisible()
    assert window.scene.sheet_fit_bounds().right() > 5000
    assert [caption.text() for caption in ground.captions.values() if caption.isVisible()] == ["GND"]
    assert not any(label.isVisible() for label in board._pin_labels)
    for name, label in (("showReference", "Show designator"), ("showValue", "Show value")):
        checkbox = window.inspector.fields[name]
        assert checkbox.text() == label and checkbox.isChecked()
    assert not window.inspector.fields["showPinLabels"].isChecked()

    labels = []
    monkeypatch.setattr(component_symbols, "_legend", lambda _p, _x, _y, _w, text, **_: labels.append(text))

    def painted_labels():
        labels.clear()
        image = QImage(200, 120, QImage.Format.Format_RGB32)
        painter = QPainter(image)
        try:
            led.paint(painter, None)
        finally:
            painter.end()
        return labels.copy()

    assert painted_labels() == []
    window.scene.select_components([led.component["id"]])
    window.inspector.fields["label"].setText("Pending label")
    window.inspector.fields["showValue"].click()
    assert window.inspector.fields["label"].text() == "Pending label"
    assert window.inspector.component["label"] != "Pending label"
    assert not led.captions["valueOffset"].isVisible()
    assert led.captions["legendOffset"].isVisible()
    assert window.scene.sheet_fit_bounds().right() < 5000
    window.undo()
    assert led.captions["valueOffset"].isVisible()
    assert window.inspector.fields["showValue"].isChecked()
    window.redo()
    assert not led.captions["valueOffset"].isVisible()
    window.inspector.fields["showValue"].click()
    window.inspector.fields["showReference"].click()
    assert not led.captions["legendOffset"].isVisible()
    assert led.captions["valueOffset"].isVisible()
    window.inspector.fields["showPinLabels"].setChecked(True)
    window.inspector.apply()
    assert painted_labels() == ["A", "K"]
    assert window._circuit_content(window.project) == baseline

    window.scene.select_components([ground.component["id"]])
    window.inspector.fields["showValue"].click()
    assert not any(caption.isVisible() for caption in ground.captions.values())
    reopened = parse_document(serialize_document(window.document, window.registry), window.registry)
    window.scene.set_project(reopened["circuit"])
    assert not led.captions["legendOffset"].isVisible()
    assert led.captions["valueOffset"].isVisible()
    assert not ground.captions["valueOffset"].isVisible()
    assert reopened["circuit"]["components"][0]["properties"]["showPinLabels"] is True


@pytest.mark.parametrize(("rotation", "flip", "above"), [(0, False, True), (90, False, True),
                                                          (180, False, False), (0, True, False)])
def test_rail_value_tracks_its_bar_without_a_duplicate_caption(qtbot, rotation, flip, above):
    registry = create_registry()
    component = registry.create("power-3v3", 240, 160)
    component["rotation"] = rotation
    component["properties"]["flipVertical"] = flip
    scene = CircuitScene(registry)
    project = {**scene.project, "components": [component]}
    scene.set_project(project)
    part = scene.parts[component["id"]]
    value = part.captions["valueOffset"]
    assert value.isVisible() and value.text() == "3.3V"
    assert not part.captions["legendOffset"].isVisible()
    bar = supply_bar(component["kind"])
    first, last = part.mapToScene(bar.p1()), part.mapToScene(bar.p2())
    assert value.sceneBoundingRect().center().x() == pytest.approx((first.x() + last.x()) / 2)
    if above:
        assert value.sceneBoundingRect().bottom() == pytest.approx(min(first.y(), last.y()) - 2)
    else:
        assert value.sceneBoundingRect().top() == pytest.approx(max(first.y(), last.y()) + 2)
    component["properties"].update(netName="VDD_A", showReference=False)
    scene.set_project(project)
    assert value.isVisible() and value.text() == "VDD_A"
    component["properties"]["showValue"] = False
    scene.set_project(project)
    assert not value.isVisible()


def test_resistor_model_alias_draws_the_rating_only_as_a_visible_caption(qtbot):
    class TextRecorder(QPainter):
        def __init__(self, device):
            super().__init__(device)
            self.labels = []

        def drawText(self, rect, flags, text):
            self.labels.append(text)
            return super().drawText(rect, flags, text)

    registry = create_registry()
    definition = {**registry.get("resistor"), "name": "Custom resistor", "engineKind": "resistor"}
    definition.pop("symbol", None)
    registry.register("rated-resistor", definition)
    component = registry.create("rated-resistor")
    scene = CircuitScene(registry)
    scene.set_project({**scene.project, "components": [component]})
    part = scene.parts[component["id"]]
    preview = ComponentItem(component, definition, None, schematic_presentation=False)
    image = QImage(200, 160, QImage.Format.Format_RGB32)
    painter = TextRecorder(image)
    try:
        part.paint(painter, None)
        assert "220 Ω" not in painter.labels
        preview.paint(painter, None)
        assert "220 Ω" in painter.labels
    finally:
        painter.end()
