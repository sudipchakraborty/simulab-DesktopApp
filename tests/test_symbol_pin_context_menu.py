"""Verify that native pin context commands edit the symbol's drawing geometry."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, QTimer, Qt
from PySide6.QtWidgets import QApplication, QMenu, QPushButton, QToolButton

from simulab_desktop.components import ComponentLibrary, component_definition, make_component_design
from simulab_desktop.components.design import PinAppearance
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.variants import GROUPED_N16R8_KIND
from simulab_desktop.ui.canvas import ComponentItem
from simulab_desktop.ui.component_editor import ComponentEditorPanel
from simulab_desktop.ui.symbol_drawing import SymbolDrawingDialog


class _LocalClipboard:
    """Keep native menu tests isolated from the user's OS clipboard."""

    def __init__(self):
        self._mime = QMimeData()

    def mimeData(self):
        return self._mime

    def setMimeData(self, mime):
        self._mime = mime


@pytest.fixture(autouse=True)
def _local_clipboard(monkeypatch):
    clipboard = _LocalClipboard()
    monkeypatch.setattr(QApplication, "clipboard", lambda: clipboard)


def _open_editor(qtbot, *, appearances=None, lengths=None):
    registry = create_registry()
    model = registry.get(GROUPED_N16R8_KIND)
    design = make_component_design("context-pin-test", GROUPED_N16R8_KIND, model)
    if appearances or lengths:
        design = replace(design, pins=tuple(replace(
            pin, appearance=(appearances or {}).get(pin.pin_id, pin.appearance),
            lead_length=(lengths or {}).get(pin.pin_id, pin.lead_length),
        ) for pin in design.pins))
    definition = component_definition(design, model)
    dialog = SymbolDrawingDialog(registry.create(GROUPED_N16R8_KIND), definition, design.artwork)
    qtbot.addWidget(dialog)
    dialog.showMaximized()
    qtbot.waitExposed(dialog)
    return dialog, definition


def _pin_id(definition, number):
    return next(pin["id"] for pin in definition["pins"] if pin.get("padNumber") == number)


def _lead(dialog, pin_id):
    return dialog.view._symbol.editable_pin_lead(pin_id)


def _context_menu(qtbot, dialog, point, *, name="symbolPinContextMenu"):
    view = dialog.view
    position = view.mapFromScene(point)
    assert view.viewport().rect().contains(position)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.RightButton, pos=position)
    qtbot.waitUntil(lambda: isinstance(QApplication.activePopupWidget(), QMenu))
    menu = QApplication.activePopupWidget()
    assert menu.objectName() == name
    return menu


def _menu_action(menu, name):
    return next(action for action in menu.actions() if action.objectName() == name)


def _choose(qtbot, menu, name):
    action = _menu_action(menu, name)
    assert action.isEnabled()
    qtbot.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
    qtbot.waitUntil(lambda: QApplication.activePopupWidget() is None)


def test_pin_caption_opens_context_menu_and_right_drag_pans(qtbot):
    dialog, definition = _open_editor(qtbot)
    pin_id = _pin_id(definition, "4")
    view = dialog.view
    viewport = view.viewport()
    label = next(item for owner, role, item in view._symbol.editable_pin_caption_parts()
                 if owner == pin_id and role == "name")
    menu = _context_menu(qtbot, dialog, label.sceneBoundingRect().center())
    assert dialog.pin_choice.currentData() == pin_id
    assert dialog.findChild(QToolButton, "symbolToolSelect").isChecked()
    assert {action.objectName() for action in menu.actions() if not action.isSeparator()} == {
        "symbolPinCopy", "symbolPinFlipHorizontal", "symbolPinFlipVertical",
        "symbolPinRotateClockwise", "symbolPinRotateCounterclockwise",
    }
    qtbot.keyClick(menu, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: QApplication.activePopupWidget() is None)

    inner, outer, _ = _lead(dialog, pin_id)
    position = view.mapFromScene((inner + outer) / 2)
    prior_center = view.mapToScene(viewport.rect().center())
    qtbot.mousePress(viewport, Qt.MouseButton.RightButton, pos=position)
    qtbot.mouseRelease(viewport, Qt.MouseButton.RightButton, pos=position + QPoint(25, 18))
    assert QApplication.activePopupWidget() is None
    assert view.mapToScene(viewport.rect().center()).x() < prior_center.x()


