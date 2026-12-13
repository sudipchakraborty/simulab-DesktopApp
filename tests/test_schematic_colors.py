"""Verify schematic color settings, contrast, and rendering of selected artwork."""

import json

from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QColorDialog, QDialog, QDialogButtonBox, QLineEdit, QPushButton, QStyle, QStyleOptionGraphicsItem
import pytest

from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import CircuitScene, WireItem
from simulab_desktop.ui.editor_preferences import editor_preferences
from simulab_desktop.ui.main_window import MainWindow
from simulab_desktop.ui.schematic_colors import SchematicColorProfile, SchematicColorsDialog, schematic_symbol_role
from simulab_desktop.ui.schematic_images import SchematicImageItem
from simulab_desktop.ui.theme import canvas_colors, canvas_stroke, schematic_selection_color


def _paint_item(item):
    bounds = item.boundingRect().toAlignedRect().adjusted(-2, -2, 2, 2)
    image = QImage(bounds.size() * 2, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    option = QStyleOptionGraphicsItem()
    if item.isSelected():
        option.state |= QStyle.StateFlag.State_Selected
    try:
        painter.scale(2, 2)
        painter.translate(-bounds.topLeft())
        item.paint(painter, option)
    finally:
        painter.end()
    return image


def _assert_recolored_artwork(regular, selected):
    assert selected != regular
    assert selected.convertToFormat(QImage.Format.Format_Alpha8) == regular.convertToFormat(QImage.Format.Format_Alpha8)


def _assert_selection_ink(image):
    ink = bytes(schematic_selection_color().getRgb())
    assert ink in bytes(image.convertToFormat(QImage.Format.Format_RGBA8888).constBits())


@pytest.mark.parametrize(("kind", "role"), (
    ("switch", "symbols"),
    ("switch-spdt", "symbols"),
    ("relay", "symbols"),
    ("arm-6dof", "symbols"),
    ("terminal-2", "ports"),
    ("net-flag-right", "ports"),
    ("uno", "integrated"),
    ("cd4094", "integrated"),
    ("rs485-module", "integrated"),
    ("bc548", "semiconductors"),
    ("power-vcc", "power"),
))
def test_stock_components_use_their_schematic_color_controls(kind, role):
    assert schematic_symbol_role(kind, create_registry().get(kind)) == role


def test_custom_integrated_part_can_use_a_designator_prefix_to_select_its_color():
    registry = create_registry()
    registry.register("custom-controller", {"category": "Special Purpose", "designatorPrefix": "U", "pins": []})
    assert schematic_symbol_role("custom-controller", registry.get("custom-controller")) == "integrated"


def test_profile_normalizes_saved_colors_and_adapts_to_dark_paper():
    profile = SchematicColorProfile({"ports": "#112233", "symbols": "invalid", "unexpected": "#127654"})
    assert profile.settings()["ports"] == "#112233"
    assert profile.settings()["symbols"] == SchematicColorProfile().settings()["symbols"]
    assert "unexpected" not in profile.settings()
    assert profile.color("ports", "#ffffff") == QColor("#112233")
    assert profile.color("ports", "#17232e").lightness() > QColor("#112233").lightness()
    assert profile.color("symbols", "#ffffff").red() > profile.color("symbols", "#ffffff").blue()


def test_profile_wire_color_yields_to_explicit_wire_color(qapp):
    prefs = editor_preferences()
    previous = prefs.schematic_colors.settings()
    scene = CircuitScene(create_registry())
    endpoint = {"componentId": "test", "pinId": "1"}
    wire = {"id": "wire", "from": endpoint, "to": endpoint}
    try:
        prefs.set_schematic_colors({"wires": "#176143"})
        default = WireItem({**wire, "color": "#5bbfa8"}, scene)
        custom = WireItem({**wire, "color": "#e884aa"}, scene)
        assert default.pen().color() == prefs.schematic_colors.color("wires", canvas_colors()["page"])
        assert custom.pen().color() == canvas_stroke("#e884aa")
        prefs.set_schematic_colors({"wires": "#aa4103"})
        default.refresh_theme()
        custom.refresh_theme()
        assert default.pen().color() == prefs.schematic_colors.color("wires", canvas_colors()["page"])
        assert custom.pen().color() == canvas_stroke("#e884aa")
    finally:
        prefs.set_schematic_colors(previous)


@pytest.mark.parametrize("kind", (
    "power-ground", "net-flag-right", "resistor", "led", "relay-spst-12v", "max485", "rgb-led-common-cathode", "junction",
))
def test_selection_recolors_symbol_artwork_where_it_already_draws(qapp, kind):
    registry = create_registry()
    scene = CircuitScene(registry)
    component = registry.create(kind, 120, 100)
    scene.set_project({**scene.project, "components": [component]})
    part = scene.parts[component["id"]]
    artwork = part.pins["J"] if kind == "junction" else part
    regular = _paint_item(artwork)
    visible_captions = [caption for caption in part.captions.values() if caption.isVisible()]
    initial_caption_colors = [caption.brush().color() for caption in visible_captions]
    initial_lead_colors = [lead.pen().color() for lead in part._leads.values()]

    scene.select_components([component["id"]])
    assert scene.selected_components() == [component["id"]]
    selected = _paint_item(artwork)
    _assert_recolored_artwork(regular, selected)
    _assert_selection_ink(selected)
    assert all(caption.brush().color() == schematic_selection_color() for caption in visible_captions)
    assert all(lead.pen().color() == schematic_selection_color() for lead in part._leads.values())
    if part.flag_resize_handle is not None:
        assert part.flag_resize_handle.isVisible()

    scene.clearSelection()
    assert _paint_item(artwork) == regular
    assert [caption.brush().color() for caption in visible_captions] == initial_caption_colors
    assert [lead.pen().color() for lead in part._leads.values()] == initial_lead_colors
    if part.flag_resize_handle is not None:
        assert not part.flag_resize_handle.isVisible()
    assert scene.project["components"] == [component]


def test_selected_bent_wire_has_only_its_normal_stroke_geometry(qapp):
    scene = CircuitScene(create_registry())
    endpoint = {"componentId": "test", "pinId": "1"}
    wire_data = {"id": "wire", "from": endpoint, "to": endpoint, "color": "#a15879", "strokeWidth": 2.5}
    wire = WireItem(wire_data, scene)
    path = QPainterPath(QPointF(6, 6))
    path.lineTo(6, 34)
    path.lineTo(50, 34)
    wire.setPath(path)
    scene.addItem(wire)
    regular = _paint_item(wire)

    wire.setSelected(True)
    selected = _paint_item(wire)
    _assert_recolored_artwork(regular, selected)
    _assert_selection_ink(selected)
    assert wire.wire == wire_data
    wire.setSelected(False)
    assert _paint_item(wire) == regular


def test_selected_image_tints_its_pixels_and_preserves_transparency(qapp):
    image = QImage(30, 20, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        painter.fillRect(QRect(4, 4, 8, 12), QColor(20, 70, 150, 255))
        painter.fillRect(QRect(13, 4, 8, 12), QColor(36, 144, 170, 100))
    finally:
        painter.end()
    scene = CircuitScene(create_registry())
    artwork = QPixmap.fromImage(image)
    placement = {"id": "image", "asset": "image.png", "width": 30, "height": 20, "position": {"x": 120, "y": 80}}
    item = SchematicImageItem(placement, artwork, lambda: None)
    scene.addItem(item)
    regular = _paint_item(item)

    item.setSelected(True)
    _assert_recolored_artwork(regular, _paint_item(item))
    assert item.pixmap().cacheKey() == artwork.cacheKey()
    assert item.pixmap().toImage().pixelColor(15, 7) == image.pixelColor(15, 7)
    item.setSelected(False)
    assert _paint_item(item) == regular


def _color_swatch(dialog, role):
    swatch = dialog.findChild(QPushButton, f"schematicColor-{role}")
    assert swatch is not None
    return swatch


def _swatch_ink(swatch):
    image = swatch.icon().pixmap(swatch.iconSize()).toImage()
    assert not image.isNull()
    return image.pixelColor(image.rect().center())


def test_schematic_color_swatches_keep_picker_changes_in_a_draft(qtbot, monkeypatch):
    profile = SchematicColorProfile({"labels": "#315a9e"})
    dialog = SchematicColorsDialog(profile)
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.findChildren(QLineEdit)
    for role, color in profile.settings().items():
        swatch = _color_swatch(dialog, role)
        assert not swatch.text()
        assert _swatch_ink(swatch) == QColor(color)

    original = QColor("#315a9e")
    picked = QColor("#aa5062")
    choices = iter([QColor(), picked])
    calls = []

    def choose_color(current, owner, title):
        calls.append((QColor(current), owner, title))
        return next(choices)

    monkeypatch.setattr(QColorDialog, "getColor", choose_color)
    labels = _color_swatch(dialog, "labels")
    qtbot.mouseClick(labels, Qt.MouseButton.LeftButton)
    assert calls[-1] == (original, dialog, "Labels and values")
    assert _swatch_ink(labels) == original
    qtbot.mouseClick(labels, Qt.MouseButton.LeftButton)
    assert _swatch_ink(labels) == picked
    assert dialog.profile.settings() == profile.settings()

    buttons = dialog.findChild(QDialogButtonBox)
    qtbot.mouseClick(buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults), Qt.MouseButton.LeftButton)
    assert _swatch_ink(labels) == QColor(SchematicColorProfile().settings()["labels"])
    qtbot.mouseClick(buttons.button(QDialogButtonBox.StandardButton.Cancel), Qt.MouseButton.LeftButton)
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert dialog.profile.settings()["labels"] == original.name()


def test_edit_menu_saves_color_picked_from_a_schematic_swatch(qtbot, monkeypatch, tmp_path):
    from simulab_desktop.ui import main_window

    class PickAndAcceptDialog(SchematicColorsDialog):
        def exec(self):
            _color_swatch(self, "labels").click()
            self.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
            return self.result()

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    monkeypatch.setattr(QColorDialog, "getColor", lambda *_args: QColor("#315a9e"))
    monkeypatch.setattr(main_window, "SchematicColorsDialog", PickAndAcceptDialog)
    edit = next(action.menu() for action in window.menuBar().actions() if action.text() == "&Edit")
    action = next(action for action in edit.actions() if action.text() == "Schematic colors…")
    try:
        action.trigger()
        stored = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
        assert stored["schematicColors"]["labels"] == "#315a9e"
    finally:
        editor_preferences().set_schematic_colors(None)
