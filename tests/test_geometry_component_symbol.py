"""Verify a bodyless symbol can serve as a blank or geometry-based model design."""

from dataclasses import replace

import pytest
from PySide6.QtGui import QColor, QImage, QPainter

from simulab_desktop.components import ComponentLibrary, SymbolPrimitive, component_definition, make_component_design
from simulab_desktop.components.kicad_symbol_export import encode_kicad_symbol
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import ComponentItem


@pytest.mark.parametrize("artwork", [
    (),
    (SymbolPrimitive("rectangle", ((.28, .25), (.72, .75)), stroke="#ad1763", width=3),),
])
def test_geometry_component_without_a_body_retains_automatic_leads(qapp, tmp_path, artwork):
    registry = create_registry()
    model = registry.get("led")
    seed = replace(make_component_design("geometry-led", "led", model), body_bounds=(.08, .15, .92, .85),
                   body_outline_color="#80942b")
    original = ComponentItem(registry.create("led"), component_definition(seed, model), None,
                             schematic_presentation=False)
    original_leads = {key: original.editable_pin_lead(key) for key in original.pins}
    original_labels = {key: item.sceneBoundingRect() for key, item in original.editable_pin_captions()}

    draft = replace(seed, shape="none", body_pin_layout=True, artwork=artwork)
    ComponentLibrary(tmp_path, registry).save(draft)
    reopened_registry = create_registry()
    reopened = ComponentLibrary(tmp_path, reopened_registry)
    assert reopened.load() == []
    assert reopened.designs[draft.kind] == draft
    definition = reopened_registry.get(draft.kind)
    assert definition["engineKind"] == "led"
    placed = ComponentItem(reopened_registry.create(draft.kind), definition, None,
                           schematic_presentation=False)
    assert {key: placed.editable_pin_lead(key) for key in placed.pins} == original_leads
    assert {key: item.sceneBoundingRect() for key, item in placed.editable_pin_captions()} == original_labels

    background = QColor("white")
    image = QImage(placed.width, placed.height, QImage.Format.Format_RGB32)
    image.fill(background)
    painter = QPainter(image)
    try:
        placed.paint(painter, None)
    finally:
        painter.end()
    assert image.pixelColor(round(placed.width / 2), round(placed.height * .15)) == background
    assert image.pixelColor(round(placed.width / 2), round(placed.height / 2)) == background
    outline = image.pixelColor(round(placed.width / 2), round(placed.height / 4))
    assert outline == (QColor("#ad1763") if artwork else background)

    original_pins = [line for line in encode_kicad_symbol(seed, component_definition(seed, model), "Original").splitlines()
                     if line.lstrip().startswith("(pin ")]
    exported = encode_kicad_symbol(draft, definition, "Geometry")
    assert [line for line in exported.splitlines() if line.lstrip().startswith("(pin ")] == original_pins
    assert exported.count("(rectangle ") == len(artwork)
