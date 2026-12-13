"""Verify that the symbol inspector applies common properties to the whole selection."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QColor, QMouseEvent
from PySide6.QtWidgets import QApplication, QColorDialog, QPushButton, QWidget

from simulab_desktop.components import SYMBOL_UNITS_PER_MM, SymbolPrimitive, component_definition, make_component_design
from simulab_desktop.components.design import PIN_STROKE_MIN, PinAppearance
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.editor_grid import EditorGridSettings, LengthSpinBox
from simulab_desktop.ui.editor_preferences import EditorPreferences
from simulab_desktop.ui.symbol_drawing import SymbolDrawingDialog


@pytest.fixture
def editor(qtbot):
    registry = create_registry()
    kind = "switch-spdt"
    model = registry.get(kind)
    design = make_component_design("bulk-inspector-test", kind, model)
    width, height = 320, 200
    pins = tuple(replace(pin, side="left", lead_length=20, drawn_position=(40 / width, y / height),
                         appearance=PinAppearance(width=lead_width, stroke="#164b82"))
                 for pin, y, lead_width in zip(design.pins, (40, 60, 100), (1, 3, 2), strict=True))
    artwork = (SymbolPrimitive("rectangle", ((.35, .22), (.50, .36)), stroke="#164b82", width=2),
               SymbolPrimitive("ellipse", ((.55, .44), (.75, .62)), stroke="#164b82", width=2))
    design = replace(design, shape="none", width=width, height=height, artwork=artwork, pins=pins)
    grid = EditorGridSettings(preferences=EditorPreferences(), schematic=True)
    dialog = SymbolDrawingDialog(registry.create(kind), component_definition(design, model), artwork, grid_settings=grid)
    qtbot.addWidget(dialog)
    dialog.resize(1100, 680)
    dialog.show()
    qtbot.waitExposed(dialog)
    return dialog, tuple(pin.pin_id for pin in pins)


def _marquee(qtbot, view):
    viewport = view.viewport()
    start, finish = (view.mapFromScene(point) for point in (QPointF(19, 22), QPointF(65, 76)))
    assert viewport.rect().contains(start) and viewport.rect().contains(finish)
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(finish), QPointF(viewport.mapToGlobal(finish)),
                        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    with qtbot.waitSignal(view.pin_selection_boxed) as selected:
        qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
        QApplication.sendEvent(viewport, event)
        qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=finish)
    return tuple(selected.args[0])


def _panel(dialog):
    panel = dialog.findChild(QWidget, "symbolBulkProperties")
    assert panel is not None and panel.isVisible()
    return panel


def _enter_length(qtbot, field, value):
    assert field is not None and field.isEnabled()
    field.setFocus()
    entry = field.lineEdit()
    qtbot.keyClick(entry, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    qtbot.keyClicks(entry, str(value))
    qtbot.keyClick(entry, Qt.Key.Key_Return)


def _mixed(field):
    return "Mixed" in field.lineEdit().text() or "Mixed" in field.lineEdit().placeholderText()


def _click_scene(qtbot, view, x, y, *, toggle=False):
    point = view.mapFromScene(QPointF(x, y))
    assert view.viewport().rect().contains(point)
    modifier = Qt.KeyboardModifier.ControlModifier if toggle else Qt.KeyboardModifier.NoModifier
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, modifier, pos=point)


def test_ctrl_click_toggles_artwork_and_applies_one_bulk_edit(editor, qtbot):
    dialog, _ = editor
    view = dialog.view
    before = dialog.artwork
    _click_scene(qtbot, view, 133, 56)
    _click_scene(qtbot, view, 208, 88, toggle=True)
    assert dialog.properties.text() == "2 objects selected"
    _click_scene(qtbot, view, 290, 146, toggle=True)
    assert dialog.properties.text() == "2 objects selected"

    _enter_length(qtbot, _panel(dialog).findChild(LengthSpinBox, "symbolBulkStrokeWidth"), "0.25")
    assert dialog.artwork == tuple(replace(shape, width=4) for shape in before)
    assert dialog.undo.isEnabled()
    dialog.undo.click()
    assert dialog.artwork == before
    assert dialog.properties.text() == "2 objects selected"
    _click_scene(qtbot, view, 208, 88, toggle=True)
    assert dialog.properties.text() == "Rectangle properties"
    _click_scene(qtbot, view, 133, 56, toggle=True)
    assert dialog.properties.text() == "Properties"


def test_ctrl_click_combines_pins_and_artwork_without_dragging(editor, qtbot):
    dialog, pin_ids = editor
    view = dialog.view
    endpoints = {pin_id: view.pin_endpoint(pin_id) for pin_id in pin_ids}
    _click_scene(qtbot, view, *endpoints[pin_ids[0]])
    _click_scene(qtbot, view, *endpoints[pin_ids[1]], toggle=True)
    assert dialog.properties.text() == "2 pins selected"

    viewport = view.viewport()
    start = view.mapFromScene(QPointF(133, 56))
    finish = view.mapFromScene(QPointF(170, 122))
    modifier = Qt.KeyboardModifier.ControlModifier
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, modifier, pos=start)
    QApplication.sendEvent(viewport, QMouseEvent(
        QEvent.Type.MouseMove, QPointF(finish), QPointF(viewport.mapToGlobal(finish)),
        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, modifier,
    ))
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, modifier, pos=finish)
    assert dialog.properties.text() == "1 object and 2 pins selected"
    assert not dialog.undo.isEnabled()
    assert {pin_id: view.pin_endpoint(pin_id) for pin_id in pin_ids} == endpoints

    _enter_length(qtbot, _panel(dialog).findChild(LengthSpinBox, "symbolBulkStrokeWidth"), "0.25")
    assert [shape.width for shape in dialog.artwork] == [4, 2]
    assert [dialog.pin_appearance[pin_id].width for pin_id in pin_ids] == [4, 4, 2]
    _click_scene(qtbot, view, *endpoints[pin_ids[0]], toggle=True)
    assert dialog.properties.text() == "1 object and 1 pin selected"
    _click_scene(qtbot, view, 208, 88)
    assert dialog.properties.text() == "Ellipse properties"


def test_box_selected_pin_width_and_length_update_in_separate_undoable_edits(editor, qtbot):
    dialog, pin_ids = editor
    view = dialog.view
    before = dialog.pin_appearance
    endpoints = {pin_id: view.pin_endpoint(pin_id) for pin_id in pin_ids}
    assert set(_marquee(qtbot, view)) == set(pin_ids[:2])
    width = _panel(dialog).findChild(LengthSpinBox, "symbolBulkStrokeWidth")
    length = _panel(dialog).findChild(LengthSpinBox, "symbolBulkLeadLength")
    assert _mixed(width)
    assert length.value_mm() == pytest.approx(20 / SYMBOL_UNITS_PER_MM)
    dialog.grid_settings.set_unit("mil")
    assert _mixed(width) and length.suffix() == " mil"
    assert dialog.pin_appearance == before and not dialog.undo.isEnabled()
    dialog.grid_settings.set_unit("mm")

    _enter_length(qtbot, width, PIN_STROKE_MIN / SYMBOL_UNITS_PER_MM)
    assert all(dialog.pin_appearance[pin_id].width == PIN_STROKE_MIN for pin_id in pin_ids[:2])
    dialog.undo.click()
    width = _panel(dialog).findChild(LengthSpinBox, "symbolBulkStrokeWidth")
    assert _mixed(width) and dialog.pin_appearance == before

    _enter_length(qtbot, width, "0.375")
    for pin_id in pin_ids[:2]:
        assert dialog.pin_appearance[pin_id] == replace(before[pin_id], width=.375 * SYMBOL_UNITS_PER_MM)
        assert view._symbol._leads[pin_id].pen().widthF() == pytest.approx(.375 * SYMBOL_UNITS_PER_MM)
    assert dialog.pin_appearance[pin_ids[2]] == before[pin_ids[2]]
    assert _panel(dialog).findChild(LengthSpinBox, "symbolBulkStrokeWidth").value_mm() == pytest.approx(.375)

    _enter_length(qtbot, _panel(dialog).findChild(LengthSpinBox, "symbolBulkLeadLength"), "2.5")
    assert [view.pin_length(pin_id) for pin_id in pin_ids] == pytest.approx([40, 40, 20])
    assert {pin_id: view.pin_endpoint(pin_id) for pin_id in pin_ids} == endpoints

    dialog.undo.click()
    assert [view.pin_length(pin_id) for pin_id in pin_ids] == pytest.approx([20, 20, 20])
    assert dialog.pin_appearance[pin_ids[0]].width == pytest.approx(6)
    dialog.undo.click()
    assert dialog.pin_appearance == before
    assert dialog.properties.text() == "2 pins selected"
    assert _panel(dialog).findChild(LengthSpinBox, "symbolBulkStrokeWidth").isVisible()
    assert not dialog.undo.isEnabled()
    dialog.redo.click()
    dialog.redo.click()
    assert [view.pin_length(pin_id) for pin_id in pin_ids] == pytest.approx([40, 40, 20])
    assert {pin_id: view.pin_endpoint(pin_id) for pin_id in pin_ids} == endpoints

    reset = _panel(dialog).findChild(QPushButton, "symbolBulkStrokeWidthReset")
    assert reset is not None and reset.isEnabled()
    reset.click()
    for pin_id in pin_ids[:2]:
        assert dialog.pin_appearance[pin_id].width is None
        assert view._symbol._leads[pin_id].pen().widthF() == pytest.approx(view._symbol._lead_width)
    assert dialog.pin_appearance[pin_ids[2]] == before[pin_ids[2]]
    assert [view.pin_length(pin_id) for pin_id in pin_ids] == pytest.approx([40, 40, 20])
    dialog.undo.click()
    assert all(dialog.pin_appearance[pin_id].width == .375 * SYMBOL_UNITS_PER_MM for pin_id in pin_ids[:2])


def test_mixed_pin_and_shape_selection_offers_only_shared_fields(editor, qtbot, monkeypatch):
    dialog, pin_ids = editor
    before_artwork = dialog.artwork
    before_pins = dialog.pin_appearance
    dialog._select_mixed_group((0,), (pin_ids[0],))
    panel = _panel(dialog)
    assert panel.findChild(LengthSpinBox, "symbolBulkLeadLength") is None
    assert panel.findChild(QWidget, "symbolBulkFill") is None
    assert panel.findChild(QWidget, "symbolBulkWidth") is None

    _enter_length(qtbot, panel.findChild(LengthSpinBox, "symbolBulkStrokeWidth"), "0.25")
    assert dialog.artwork[0] == replace(before_artwork[0], width=.25 * SYMBOL_UNITS_PER_MM)
    assert dialog.pin_appearance[pin_ids[0]] == replace(before_pins[pin_ids[0]], width=.25 * SYMBOL_UNITS_PER_MM)
    panel = _panel(dialog)
    monkeypatch.setattr(QColorDialog, "getColor", lambda *_: QColor("#b31452"))
    panel.findChild(QPushButton, "symbolBulkStrokeColor").click()
    assert dialog.artwork[0].stroke == "#b31452"
    assert dialog.pin_appearance[pin_ids[0]].stroke == "#b31452"
    assert dialog.artwork[1] == before_artwork[1]
    assert {pin_id: dialog.pin_appearance[pin_id] for pin_id in pin_ids[1:]} == {
        pin_id: before_pins[pin_id] for pin_id in pin_ids[1:]
    }
    dialog.undo.click()
    assert dialog.artwork[0].stroke == before_artwork[0].stroke
    assert dialog.pin_appearance[pin_ids[0]].stroke == before_pins[pin_ids[0]].stroke

    dialog._select_group((0, 1))
    panel = _panel(dialog)
    fill = panel.findChild(QWidget, "symbolBulkFill")
    width = panel.findChild(LengthSpinBox, "symbolBulkWidth")
    assert fill is not None and width is not None
    qtbot.waitUntil(lambda: fill.isVisible() and width.isVisible())
    assert panel.findChild(LengthSpinBox, "symbolBulkLeadLength") is None

    before_resize = dialog.artwork
    _enter_length(qtbot, width, 5)
    frame_width = dialog.view.symbol_size().width()
    for old, updated in zip(before_resize, dialog.artwork, strict=True):
        anchor, end = updated.points
        assert anchor == old.points[0]
        assert end[1] == old.points[1][1]
        assert (end[0] - anchor[0]) * frame_width == pytest.approx(5 * SYMBOL_UNITS_PER_MM)
    dialog.undo.click()
    assert dialog.artwork == before_resize
