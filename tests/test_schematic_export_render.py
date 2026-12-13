"""Verify schematic exports preserve the active drawing without editor overlays."""

import re

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap

from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.units import SYMBOL_UNITS_PER_MM
from simulab_desktop.ui.canvas import CircuitScene
from simulab_desktop.ui.schematic_export import export_schematic
from simulab_desktop.ui.schematic_print import _print_drawing
from simulab_desktop.ui.theme import DARK_WHITE_CANVAS, DARK_WHITE_PAGE, canvas_colors, canvas_theme


@pytest.mark.parametrize("theme", ["dark", "light", "contrast", DARK_WHITE_CANVAS, DARK_WHITE_PAGE])
@pytest.mark.parametrize(("file_format", "extension"), [("png", ".png"), ("jpeg", ".jpg"), ("jpeg", ".jpeg")])
def test_raster_export_includes_active_sheet_artwork_on_white(qapp, tmp_path, file_format, extension, theme):
    artwork = QPixmap(40, 30)
    artwork.fill(QColor("red"))
    scene = CircuitScene(create_registry(), image_loader=lambda _asset: artwork)
    scene.set_project({"schemaVersion": "1.4.0", "name": "Export test", "components": [], "wires": [],
                       "sheets": [{"id": "a", "name": "First", "width": 700, "height": 600},
                                  {"id": "b", "name": "Second", "width": 1200, "height": 800}],
                       "images": [{"id": "illustration", "asset": "example.png", "sheetId": "b",
                                   "position": {"x": 1075, "y": 90}, "width": 60, "height": 50}]})
    assert scene.set_sheet("b")
    selected = scene.images["illustration"]
    selected.setSelected(True)
    scene.setSceneRect(QRectF(-8000, -8000, 16000, 16000))

    destination = tmp_path / ("schematic" + extension)
    with canvas_theme(theme):
        editor_colors = canvas_colors().copy()
        export_schematic(scene, destination, file_format)
        assert canvas_colors() == editor_colors

    image = QImage(str(destination))
    assert (image.width(), image.height()) == (1200, 800)
    # Sample between grid lines, allowing minor JPEG compression artifacts.
    assert min(image.pixelColor(110, 110).getRgb()[:3]) >= 248
    fill = image.pixelColor(1102, 116)
    assert fill.red() >= 240 and fill.green() <= 12 and fill.blue() <= 12
    assert scene.selectedItems() == [selected] and scene.sheet_id == "b"


@pytest.mark.parametrize("theme", ["dark", DARK_WHITE_CANVAS, DARK_WHITE_PAGE])
def test_pdf_records_a_white_vector_sheet_with_its_physical_size(qapp, tmp_path, monkeypatch, theme):
    backgrounds = []
    draw_background = CircuitScene.drawBackground

    def observe_background(self, painter, rect):
        colors = canvas_colors()
        backgrounds.append((colors["page"], colors["outside"]))
        draw_background(self, painter, rect)

    monkeypatch.setattr(CircuitScene, "drawBackground", observe_background)
    registry = create_registry()
    scene = CircuitScene(registry)
    scene.set_project({"schemaVersion": "1.4.0", "name": "Vector schematic", "wires": [],
                       "components": [registry.create("resistor", 150, 150)]})

    destination = tmp_path / "drawing.pdf"
    with canvas_theme(theme):
        editor_colors = canvas_colors().copy()
        export_schematic(scene, destination, "pdf")
        assert canvas_colors() == editor_colors
    assert backgrounds and set(backgrounds) == {("#ffffff", "#ffffff")}

    contents = destination.read_bytes()
    assert contents.startswith(b"%PDF-") and contents.rstrip().endswith(b"%%EOF")
    assert b"/Subtype /Image" not in contents
    media_box = re.search(rb"/MediaBox\s*\[\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*\]", contents)
    assert media_box is not None
    bounds = scene.sheet_fit_bounds()
    points_per_unit = 72 / (25.4 * SYMBOL_UNITS_PER_MM)
    expected = (0, 0, bounds.width() * points_per_unit, bounds.height() * points_per_unit)
    assert tuple(map(float, media_box.groups())) == pytest.approx(expected, abs=0.5)


@pytest.mark.parametrize("theme", ["contrast", DARK_WHITE_CANVAS, DARK_WHITE_PAGE])
def test_print_drawing_is_white_in_the_selected_editor_theme(qapp, theme):
    registry = create_registry()
    artwork = QPixmap(40, 30)
    artwork.fill(QColor("red"))
    scene = CircuitScene(registry, image_loader=lambda _asset: artwork)
    scene.set_project({"schemaVersion": "1.4.0", "name": "Print test", "components": [], "wires": [],
                       "images": [{"id": "illustration", "asset": "example.png",
                                   "position": {"x": 150, "y": 160}, "width": 60, "height": 50}]})

    with canvas_theme(theme):
        editor_colors = canvas_colors().copy()
        drawing, bounds = _print_drawing(scene)
        assert canvas_colors() == editor_colors

    image = QImage(bounds.size().toSize(), QImage.Format.Format_RGB32)
    image.fill(QColor("black"))
    painter = QPainter(image)
    try:
        painter.scale(drawing.logicalDpiX() / image.logicalDpiX(), drawing.logicalDpiY() / image.logicalDpiY())
        painter.drawPicture(0, 0, drawing)
    finally:
        painter.end()
    assert image.pixelColor(110, 110) == QColor("white")
    assert image.pixelColor(180, 185) == QColor("red")
