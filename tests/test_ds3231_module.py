"""Check board-scale artwork and physical canvas terminals for the ZS-042."""

import pytest

from simulab_desktop.components.artwork import decode_symbol_artwork
from simulab_desktop.components.design import SYMBOL_UNITS_PER_MM
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import ComponentItem


def test_module_artwork_and_terminal_geometry(qtbot):
    registry = create_registry()
    assert registry.get("ds3231")["name"] == "DS3231 RTC"
    kind = "ds3231-module"
    definition = registry.get(kind)
    assert definition["name"] == "DS3231 Module"
    assert definition["engineKind"] == "ds3231"
    style = definition["symbol"]
    assert style["shape"] == "none"

    artwork = decode_symbol_artwork(style["artwork"])
    body = artwork[0]
    assert body.kind == "polygon"
    x, y = zip(*body.points)
    assert (max(x) - min(x)) * style["width"] / SYMBOL_UNITS_PER_MM == pytest.approx(38)
    assert (max(y) - min(y)) * style["height"] / SYMBOL_UNITS_PER_MM == pytest.approx(22)
    assert [shape.text for shape in artwork if shape.kind == "text"][:2] == ["DS3231SN", "AT24C32"]

    item = ComponentItem(registry.create(kind), definition, None)
    assert (item.width, item.height) == (44 * SYMBOL_UNITS_PER_MM, 22 * SYMBOL_UNITS_PER_MM)
    assert tuple(item.pins) == ("32K", "SQW", "SCL", "SDA", "VCC", "GND", "SCL2", "SDA2", "VCC2", "GND2")
    assert item.pins["32K"].pos().x() == 0
    assert 6 * SYMBOL_UNITS_PER_MM < item.pins["SCL2"].pos().x() < item.width
    for upper, lower in (("32K", "SQW"), ("VCC", "GND"), ("SCL2", "SDA2")):
        pitch = (item.pins[lower].pos().y() - item.pins[upper].pos().y()) / SYMBOL_UNITS_PER_MM
        assert pitch == pytest.approx(2.54)
