"""Exercise symbol editing with native Qt canvas gestures and inspector controls."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QComboBox, QDoubleSpinBox, QLineEdit, QToolButton

from simulab_desktop.components import SymbolPrimitive, component_definition, make_component_design
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.symbol_drawing import SymbolDrawingDialog


@pytest.fixture
def editor(qtbot):
    return _make_editor(qtbot, (SymbolPrimitive("rectangle", ((.2, .2), (.6, .6))),))


def _make_editor(qtbot, artwork, *, lead_length=0.0):
    registry = create_registry()
    component = registry.create("led")
    model = registry.get("led")
    design = replace(make_component_design("symbol-test", "led", model), lead_length=lead_length)
    definition = component_definition(design, model)
    dialog = SymbolDrawingDialog(component, definition, artwork)
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def _click(editor, name):
    editor.findChild(QToolButton, name).click()


def _point(editor, x, y):
    size = editor.view.symbol_size()
    return editor.view.mapFromScene(QPointF(x * size.width(), y * size.height()))


def _drag(editor, qtbot, start, end):
    viewport = editor.view.viewport()
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=_point(editor, *start))
    qtbot.mouseMove(viewport, pos=_point(editor, *end))
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=_point(editor, *end))


def test_arrow_pointer_snap_handle_resize_and_undo(editor, qtbot):
    _click(editor, "symbolToolLine")
    assert editor.view.viewport().cursor().shape() == Qt.CursorShape.ArrowCursor
    _drag(editor, qtbot, (.23, .33), (.68, .73))
    assert editor.artwork[-1].points == ((.25, .35), (.7, .75))
    _click(editor, "symbolToolSelect")
    _drag(editor, qtbot, (.7, .75), (.8, .8))
    assert editor.artwork[-1].points == ((.25, .35), (.8, .8))
    _click(editor, "symbolUndo")
    assert editor.artwork[-1].points[-1] == (.7, .75)
    _click(editor, "symbolRedo")
    assert editor.artwork[-1].points[-1] == (.8, .8)


def test_physical_grid_nudge_keeps_the_same_step_in_mm_and_mil(editor, qtbot):
    resolution = editor.findChild(QComboBox, "symbolGridResolution")
    units = editor.findChild(QComboBox, "symbolGridUnit")
    assert resolution is not None
    assert units is not None
    resolution.setCurrentIndex(resolution.findText("0.508"))
    _click(editor, "symbolToolSelect")
    width = editor.view.symbol_size().width()
    original = editor.artwork[0]

    qtbot.keyClick(editor.view, Qt.Key.Key_Right)
    first = editor.artwork[0]
    assert (first.points[0][0] - original.points[0][0]) * width == pytest.approx(8.128, abs=0.0002)
    units.setCurrentIndex(units.findText("mil"))
    assert resolution.currentText() == "20"
    assert editor.artwork[0] == first
    qtbot.keyClick(editor.view, Qt.Key.Key_Right)
    assert (editor.artwork[0].points[0][0] - first.points[0][0]) * width == pytest.approx(8.128, abs=0.0002)


def test_numeric_vertex_edit_and_duplicate_use_the_selected_object(editor, qtbot):
    editor.shapes.setCurrentRow(0)
    field = editor.findChild(QDoubleSpinBox, "symbolPointX")
    field.setFocus()
    field.selectAll()
    qtbot.keyClicks(field, "0.75")
    qtbot.keyClick(field, Qt.Key.Key_Return)
    assert editor.isVisible()
    assert editor.artwork[0].points[0][0] == pytest.approx(12 / editor.view.symbol_size().width())
    _click(editor, "symbolDuplicate")
    assert len(editor.artwork) == 2
    assert editor.artwork[0].points != editor.artwork[1].points
    _click(editor, "symbolUndo")
    assert len(editor.artwork) == 1


def test_outline_rectangle_can_be_selected_inside_and_resized_from_either_side(editor, qtbot):
    viewport = editor.view.viewport()
    editor.shapes.setCurrentRow(-1)
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=_point(editor, .4, .4))
    assert editor.shapes.currentRow() == 0
    assert editor.findChild(QComboBox, "symbolPointChoice").count() == 8

    _drag(editor, qtbot, (.6, .2), (.75, .3))
    assert editor.artwork == (SymbolPrimitive("rectangle", ((.2, .3), (.75, .6))),)
    _drag(editor, qtbot, (.2, .6), (.3, .75))
    assert editor.artwork == (SymbolPrimitive("rectangle", ((.3, .3), (.75, .75))),)


def test_rectangle_edge_handle_resizes_only_across_its_edge(editor, qtbot):
    viewport = editor.view.viewport()
    at = _point(editor, .4, .2)
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(at), QPointF(viewport.mapToGlobal(at)),
                        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)
    assert viewport.cursor().shape() == Qt.CursorShape.SizeVerCursor
    _drag(editor, qtbot, (.4, .2), (.55, .1))
    assert editor.artwork[0].points == ((.2, .1), (.6, .6))
    _click(editor, "symbolUndo")
    assert editor.artwork[0].points == ((.2, .2), (.6, .6))


def test_segment_midpoint_keeps_the_segment_parallel(editor, qtbot):
    _click(editor, "symbolToolLine")
    _drag(editor, qtbot, (.3, .2), (.5, .4))
    _click(editor, "symbolToolSelect")
    _drag(editor, qtbot, (.4, .3), (.45, .4))
    assert editor.artwork[-1].points == ((.35, .3), (.55, .5))


def test_drag_box_moves_two_objects_with_one_undo(editor, qtbot):
    _click(editor, "symbolToolLine")
    _drag(editor, qtbot, (.62, .32), (.73, .52))
    _click(editor, "symbolToolSelect")
    originals = editor.artwork
    _drag(editor, qtbot, (.14, .12), (.8, .68))
    assert len(editor.shapes.selectedItems()) == 2
    _drag(editor, qtbot, (.4, .4), (.45, .5))
    assert editor.artwork[0].points == ((.25, .3), (.65, .7))
    assert editor.artwork[1].points == ((.65, .4), (.8, .6))
    _click(editor, "symbolUndo")
    assert editor.artwork == originals


@pytest.mark.parametrize(("artwork", "selected"), [
    ((), {"Symbol body"}),
    ((SymbolPrimitive("rectangle", ((.2, .2), (.6, .6))),), {"1   Rectangle"}),
])
def test_drag_box_around_deselected_symbol_reselects_enclosed_geometry(qtbot, artwork, selected):
    editor = _make_editor(qtbot, artwork)
    editor.view.zoom_by(.5)
    qtbot.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton, pos=_point(editor, -.12, -.12))
    assert not editor.shapes.selectedItems()
    _drag(editor, qtbot, (-.12, -.12), (1.12, 1.12))
    assert {item.text() for item in editor.shapes.selectedItems()} == selected


def test_right_drag_pans_without_finishing_an_open_path(editor, qtbot):
    _click(editor, "symbolToolPolyline")
    viewport = editor.view.viewport()
    for at in ((.25, .25), (.55, .55)):
        qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=_point(editor, *at))
    center = viewport.rect().center()
    prior_center = editor.view.mapToScene(center)
    qtbot.mousePress(viewport, Qt.MouseButton.RightButton, pos=center)
    qtbot.mouseRelease(viewport, Qt.MouseButton.RightButton, pos=center + QPoint(30, 20))
    assert editor.view.mapToScene(center).x() < prior_center.x()
    assert editor.view.path_vertex_count() == 2
    qtbot.mouseClick(viewport, Qt.MouseButton.RightButton, pos=center)
    assert editor.artwork[-1].kind == "polyline"


def test_dragging_wiring_endpoint_moves_pin_with_unchanged_lead_length(qtbot):
    editor = _make_editor(qtbot, (), lead_length=16)
    viewport = editor.view.viewport()
    pin_id = "A"
    start, original, orientation = editor.view._symbol.editable_pin_lead(pin_id)
    target = _point(editor, .25, .65)
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=editor.view.mapFromScene(original))
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=target)
    moved_start, moved_end, moved_orientation = editor.view._symbol.editable_pin_lead(pin_id)
    assert moved_end == QPointF(editor.view.symbol_size().width() * .25, editor.view.symbol_size().height() * .65)
    assert moved_end - moved_start == original - start
    assert moved_orientation == orientation
    other = editor.view._symbol.pins["K"].pos()
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=editor.view.mapFromScene(other))
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=_point(editor, .25, .65))
    assert editor.view._symbol.pins["K"].pos() == other
    _click(editor, "symbolUndo")
    assert editor.view._symbol.pins[pin_id].pos() == original


def test_wheel_without_modifier_zooms_about_cursor(editor, qtbot):
    view = editor.view
    viewport = view.viewport()
    at = _point(editor, .27, .33)
    before = view.transform().m11()
    scene_at = view.mapToScene(at)
    event = QWheelEvent(QPointF(at), QPointF(viewport.mapToGlobal(at)), QPoint(), QPoint(0, 120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    view.wheelEvent(event)
    assert view.transform().m11() > before
    assert (view.mapToScene(at) - scene_at).manhattanLength() < 2 / before


def test_grid_covers_viewport_outside_symbol_frame(editor):
    editor.view.zoom_by(.5)
    viewport = editor.view.viewport()
    with_grid = viewport.grab().toImage()
    _click(editor, "symbolGrid")
    without_grid = viewport.grab().toImage()
    assert any(with_grid.pixel(x, y) != without_grid.pixel(x, y) for x in range(8, 60) for y in range(8, 60))


def test_pin_length_shortens_while_its_wiring_endpoint_stays_fixed(qtbot):
    registry = create_registry()
    model = registry.get("led")
    design = replace(make_component_design("symbol-test", "led", model), lead_length=16.0)
    dialog = SymbolDrawingDialog(registry.create("led"), component_definition(design, model), ())
    qtbot.addWidget(dialog)
    dialog.show()
    pin = dialog.view._symbol.pins["A"]
    endpoint = pin.pos()
    qtbot.mouseClick(dialog.view.viewport(), Qt.MouseButton.LeftButton, pos=dialog.view.mapFromScene(endpoint))
    length = dialog.findChild(QDoubleSpinBox, "symbolPinLength")
    assert length is not None and length.isEnabled()
    assert length.value() == pytest.approx(1)
    length.setValue(.5)
    assert dialog.pin_lengths == {"A": 8}
    assert dialog.view._symbol.pins["A"].pos() == endpoint
    assert dialog.view._symbol._leads["A"].line().length() == pytest.approx(8)
    _click(dialog, "symbolUndo")
    assert dialog.pin_lengths == {}
    assert dialog.view._symbol._leads["A"].line().length() == pytest.approx(16)
    _click(dialog, "symbolSnap")
    start, end, inward = dialog.view._symbol.editable_pin_lead("A")
    viewport = dialog.view.viewport()
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=dialog.view.mapFromScene(start))
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=dialog.view.mapFromScene(end + 5 * inward))
    assert dialog.pin_lengths["A"] == pytest.approx(5, abs=1 / dialog.view.transform().m11())
    assert dialog.view._symbol.pins["A"].pos() == endpoint


def test_generated_symbol_body_can_be_resized_without_replacing_artwork_or_pins(editor, qtbot):
    viewport = editor.view.viewport()
    originals = {pin_id: pin.pos() for pin_id, pin in editor.view._symbol.pins.items()}
    artwork = editor.artwork
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=_point(editor, .9, .7))
    assert editor.shapes.currentItem().text() == "Symbol body"
    _drag(editor, qtbot, (1, 1), (.85, .9))
    assert editor.body_bounds == (0, 0, .85, .9)
    assert editor.artwork == artwork
    assert {pin_id: pin.pos() for pin_id, pin in editor.view._symbol.pins.items()} == originals
    _click(editor, "symbolUndo")
    assert editor.body_bounds is None
    _click(editor, "symbolRedo")
    assert editor.body_bounds == (0, 0, .85, .9)


def test_polyline_and_text_tools_create_editable_geometry(editor, qtbot):
    _click(editor, "symbolToolPolyline")
    viewport = editor.view.viewport()
    for point in ((.1, .2), (.5, .7), (.8, .2)):
        qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=_point(editor, *point))
    qtbot.keyClick(editor.view, Qt.Key.Key_Return)
    assert editor.artwork[-1] == SymbolPrimitive("polyline", ((.1, .2), (.5, .7), (.8, .2)))
    _click(editor, "symbolToolText")
    _drag(editor, qtbot, (.15, .15), (.7, .4))
    text = editor.findChild(QLineEdit, "symbolShapeText")
    text.setText("ANODE")
    text.editingFinished.emit()
    assert editor.artwork[-1].kind == "text"
    assert editor.artwork[-1].text == "ANODE"


def test_path_vertices_can_be_added_removed_and_nudged(editor, qtbot):
    _click(editor, "symbolToolPolyline")
    viewport = editor.view.viewport()
    for point in ((.1, .2), (.5, .7), (.8, .2)):
        qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=_point(editor, *point))
    qtbot.keyClick(editor.view, Qt.Key.Key_Return)
    original = editor.artwork[-1]
    editor.findChild(QComboBox, "symbolPointChoice").setCurrentIndex(0)
    _click(editor, "symbolInsertPoint")
    assert len(editor.artwork[-1].points) == 4
    assert editor.artwork[-1].points[1] == pytest.approx((.3, .45))
    _click(editor, "symbolRemovePoint")
    assert editor.artwork[-1] == original
    _click(editor, "symbolToolSelect")
    qtbot.keyClick(editor.view, Qt.Key.Key_Right)
    assert editor.artwork[-1].points[0] == (.15, .2)


def test_pan_zoom_fit_and_cancel_leave_the_input_drawing_unchanged(editor, qtbot):
    source = editor.artwork
    before = editor.view.transform().m11()
    for _ in range(4):
        _click(editor, "symbolZoomIn")
    assert editor.view.transform().m11() > before
    viewport = editor.view.viewport()
    center = viewport.rect().center()
    original_center = editor.view.mapToScene(center)
    qtbot.mousePress(viewport, Qt.MouseButton.MiddleButton, pos=center)
    qtbot.mouseMove(viewport, pos=center + QPoint(-35, -25))
    qtbot.mouseRelease(viewport, Qt.MouseButton.MiddleButton, pos=center + QPoint(-35, -25))
    assert editor.view.mapToScene(center).x() > original_center.x()
    assert editor.view.viewport().cursor().shape() == Qt.CursorShape.ArrowCursor
    _click(editor, "symbolFit")
    assert editor.view.transform().m11() == pytest.approx(before)
    _click(editor, "symbolToolPolygon")
    qtbot.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton, pos=_point(editor, .25, .25))
    assert editor.view.path_vertex_count() == 1
    qtbot.keyClick(editor.view, Qt.Key.Key_Escape)
    assert editor.view.path_vertex_count() == 0
    assert editor.artwork == source
