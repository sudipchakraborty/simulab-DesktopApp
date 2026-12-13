"""Verify joint symbol artwork and electrical pin selection through native Qt gestures."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, QMimeData, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QToolButton

from simulab_desktop.components import component_definition, make_component_design
from simulab_desktop.components.artwork import SymbolPrimitive, decode_symbol_artwork
from simulab_desktop.components.design import PinAppearance
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.variants import GROUPED_N16R8_KIND
from simulab_desktop.ui.editor_grid import EditorGridSettings
from simulab_desktop.ui.editor_preferences import EditorPreferences
from simulab_desktop.ui.symbol_drawing import SymbolDrawingDialog


class _LocalClipboard:
    """Supply the symbol clipboard without changing the user's clipboard."""

    def __init__(self):
        self._mime = QMimeData()

    def mimeData(self):
        return self._mime

    def setMimeData(self, mime):
        self._mime = mime


@pytest.fixture
def mixed_editor(qtbot):
    registry = create_registry()
    kind = "switch-spdt"
    model = registry.get(kind)
    design = make_component_design("mixed-selection-test", kind, model)
    width, height = 320, 200
    pins = [replace(pin, side="left", lead_length=20, drawn_position=(40 / width, y / height),
                    appearance=PinAppearance(stroke="#6b1ea2"))
            for pin, y in zip(design.pins, (40, 60, 80), strict=True)]
    artwork = (SymbolPrimitive("rectangle", ((.3, .24), (.46, .36)), fill="#cfd9f1"),
               SymbolPrimitive("line", ((.68, .56), (.86, .58))))
    design = replace(design, shape="none", width=width, height=height, artwork=artwork, pins=tuple(pins))
    grid = EditorGridSettings(preferences=EditorPreferences(), schematic=True)
    dialog = SymbolDrawingDialog(registry.create(kind), component_definition(design, model), artwork, grid_settings=grid)
    qtbot.addWidget(dialog)
    dialog.resize(1100, 680)
    dialog.show()
    qtbot.waitExposed(dialog)
    return dialog, tuple(pin.pin_id for pin in pins)


def _pixel(view, point):
    pixel = view.mapFromScene(point)
    assert view.viewport().rect().contains(pixel)
    return pixel


def _move(view, point):
    viewport = view.viewport()
    pixel = _pixel(view, point)
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(pixel), QPointF(viewport.mapToGlobal(pixel)),
                        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)


def _drag(qtbot, view, start, finish):
    viewport = view.viewport()
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=_pixel(view, start))
    _move(view, finish)
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=_pixel(view, finish))


def _select_artwork_and_two_pins(qtbot, dialog, pin_ids):
    view = dialog.view
    # Start above the first pin caption, whose native font metrics vary with DPI.
    start = QPointF(35, 8)
    pixel = _pixel(view, start)
    assert view._selection_target(pixel, view.mapToScene(pixel))[1] == ""
    with qtbot.waitSignal(view.mixed_selection_boxed) as selected:
        _drag(qtbot, view, start, QPointF(164, 76))
    assert tuple(selected.args[0]) == (0,)
    assert set(selected.args[1]) == set(pin_ids[:2])
    assert dialog.shapes.item(0).isSelected() and not dialog.shapes.item(1).isSelected()


def _pin_points(view, pin_ids):
    return {pin_id: QPointF(*view.pin_endpoint(pin_id)) for pin_id in pin_ids}


def _assert_point(actual, expected):
    assert actual.toTuple() == pytest.approx(expected.toTuple(), abs=0.001)


def _assert_translated(view, actual, before, dx, dy):
    size = view.symbol_size()
    expected = [(x + dx / size.width(), y + dy / size.height()) for x, y in before.points]
    for point, target in zip(actual.points, expected, strict=True):
        assert point == pytest.approx(target, abs=1e-6)
    assert replace(actual, points=before.points) == before


