"""Exercise saved font families in native symbol artwork and terminal captions."""

from dataclasses import replace
from math import ceil

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QFontDatabase, QImage, QPainter
from PySide6.QtWidgets import QFontComboBox, QScrollArea, QStyleOptionGraphicsItem, QToolButton

from simulab_desktop.components import ComponentLibrary, make_component_design
from simulab_desktop.components.artwork import SymbolPrimitive
from simulab_desktop.components.design import PinAppearance, component_definition
from simulab_desktop.components.kicad_symbol_export import encode_kicad_symbol
from simulab_desktop.components.kicad_symbols import KiCadSymbolLibrary
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.variants import GROUPED_N16R8_KIND
from simulab_desktop.ui.canvas import ComponentItem
from simulab_desktop.ui.symbol_artwork import symbol_artwork_path
from simulab_desktop.ui.symbol_drawing import SymbolDrawingDialog
from simulab_desktop.ui.symbol_font_family import SymbolFontFamilyControl


def test_symbol_fonts_reopen_in_the_normal_component_renderer(qapp, tmp_path):
    name_family, number_family = "Georgia", "Courier New"
    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    model = library.authoring_models[GROUPED_N16R8_KIND]
    design = make_component_design("styled-controller", GROUPED_N16R8_KIND, model)
    terminal = next(pin["id"] for pin in model["pins"] if pin.get("padNumber") == "44")
    pin_style = PinAppearance(name_font_family=name_family, number_font_family=number_family)
    text = SymbolPrimitive("text", ((.4, .2), (.65, .35)), text="Wi Ri", font_family=name_family)
    design = replace(design, artwork=(text,), pins=tuple(
        replace(pin, appearance=pin_style) if pin.pin_id == terminal else pin for pin in design.pins
    ))
    library.save(design)

    reopened_registry = create_registry()
    reopened = ComponentLibrary(tmp_path, reopened_registry)
    assert reopened.load() == []
    assert reopened.designs[design.kind].artwork == (text,)
    definition = reopened_registry.get(design.kind)
    part = reopened_registry.create(design.kind)
    part["properties"]["showPinLabels"] = True
    item = ComponentItem(part, definition, None)
    captions = {role: label for owner, role, label in item.editable_pin_caption_parts() if owner == terminal}
    assert captions["name"].font().family() == name_family
    assert captions["number"].font().family() == number_family
    assert item.pins[terminal].definition["padNumber"] == "44"

    drawing = definition["symbol"]["artwork"][0]
    assert drawing["font_family"] == name_family
    if {name_family, number_family} <= set(QFontDatabase.families()):
        bounds = QRectF(0, 0, 400, 300)
        actual = symbol_artwork_path(bounds, drawing)
        alternate = symbol_artwork_path(bounds, {**drawing, "font_family": number_family})
        assert not actual.isEmpty()
        assert actual != alternate