@pytest.mark.parametrize(("actions", "expected", "name_offset"), [
    (("symbolPinFlipHorizontal",), (-1, 0), (-3, 5)),
    (("symbolPinRotateClockwise", "symbolPinFlipVertical"), (0, -1), (-5, -3)),
    (("symbolPinRotateClockwise",), (0, 1), (-5, 3)),
    (("symbolPinRotateCounterclockwise",), (0, -1), (5, -3)),
])
def test_context_transforms_rotate_or_flip_around_the_wiring_endpoint(qtbot, actions, expected, name_offset):
    pin_id = _pin_id(create_registry().get(GROUPED_N16R8_KIND), "4")
    original_style = PinAppearance(name_offset=(3, 5))
    dialog, _ = _open_editor(qtbot, appearances={pin_id: original_style})
    baseline = _lead(dialog, pin_id)
    inner, outer, direction = baseline
    assert direction.toTuple() == (1, 0)
    length = dialog.view.pin_length(pin_id)
    assert length > 0
    assert dialog.view.pin_endpoint(pin_id) == outer.toTuple()

    for action in actions:
        _choose(qtbot, _context_menu(qtbot, dialog, outer), action)
        assert dialog.view.pin_endpoint(pin_id) == outer.toTuple()
        assert dialog.view.pin_length(pin_id) == pytest.approx(length)
        pin = dialog.view._symbol.pins[pin_id]
        assert pin.endpoint["pinId"] == pin_id
        assert pin.definition["padNumber"] == "4"

    moved_inner, _, moved_direction = _lead(dialog, pin_id)
    assert moved_direction.toTuple() == expected
    assert dialog.pin_appearance[pin_id] == replace(original_style, direction=expected, name_offset=name_offset)
    assert (moved_inner - outer).toTuple() == pytest.approx(tuple(axis * length for axis in expected))
    transformed = _lead(dialog, pin_id)
    for _ in actions:
        dialog.undo.click()
    assert _lead(dialog, pin_id) == baseline
    assert dialog.pin_appearance[pin_id] == original_style
    for _ in actions:
        dialog.redo.click()
    assert _lead(dialog, pin_id) == transformed


def _new_pin(view, original_ids):
    new_ids = set(view.pin_ids()) - original_ids
    assert len(new_ids) == 1
    pin_id, = new_ids
    assert pin_id.startswith("user-pin-")
    return pin_id


def test_place_pin_starts_a_new_pin_even_when_a_model_terminal_is_selected(qtbot):
    dialog, definition = _open_editor(qtbot)
    view = dialog.view
    view.set_grid_spacing_mm(1.25)
    existing = _pin_id(definition, "4")
    initial_ids = set(view.pin_ids())
    initial_placement = _lead(dialog, existing)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton,
                     pos=view.mapFromScene(initial_placement[1]))
    assert dialog.pin_choice.currentData() == existing

    dialog.findChild(QToolButton, "symbolToolPin").click()
    assert dialog.pin_choice.currentData() == ""
    assert dialog.pin_choice.currentText() == "New Pin"
    target = view.mapFromScene(QPointF(106, 164))
    assert view.viewport().rect().contains(target)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=target)

    added = _new_pin(view, initial_ids)
    assert view.pin_endpoint(added) == pytest.approx((100, 160))
    assert _lead(dialog, existing) == initial_placement
    assert added in view.placed_pin_ids()
    assert dialog.pin_choice.currentData() == ""

    dialog.undo.click()
    assert set(view.pin_ids()) == initial_ids
    assert _lead(dialog, existing) == initial_placement


