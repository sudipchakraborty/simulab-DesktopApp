"""Exercise box selection and atomic moves of symbol pins with real Qt gestures."""

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from simulab_desktop.components.artwork import decode_symbol_artwork
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.variants import GROUPED_N16R8_KIND
from simulab_desktop.ui.editor_grid import EditorGridSettings
from simulab_desktop.ui.editor_preferences import EditorPreferences
from simulab_desktop.ui.symbol_drawing import SymbolDrawingDialog


@pytest.fixture
def grouped_symbol(qtbot):
    registry = create_registry()
    definition = registry.get(GROUPED_N16R8_KIND)
    artwork = decode_symbol_artwork(definition["symbol"]["artwork"])
    grid = EditorGridSettings(preferences=EditorPreferences(), schematic=True)
    dialog = SymbolDrawingDialog(registry.create(GROUPED_N16R8_KIND), definition, artwork, grid_settings=grid)
    qtbot.addWidget(dialog)
    dialog.showMaximized()
    qtbot.waitExposed(dialog)
    pins_by_pad = {pin["padNumber"]: pin["id"] for pin in definition["pins"] if "padNumber" in pin}
    return dialog, (pins_by_pad["1"], pins_by_pad["2"])


def _pixel(view, scene_point):
    point = view.mapFromScene(scene_point)
    assert view.viewport().rect().contains(point)
    return point


def _move(view, scene_point):
    viewport = view.viewport()
    point = _pixel(view, scene_point)
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(point), QPointF(viewport.mapToGlobal(point)),
                        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)


def _positions(view):
    return {pin_id: pin.scenePos() for pin_id, pin in view._symbol.pins.items()}


def _box_select(view, qtbot, pin_ids, *, shafts_only=False):
    first_inner, first_endpoint, _ = view._symbol.editable_pin_lead(pin_ids[0])
    _, second_endpoint, _ = view._symbol.editable_pin_lead(pin_ids[1])
    left, right = sorted((first_inner.x(), first_endpoint.x()))
    if shafts_only:
        # Cross the two leads with a narrow box that contains neither endpoint.
        left, right = left + 8, right - 8
    else:
        left -= 22
        right -= 6
    top_right = QPointF(right, first_endpoint.y() - 16)
    bottom_left = QPointF(left, second_endpoint.y() + 8)
    viewport = view.viewport()
    with qtbot.waitSignal(view.pin_selection_boxed) as selection:
        # Draw the box backwards to cover normalization of the rectangle.
        qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=_pixel(view, top_right))
        _move(view, bottom_left)
        qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=_pixel(view, bottom_left))
    assert set(selection.args[0]) == set(pin_ids)
    return (first_inner + first_endpoint) / 2


@pytest.mark.parametrize("shafts_only", (False, True))
def test_box_selected_pins_move_together_with_one_undo(grouped_symbol, qtbot, shafts_only):
    dialog, pin_ids = grouped_symbol
    view = dialog.view
    viewport = view.viewport()
    artwork = dialog.artwork
    before = _positions(view)
    original_leads = {pin_id: view._symbol.editable_pin_lead(pin_id) for pin_id in pin_ids}

    anchor = _box_select(view, qtbot, pin_ids, shafts_only=shafts_only)
    assert not dialog.undo.isEnabled()
    step = dialog.grid_settings.schematic_grid.spacing
    expected_offset = QPointF(0, -step)
    target = anchor + QPointF(4, -step - 4)
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=_pixel(view, anchor))
    _move(view, target)
    preview = {pin_id: point + expected_offset if pin_id in pin_ids else point for pin_id, point in before.items()}
    assert _positions(view) == preview
    assert {pin_id: view.pin_endpoint(pin_id) for pin_id in before} == {
        pin_id: point.toTuple() for pin_id, point in before.items()
    }
    assert not dialog.pin_positions and not dialog.undo.isEnabled()
    assert view._pending_pins_delta == expected_offset
    with qtbot.waitSignal(view.pins_moved) as moved:
        qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=_pixel(view, target))

    assert set(moved.args[0]) == set(pin_ids)
    after = _positions(view)
    for pin_id, start in before.items():
        expected = start + expected_offset if pin_id in pin_ids else start
        assert (after[pin_id] - expected).manhattanLength() < 0.001
    for pin_id, (old_inner, old_endpoint, old_direction) in original_leads.items():
        inner, endpoint, direction = view._symbol.editable_pin_lead(pin_id)
        assert ((inner - endpoint) - (old_inner - old_endpoint)).manhattanLength() < 0.001
        assert direction == old_direction
    # Moving a pin into the old coordinate of another selected pin is allowed.
    assert (after[pin_ids[1]] - before[pin_ids[0]]).manhattanLength() < 0.001
    assert dialog.artwork == artwork and set(dialog.pin_positions) == set(pin_ids)

    dialog.undo.click()
    assert _positions(view) == before
    assert not dialog.undo.isEnabled() and dialog.redo.isEnabled()
    dialog.redo.click()
    assert _positions(view) == after


@pytest.mark.parametrize("cancel", ("occupied", "escape"))
def test_pin_group_cancel_or_collision_leaves_every_pin_in_place(grouped_symbol, qtbot, cancel):
    dialog, pin_ids = grouped_symbol
    view = dialog.view
    viewport = view.viewport()
    artwork = dialog.artwork
    before = _positions(view)
    anchor = _box_select(view, qtbot, pin_ids)
    step = dialog.grid_settings.schematic_grid.spacing
    # A downward drag would put pad 2 onto the stationary pad 3.
    target = anchor + QPointF(0, step if cancel == "occupied" else -step)
    with qtbot.assertNotEmitted(view.pins_moved), qtbot.assertNotEmitted(view.pin_position_moved):
        qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=_pixel(view, anchor))
        _move(view, target)
        if cancel == "occupied":
            assert viewport.cursor().shape() == Qt.CursorShape.ForbiddenCursor
        else:
            assert view._pending_pins_delta == QPointF(0, -step)
            qtbot.keyClick(view, Qt.Key.Key_Escape)
        qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=_pixel(view, target))

    assert _positions(view) == before and dialog.artwork == artwork
    assert dialog.pin_positions == {} and not dialog.undo.isEnabled()