@pytest.mark.parametrize("anchor", ("artwork", "pin"))
def test_mixed_marquee_drag_moves_shapes_and_pins_by_one_snap_offset(mixed_editor, qtbot, anchor):
    dialog, pin_ids = mixed_editor
    view = dialog.view
    original_artwork = dialog.artwork
    original_pins = _pin_points(view, pin_ids)
    original_lengths = {pin_id: view.pin_length(pin_id) for pin_id in pin_ids}
    _select_artwork_and_two_pins(qtbot, dialog, pin_ids)
    step = dialog.grid_settings.schematic_grid.spacing
    start = QPointF(132, 58) if anchor == "artwork" else original_pins[pin_ids[0]] + QPointF(8, 0)

    with qtbot.waitSignal(view.mixed_group_moved):
        _drag(qtbot, view, start, start + QPointF(step + 3, step - 3))

    _assert_translated(view, dialog.artwork[0], original_artwork[0], step, step)
    assert dialog.artwork[1] == original_artwork[1]
    for pin_id, point in _pin_points(view, pin_ids).items():
        offset = QPointF(step, step) if pin_id in pin_ids[:2] else QPointF()
        _assert_point(point, original_pins[pin_id] + offset)
        assert view.pin_length(pin_id) == pytest.approx(original_lengths[pin_id])

    dialog.undo.click()
    assert dialog.artwork == original_artwork
    assert _pin_points(view, pin_ids) == original_pins
    assert not dialog.undo.isEnabled()
    dialog.redo.click()
    _assert_translated(view, dialog.artwork[0], original_artwork[0], step, step)
    _assert_point(_pin_points(view, pin_ids)[pin_ids[0]], original_pins[pin_ids[0]] + QPointF(step, step))


@pytest.mark.parametrize("cancel", ("occupied", "escape"))
def test_mixed_drag_cancellation_keeps_artwork_and_pins_in_place(mixed_editor, qtbot, cancel):
    dialog, pin_ids = mixed_editor
    view = dialog.view
    before_pins = _pin_points(view, pin_ids)
    before_artwork = dialog.artwork
    _select_artwork_and_two_pins(qtbot, dialog, pin_ids)
    step = dialog.grid_settings.schematic_grid.spacing
    start = QPointF(132, 58)
    finish = start + (QPointF(0, step) if cancel == "occupied" else QPointF(step, -step))

    with qtbot.assertNotEmitted(view.mixed_group_moved):
        qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=_pixel(view, start))
        _move(view, finish)
        if cancel == "occupied":
            assert view.viewport().cursor().shape() == Qt.CursorShape.ForbiddenCursor
        else:
            qtbot.keyClick(view, Qt.Key.Key_Escape)
        qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=_pixel(view, finish))

    assert dialog.artwork == before_artwork
    assert _pin_points(view, pin_ids) == before_pins
    assert not dialog.undo.isEnabled()


def test_grouped_controller_marquee_selects_body_artwork_and_all_physical_pins(qtbot):
    registry = create_registry()
    definition = registry.get(GROUPED_N16R8_KIND)
    artwork = decode_symbol_artwork(definition["symbol"]["artwork"])
    grid = EditorGridSettings(preferences=EditorPreferences(), schematic=True)
    dialog = SymbolDrawingDialog(registry.create(GROUPED_N16R8_KIND), definition, artwork, grid_settings=grid)
    qtbot.addWidget(dialog)
    dialog.showMaximized()
    qtbot.waitExposed(dialog)
    view = dialog.view
    view.fit_symbol()
    view.zoom_by(1 / 1.25)
    bounds = view._symbol.mapRectToScene(view._symbol.boundingRect().united(view._symbol.childrenBoundingRect()))
    bounds = bounds.adjusted(-6, -6, 6, 6)
    view.centerOn(bounds.center())
    physical_pins = {pin["id"] for pin in definition["pins"] if "padNumber" in pin}

    with qtbot.waitSignal(view.mixed_selection_boxed) as selected:
        _drag(qtbot, view, bounds.topLeft(), bounds.bottomRight())

    assert len(physical_pins) == 44
    assert set(selected.args[1]) == physical_pins
    assert tuple(selected.args[0]) == tuple(range(len(artwork) + 1))
    assert len(dialog.shapes.selectedItems()) == len(artwork) + 1

    body = view.object_at(len(artwork))
    original_pins = _pin_points(view, view.pin_ids())
    lengths = {pin_id: view.pin_length(pin_id) for pin_id in physical_pins}
    first_pin = next(pin["id"] for pin in definition["pins"] if pin.get("padNumber") == "1")
    caption = next(item.sceneBoundingRect().center()
                   for pin_id, role, item in view._symbol.editable_pin_caption_parts()
                   if pin_id == first_pin and role == "name")
    inner, endpoint, _ = view._symbol.editable_pin_lead(first_pin)
    anchor = (inner + endpoint) / 2
    step = grid.schematic_grid.spacing
    with qtbot.waitSignal(view.mixed_group_moved):
        _drag(qtbot, view, anchor, anchor + QPointF(step, 0))

    _assert_translated(view, view.object_at(len(artwork)), body, step, 0)
    for actual, original in zip(dialog.artwork, artwork, strict=True):
        _assert_translated(view, actual, original, step, 0)
    for pin_id, point in _pin_points(view, view.pin_ids()).items():
        _assert_point(point, original_pins[pin_id] + QPointF(step, 0))
        if pin_id in lengths:
            assert view.pin_length(pin_id) == pytest.approx(lengths[pin_id], abs=0.001)
    moved_caption = next(item.sceneBoundingRect().center()
                         for pin_id, role, item in view._symbol.editable_pin_caption_parts()
                         if pin_id == first_pin and role == "name")
    _assert_point(moved_caption, caption + QPointF(step, 0))


