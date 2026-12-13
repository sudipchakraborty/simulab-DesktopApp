"""Verify the defaults used for new geometry and pin placements."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QDoubleSpinBox, QToolButton

from simulab_desktop.components import SYMBOL_UNITS_PER_MM, SymbolPrimitive, component_definition, make_component_design
from simulab_desktop.components.design import PinAppearance
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.variants import GROUPED_N16R8_KIND
from simulab_desktop.ui.editor_grid import EditorGridSettings
from simulab_desktop.ui.editor_preferences import EditorPreferences
from simulab_desktop.ui.symbol_drawing import SymbolDrawingDialog


def _open_editor(qtbot, registry, model, design):
    grid = EditorGridSettings(preferences=EditorPreferences(), schematic=True)
    definition = component_definition(design, model)
    dialog = SymbolDrawingDialog(registry.create(design.model), definition, design.artwork, grid_settings=grid)
    qtbot.addWidget(dialog)
    dialog.resize(1120, 740)
    dialog.show()
    qtbot.waitExposed(dialog)
    return dialog


def _select_tool(dialog, tool):
    dialog.findChild(QToolButton, f"symbolTool{tool}").click()


@pytest.mark.parametrize(("tool", "kind"), [("Line", "line"), ("Rectangle", "rectangle")])
def test_new_geometry_uses_the_drafting_stroke_defaults(qtbot, tool, kind):
    registry = create_registry()
    model = registry.get("led")
    old = SymbolPrimitive("line", ((.12, .15), (.25, .15)), stroke="#156ac0", width=3)
    design = replace(make_component_design("drafting-defaults", "led", model), artwork=(old,))
    dialog = _open_editor(qtbot, registry, model, design)
    _select_tool(dialog, tool)
    view = dialog.view
    size = view.symbol_size()
    start, end = (view.mapFromScene(QPointF(x * size.width(), y * size.height()))
                  for x, y in ((.3, .3), (.7, .7)))
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(view.viewport(), end)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)

    saved, created = dialog.artwork
    assert saved == old
    assert (created.kind, created.stroke, created.width) == (kind, "#a00000", 1)
    assert dialog.findChild(QDoubleSpinBox, "symbolShapeStrokeWidth").value_mm() == pytest.approx(1 / SYMBOL_UNITS_PER_MM)
    dialog.undo.click()
    assert dialog.artwork == (old,)


@pytest.mark.parametrize("edited", (False, True), ids=("new-defaults", "explicit-presentation"))
def test_place_pin_fills_unset_defaults_and_preserves_authored_values(qtbot, edited):
    registry = create_registry()
    model = registry.get(GROUPED_N16R8_KIND)
    design = make_component_design("pin-placement-defaults", GROUPED_N16R8_KIND, model)
    pin_id = next(pin["id"] for pin in model["pins"] if pin.get("padNumber") == "4")
    authored = PinAppearance(placed=False)
    if edited:
        authored = replace(authored, name_font_family="Consolas", label_size=10,
                           number_font_family="Tahoma", number_size=12, text_color="#153060")
    authored_length = 30 if edited else None
    pins = tuple(replace(pin, appearance=authored, lead_length=authored_length)
                 if pin.pin_id == pin_id else pin for pin in design.pins)
    dialog = _open_editor(qtbot, registry, model, replace(design, pins=pins))
    view = dialog.view
    original_endpoint = view.pin_endpoint(pin_id)
    assert dialog.pin_appearance[pin_id] == authored
    _select_tool(dialog, "Pin")
    dialog.pin_choice.setCurrentIndex(dialog.pin_choice.findData(pin_id))
    expected_name_size = authored.label_size if edited else .08 * 72
    expected_number_size = authored.number_size if edited else 14
    expected_length = authored_length if edited else .1969 * 25.4 * SYMBOL_UNITS_PER_MM
    assert dialog.findChild(QDoubleSpinBox, "symbolPinNameSize").value() == pytest.approx(expected_name_size)
    assert dialog.findChild(QDoubleSpinBox, "symbolPinNumberSize").value() == pytest.approx(expected_number_size)
    assert dialog.pin_length.value_mm() == pytest.approx(expected_length / SYMBOL_UNITS_PER_MM)
    destination = view.mapFromScene(QPointF(120, 120))
    assert view.viewport().rect().contains(destination)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=destination)

    appearance = dialog.pin_appearance[pin_id]
    assert appearance.placed is not False
    if edited:
        assert appearance == replace(authored, placed=appearance.placed)
    else:
        assert appearance.name_font_family == "Arial"
        assert appearance.number_font_family == "Arial"
        assert appearance.label_size == pytest.approx(expected_name_size)
        assert appearance.number_size == expected_number_size
        assert appearance.text_color == "#000000"
    assert view.pin_length(pin_id) == pytest.approx(expected_length)
    pin_item = view._symbol.pins[pin_id]
    assert pin_item.endpoint["pinId"] == pin_id
    assert pin_item.definition["padNumber"] == "4"
    assert view.pin_endpoint(pin_id) != original_endpoint
    captions = {role: item for owner, role, item in view._symbol.editable_pin_caption_parts() if owner == pin_id}
    for role, size in (("name", expected_name_size), ("number", expected_number_size)):
        item = captions[role]
        assert item.font().pointSizeF() == pytest.approx(size)
        assert item.font().family() == getattr(appearance, f"{role}_font_family")
        assert item.brush().color().name() == appearance.text_color

    dialog.undo.click()
    assert dialog.pin_appearance[pin_id] == authored
    assert view.pin_endpoint(pin_id) == original_endpoint
    assert dialog.pin_lengths.get(pin_id) == authored_length
