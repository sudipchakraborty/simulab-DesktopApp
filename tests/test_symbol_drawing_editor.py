"""Exercise symbol editing with native Qt canvas gestures and inspector controls."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, QLineF, QLocale, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QWheelEvent
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QDoubleSpinBox, QLineEdit, QToolButton

from simulab_desktop.components import SYMBOL_UNITS_PER_MM, SymbolPrimitive, component_definition, make_component_design
from simulab_desktop.components.artwork import decode_symbol_artwork
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.variants import GROUPED_N16R8_KIND
from simulab_desktop.ui.editor_grid import EditorGridSettings
from simulab_desktop.ui.editor_preferences import EditorPreferences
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
    dialog = SymbolDrawingDialog(component, definition, artwork, grid_settings=EditorGridSettings())
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def _make_grouped_editor(qtbot, *backdrop):
    registry = create_registry()
    definition = registry.get(GROUPED_N16R8_KIND)
    artwork = (*backdrop, *decode_symbol_artwork(definition["symbol"]["artwork"]))
    grid = EditorGridSettings(preferences=EditorPreferences(), schematic=True)
    dialog = SymbolDrawingDialog(registry.create(GROUPED_N16R8_KIND), definition, artwork, grid_settings=grid)
    qtbot.addWidget(dialog)
    dialog.showMaximized()
    return dialog, definition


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


def test_line_drawing_cursor_right_click_select_and_handle_resize(editor, qtbot):
    viewport = editor.view.viewport()
    _click(editor, "symbolToolLine")
    assert viewport.cursor().shape() == Qt.CursorShape.CrossCursor
    _drag(editor, qtbot, (.23, .33), (.68, .73))
    assert editor.artwork[-1].points == ((.25, .35), (.7, .75))
    assert viewport.cursor().shape() == Qt.CursorShape.CrossCursor
    qtbot.mouseClick(viewport, Qt.MouseButton.RightButton, pos=_point(editor, .68, .73))
    assert editor.findChild(QToolButton, "symbolToolSelect").isChecked()
    assert viewport.cursor().shape() == Qt.CursorShape.ArrowCursor
    _drag(editor, qtbot, (.7, .75), (.8, .8))
    assert editor.artwork[-1].points == ((.25, .35), (.8, .8))
    _click(editor, "symbolUndo")
    assert editor.artwork[-1].points[-1] == (.7, .75)
    _click(editor, "symbolRedo")
    assert editor.artwork[-1].points[-1] == (.8, .8)


@pytest.mark.parametrize(("tool", "kind"), [
    ("Rectangle", "rectangle"), ("Ellipse", "ellipse"), ("Triangle", "polygon"), ("Text", "text"),
])
def test_drag_tools_keep_drawing_cursor_until_right_click(editor, qtbot, tool, kind):
    viewport = editor.view.viewport()
    _click(editor, f"symbolTool{tool}")
    assert viewport.cursor().shape() == Qt.CursorShape.CrossCursor
    _drag(editor, qtbot, (.25, .25), (.75, .75))
    assert editor.artwork[-1].kind == kind
    assert editor.findChild(QToolButton, f"symbolTool{tool}").isChecked()
    assert viewport.cursor().shape() == Qt.CursorShape.CrossCursor
    artwork = editor.artwork

    qtbot.mouseClick(viewport, Qt.MouseButton.RightButton, pos=viewport.rect().center())

    assert editor.findChild(QToolButton, "symbolToolSelect").isChecked()
    assert viewport.cursor().shape() == Qt.CursorShape.ArrowCursor
    assert editor.artwork == artwork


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


def test_global_grid_resolution_refines_an_open_symbol_drawing(editor, qtbot):
    preferences = editor.grid_settings.preferences
    previous_resolution = preferences.grid_resolution
    artwork = editor.artwork
    try:
        preferences.set_grid_resolution(4)
        assert editor.artwork == artwork
        _click(editor, "symbolToolLine")
        _drag(editor, qtbot, (.225, .325), (.675, .725))
        assert editor.artwork[-1].points == ((.225, .325), (.675, .725))

        position = _point(editor, .675, .725)
        qtbot.mouseClick(editor.view.viewport(), Qt.MouseButton.RightButton, pos=position)
        _drag(editor, qtbot, (.675, .725), (.7875, .8125))
        assert editor.artwork[-1].points == ((.225, .325), (.7875, .8125))
    finally:
        preferences.set_grid_resolution(previous_resolution)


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


@pytest.mark.parametrize("kind", ("rectangle", "ellipse"))
def test_box_resize_handles_match_the_native_screen_directions(qtbot, kind):
    dialog = _make_editor(qtbot, (SymbolPrimitive(kind, ((.2, .2), (.6, .6))),))
    viewport = dialog.view.viewport()
    for point, cursor in (
        ((.2, .2), Qt.CursorShape.SizeFDiagCursor),  # Top left to bottom right
        ((.6, .2), Qt.CursorShape.SizeBDiagCursor),  # Top right to bottom left
        ((.6, .6), Qt.CursorShape.SizeFDiagCursor),
        ((.2, .6), Qt.CursorShape.SizeBDiagCursor),
        ((.4, .2), Qt.CursorShape.SizeVerCursor),
        ((.6, .4), Qt.CursorShape.SizeHorCursor),
        ((.4, .6), Qt.CursorShape.SizeVerCursor),
        ((.2, .4), Qt.CursorShape.SizeHorCursor),
    ):
        at = _point(dialog, *point)
        event = QMouseEvent(QEvent.Type.MouseMove, QPointF(at), QPointF(viewport.mapToGlobal(at)),
                            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, event)
        assert viewport.cursor().shape() == cursor


def test_resize_cursor_starts_on_press_stays_during_drag_and_clears_on_escape(editor, qtbot):
    view, viewport = editor.view, editor.view.viewport()
    artwork = editor.artwork
    at, target = _point(editor, .6, .2), _point(editor, .75, .1)
    assert viewport.cursor().shape() == Qt.CursorShape.ArrowCursor
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=at)
    assert viewport.cursor().shape() == Qt.CursorShape.SizeBDiagCursor
    qtbot.mouseMove(viewport, pos=target)
    assert viewport.cursor().shape() == Qt.CursorShape.SizeBDiagCursor
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    assert editor.findChild(QToolButton, "symbolToolSelect").isChecked()
    assert viewport.cursor().shape() == Qt.CursorShape.ArrowCursor
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=target)
    assert editor.artwork == artwork and editor.isVisible()


def test_corner_resize_cursor_follows_the_diagonal_across_its_anchor(editor, qtbot):
    viewport = editor.view.viewport()
    start, target = _point(editor, .2, .2), _point(editor, .75, .3)
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    assert viewport.cursor().shape() == Qt.CursorShape.SizeFDiagCursor
    qtbot.mouseMove(viewport, pos=target)
    assert viewport.cursor().shape() == Qt.CursorShape.SizeBDiagCursor
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=target)
    assert editor.artwork[0].points == ((.6, .3), (.75, .6))


def test_escape_from_inspector_returns_to_select_without_closing_editor(editor, qtbot):
    field = editor.findChild(QDoubleSpinBox, "symbolPointX")
    _click(editor, "symbolToolRectangle")
    field.setFocus()
    qtbot.keyClick(field, Qt.Key.Key_Escape)
    assert editor.isVisible()
    assert editor.findChild(QToolButton, "symbolToolSelect").isChecked()
    assert editor.view.viewport().cursor().shape() == Qt.CursorShape.ArrowCursor


def test_segment_midpoint_keeps_the_segment_parallel(editor, qtbot):
    _click(editor, "symbolToolLine")
    _drag(editor, qtbot, (.3, .2), (.5, .4))
    _click(editor, "symbolToolSelect")
    _drag(editor, qtbot, (.4, .3), (.45, .4))
    assert editor.artwork[-1].points == ((.35, .3), (.55, .5))


def test_free_line_endpoint_uses_four_direction_move_cursor(qtbot):
    dialog = _make_editor(qtbot, (SymbolPrimitive("line", ((.3, .2), (.5, .4))),))
    viewport = dialog.view.viewport()
    start, goal = _point(dialog, .5, .4), _point(dialog, .4, .55)
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    assert viewport.cursor().shape() == Qt.CursorShape.SizeAllCursor
    qtbot.mouseMove(viewport, pos=goal)
    assert viewport.cursor().shape() == Qt.CursorShape.SizeAllCursor
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=goal)
    assert dialog.artwork[0].points == ((.3, .2), (.4, .55))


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


@pytest.mark.parametrize(("grouped", "destination_y"), ((False, .65), (True, .65), (False, 1.15)),
                         ids=("single", "group", "outside-original-frame"))
def test_drag_paints_artwork_only_at_its_preview_position(qtbot, grouped, destination_y):
    artwork = (
        SymbolPrimitive("rectangle", ((.18, .18), (.32, .32)), fill="#8038e9"),
        SymbolPrimitive("ellipse", ((.48, .18), (.62, .32)), fill="#ba3786"),
    )
    dialog = _make_editor(qtbot, artwork)
    qtbot.waitExposed(dialog)
    view = dialog.view
    viewport = view.viewport()
    view.set_grid_spacing_mm(None)
    view.set_snap(True)
    if destination_y > 1:
        size = view.symbol_size()
        view.zoom_by(.75)
        view.centerOn(QPointF(size.width() / 2, size.height() * .68))
    if grouped:
        dialog._select_group((0, 1))

    def pixel_colors(*points):
        screenshot = viewport.grab()
        image = screenshot.toImage()
        scale = screenshot.devicePixelRatio()
        pixels = [_point(dialog, *point) for point in points]
        assert all(viewport.rect().contains(pixel) for pixel in pixels)
        return tuple(image.pixelColor(round(pixel.x() * scale), round(pixel.y() * scale)) for pixel in pixels)

    sources = ((.25, .25), (.55, .25))
    destinations = ((.25, destination_y), (.55, destination_y))
    fills = tuple(QColor(shape.fill) for shape in artwork)
    assert pixel_colors(*sources) == fills
    background = pixel_colors(*destinations)
    assert all(pixel not in fills for pixel in background)

    def begin_drag():
        start, finish = (_point(dialog, *point) for point in (sources[0], destinations[0]))
        qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
        move = QMouseEvent(QEvent.Type.MouseMove, QPointF(finish), QPointF(viewport.mapToGlobal(finish)),
                           Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, move)
        return finish

    finish = begin_drag()
    source_pixels = pixel_colors(*sources)
    assert source_pixels[0] != fills[0]
    assert (source_pixels[1] != fills[1]) is grouped
    assert pixel_colors(*destinations) == (fills[0], fills[1] if grouped else background[1])
    assert dialog.artwork == artwork and not dialog.undo.isEnabled()

    qtbot.keyClick(view, Qt.Key.Key_Escape)
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=finish)
    assert pixel_colors(*sources) == fills
    assert pixel_colors(*destinations) == background
    assert dialog.artwork == artwork and not dialog.undo.isEnabled()

    finish = begin_drag()
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=finish)
    assert pixel_colors(*destinations) == (fills[0], fills[1] if grouped else background[1])
    assert dialog.artwork != artwork and dialog.undo.isEnabled()
    dialog.undo.click()
    assert pixel_colors(*sources) == fills
    assert dialog.artwork == artwork


@pytest.mark.parametrize(("artwork", "selected"), [
    ((), {"Symbol body"}),
    ((SymbolPrimitive("rectangle", ((.2, .2), (.6, .6))),), {"1   Rectangle", "Symbol body"}),
])
def test_drag_box_around_deselected_symbol_reselects_enclosed_geometry(qtbot, artwork, selected):
    editor = _make_editor(qtbot, artwork)
    editor.view.zoom_by(.5)
    qtbot.mouseClick(editor.view.viewport(), Qt.MouseButton.LeftButton, pos=_point(editor, -.12, -.12))
    assert not editor.shapes.selectedItems()
    _drag(editor, qtbot, (-.12, -.12), (1.12, 1.12))
    assert {item.text() for item in editor.shapes.selectedItems()} == selected
    assert set(editor._pin_group) == {"A", "K"}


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
    assert editor.findChild(QToolButton, "symbolToolPolyline").isChecked()
    assert viewport.cursor().shape() == Qt.CursorShape.CrossCursor
    qtbot.mouseClick(viewport, Qt.MouseButton.RightButton, pos=center)
    assert editor.artwork[-1].kind == "polyline"
    assert editor.findChild(QToolButton, "symbolToolSelect").isChecked()
    assert viewport.cursor().shape() == Qt.CursorShape.ArrowCursor


@pytest.mark.parametrize("vertices", [2, 3])
def test_right_click_finishes_valid_polygon_and_leaves_drawing_mode(editor, qtbot, vertices):
    original = editor.artwork
    viewport = editor.view.viewport()
    _click(editor, "symbolToolPolygon")
    assert viewport.cursor().shape() == Qt.CursorShape.CrossCursor
    points = ((.25, .25), (.5, .75), (.75, .25))
    for point in points[:vertices]:
        qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=_point(editor, *point))
    qtbot.mouseClick(viewport, Qt.MouseButton.RightButton, pos=_point(editor, .75, .75))

    expected = (*original, SymbolPrimitive("polygon", points, stroke="#a00000", width=1)) if vertices == 3 else original
    assert editor.artwork == expected
    assert editor.view.path_vertex_count() == 0
    assert editor.findChild(QToolButton, "symbolToolSelect").isChecked()
    assert viewport.cursor().shape() == Qt.CursorShape.ArrowCursor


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


@pytest.mark.parametrize("grab_at", ("shaft", "inner handle"))
def test_grouped_controller_pin_moves_with_a_vertical_drag(qtbot, grab_at):
    dialog, definition = _make_grouped_editor(qtbot)
    artwork = dialog.artwork
    spacing = dialog.grid_settings.schematic_grid.spacing
    view, viewport = dialog.view, dialog.view.viewport()
    pin_id = next(pin["id"] for pin in definition["pins"] if pin.get("padNumber") == "1")
    pin_shape = view._symbol.editable_pin_lead(pin_id)
    inner, original, _ = pin_shape
    if grab_at == "inner handle":
        qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=view.mapFromScene(original))
    grab = inner if grab_at == "inner handle" else (inner + original) / 2
    goal = view.mapFromScene(grab - QPointF(0, 2 * spacing))
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=view.mapFromScene(grab))
    qtbot.mouseMove(viewport, pos=goal)
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=goal)

    moved_inner, moved_endpoint, _ = view._symbol.editable_pin_lead(pin_id)
    assert dialog.pin_choice.currentData() == pin_id
    assert moved_endpoint.x() == pytest.approx(original.x(), abs=.001)
    assert moved_endpoint.y() == pytest.approx(original.y() - 2 * spacing, abs=.001)
    assert moved_inner - moved_endpoint == inner - original
    assert dialog.artwork == artwork
    assert view._symbol.pins[pin_id].definition["padNumber"] == "1"
    _click(dialog, "symbolUndo")
    assert view._symbol.editable_pin_lead(pin_id) == pin_shape
    occupied = view.mapFromScene(grab + QPointF(0, spacing))
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=view.mapFromScene(grab))
    qtbot.mouseMove(viewport, pos=occupied)
    assert viewport.cursor().shape() == Qt.CursorShape.ForbiddenCursor
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=occupied)
    assert view._symbol.editable_pin_lead(pin_id) == pin_shape
    assert not dialog.undo.isEnabled()


def test_grouped_controller_pin_join_selects_terminal_over_body_edge(qtbot):
    dialog, definition = _make_grouped_editor(qtbot)
    view = dialog.view
    pin_id = next(pin["id"] for pin in definition["pins"] if pin.get("padNumber") == "1")
    pin_geometry = view._symbol.editable_pin_lead(pin_id)
    inner, _, _ = pin_geometry
    view.zoom_by(1 / view.transform().m11())
    view.centerOn(inner)
    click = view.mapFromScene(inner)
    assert view.mapToScene(click) == inner
    assert view._hit_shape(inner, body_interior=False) == len(dialog.artwork)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=click)

    assert dialog.pin_choice.currentData() == pin_id
    assert view._symbol.editable_pin_lead(pin_id) == pin_geometry
    assert not dialog.undo.isEnabled()


def test_selected_grouped_body_resize_handle_takes_priority_at_an_overlapping_pin(qtbot):
    dialog, definition = _make_grouped_editor(qtbot)
    view, viewport = dialog.view, dialog.view.viewport()
    joint = QPointF(540, 380)
    pin_id = next(pin["id"] for pin in definition["pins"]
                  if (lead := view._symbol.editable_pin_lead(pin["id"])) is not None and lead[0] == joint)
    original_lead = view._symbol.editable_pin_lead(pin_id)
    original_pad = view._symbol.pins[pin_id].definition["padNumber"]
    original_body = dialog.body_bounds
    dialog.shapes.setCurrentRow(len(dialog.artwork))
    assert dialog.shapes.currentItem().text() == "Symbol body"
    view.zoom_by(1 / view.transform().m11())
    view.centerOn(joint)
    at = view.mapFromScene(joint)
    assert view.mapToScene(at) == joint
    move = QMouseEvent(QEvent.Type.MouseMove, QPointF(at), QPointF(viewport.mapToGlobal(at)),
                       Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, move)
    assert viewport.cursor().shape() == Qt.CursorShape.SizeHorCursor

    target = at - QPoint(40, 0)
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=at)
    assert viewport.cursor().shape() == Qt.CursorShape.SizeHorCursor
    qtbot.mouseMove(viewport, pos=target)
    assert viewport.cursor().shape() == Qt.CursorShape.SizeHorCursor
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    assert viewport.cursor().shape() == Qt.CursorShape.ArrowCursor
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=target)
    assert dialog.shapes.currentItem().text() == "Symbol body"
    assert dialog.body_bounds == original_body and not dialog.undo.isEnabled()
    assert view._symbol.editable_pin_lead(pin_id) == original_lead
    assert view._symbol.pins[pin_id].definition["padNumber"] == original_pad


def test_bodyless_symbol_pin_can_be_selected_before_drawing(qtbot):
    registry = create_registry()
    model = registry.get("led")
    design = replace(make_component_design("symbol-test", "led", model), shape="none", lead_length=16)
    definition = component_definition(design, model)
    dialog = SymbolDrawingDialog(registry.create("led"), definition, ())
    qtbot.addWidget(dialog)
    dialog.show()

    select = dialog.findChild(QToolButton, "symbolToolSelect")
    assert select.isChecked()
    endpoint = QPointF(*dialog.view.pin_endpoint("A"))
    qtbot.mouseClick(dialog.view.viewport(), Qt.MouseButton.LeftButton, pos=dialog.view.mapFromScene(endpoint))
    assert dialog.pin_choice.currentData() == "A"
    assert not dialog.artwork


def _pin_caption_parts(view, pin_id):
    return {role: item for owner, role, item in view._symbol.editable_pin_caption_parts() if owner == pin_id}


@pytest.mark.parametrize(("pad", "role", "name"), [
    ("1", "number", "3V3"),
    ("1", "name", "3V3"),
    ("44", "name", "GND"),
])
def test_grouped_controller_pin_caption_selects_its_terminal(qtbot, pad, role, name):
    first_pin_backdrop = SymbolPrimitive("rectangle", ((.04, .06), (.2, .1)), fill="#c1dedd")
    dialog, definition = _make_grouped_editor(qtbot, first_pin_backdrop)
    artwork = dialog.artwork

    view, viewport = dialog.view, dialog.view.viewport()
    pin_id = next(pin["id"] for pin in definition["pins"] if pin.get("padNumber") == pad)
    original_lead = view._symbol.editable_pin_lead(pin_id)
    label = _pin_caption_parts(view, pin_id)[role]
    assert label.text() == (pad if role == "number" else name)
    label_point = label.sceneBoundingRect().center()
    assert dialog.pin_choice.currentData() != pin_id
    if pad == "1":
        assert view._hit_shape(label_point, body_interior=False) == 0
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=view.mapFromScene(label_point))

    assert dialog.properties.text() == "Terminal properties"
    assert dialog.pin_choice.currentData() == pin_id
    assert dialog.findChild(QLineEdit, "symbolPinName").text() == name
    assert dialog.findChild(QLineEdit, "symbolPinDisplayNumber").placeholderText() == pad
    assert view._symbol.editable_pin_lead(pin_id) == original_lead
    assert dialog.artwork == artwork
    assert not dialog.undo.isEnabled()


def _start_pin_caption_drag(qtbot, view, start, end):
    viewport = view.viewport()
    start_pixel, end_pixel = view.mapFromScene(start), view.mapFromScene(end)
    assert viewport.rect().contains(start_pixel) and viewport.rect().contains(end_pixel)
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start_pixel)
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(end_pixel), QPointF(viewport.mapToGlobal(end_pixel)),
                        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)
    return end_pixel, view.mapToScene(end_pixel) - view.mapToScene(start_pixel)


def test_grouped_controller_pin_number_and_name_drag_independently(qtbot):
    dialog, definition = _make_grouped_editor(qtbot)
    qtbot.waitExposed(dialog)
    view = dialog.view
    pin_id = next(pin["id"] for pin in definition["pins"] if pin.get("padNumber") == "1")
    original_lead = view._symbol.editable_pin_lead(pin_id)
    original_endpoint = view.pin_endpoint(pin_id)
    original_style = dialog.pin_appearance
    original_artwork = dialog.artwork
    inner, outer, _ = original_lead
    view.zoom_by(1 / view.transform().m11())
    view.centerOn(inner)
    before = {role: item.sceneBoundingRect() for role, item in _pin_caption_parts(view, pin_id).items()}
    number_target = (inner + outer) / 2 - QPointF(0, before["number"].height() / 2 + 7)
    name_target = before["name"].center() + QPointF(49, 5)
    targets = {"number": number_target, "name": name_target}
    expected_bounds = dict(before)

    for role, target in targets.items():
        with qtbot.assertNotEmitted(view.pin_position_moved), qtbot.waitSignal(view.pin_caption_moved) as moved:
            release, delta = _start_pin_caption_drag(qtbot, view, before[role].center(), target)
            qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=release)
        assert moved.args[:2] == [pin_id, role]
        assert moved.args[2] == pytest.approx(delta.toTuple())
        parts = _pin_caption_parts(view, pin_id)
        expected_bounds[role] = before[role].translated(delta)
        for caption, expected in expected_bounds.items():
            actual = parts[caption].sceneBoundingRect()
            assert actual.topLeft().toTuple() == pytest.approx(expected.topLeft().toTuple())
            assert actual.size() == expected.size()
        assert parts["number"].sceneBoundingRect().right() < inner.x()
        assert parts["number"].sceneBoundingRect().bottom() < inner.y()
        assert view.pin_endpoint(pin_id) == original_endpoint
        assert view._symbol.editable_pin_lead(pin_id) == original_lead
        assert view._symbol.pins[pin_id].definition["padNumber"] == "1"
        assert dialog.artwork == original_artwork

    dialog.undo.click()
    parts = _pin_caption_parts(view, pin_id)
    assert parts["name"].sceneBoundingRect() == before["name"]
    assert parts["number"].sceneBoundingRect().topLeft().toTuple() == pytest.approx(
        expected_bounds["number"].topLeft().toTuple())
    dialog.undo.click()
    assert {role: item.sceneBoundingRect() for role, item in _pin_caption_parts(view, pin_id).items()} == before
    assert dialog.pin_appearance == original_style and not dialog.undo.isEnabled()


def test_escape_cancels_pin_caption_drag_without_moving_the_pin(qtbot):
    dialog, definition = _make_grouped_editor(qtbot)
    qtbot.waitExposed(dialog)
    view = dialog.view
    pin_id = next(pin["id"] for pin in definition["pins"] if pin.get("padNumber") == "1")
    original_endpoint = view.pin_endpoint(pin_id)
    original_style = dialog.pin_appearance
    before = _pin_caption_parts(view, pin_id)["name"].sceneBoundingRect()
    view.centerOn(before.center())

    with qtbot.assertNotEmitted(view.pin_caption_moved), qtbot.assertNotEmitted(view.pin_position_moved):
        release, _ = _start_pin_caption_drag(qtbot, view, before.center(), before.center() + QPointF(60, 25))
        qtbot.keyClick(view, Qt.Key.Key_Escape)
        qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=release)

    assert _pin_caption_parts(view, pin_id)["name"].sceneBoundingRect() == before
    assert view.pin_endpoint(pin_id) == original_endpoint
    assert dialog.pin_appearance == original_style and not dialog.undo.isEnabled()


def test_symbol_drawing_omits_idle_virtual_endpoint_markers(qtbot):
    dialog, _ = _make_grouped_editor(qtbot)
    scene = dialog.view.scene()
    pins = dialog.view._symbol.pins

    def render_endpoint(pin):
        image = QImage(12, 12, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        bounds = QRectF(pin.scenePos() - QPointF(6, 6), image.size())
        scene.render(painter, source=bounds)
        painter.end()
        return image

    for pin_id in ("DEBUG", "CONSOLE"):
        pin = pins[pin_id]
        with_pin = render_endpoint(pin)
        pin.hide()
        assert with_pin == render_endpoint(pin), f"Unexpected dot at the {pin_id} virtual endpoint"
        pin.show()

    physical_pin = next(pin for pin_id, pin in pins.items() if pin_id not in ("DEBUG", "CONSOLE"))
    with_pin = render_endpoint(physical_pin)
    physical_pin.hide()
    assert with_pin != render_endpoint(physical_pin), "The physical pin marker should be visible"


@pytest.mark.parametrize(("pin_id", "other_id", "name"), [
    ("DEBUG", "CONSOLE", "Debug (virtual)"),
    ("CONSOLE", "DEBUG", "Console (virtual)"),
])
def test_virtual_pin_caption_can_be_dragged_without_moving_its_terminal(qtbot, pin_id, other_id, name):
    dialog, _ = _make_grouped_editor(qtbot)
    qtbot.waitExposed(dialog)
    view = dialog.view
    endpoints = {identity: view.pin_endpoint(identity) for identity in (pin_id, other_id)}
    original_style = dialog.pin_appearance
    caption = _pin_caption_parts(view, pin_id)["name"]
    assert caption.text() == name
    before = caption.sceneBoundingRect()
    other = _pin_caption_parts(view, other_id)["name"].sceneBoundingRect()
    view.zoom_by(1 / view.transform().m11())
    view.centerOn(before.center())

    with qtbot.assertNotEmitted(view.pin_position_moved), qtbot.waitSignal(view.pin_caption_moved) as moved:
        release, delta = _start_pin_caption_drag(qtbot, view, before.center(), before.center() + QPointF(45, 30))
        qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=release)

    assert moved.args[:2] == [pin_id, "name"]
    assert moved.args[2] == pytest.approx(delta.toTuple())
    assert dialog.pin_appearance[pin_id].name_offset == pytest.approx(delta.toTuple())
    expected = before.translated(delta)
    actual = _pin_caption_parts(view, pin_id)["name"].sceneBoundingRect()
    assert actual.topLeft().toTuple() == pytest.approx(expected.topLeft().toTuple())
    assert actual.size() == expected.size()
    assert _pin_caption_parts(view, other_id)["name"].sceneBoundingRect() == other
    assert {identity: view.pin_endpoint(identity) for identity in endpoints} == endpoints

    dialog.undo.click()
    assert dialog.pin_appearance == original_style
    assert _pin_caption_parts(view, pin_id)["name"].sceneBoundingRect() == before
    dialog.redo.click()
    assert _pin_caption_parts(view, pin_id)["name"].sceneBoundingRect() == actual
    assert {identity: view.pin_endpoint(identity) for identity in endpoints} == endpoints

    reset = dialog.findChild(QAbstractButton, "symbolResetVirtualCaption")
    assert reset.isVisible() and reset.isEnabled()
    reset.click()
    assert _pin_caption_parts(view, pin_id)["name"].sceneBoundingRect() == before
    assert not reset.isEnabled()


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


def test_delete_generated_body_preserves_other_artwork_and_electrical_pins(editor):
    original_artwork = editor.artwork
    original_leads = {pin_id: editor.view._symbol.editable_pin_lead(pin_id) for pin_id in editor.view.pin_ids()}
    assert not editor.view.toolTip()
    assert not editor.status.text()

    editor.shapes.setCurrentRow(len(original_artwork))
    _click(editor, "removeSymbolShape")
    assert not editor.view.has_body
    assert editor.artwork == original_artwork
    assert editor.shapes.count() == len(original_artwork)
    assert {pin_id: editor.view._symbol.editable_pin_lead(pin_id) for pin_id in editor.view.pin_ids()} == original_leads

    editor.undo.click()
    assert editor.view.has_body and editor.shapes.count() == len(original_artwork) + 1
    editor.redo.click()
    assert not editor.view.has_body and editor.artwork == original_artwork


def test_polyline_and_text_tools_create_editable_geometry(editor, qtbot):
    _click(editor, "symbolToolPolyline")
    viewport = editor.view.viewport()
    for point in ((.1, .2), (.5, .7), (.8, .2)):
        qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=_point(editor, *point))
    qtbot.keyClick(editor.view, Qt.Key.Key_Return)
    assert editor.artwork[-1] == SymbolPrimitive("polyline", ((.1, .2), (.5, .7), (.8, .2)), stroke="#a00000", width=1)
    _click(editor, "symbolToolText")
    _drag(editor, qtbot, (.15, .15), (.7, .4))
    text = editor.findChild(QLineEdit, "symbolShapeText")
    text.setText("ANODE")
    text.editingFinished.emit()
    assert editor.artwork[-1].kind == "text"
    assert editor.artwork[-1].text == "ANODE"
    height = editor.findChild(QDoubleSpinBox, "symbolShapeTextSize")
    before = height.value()
    height.setValue(before * 1.5)
    assert height.value() == pytest.approx(before * 1.5, abs=.000002)
    _click(editor, "symbolUndo")
    assert height.value() == pytest.approx(before)


def test_exact_line_length_keeps_the_first_endpoint_and_direction(qtbot):
    line = SymbolPrimitive("line", ((.75, .75), (.5, .5)))
    editor = _make_editor(qtbot, (line,))
    length = editor.findChild(QDoubleSpinBox, "symbolShapeLength")
    length.setValue(length.value() * 2)
    start, end = editor.artwork[0].points
    assert start == (.75, .75)
    assert end == pytest.approx((.25, .25), abs=.000002)


@pytest.mark.parametrize(("unit", "width_text", "height_text", "mm_per_unit"), [
    ("mm", "60", "80", 1),
    ("mil", "1200", "1500", 0.0254),
])
def test_symbol_body_dimensions_accept_typed_replacements(qtbot, unit, width_text, height_text, mm_per_unit):
    editor, _ = _make_grouped_editor(qtbot)
    body_row = editor.shapes.count() - 1
    assert editor.shapes.item(body_row).text() == "Symbol body"
    editor.shapes.setCurrentRow(body_row)
    editor.findChild(QComboBox, "symbolGridUnit").setCurrentText(unit)
    fields = (editor.findChild(QDoubleSpinBox, "symbolShapeWidth"),
              editor.findChild(QDoubleSpinBox, "symbolShapeHeight"))
    assert tuple(field.value_mm() for field in fields) == pytest.approx((32.5, 42.5))
    original_body = editor.view.object_at(body_row)
    original_frame = editor.view.symbol_size()
    original_artwork = editor.artwork

    def pin_positions():
        return {pin_id: (pin.definition.get("padNumber"), pin.pos().toTuple())
                for pin_id, pin in editor.view._symbol.pins.items()}

    original_pins = pin_positions()

    for field, typed_text in zip(fields, (width_text, height_text), strict=True):
        assert field.isVisible()
        field.setLocale(QLocale.c())
        original = field.value_mm()
        line_edit = field.lineEdit()
        qtbot.mouseClick(line_edit, Qt.MouseButton.LeftButton)
        qtbot.keyClicks(line_edit, typed_text)
        assert line_edit.text().removesuffix(f" {unit}") == typed_text
        assert field.value_mm() == pytest.approx(original)

        qtbot.keyClick(line_edit, Qt.Key.Key_Return)
        assert editor.isVisible()
        assert field.text() == f"{typed_text} {unit}"
        assert field.value_mm() == pytest.approx(int(typed_text) * mm_per_unit, abs=.00001)

    body = editor.view.object_at(body_row)
    (left, top), (right, bottom) = body.points
    frame = editor.view.symbol_size()
    dimensions_mm = ((right - left) * frame.width() / SYMBOL_UNITS_PER_MM,
                     (bottom - top) * frame.height() / SYMBOL_UNITS_PER_MM)
    assert dimensions_mm == pytest.approx((int(width_text) * mm_per_unit, int(height_text) * mm_per_unit), abs=.00001)
    resized_pins = pin_positions()
    assert resized_pins.keys() == original_pins.keys()
    for pin_id, (pad, anchor) in original_pins.items():
        resized_pad, resized_anchor = resized_pins[pin_id]
        assert resized_pad == pad
        assert resized_anchor == pytest.approx(anchor, abs=.0001)

    _click(editor, "symbolUndo")
    _click(editor, "symbolUndo")
    assert editor.view.symbol_size() == original_frame
    assert editor.view.object_at(body_row) == original_body
    assert editor.artwork == original_artwork
    assert pin_positions() == original_pins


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
    assert editor.findChild(QToolButton, "symbolToolSelect").isChecked()
    assert viewport.cursor().shape() == Qt.CursorShape.ArrowCursor


def test_symbol_ruler_measures_a_whole_edge_and_snaps_to_its_centerline(editor, qtbot):
    view = editor.view
    viewport = view.viewport()
    artwork = editor.artwork
    edge_y = view.symbol_size().height() * .2
    click = _point(editor, .4, .2) + QPoint(0, 3)
    _click(editor, "symbolToolMeasure")
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=click)

    start = QPointF(view.mapToScene(click).x(), edge_y)
    assert view.measurement.start == start and not view.measurement.complete
    measured_mm = float(view.measurement_label.removesuffix(" mm"))
    assert measured_mm == pytest.approx(view.symbol_size().width() * .4 / SYMBOL_UNITS_PER_MM, abs=.0001)

    second_click = _point(editor, .85, .35)
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, pos=second_click)
    assert view.measurement.complete
    assert view.measurement.end == QPointF(view.mapToScene(second_click).x(), edge_y)
    assert editor.artwork == artwork
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    assert view.measurement.start is None and not view.measurement_label
    assert editor.findChild(QToolButton, "symbolToolSelect").isChecked()


def test_symbol_ruler_reuses_real_terminal_locations_and_clears_on_right_click(qtbot):
    editor = _make_editor(qtbot, (), lead_length=SYMBOL_UNITS_PER_MM)
    view = editor.view
    viewport = view.viewport()
    view.set_measurement_unit("mil")
    start, end = (view._symbol.pins[pin_id].scenePos() for pin_id in ("A", "K"))
    first_click, second_click = (view.mapFromScene(point) + QPoint(2, -1) for point in (start, end))
    _click(editor, "symbolToolMeasure")
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=first_click)
    assert view.measurement.start == start and not view.measurement.complete
    assert view.measurement_label == "39.37 mil"

    move = QMouseEvent(QEvent.Type.MouseMove, QPointF(second_click), QPointF(viewport.mapToGlobal(second_click)),
                       Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, move)
    assert view.measurement.end == end
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=second_click)
    assert view.measurement.end == end and view.measurement.complete
    measured_mil = float(view.measurement_label.removesuffix(" mil"))
    assert measured_mil == pytest.approx(QLineF(start, end).length() / SYMBOL_UNITS_PER_MM / 0.0254, abs=0.01)

    qtbot.mouseClick(viewport, Qt.MouseButton.RightButton, pos=second_click)
    assert view.measurement.start is None and view.measurement.end is None and not view.measurement_label
    assert editor.findChild(QToolButton, "symbolToolSelect").isChecked()
