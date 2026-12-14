"""Exercise KiCad pad changes through the native editor and the actual KiCad adapter."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QDialogButtonBox

from simulab_desktop.footprints.geometry import FootprintSource, KiCadPadGeometry, load_footprint_source, save_edited_footprint
from simulab_desktop.pcb.kicad import KiCadToolchain
from simulab_desktop.ui.editor_preferences import editor_preferences
from simulab_desktop.ui.footprint_edit_dialogs import KiCadPadEditor
from simulab_desktop.ui import model_footprints


def _example_pads():
    return (
        KiCadPadGeometry(1, "1", "rect", 0, 0, 1.8, 1.8, 0, "through_hole", 0.9, 0.9, source_number="1"),
        KiCadPadGeometry(4, "2", "oval", 2.54, 0, 2.2, 1.8, 0, "through_hole", 0.9, 0.9, source_number="2"),
    )


def test_pad_canvas_selects_and_moves_with_an_arrow_and_one_undo(qtbot):
    first, second = _example_pads()
    editor = KiCadPadEditor((first, second))
    qtbot.addWidget(editor)
    editor.show()
    canvas = editor.canvas
    qtbot.waitUntil(lambda: canvas.isVisible() and canvas.width() > 200)
    canvas.repaint()
    assert canvas.cursor().shape() == Qt.CursorShape.ArrowCursor
    start = canvas.world_to_canvas(QPointF(second.x, second.y)).toPoint()
    end = canvas.world_to_canvas(QPointF(second.x + 0.8, second.y + 0.5)).toPoint()
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(canvas, end)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
    assert editor.pad_list.currentItem().data(Qt.ItemDataRole.UserRole) == second.index
    assert editor.edits[second.index].x == pytest.approx(second.x + 0.8, abs=0.025)
    assert editor.edits[second.index].y == pytest.approx(second.y + 0.5, abs=0.025)
    assert editor.fields["x"].value() == editor.edits[second.index].x
    qtbot.mouseClick(editor.undo_button, Qt.MouseButton.LeftButton)
    assert not editor.edits
    qtbot.mouseClick(editor.redo_button, Qt.MouseButton.LeftButton)
    assert editor.edits[second.index].x > second.x
    assert editor.save_button.isEnabled()


def test_open_kicad_pad_editor_uses_global_grid_subdivisions(qtbot):
    first, second = _example_pads()
    preferences = editor_preferences()
    previous_resolution = preferences.grid_resolution
    try:
        preferences.set_grid_resolution(4)
        editor = KiCadPadEditor((first, second))
        qtbot.addWidget(editor)
        editor.show()
        assert editor.grid_controls.resolution.currentText() == "0.025"
        assert editor.canvas.grid_mm == 0.025 and not editor.edits
        assert editor.snap.isChecked() and editor.canvas.snap_mm == 0.025
        canvas = editor.canvas
        start = canvas.world_to_canvas(QPointF(second.x, second.y)).toPoint()
        target = canvas.world_to_canvas(QPointF(3.275, 0.625)).toPoint()
        qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
        qtbot.mouseMove(canvas, target)
        qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target)
        pad = editor.edits[second.index]
        assert (pad.x, pad.y) == (3.275, 0.625)

        qtbot.mouseClick(editor.snap, Qt.MouseButton.LeftButton)
        preferences.set_grid_resolution(5)
        assert canvas.grid_mm == 0.02 and canvas.snap_mm == 0.0 and not editor.snap.isChecked()
    finally:
        preferences.set_grid_resolution(previous_resolution)


def test_kicad_pad_side_handle_shrinks_width_and_preserves_the_drill(qtbot):
    first, second = _example_pads()
    editor = KiCadPadEditor((first, second))
    qtbot.addWidget(editor)
    editor.show()
    canvas = editor.canvas
    start = canvas.world_to_canvas(QPointF(first.width / 2, 0)).toPoint()
    target = canvas.world_to_canvas(QPointF(0.45, 0)).toPoint()
    hover = QMouseEvent(QEvent.Type.MouseMove, QPointF(start), canvas.mapToGlobal(QPointF(start)),
                        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(canvas, hover)
    assert canvas.cursor().shape() == Qt.CursorShape.SizeHorCursor
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(canvas, target)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target)
    pad = editor.edits[first.index]
    assert (pad.width, pad.x) == pytest.approx((1.35, -0.225), abs=0.025)
    assert (pad.height, pad.drill_width, pad.drill_height) == (1.8, 0.9, 0.9)
    assert editor.fields["width"].value() == pad.width
    qtbot.mouseClick(editor.undo_button, Qt.MouseButton.LeftButton)
    assert not editor.edits


def test_kicad_pad_typed_geometry_commits_to_open_draft(qtbot):
    first, second = _example_pads()
    editor = KiCadPadEditor((first, second))
    qtbot.addWidget(editor)
    editor.show()
    editor.pad_list.setCurrentRow(0)
    field = editor.fields["width"]
    field.setFocus()
    field.selectAll()
    qtbot.keyClicks(field, "2.25")
    assert not editor.edits
    qtbot.keyClick(field.lineEdit(), Qt.Key.Key_Enter)
    assert editor.isVisible()
    assert editor.edits[first.index].width == pytest.approx(2.25)


def test_kicad_wheel_zooms_around_the_pointer_without_a_modifier(qtbot):
    editor = KiCadPadEditor(_example_pads())
    qtbot.addWidget(editor)
    editor.show()
    canvas = editor.canvas
    anchor = canvas.world_to_canvas(QPointF(2.54, 0))
    first_pad_before = canvas.world_to_canvas(QPointF())
    wheel = QWheelEvent(anchor, canvas.mapToGlobal(anchor), QPointF().toPoint(), QPointF(0, 120).toPoint(),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(canvas, wheel)
    assert canvas.world_to_canvas(QPointF(2.54, 0)).x() == pytest.approx(anchor.x())
    assert canvas.world_to_canvas(QPointF()).x() < first_pad_before.x()
    assert not editor.edits


def test_kicad_box_selection_moves_pads_and_undoes_as_one_edit(qtbot):
    first, second = _example_pads()
    editor = KiCadPadEditor((first, second))
    qtbot.addWidget(editor)
    editor.show()
    canvas = editor.canvas
    for start, target in ((QPointF(-1.1, -1.1), QPointF(3.9, 1.1)),
                          (QPointF(second.x, 0), QPointF(second.x + 0.5, 1))):
        begin, end = (canvas.world_to_canvas(point).toPoint() for point in (start, target))
        qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=begin)
        qtbot.mouseMove(canvas, end)
        qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)
    assert set(editor.edits) == {first.index, second.index}
    assert editor.edits[first.index].x == pytest.approx(0.5, abs=0.03)
    assert editor.edits[second.index].x - editor.edits[first.index].x == pytest.approx(second.x)
    qtbot.mouseClick(editor.undo_button, Qt.MouseButton.LeftButton)
    assert not editor.edits


def test_add_duplicate_remove_and_restore_a_pad(qtbot):
    first, second = _example_pads()
    editor = KiCadPadEditor((first, second), reserved_numbers=("1", "2", "3"))
    qtbot.addWidget(editor)
    editor.show()
    assert not editor.save_button.isEnabled()
    qtbot.mouseClick(editor.duplicate_button, Qt.MouseButton.LeftButton)
    duplicated, = editor.added_pads
    assert duplicated.number == "4" and duplicated.shape == first.shape
    assert duplicated.x > second.x + (first.width + second.width) / 2
    qtbot.mouseClick(editor.add_button, Qt.MouseButton.LeftButton)
    assert [pad.number for pad in editor.added_pads] == ["4", "5"]
    qtbot.mouseClick(editor.remove_button, Qt.MouseButton.LeftButton)
    assert editor.added_pads == (duplicated,)
    assert not editor.removed_pads
    editor.pad_list.setCurrentRow(1)
    qtbot.mouseClick(editor.remove_button, Qt.MouseButton.LeftButton)
    assert editor.removed_pads == (second,)
    qtbot.mouseClick(editor.undo_button, Qt.MouseButton.LeftButton)
    assert not editor.removed_pads and editor.added_pads == (duplicated,)
    qtbot.mouseClick(editor.reset_button, Qt.MouseButton.LeftButton)
    assert editor.pad_list.count() == 2 and not editor.added_pads
    assert not editor.save_button.isEnabled()
    qtbot.mouseClick(editor.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel),
                     Qt.MouseButton.LeftButton)
    assert editor.result() == 0


def test_mil_grid_snaps_kicad_pad_to_the_same_physical_spacing(qtbot):
    first, second = _example_pads()
    editor = KiCadPadEditor((first, second))
    qtbot.addWidget(editor)
    editor.show()
    grid = editor.findChild(QComboBox, "kicadPadGridResolution")
    units = editor.findChild(QComboBox, "kicadPadGridUnit")
    assert grid is not None and units is not None
    assert {"2.54", "1.27", "0.508", "0.254"} <= {grid.itemText(i) for i in range(grid.count())}
    grid.setCurrentText("1.27")
    units.setCurrentText("mil")
    assert grid.currentText() == "50"
    assert not editor.edits and not editor.save_button.isEnabled()

    editor.pad_list.setCurrentRow(1)
    assert editor.fields["x"].value() == pytest.approx(100)
    editor.fields["width"].setValue(75)
    assert editor.edits[second.index].width == pytest.approx(1.905)
    qtbot.mouseClick(editor.snap, Qt.MouseButton.LeftButton)
    canvas = editor.canvas
    start = canvas.world_to_canvas(QPointF(2.54, 0)).toPoint()
    target = canvas.world_to_canvas(QPointF(3.6, 1.1)).toPoint()
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(canvas, target)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=target)
    pad = editor.edits[second.index]
    assert (pad.x, pad.y) == pytest.approx((3.81, 1.27))
    units.setCurrentText("mm")
    assert grid.currentText() == "1.27"
    assert editor.edits[second.index] == pad


def test_invalid_new_pad_number_keeps_draft_open(qtbot):
    editor = KiCadPadEditor(_example_pads(), reserved_numbers=("1", "2", "3"))
    qtbot.addWidget(editor)
    editor.show()
    qtbot.mouseClick(editor.add_button, Qt.MouseButton.LeftButton)
    editor.number.setText("2")
    qtbot.mouseClick(editor.save_button, Qt.MouseButton.LeftButton)
    assert editor.isVisible() and editor.added_pads[0].number == "4"
    editor.number.setText("A5")
    qtbot.mouseClick(editor.save_button, Qt.MouseButton.LeftButton)
    assert not editor.isVisible() and editor.added_pads[0].number == "A5"


def test_save_collision_leaves_existing_copy(qtbot, monkeypatch, tmp_path):
    target = tmp_path / "Existing.kicad_mod"
    original = b"existing local footprint bytes"
    target.write_bytes(original)
    editor = model_footprints.ModelFootprintEditor({}, directory=tmp_path, assignments=None)
    qtbot.addWidget(editor)
    editor._descriptor = FootprintSource(target.with_stem("Input"), None, ("1", "2"), editable_pads=_example_pads())
    monkeypatch.setattr(editor, "_copy_destination", lambda _name: target)

    def finish(dialog):
        dialog.fields["x"].setValue(0.5)
        return QDialog.DialogCode.Accepted

    def fail_to_create(*args, **kwargs):
        raise FileExistsError(target)

    def run_save(_source, _mapping, *, manual, operation):
        assert manual
        with pytest.raises(FileExistsError):
            operation()

    monkeypatch.setattr(KiCadPadEditor, "exec", finish)
    monkeypatch.setattr(model_footprints, "save_edited_footprint", fail_to_create)
    monkeypatch.setattr(editor, "_queue", run_save)
    editor._edit_geometry()
    assert target.read_bytes() == original


def test_kicad_copy_adds_and_removes_pads_while_preserving_library_geometry(tmp_path):
    try:
        toolchain = KiCadToolchain.discover()
    except FileNotFoundError as error:
        pytest.skip(str(error))
    if toolchain.footprint_root is None:
        pytest.skip("KiCad stock footprint library not installed.")
    source = load_footprint_source("Resistor_SMD:R_0603_1608Metric", "resistor", toolchain=toolchain)
    fabrication = next(graphic for graphic in source.outlines if graphic.group == "fabrication")
    assert fabrication.shape == "rect"
    assert fabrication.points == ((-0.8, -0.4125), (0.8, 0.4125))
    original = source.path.read_bytes()
    first, second = source.editable_pads
    new_pad = replace(first, index=2, number="3", x=2.5, y=1.0, source_number=None)
    target = tmp_path / "Custom_R_0603.kicad_mod"
    save_edited_footprint(source.path, target, (), added_pads=(new_pad,), removed_pads=(second,),
                          toolchain=toolchain, expected_digest=source.source_digest)
    saved = load_footprint_source(target, "resistor", toolchain=toolchain)
    assert set(saved.pad_numbers) == {"1", "3"}
    copied = next(pad for pad in saved.editable_pads if pad.number == "3")
    assert saved.outlines == source.outlines
    assert (copied.kind, copied.shape, copied.x, copied.y) == (new_pad.kind, new_pad.shape, new_pad.x, new_pad.y)
    assert all(element in target.read_bytes() for element in (b"fp_rect", b"model"))
    assert source.path.read_bytes() == original


def test_converted_hole_cannot_take_existing_pad_number(tmp_path):
    try:
        toolchain = KiCadToolchain.discover()
    except FileNotFoundError as error:
        pytest.skip(str(error))
    path = tmp_path / "NumberedPad.kicad_mod"
    path.write_text(
        '(footprint "NumberedPad" (version 20241229) (generator "simulab") (layer "F.Cu")'
        ' (pad "1" thru_hole circle (at 0 0) (size 1.8 1.8) (drill 0.9) (layers "*.Cu" "*.Mask"))'
        ' (pad "1" thru_hole circle (at 5 0) (size 1.8 1.8) (drill 0.9) (layers "*.Cu" "*.Mask"))'
        ' (pad "" np_thru_hole circle (at 2.54 0) (size 1.2 1.2) (drill 1.2) (layers "*.Cu" "*.Mask")))',
        encoding="utf-8",
    )
    source = load_footprint_source(path, "resistor", toolchain=toolchain)
    hole = next(pad for pad in source.editable_pads if pad.kind == "mounting_hole")
    target = tmp_path / "ConflictingNumber.kicad_mod"
    with pytest.raises(ValueError, match="number 1 is already in use"):
        save_edited_footprint(path, target,
                              (replace(hole, number="1", kind="through_hole", width=1.8, height=1.8),),
                              toolchain=toolchain)
    assert not target.exists()
    plated = next(pad for pad in source.editable_pads if pad.kind == "through_hole")
    saved = save_edited_footprint(path, target, (replace(plated, y=1.0),), toolchain=toolchain)
    assert saved.read_text(encoding="utf-8").count('(pad "1"') == 2
