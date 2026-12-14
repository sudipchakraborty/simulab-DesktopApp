"""Regression coverage for direct footprint geometry edits and their draft history."""

from dataclasses import replace

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QPushButton
import pytest

from simulab_desktop.footprints import Footprint, Pad, load_footprint
from simulab_desktop.ui.editor_preferences import EditorPreferences
from simulab_desktop.ui.footprint_editor import FootprintEditorPanel
from simulab_desktop.ui.footprint_preview import FootprintPreview


def _open_editor(qtbot, tmp_path):
    catalog = {"led": {"name": "LED", "category": "Lights", "pins": [{"id": "A", "label": "Anode"}]}}
    editor = FootprintEditorPanel(catalog, directory=tmp_path, compact=True, managed=True)
    qtbot.addWidget(editor)
    path = tmp_path / "led.simulab-footprint.json"
    document = Footprint("LED", "led", (Pad(number="1", pin_id="A"), Pad(number="2", x=3)))
    editor.show_document(document, path)
    editor.resize(450, 560)
    editor.show()
    editor.preview.grab()
    return editor, path, document


def _click(qtbot, editor, name, widget_type=QPushButton):
    control = editor.findChild(widget_type, name)
    assert control is not None
    qtbot.mouseClick(control, Qt.MouseButton.LeftButton)


def test_pad_drag_keeps_arrow_pointer_and_round_trips_with_undo(qtbot, tmp_path):
    editor, path, original = _open_editor(qtbot, tmp_path)
    view = editor.preview
    _click(qtbot, editor, "footprintSnap", QCheckBox)
    position = view._transform.map(QPointF(3, 0)).toPoint()
    target = view._transform.map(QPointF(4, 0.5)).toPoint()
    qtbot.mousePress(view, Qt.MouseButton.LeftButton, pos=position)
    qtbot.mouseMove(view, target)
    assert view.cursor().shape() == Qt.CursorShape.ArrowCursor
    qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, pos=target)

    moved = editor.footprint()
    assert moved.pads[0] == original.pads[0]
    assert (moved.pads[1].x, moved.pads[1].y) == (4, 0.5)
    assert (editor.pad_x.value(), editor.pad_y.value()) == (4, 0.5)
    _click(qtbot, editor, "undoFootprintEdit")
    assert editor.footprint() == original and not editor.has_unsaved_changes()
    _click(qtbot, editor, "redoFootprintEdit")
    assert editor.footprint() == moved
    _click(qtbot, editor, "saveFootprint")
    assert load_footprint(path) == moved


def test_selected_mil_grid_snaps_pad_drags_and_saves_millimeters(qtbot, tmp_path):
    editor, path, original = _open_editor(qtbot, tmp_path)
    units = editor.findChild(QComboBox, "footprintGridUnit")
    grid = editor.findChild(QComboBox, "footprintGridResolution")
    assert units is not None and grid is not None
    assert {"2.54", "1.27", "0.508", "0.254"} <= {grid.itemText(row) for row in range(grid.count())}
    units.setCurrentIndex(units.findText("mil"))
    assert editor.footprint() == original and not editor.has_unsaved_changes()
    assert editor.pad_width.value() == pytest.approx(1.8 / 0.0254)
    assert editor.pad_width.suffix() == " mil"

    grid.setCurrentIndex(grid.findText("50"))
    _click(qtbot, editor, "footprintSnap", QCheckBox)
    view = editor.preview
    view.grab()
    position = view._transform.map(QPointF(3, 0)).toPoint()
    target = view._transform.map(QPointF(4, 1.1)).toPoint()
    qtbot.mousePress(view, Qt.MouseButton.LeftButton, pos=position)
    qtbot.mouseMove(view, target)
    qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, pos=target)

    assert (editor.pad_x.value(), editor.pad_y.value()) == (150, 50)
    editor.body_width.setValue(100)
    editor.body_height.setValue(200)
    _click(qtbot, editor, "saveFootprint")
    saved = load_footprint(path)
    assert (saved.pads[1].x, saved.pads[1].y, saved.body_width) == (3.81, 1.27, 2.54)
    assert saved.body_height == 5.08


def test_open_footprint_uses_global_subdivisions_for_move_and_resize(qtbot, tmp_path):
    editor, path, original = _open_editor(qtbot, tmp_path)
    original = replace(original, pads=(replace(original.pads[0], width=2.5, height=2.5), original.pads[1]))
    editor.show_document(original, path)
    preferences = editor.grid_settings.preferences
    previous_resolution = preferences.grid_resolution
    view = editor.preview
    try:
        preferences.set_grid_resolution(4)
        assert editor.grid_controls.resolution.currentText() == "0.125"
        assert editor.footprint() == original and not editor.has_unsaved_changes()
        assert editor.snap.isChecked()
        for start, target in ((QPointF(1.25, 0), QPointF(0.625, 0)), (QPointF(3, 0), QPointF(3.625, 0.375))):
            view.grab()
            start = view._transform.map(start).toPoint()
            target = view._transform.map(target).toPoint()
            qtbot.mousePress(view, Qt.MouseButton.LeftButton, pos=start)
            qtbot.mouseMove(view, target)
            qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, pos=target)
        first, second = editor.footprint().pads
        assert (first.width, first.height, first.drill) == (1.25, 1.25, original.pads[0].drill)
        assert (second.x, second.y) == (3.625, 0.375)

        preferences.set_grid_resolution(1)
        assert not editor.snap.isChecked()
        preferences.set_grid_resolution(4)
        assert editor.snap.isChecked()
        _click(qtbot, editor, "footprintSnap", QCheckBox)
        preferences.set_grid_resolution(5)
        assert not editor.snap.isChecked() and view._snap_spacing() == 0.0
    finally:
        preferences.set_grid_resolution(previous_resolution)