def test_marquee_moves_a_generated_body_with_artwork_when_all_pins_are_unplaced(qtbot):
    registry = create_registry()
    model = registry.get("led")
    design = make_component_design("unplaced-body-test", "led", model)
    art = SymbolPrimitive("rectangle", ((.3, .25), (.65, .7)), fill="#cfd9f1")
    design = replace(design, artwork=(art,), pins=tuple(
        replace(pin, appearance=PinAppearance(placed=False)) for pin in design.pins
    ))
    dialog = SymbolDrawingDialog(registry.create("led"), component_definition(design, model), design.artwork)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    view = dialog.view
    view.zoom_by(.65)
    size = view.symbol_size()
    view.centerOn(QPointF(size.width() / 2, size.height() / 2))
    before = view.object_at(1)
    with qtbot.waitSignal(view.selection_boxed) as selected:
        _drag(qtbot, view, QPointF(-8, -8), QPointF(size.width() + 8, size.height() + 8))
    assert tuple(selected.args[0]) == (0, 1)
    step_x, step_y = view.selection_paste_delta()
    center = QPointF(.48 * size.width(), .45 * size.height())
    _drag(qtbot, view, center, center + QPointF(step_x, step_y))
    _assert_translated(view, dialog.artwork[0], art, step_x, step_y)
    _assert_translated(view, view.object_at(1), before, step_x, step_y)


def test_mixed_copy_delete_and_paste_restore_one_set_of_model_pins(mixed_editor, qtbot, monkeypatch):
    dialog, pin_ids = mixed_editor
    view = dialog.view
    clipboard = _LocalClipboard()
    monkeypatch.setattr(QApplication, "clipboard", lambda: clipboard)
    first_shape, stationary_shape = dialog.artwork
    initial_pins = _pin_points(view, pin_ids)
    pads = {pin_id: view._symbol.pins[pin_id].definition.get("padNumber") for pin_id in pin_ids}
    _select_artwork_and_two_pins(qtbot, dialog, pin_ids)
    view.setFocus()

    qtbot.keyClick(view, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert clipboard.mimeData().formats()
    assert not dialog.undo.isEnabled()
    qtbot.keyClick(view, Qt.Key.Key_Delete)

    assert dialog.artwork == (stationary_shape,)
    assert set(view.placed_pin_ids()) == {pin_ids[-1]}
    assert set(view._symbol.pins) == set(pin_ids)

    qtbot.keyClick(view, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)

    assert len(dialog.artwork) == 2 and dialog.artwork[0] == stationary_shape
    assert set(view.placed_pin_ids()) == set(pin_ids)
    assert {pin_id: pin.definition.get("padNumber") for pin_id, pin in view._symbol.pins.items()} == pads
    offset = _pin_points(view, pin_ids)[pin_ids[0]] - initial_pins[pin_ids[0]]
    assert not offset.isNull()
    _assert_point(_pin_points(view, pin_ids)[pin_ids[1]], initial_pins[pin_ids[1]] + offset)
    _assert_translated(view, dialog.artwork[1], first_shape, offset.x(), offset.y())

    dialog.undo.click()
    assert dialog.artwork == (stationary_shape,)
    assert set(view.placed_pin_ids()) == {pin_ids[-1]}
    dialog.undo.click()
    assert dialog.artwork == (first_shape, stationary_shape)
    assert set(view.placed_pin_ids()) == set(pin_ids)
    assert _pin_points(view, pin_ids) == initial_pins


def test_place_pin_restores_an_unplaced_terminal_at_its_old_endpoint(mixed_editor, qtbot):
    dialog, pin_ids = mixed_editor
    view = dialog.view
    pin_id = pin_ids[0]
    point = _pin_points(view, pin_ids)[pin_id]
    _select_artwork_and_two_pins(qtbot, dialog, pin_ids)
    dialog.remove.click()
    assert pin_id not in view.placed_pin_ids()

    dialog.findChild(QToolButton, "symbolToolPin").click()
    dialog.pin_choice.setCurrentIndex(dialog.pin_choice.findData(pin_id))
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=_pixel(view, point))

    assert set(view.placed_pin_ids()) == {pin_id, pin_ids[-1]}
    _assert_point(_pin_points(view, pin_ids)[pin_id], point)
    dialog.undo.click()
    assert pin_id not in view.placed_pin_ids()
