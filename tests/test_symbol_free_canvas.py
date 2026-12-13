"""Exercise symbol artwork outside the original component frame."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QHelpEvent, QImage
from PySide6.QtWidgets import QApplication, QToolButton, QToolTip

from simulab_desktop.components import ComponentLibrary, SymbolPrimitive, component_definition, make_component_design
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import CircuitScene
from simulab_desktop.ui.schematic_export import export_schematic
from simulab_desktop.ui.symbol_drawing import SymbolDrawingDialog


@pytest.fixture
def editor(qtbot):
    registry = create_registry()
    model = registry.get("led")
    design = make_component_design("free-canvas-led", "led", model)
    dialog = SymbolDrawingDialog(registry.create("led"), component_definition(design, model), ())
    qtbot.addWidget(dialog)
    dialog.resize(1180, 760)
    dialog.show()
    qtbot.waitExposed(dialog)
    view = dialog.view
    view.set_snap(False)
    view.zoom_by(1.0 / view.transform().m11())
    return dialog


def _point(view, ratio):
    size = view.symbol_size()
    point = view.mapFromScene(QPointF(ratio[0] * size.width(), ratio[1] * size.height()))
    assert view.viewport().rect().contains(point)
    return point


def _choose_tool(dialog, name):
    dialog.findChild(QToolButton, f"symbolTool{name}").click()


def _draw_drag(qtbot, view, start, finish):
    viewport = view.viewport()
    start_px, end_px = _point(view, start), _point(view, finish)
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start_px)
    qtbot.mouseMove(viewport, pos=end_px)
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end_px)


def test_draw_rectangle_and_text_outside_frame(editor, qtbot):
    view = editor.view
    original_pins = {pin_id: view.pin_endpoint(pin_id) for pin_id in view.pin_ids()}
    _choose_tool(editor, "Rectangle")
    _draw_drag(qtbot, view, (-.65, -.45), (-.15, -.10))
    rectangle, = editor.artwork
    assert rectangle.kind == "rectangle"
    assert all(x < 0 and y < 0 for x, y in rectangle.points)

    _choose_tool(editor, "Text")
    _draw_drag(qtbot, view, (1.18, 1.18), (1.65, 1.50))
    text = editor.artwork[-1]
    assert text.kind == "text"
    assert all(x > 1 and y > 1 for x, y in text.points)
    assert {pin_id: view.pin_endpoint(pin_id) for pin_id in view.pin_ids()} == original_pins
    editor.undo.click()
    assert editor.artwork == (rectangle,)
    editor.redo.click()
    assert editor.artwork == (rectangle, text)


def test_canvas_suppresses_preview_tooltips(editor):
    view = editor.view
    pin = view._symbol.pins["A"]
    viewport = view.viewport()
    position = view.mapFromScene(pin.scenePos())
    assert pin.toolTip() and not view.toolTip()
    QToolTip.hideText()
    event = QHelpEvent(QEvent.Type.ToolTip, position, viewport.mapToGlobal(position))
    assert QApplication.sendEvent(viewport, event)
    assert not QToolTip.isVisible()


def test_polygon_closes_outside_and_rectangle_resizes_across_frame(editor, qtbot):
    view = editor.view
    _choose_tool(editor, "Polygon")
    for point in ((1.15, -.10), (1.55, -.36)):
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=_point(view, point))
    qtbot.mouseDClick(view.viewport(), Qt.MouseButton.LeftButton, pos=_point(view, (1.38, -.54)))
    polygon, = editor.artwork
    assert polygon.kind == "polygon"
    assert len(polygon.points) == 3
    assert all(x > 1 and y < 0 for x, y in polygon.points)

    _choose_tool(editor, "Rectangle")
    _draw_drag(qtbot, view, (.3, .3), (.55, .62))
    rectangle = editor.artwork[-1]
    _choose_tool(editor, "Select")
    _draw_drag(qtbot, view, rectangle.points[1], (1.4, 1.3))
    assert editor.artwork[-1].points[0] == rectangle.points[0]
    assert all(value > 1 for value in editor.artwork[-1].points[1])


def test_exterior_artwork_survives_save_and_renders_at_print_crop(qapp, tmp_path):
    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    artwork = SymbolPrimitive("line", ((-.65, -.5), (-.2, -.5)), stroke="#ac254c", width=3)
    design = replace(make_component_design("exterior-led", "led", registry.get("led")), artwork=(artwork,))
    library.save(design)

    reopened = create_registry()
    reopened_library = ComponentLibrary(tmp_path, reopened)
    assert reopened_library.load() == []
    assert reopened_library.designs[design.kind].artwork == (artwork,)
    part = reopened.create(design.kind, 350, 350)
    scene = CircuitScene(reopened)
    scene.set_project({**scene.project, "components": [part]})
    placed = scene.parts[part["id"]]
    middle = placed.mapToScene(QPointF(-.4 * placed.width, -.5 * placed.height))
    assert placed.sceneBoundingRect().contains(middle)
    crop = QRectF(middle.x() - 8, middle.y() - 8, 16, 16)
    output = tmp_path / "outside-frame.png"
    export_schematic(scene, output, "png", source=crop)
    image = QImage(str(output))
    assert image.pixelColor(8, 8) == QColor("#ac254c")
