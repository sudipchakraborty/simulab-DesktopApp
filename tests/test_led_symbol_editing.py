"""Exercise the editable stock LED glyph through the native component editor."""

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QGraphicsView, QLineEdit, QListWidget, QPushButton, QToolButton

from simulab_desktop.components import ComponentLibrary
from simulab_desktop.components.artwork import encode_symbol_artwork
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import ComponentItem
from simulab_desktop.ui.component_editor import ComponentEditorPanel
from simulab_desktop.ui.led_symbol_artwork import editable_led_lens


def test_materialized_lens_keeps_the_modeled_led_light(qapp):
    registry = create_registry()
    component = registry.create("led")
    component["properties"]["color"] = "#fa786f"
    lens = editable_led_lens(component["properties"], 160, 140)
    definition = {**registry.get("led"), "pins": [], "symbol": {
        "shape": "rectangle", "width": 160, "height": 140, "bodyColor": "#1d2c3a",
        "replaceModelGlyph": True, "artwork": encode_symbol_artwork(lens),
    }}
    item = ComponentItem(component, definition, None)

    def sample_center(lit):
        item.lit = lit
        image = QImage(160, 140, QImage.Format.Format_RGB32)
        painter = QPainter(image)
        try:
            item.paint(painter, None)
        finally:
            painter.end()
        return image.pixelColor(80, 85)

    assert sample_center(False) == QColor("#585858")
    assert sample_center(True) == QColor("#fa786f")


def test_stock_led_diode_is_selectable_and_its_removal_survives_reload(qtbot, tmp_path):
    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    panel = ComponentEditorPanel(library, compact=True)
    qtbot.addWidget(panel)
    panel.show()
    entry = panel.findChild(QComboBox, "componentDesignEntry")
    entry.setCurrentIndex(entry.findData("led"))
    size = panel.design().width, panel.design().height
    assert panel.design().shape == "none"
    assert size == (128, 78)
    assert [round(pin.edge_position * size[1] / 100, 6) for pin in panel.design().pins] == [49, 49]
    panel.findChild(QLineEdit, "componentDesignName").setText("LED without a diode")

    def edit_diode():
        dialog = panel.findChild(QDialog, "symbolDrawingDialog")
        try:
            view = dialog.findChild(QGraphicsView, "symbolDrawingView")
            drawings = dialog.findChild(QListWidget, "symbolDrawingShapes")
            diode = next(shape for shape in dialog.artwork if shape.kind == "polygon")
            assert diode.channel == "LED"
            drawings.setCurrentRow(drawings.count() - 1)
            width, height = view.symbol_size().toTuple()
            xs, ys = zip(*diode.points, strict=True)
            center = QPointF(sum(xs) * width / len(xs), sum(ys) * height / len(ys))
            qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(center))
            assert drawings.currentRow() == dialog.artwork.index(diode)
            dialog.findChild(QToolButton, "removeSymbolShape").click()
            assert diode not in dialog.artwork
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        finally:
            if dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(0, edit_diode)
    panel.findChild(QPushButton, "editComponentDrawing").click()
    assert panel.design().replace_model_glyph
    assert panel.design().artwork
    assert all(shape.kind != "polygon" for shape in panel.design().artwork)
    panel.findChild(QPushButton, "saveComponentDesign").click()
    reopened = create_registry()
    assert not ComponentLibrary(tmp_path, reopened).load()
    definition = reopened.get("led-without-a-diode")
    assert definition["engineKind"] == "led"
    assert definition["symbol"]["replaceModelGlyph"] is True
    assert definition["symbol"]["artwork"] == encode_symbol_artwork(panel.design().artwork)
    assert {pin["id"] for pin in definition["pins"]} == {"A", "K"}


def test_saved_compact_led_still_indicates_current(qtbot, tmp_path):
    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    panel = ComponentEditorPanel(library, initial_kind="led-blue", compact=True)
    qtbot.addWidget(panel)
    panel.findChild(QLineEdit, "componentDesignName").setText("Compact blue indicator")
    panel.findChild(QPushButton, "saveComponentDesign").click()

    reopened = create_registry()
    assert not ComponentLibrary(tmp_path, reopened).load()
    kind = "compact-blue-indicator"
    component = reopened.create(kind)
    item = ComponentItem(component, reopened.get(kind), None)
    assert item.pins["A"].pos() == QPointF(0, 49)
    assert item.pins["K"].pos() == QPointF(128, 49)

    def sample_center(lit):
        item.lit = lit
        image = QImage(128, 78, QImage.Format.Format_RGB32)
        image.fill(QColor("#202830"))
        painter = QPainter(image)
        try:
            item.paint(painter, None)
        finally:
            painter.end()
        return image.pixelColor(59, 49)

    assert sample_center(False) == QColor("#585858")
    assert sample_center(True) == QColor(component["properties"]["color"])
