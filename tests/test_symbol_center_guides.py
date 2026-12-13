"""Verify optional center guides and the independent symbol origin marker."""

import pytest
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from simulab_desktop.components import component_definition, make_component_design
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.center_guides import CenterGuideSettings
from simulab_desktop.ui.editor_preferences import EditorPreferences
from simulab_desktop.ui.symbol_drawing_view import SymbolDrawingView


@pytest.fixture
def view_and_preferences(qtbot):
    registry = create_registry()
    model = registry.get("led")
    design = make_component_design("guide-test", "led", model)
    preferences = EditorPreferences()
    view = SymbolDrawingView(registry.create("led"), component_definition(design, model), preferences=preferences)
    qtbot.addWidget(view)
    view.resize(600, 440)
    view.show()
    view.set_artwork((), -1)
    return view, preferences


def _render_foreground(view):
    size = view.symbol_size().toSize()
    image = QImage(size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        view.drawForeground(painter, QRectF(image.rect()))
    finally:
        painter.end()
    return image


def test_hidden_center_guides_leave_no_cross_at_the_old_symbol_position(view_and_preferences):
    view, preferences = view_and_preferences
    assert not preferences.center_guides.visible
    view.set_origin(QPointF(20, 16))
    size = view.symbol_size()
    center_x, center_y = round(size.width() / 2), round(size.height() / 2)

    def check_foreground():
        image = _render_foreground(view)
        assert image.pixelColor(20, 16).alpha() > 0
        assert all(image.pixelColor(x, center_y).alpha() == 0
                   for x in range(round(size.width() * 0.4), round(size.width() * 0.75)))
        assert all(image.pixelColor(center_x, y).alpha() == 0
                   for y in range(round(size.height() * 0.4), round(size.height() * 0.75)))

    check_foreground()
    view.set_artwork((), -1, body_bounds=(1.2, 0.3, 2.2, 1.3))
    assert view.object_at(0).points[0] == (1.2, 0.3)
    check_foreground()


def test_centered_datum_has_dashed_axes_when_center_guides_are_hidden(view_and_preferences):
    view, _ = view_and_preferences
    size = view.symbol_size()
    center = QPointF(size.width() / 2, size.height() / 2)
    view.set_origin(center)
    image = _render_foreground(view)
    x, y = round(center.x()), round(center.y())
    horizontal = [image.pixelColor(column, y).alpha() for column in range(10, x - 8)]
    vertical = [image.pixelColor(x, row).alpha() for row in range(10, y - 8)]
    assert any(horizontal) and not all(horizontal)
    assert any(vertical) and not all(vertical)
    assert image.pixelColor(x, y).alpha() > 0


def test_solid_center_guides_use_configured_width_even_with_origin_centered(view_and_preferences):
    view, preferences = view_and_preferences
    accent = QColor("#c23c24")
    preferences.set_center_guides(CenterGuideSettings(style="solid", width=4, color=accent.name(), visible=True))
    size = view.symbol_size()
    center = QPointF(size.width() / 2, size.height() / 2)
    view.set_origin(center)
    image = _render_foreground(view)
    x, y = round(center.x()), round(center.y())

    assert all(image.pixelColor(column, y) == accent for column in range(20, 75))
    assert all(image.pixelColor(x, row) == accent for row in range(20, 45))
    for column, row, axis in ((25, y, 1), (x, 25, 0)):
        stroke = (image.pixelColor(column + (offset if axis == 0 else 0), row + (offset if axis == 1 else 0))
                  for offset in range(-6, 7))
        assert sum(pixel == accent for pixel in stroke) == 4


def test_open_symbol_view_uses_updated_line_style_and_keeps_separate_datum(view_and_preferences):
    view, preferences = view_and_preferences
    accent = QColor("#177e24")
    view.set_origin(QPointF(36, 28))
    y = round(view.symbol_size().height() / 2)
    samples = range(45, 105)

    preferences.set_center_guides(CenterGuideSettings(style="dotted", width=2, color=accent.name(), visible=True))
    dotted = _render_foreground(view)
    assert 0 < sum(dotted.pixelColor(x, y) == accent for x in samples) < len(samples)

    new_color = QColor("#5038aa")
    preferences.set_center_guides(CenterGuideSettings(style="solid", width=3, color=new_color.name(), visible=True))
    solid = _render_foreground(view)
    assert all(solid.pixelColor(x, y) == new_color for x in samples)
    # Center-guide styling leaves the separately placed datum marker intact.
    marker = QRectF(28, 20, 16, 16).toRect()
    assert dotted.pixelColor(36, 28).alpha() > 0
    assert dotted.copy(marker) == solid.copy(marker)

    preferences.set_center_guides(CenterGuideSettings(style="solid", width=3, color=new_color.name()))
    hidden = _render_foreground(view)
    assert all(hidden.pixelColor(x, y).alpha() == 0 for x in samples)
    assert hidden.copy(marker) == solid.copy(marker)
