"""Verify larger stock artwork leaves placed and printed pin positions unchanged."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter

from simulab_desktop.components import component_definition, make_component_design
from simulab_desktop.components.artwork import SymbolPrimitive
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.schematic_style import ENLARGED_SYMBOL_SCALE
from simulab_desktop.ui.canvas import CircuitScene, ComponentItem
from simulab_desktop.ui.schematic_export import snapshot_schematic_sheet


@pytest.mark.parametrize(("kind", "anchors", "on_stroke", "off_stroke"), [
    ("short-link", {"1": (0, 20), "2": (64, 20)}, (10, 23), (10, 26)),
    ("voltage-probe", {"P": (45, 54)}, (48, 50), (51, 50)),
    ("test-pin", {"1": (0, 58)}, (8, 61), (8, 64)),
    ("resistor-zigzag", {"1": (0, 20), "2": (84, 20)}, (4, 23), (4, 26)),
    ("resistor-rectangle", {"1": (0, 20), "2": (84, 20)}, (3, 23), (3, 26)),
    ("capacitor-104", {"1": (32, 0), "2": (32, 80)}, (35, 10), (38, 10)),
])
def test_stock_toolbox_ink_is_heavier_in_canvas_preview_and_print(qapp, kind, anchors, on_stroke, off_stroke):
    registry = create_registry()
    component = registry.create(kind)
    scene = CircuitScene(registry, show_grid=False)
    scene.set_project({"components": [component], "wires": []})
    printed = snapshot_schematic_sheet(scene, show_grid=False)
    preview = ComponentItem(component, registry.get(kind), None)

    for item in (scene.parts[component["id"]], printed.parts[component["id"]], preview):
        assert {pin: (graphic.pos().x(), graphic.pos().y()) for pin, graphic in item.pins.items()} == anchors
        assert item.captions["legendOffset"].font().pointSizeF() == pytest.approx(9 * ENLARGED_SYMBOL_SCALE)
        image = QImage(240, 200, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            painter.translate(20, 50)
            item.paint(painter, None)
        finally:
            painter.end()
        assert image.pixelColor(on_stroke[0] + 20, on_stroke[1] + 50).alpha() > 128
        assert image.pixelColor(off_stroke[0] + 20, off_stroke[1] + 50).alpha() == 0


def test_stock_test_point_caption_follows_compact_glyph_in_its_original_rotation_frame(qapp):
    registry = create_registry()
    component = registry.create("test-pin")
    item = ComponentItem(component, registry.get("test-pin"), None)
    bounds = item.boundingRect()

    assert item.transformOriginPoint() == QPointF(87, 64)
    assert item.pins["1"].pos() == QPointF(0, 58)
    assert bounds.right() < 60 and bounds.height() < 45
    pin = item.pins["1"]
    visual_bounds = bounds.united(pin.mapRectToParent(pin.boundingRect()))
    assert item.captions["legendOffset"].sceneBoundingRect().center().x() == pytest.approx(visual_bounds.center().x())


def test_authored_104_keeps_its_artwork_and_caption_size(qapp):
    registry = create_registry()
    definition = registry.get("capacitor-104")
    artwork = SymbolPrimitive("line", ((.2, .4), (.8, .4)), width=3.5)
    draft = replace(make_component_design("capacitor-104", "capacitor", definition), artwork=(artwork,))
    authored = component_definition(draft, registry.get("capacitor"))
    component = registry.create("capacitor-104")
    component["rotation"] = 90
    component["properties"]["flipHorizontal"] = True
    item = ComponentItem(component, authored, None)
    stock = ComponentItem(component, definition, None)

    assert {pin: graphic.scenePos() for pin, graphic in item.pins.items()} == {
        pin: stock.mapToScene(QPointF(*point)) for pin, point in {"1": (32, 0), "2": (32, 80)}.items()
    }
    assert item._artwork == authored["symbol"]["artwork"]
    assert item.captions["legendOffset"].font().pointSizeF() == 9
