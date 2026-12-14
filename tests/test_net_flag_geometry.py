"""Verify the net flag outline, its wire attachment and its inline label space."""

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter

from simulab_desktop.core.ports import PORT_SCALE_DEFAULT, PORT_SCALE_PROPERTIES
from simulab_desktop.core.registry import create_registry


def _compact_flag(kind):
    flag = create_registry().create(kind)
    flag["properties"].update(dict.fromkeys(PORT_SCALE_PROPERTIES, PORT_SCALE_DEFAULT))
    return flag


@pytest.mark.parametrize(("kind", "left_tip", "right_tip"), [
    ("net-flag-right", False, True),
    ("net-flag-left", True, False),
    ("net-flag-bidirectional", True, True),
])
def test_net_flag_stretches_its_middle_without_moving_its_pin_or_arrow_ends(qapp, kind, left_tip, right_tip):
    from simulab_desktop.ui import port_symbols

    assert port_symbols.port_layout(kind) == (44, 34, 0, 17)
    width = 144
    small = port_symbols.net_flag_text_rect(kind, 44)
    wide = port_symbols.net_flag_text_rect(kind, width)
    assert wide.left() == small.left()
    assert wide.width() - small.width() == width - 44
    assert port_symbols.net_flag_resize_point(kind, width) == QPointF(width - 5, 17)

    component = _compact_flag(kind)
    image = QImage(width, 34, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        port_symbols.paint_port(painter, component, show_caption=False, flag_width=width)
    finally:
        painter.end()
    assert image.pixelColor(1, 17).alpha()
    assert image.pixelColor(65, 8).alpha() and image.pixelColor(65, 26).alpha()
    assert image.pixelColor(139, 17).alpha()
    assert bool(image.pixelColor(7, 8).alpha()) is not left_tip
    assert bool(image.pixelColor(139, 10).alpha()) is not right_tip


def test_net_flag_name_is_painted_inside_the_outline(qapp):
    from simulab_desktop.ui import port_symbols

    flag = _compact_flag("net-flag-bidirectional")
    flag["properties"]["netName"] = "UART_RX"
    width = 144
    text_rect = port_symbols.net_flag_text_rect(flag["kind"], width)
    assert port_symbols.net_flag_font().pixelSize() > 0

    image = QImage(width, 34, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        port_symbols.paint_port(painter, flag, show_caption=True, flag_width=width)
    finally:
        painter.end()

    assert any(image.pixelColor(x, y).alpha()
               for x in range(int(text_rect.left()), int(text_rect.right()))
               for y in range(int(text_rect.top()), int(text_rect.bottom())))
    assert not any(image.pixelColor(x, y).alpha() for x in range(width) for y in range(29, 34))