def test_automatic_footprint_grid_refines_at_the_existing_zoom(qtbot):
    preferences = EditorPreferences()
    view = FootprintPreview(preferences=preferences)
    qtbot.addWidget(view)
    view.set_footprint(Footprint("LED", "led", (Pad(number="1"), Pad(number="2", x=3))), 0)
    view.set_snap_spacing(None)
    view.grab()
    base = view._grid_spacing()

    preferences.set_grid_resolution(4)
    assert view._grid_spacing() == view._snap_spacing() == base / 4


def test_footprint_zoom_stays_anchored_and_fit_resets_view(qtbot, tmp_path):
    editor, _path, _document = _open_editor(qtbot, tmp_path)
    view = editor.preview
    fitted = view._transform
    point = fitted.map(QPointF(3, 0))
    wheel = QWheelEvent(point, view.mapToGlobal(point), QPointF().toPoint(), QPointF(0, 120).toPoint(),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(view, wheel)
    view.grab()
    assert view._transform.m11() > fitted.m11()
    assert (view._transform.map(QPointF(3, 0)) - point).manhattanLength() < 0.01
    _click(qtbot, editor, "fitFootprintView")
    view.grab()
    assert view._transform == fitted


def test_midpoint_handle_shrinks_a_round_pad_without_changing_its_drill(qtbot, tmp_path):
    editor, _path, original = _open_editor(qtbot, tmp_path)
    view = editor.preview
    start = view._transform.map(QPointF(0.9, 0)).toPoint()
    target = view._transform.map(QPointF(0.5, 0)).toPoint()
    hover = QMouseEvent(QEvent.Type.MouseMove, QPointF(start), view.mapToGlobal(QPointF(start)),
                        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(view, hover)
    assert view.cursor().shape() == Qt.CursorShape.SizeHorCursor
    qtbot.mousePress(view, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(view, target)
    qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, pos=target)
    pad = editor.footprint().pads[0]
    assert (pad.width, pad.height) == pytest.approx((1, 1), abs=0.05)
    assert (pad.x, pad.y, pad.drill) == (0, 0, original.pads[0].drill)
    assert editor.pad_width.value() == pad.width
    _click(qtbot, editor, "undoFootprintEdit")
    assert editor.footprint() == original


def test_body_outline_side_handle_shrinks_around_the_footprint_origin(qtbot, tmp_path):
    editor, path, original = _open_editor(qtbot, tmp_path)
    draft = replace(original, body_width=6, body_height=3)
    editor.show_document(draft, path)
    view = editor.preview
    view.grab()
    start = view._transform.map(QPointF(-3, 0)).toPoint()
    target = view._transform.map(QPointF(-2, 0)).toPoint()
    qtbot.mouseClick(view, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mousePress(view, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(view, target)
    qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, pos=target)
    updated = editor.footprint()
    assert updated.body_width == pytest.approx(4, abs=0.08)
    assert (updated.body_height, updated.pads) == (3, draft.pads)
    _click(qtbot, editor, "undoFootprintEdit")
    assert editor.footprint() == draft


def test_box_selection_moves_both_pads_in_one_undo(qtbot, tmp_path):
    editor, _path, original = _open_editor(qtbot, tmp_path)
    view = editor.preview
    _click(qtbot, editor, "footprintSnap", QCheckBox)
    for start, target in ((QPointF(-1.1, -1.15), QPointF(4.1, 1.15)),
                          (QPointF(0, 0), QPointF(0.5, 1))):
        begin = view._transform.map(start).toPoint()
        end = view._transform.map(target).toPoint()
        qtbot.mousePress(view, Qt.MouseButton.LeftButton, pos=begin)
        qtbot.mouseMove(view, end)
        qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, pos=end)
    assert [(pad.x, pad.y) for pad in editor.footprint().pads] == [(0.5, 1), (3.5, 1)]
    _click(qtbot, editor, "undoFootprintEdit")
    assert editor.footprint() == original and not editor.has_unsaved_changes()


def test_pan_and_cancelled_drag_leave_footprint_unchanged(qtbot, tmp_path):
    editor, _path, original = _open_editor(qtbot, tmp_path)
    view = editor.preview
    middle = view._transform.map(QPointF(0, 0)).toPoint()
    offset = QPoint(32, -12)
    qtbot.mousePress(view, Qt.MouseButton.MiddleButton, pos=middle)
    qtbot.mouseMove(view, middle + offset)
    qtbot.mouseRelease(view, Qt.MouseButton.MiddleButton, pos=middle + offset)
    view.grab()
    assert view._transform.map(QPointF(0, 0)).toPoint() == middle + offset
    assert view.cursor().shape() == Qt.CursorShape.ArrowCursor

    second_pad = view._transform.map(QPointF(3, 0)).toPoint()
    target = second_pad + QPoint(18, 9)
    qtbot.mousePress(view, Qt.MouseButton.LeftButton, pos=second_pad)
    qtbot.mouseMove(view, target)
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, pos=target)
    assert editor.footprint() == original and not editor.has_unsaved_changes()


def test_duplicate_has_unique_number_unassigned_mapping_and_undo(qtbot, tmp_path):
    editor, _path, original = _open_editor(qtbot, tmp_path)
    _click(qtbot, editor, "duplicateFootprintPad")
    first, second, duplicate = editor.footprint().pads
    assert (first, second) == original.pads
    assert (duplicate.number, duplicate.pin_id) == ("3", "")
    assert (duplicate.x, duplicate.y) != (first.x, first.y)
    assert (duplicate.width, duplicate.height, duplicate.drill) == (first.width, first.height, first.drill)
    _click(qtbot, editor, "undoFootprintEdit")
    assert editor.footprint() == original