def test_copy_pin_pastes_a_new_pin_at_the_canvas_context_location(qtbot):
    model = create_registry().get(GROUPED_N16R8_KIND)
    source = _pin_id(model, "4")
    source_style = PinAppearance(stroke="#4a9c27", width=2.5, label_size=11, number="SOURCE",
                                 direction=(0, 1))
    dialog, _ = _open_editor(qtbot, appearances={source: source_style}, lengths={source: 16})
    view = dialog.view
    view.set_grid_spacing_mm(1.25)
    initial_ids = set(view.pin_ids())
    source_geometry = _lead(dialog, source)
    source_label = dialog.pin_labels[source]

    _choose(qtbot, _context_menu(qtbot, dialog, source_geometry[1]), "symbolPinCopy")
    assert not dialog.undo.isEnabled()
    menu = _context_menu(qtbot, dialog, QPointF(146, 203), name="symbolCanvasContextMenu")
    assert _menu_action(menu, "symbolPinPaste").text() == "Paste Pin"
    _choose(qtbot, menu, "symbolPinPaste")

    added = _new_pin(view, initial_ids)
    pasted = dialog.pin_appearance[added]
    assert pasted.stroke == source_style.stroke
    assert pasted.width == source_style.width
    assert pasted.label_size == source_style.label_size
    assert dialog.pin_labels[added] == source_label
    assert view.pin_endpoint(added) == pytest.approx((140, 200))
    assert view.pin_length(added) == pytest.approx(16)
    assert _lead(dialog, added)[2].toTuple() == (0, 1)
    assert _lead(dialog, source) == source_geometry
    assert dialog.pin_appearance[source] == source_style
    assert view._symbol.pins[source].definition["padNumber"] == "4"
    added_definition = view._symbol.pins[added].definition
    assert added_definition["schematicOnly"] is True
    assert "padNumber" not in added_definition
    caption = next(item.text() for pin_id, role, item in view._symbol.editable_pin_caption_parts()
                   if pin_id == added and role == "number")
    assert caption == added_definition["symbolPinNumber"] == "45"
    assert dialog.pin_choice.currentData() == added

    dialog.undo.click()
    assert set(view.pin_ids()) == initial_ids
    assert _lead(dialog, source) == source_geometry
    dialog.redo.click()
    assert view.pin_endpoint(added) == pytest.approx((140, 200))


def test_added_and_rotated_pins_save_with_the_component_on_drawing_close(qtbot, tmp_path):
    registry = create_registry()
    model = registry.get(GROUPED_N16R8_KIND)
    pin_id = _pin_id(model, "40")
    library = ComponentLibrary(tmp_path, registry)
    panel = ComponentEditorPanel(library, initial_kind=GROUPED_N16R8_KIND)
    qtbot.addWidget(panel)
    panel.show()
    transformed = []
    added_ids = []

    def edit_and_close():
        dialog = panel.findChild(SymbolDrawingDialog)
        try:
            qtbot.waitExposed(dialog)
            outer = _lead(dialog, pin_id)[1]
            _choose(qtbot, _context_menu(qtbot, dialog, outer), "symbolPinRotateCounterclockwise")
            transformed.append(_lead(dialog, pin_id))
            view = dialog.view
            initial_ids = set(view.pin_ids())
            view.set_grid_spacing_mm(1.25)
            dialog.findChild(QToolButton, "symbolToolPin").click()
            position = view.mapFromScene(QPointF(106, 164))
            assert view.viewport().rect().contains(position)
            qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=position)
            added_ids.append(_new_pin(view, initial_ids))
            assert dialog.close()
        finally:
            if dialog.isVisible():
                dialog.done(dialog.DialogCode.Rejected)

    QTimer.singleShot(0, edit_and_close)
    panel.findChild(QPushButton, "editComponentDrawing").click()
    assert transformed and transformed[0][2].toTuple() == (0, 1)
    added, = added_ids
    authored_row = panel.pin_table.rowCount() - 1
    panel.pin_table.setCurrentCell(authored_row, 1)
    assert panel.pin_table.item(authored_row, 0).text() == "45"
    assert panel.pin_table.item(authored_row, 2).text() == "Drawn"
    assert not panel.pin_position.isEnabled()
    reopened_registry = create_registry()
    reopened = ComponentLibrary(tmp_path, reopened_registry)
    assert reopened.load() == []
    saved = reopened.designs[GROUPED_N16R8_KIND]
    assert next(pin.appearance.direction for pin in saved.pins if pin.pin_id == pin_id) == (0, 1)
    assert any(pin.pin_id == added for pin in saved.pins)
    definition = reopened_registry.get(saved.kind)
    assert next(pin for pin in definition["pins"] if pin["id"] == added)["schematicOnly"] is True
    placed = ComponentItem(reopened_registry.create(saved.kind), definition, None)
    assert placed.editable_pin_lead(pin_id) == transformed[0]
    assert placed.editable_pin_lead(added)[1].toTuple() == pytest.approx((100, 160))
    original_pads = {pin["id"]: pin["padNumber"] for pin in model["pins"] if "padNumber" in pin}
    assert {pin["id"]: pin["padNumber"] for pin in definition["pins"] if "padNumber" in pin} == original_pads