def test_custom_pin_number_renders_as_a_smooth_outline_at_high_zoom(qapp):
    registry = create_registry()
    model = registry.get(GROUPED_N16R8_KIND)
    design = make_component_design("smooth-caption", GROUPED_N16R8_KIND, model)
    terminal = next(pin["id"] for pin in model["pins"] if pin.get("padNumber") == "44")
    style = PinAppearance(number="89", number_font_family="Courier New", number_size=8.5,
                          name_font_family="Georgia", name_offset=(6, 0))
    design = replace(design, pins=tuple(replace(pin, appearance=style) if pin.pin_id == terminal else pin
                                       for pin in design.pins))
    part = registry.create(GROUPED_N16R8_KIND)
    part["properties"]["showPinLabels"] = True
    item = ComponentItem(part, component_definition(design, model), None, split_pin_captions=True)
    captions = {role: label for owner, role, label in item.editable_pin_caption_parts() if owner == terminal}
    number = captions["number"]
    assert number.text() == "89"
    assert number.font().family() == "Courier New"
    assert number.font().pointSizeF() == 8.5
    assert captions["name"].font().family() == "Georgia"
    assert item.pins[terminal].definition["padNumber"] == "44"

    outlines = []

    class OutlinePainter(QPainter):
        def drawPath(self, path):
            outlines.append(path)
            super().drawPath(path)

        def fillPath(self, path, brush):
            outlines.append(path)
            super().fillPath(path, brush)

    zoom = 16
    bounds = number.boundingRect().adjusted(-2, -2, 2, 2)
    image = QImage(ceil(bounds.width() * zoom), ceil(bounds.height() * zoom), QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = OutlinePainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(zoom, zoom)
        painter.translate(-bounds.left(), -bounds.top())
        number.paint(painter, QStyleOptionGraphicsItem())
    finally:
        painter.end()

    assert any(not path.isEmpty() for path in outlines)
    alpha = {image.pixelColor(x, y).alpha() for y in range(image.height()) for x in range(image.width())}
    assert {0, 255} <= alpha
    assert any(0 < value < 255 for value in alpha)


def test_drawing_font_picker_commits_a_choice_and_restores_default(qtbot):
    if len(QFontDatabase.families()) < 2:
        pytest.skip("The Qt platform does not expose a choice of installed fonts.")
    registry = create_registry()
    definition = registry.get(GROUPED_N16R8_KIND)
    text = SymbolPrimitive("text", ((.4, .2), (.65, .35)), text="Legend")
    dialog = SymbolDrawingDialog(registry.create(GROUPED_N16R8_KIND), definition, (text,), initial_object=0)
    qtbot.addWidget(dialog)
    dialog.show()
    control = dialog.findChild(SymbolFontFamilyControl, "symbolShapeFontFamily")
    assert control.isVisible()
    scroll = control.parentWidget().findChild(QScrollArea)
    assert scroll is not None and not scroll.isAncestorOf(control)
    combo = control.findChild(QFontComboBox)
    combo.setCurrentIndex(0)
    with qtbot.waitSignal(control.family_changed) as edited:
        qtbot.keyClick(combo, Qt.Key.Key_Down)
    family = edited.args[0]
    assert family == combo.currentFont().family()
    assert dialog.artwork[0].font_family == family
    with qtbot.assertNotEmitted(control.family_changed):
        control.set_family(family)
    with qtbot.waitSignal(control.family_changed) as reset:
        qtbot.mouseClick(control.findChild(QToolButton), Qt.MouseButton.LeftButton)
    assert reset.args == [""]
    assert dialog.artwork[0] == text
    dialog.undo.click()
    assert dialog.artwork[0].font_family == family


def test_terminal_fonts_are_directly_accessible_and_update_their_captions(qtbot):
    if len(QFontDatabase.families()) < 2:
        pytest.skip("The Qt platform does not expose a choice of installed fonts.")
    registry = create_registry()
    definition = registry.get(GROUPED_N16R8_KIND)
    pin_id = next(pin["id"] for pin in definition["pins"] if pin.get("padNumber") == "44")
    dialog = SymbolDrawingDialog(registry.create(GROUPED_N16R8_KIND), definition, ())
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog.pin_choice.setCurrentIndex(dialog.pin_choice.findData(pin_id))
    terminal = dialog.terminal_properties
    scroll = terminal.findChild(QScrollArea)
    scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())

    families = {}
    for role in ("name", "number"):
        control = terminal.findChild(SymbolFontFamilyControl, f"symbolPin{role.title()}FontFamily")
        assert control.visibleRegion().contains(control.rect().center())
        assert not scroll.isAncestorOf(control)
        combo = control.findChild(QFontComboBox)
        combo.setCurrentIndex(0 if role == "name" else 1)
        with qtbot.waitSignal(control.family_changed) as edited:
            qtbot.keyClick(combo, Qt.Key.Key_Down)
        families[role] = edited.args[0]

    appearance = dialog.pin_appearance[pin_id]
    assert (appearance.name_font_family, appearance.number_font_family) == (families["name"], families["number"])
    assert {role: label.font().family() for owner, role, label in dialog.view._symbol.editable_pin_caption_parts()
            if owner == pin_id} == families


def test_drawn_font_family_round_trips_through_kicad(tmp_path):
    model = create_registry().get("led")
    text = SymbolPrimitive("text", ((.2, .1), (.7, .3)), text="Indicator", font_family="Arial Black")
    design = replace(make_component_design("text-marker", "led", model), artwork=(text,))
    path = tmp_path / "text-marker.kicad_sym"
    path.write_text(encode_kicad_symbol(design, component_definition(design, model), design.kind), encoding="utf-8")
    entry = KiCadSymbolLibrary.load(path).symbol(design.kind)
    imported = next(shape for shape in entry.artwork if shape.kind == "text")
    assert (imported.text, imported.font_family) == (text.text, text.font_family)
