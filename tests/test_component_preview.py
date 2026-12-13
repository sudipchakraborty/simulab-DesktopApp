"""Exercise preview from real canvas and library selections."""

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QDialog, QGraphicsView, QLabel, QWidget

from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.sheets import project_sheets
from simulab_desktop.ui.canvas import CircuitScene, ComponentItem
from simulab_desktop.ui.component_preview import ComponentPreviewWindow, preview_position
from simulab_desktop.ui.main_window import MainWindow
from simulab_desktop.ui.theme import canvas_colors


def _show(qtbot, data_dir):
    window = MainWindow(create_registry(), data_dir=data_dir, restore=False)
    qtbot.addWidget(window, before_close_func=lambda app: setattr(app, "dirty", False))
    window.show()
    window.code_window.hide()
    return window


def _preview(window):
    return window.findChild(QDialog, "component-preview")


def _image(dialog):
    return dialog.findChild(QGraphicsView, "component-preview-image")


def _symbol(dialog):
    return next(item for item in _image(dialog).scene().items() if isinstance(item, ComponentItem))


def test_canvas_selection_opens_properties_without_a_floating_preview(qtbot, tmp_path):
    window = _show(qtbot, tmp_path)
    for kind, x in [("lcd1602", 180), ("resistor-470", 600)]:
        window.place_component(kind, x, 240)
    assert not _preview(window).isVisible()
    window.scene.clearSelection()
    window.view.fit_sheet()
    lcd, resistor = [part["id"] for part in window.project["components"]]

    def click_lcd():
        item = window.scene.parts[lcd]
        pos = window.view.mapFromScene(item.mapToScene(QPointF(70, 65)))
        qtbot.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        return window.view.viewport().mapToGlobal(pos)

    window.activateWindow()
    window.view.setFocus()
    qtbot.waitUntil(lambda: QApplication.activeWindow() is window and window.view.hasFocus())
    click_lcd()
    preview = _preview(window)
    assert preview is not None and not preview.isVisible()
    assert window.inspector.component["id"] == lcd
    assert window.view.hasFocus()

    edited = {**window.scene.parts[lcd].component, "rotation": 90, "properties": {"leadLength": 35}}
    window._edit_component(edited)
    assert window.scene.parts[lcd].rotation() == 90
    assert not preview.isVisible() and window.scene.selected_components() == [lcd]
    click_lcd()
    assert not preview.isVisible()
    window.scene.select_components([lcd, resistor])
    assert not preview.isVisible()
    other_sheet = {**project_sheets(window.project)[0], "id": "sheet-2", "name": "Sheet 2"}
    window.commit_project({**window.project, "sheets": [*project_sheets(window.project), other_sheet]})
    window._show_sheet(other_sheet["id"])
    assert window.scene.sheet_id == other_sheet["id"]
    assert not preview.isVisible()


def test_pointer_placement_flips_at_screen_boundaries():
    area = QRect(-1280, 30, 1280, 720)
    size = QSize(260, 280)
    for point in (area.topLeft(), area.topRight(), area.bottomLeft(), area.bottomRight()):
        position = preview_position(point, size, area)
        frame = QRect(position, size)
        assert area.contains(frame)
        assert not frame.contains(point)
    assert preview_position(area.topLeft(), size, area) == area.topLeft() + QPoint(12, 12)
    assert QRect(preview_position(area.bottomRight(), size, area), size).bottomRight() == area.bottomRight() - QPoint(13, 13)


def test_dragging_an_instance_does_not_reveal_preview(qtbot, tmp_path):
    window = _show(qtbot, tmp_path)
    window.place_component("lcd1602", 300, 200)
    window.scene.clearSelection()
    window.view.fit_sheet()
    item = next(iter(window.scene.parts.values()))
    original = item.pos()
    start = window.view.mapFromScene(item.mapToScene(QPointF(70, 65)))
    target = start + QPoint(65, 30)
    viewport = window.view.viewport()
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(viewport, target)
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=target)
    assert item.pos() != original
    assert not _preview(window).isVisible()


def _assert_preview_beside(preview, pointer):
    frame = preview.frameGeometry()
    assert not frame.contains(pointer)
    assert min(abs(frame.left() - pointer.x()), abs(frame.right() - pointer.x())) <= 30
    assert QApplication.screenAt(pointer).availableGeometry().contains(frame)


def test_library_single_click_previews_and_blank_canvas_dismisses(qtbot, tmp_path):
    window = _show(qtbot, tmp_path)
    window.library.search.setText("lcd1604")
    tree = window.library.tree
    row = window.library._rows["lcd1604"]
    position = tree.visualItemRect(row).center()
    tree.setCurrentItem(row)
    assert not _preview(window).isVisible()
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=position)
    preview = _preview(window)
    assert preview is not None and preview.isVisible()
    assert _symbol(preview).component["kind"] == "lcd1604"
    assert preview.findChild(QLabel, "component-preview-name").text() == row.text(0)
    assert not window.project["components"]
    _assert_preview_beside(preview, tree.viewport().mapToGlobal(position))
    try:
        window._set_theme("light")
        assert _image(preview).backgroundBrush().color() == QColor(canvas_colors()["page"])
    finally:
        window._set_theme("dark")
    first_position = preview.pos()
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=position + QPoint(-36, 0))
    assert preview.pos() != first_position
    _assert_preview_beside(preview, tree.viewport().mapToGlobal(position + QPoint(-36, 0)))

    preview.close()
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=position)
    assert preview.isVisible()
    viewport = window.view.viewport()
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=viewport.rect().center())
    assert not preview.isVisible()


def _symbol_bounds(item):
    bounds = item.sceneBoundingRect()
    for child in item.childItems():
        if child.isVisible():
            bounds = bounds.united(child.sceneBoundingRect())
    return bounds


def _rasterize(scene, bounds):
    size = bounds.size().toSize().expandedTo(QSize(1, 1))
    image = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        scene.render(painter, QRectF(QPointF(), image.rect().size()), bounds)
    finally:
        painter.end()
    return image


def test_library_preview_matches_default_canvas_artwork_for_all_catalog_parts(qtbot):
    class SymbolsOnlyScene(CircuitScene):
        def drawBackground(self, painter, rect):
            pass

    registry = create_registry()
    canvas = SymbolsOnlyScene(registry)
    parent = QWidget()
    qtbot.addWidget(parent)
    preview = ComponentPreviewWindow(parent)
    for kind, definition in registry.definitions.items():
        component = registry.create(kind, 0, 0)
        canvas.set_project({**canvas.project, "components": [component]})
        placed = canvas.parts[component["id"]]
        preview.display(component, definition, origin="library", pointer=QPoint())
        displayed = _symbol(preview)
        bounds = _symbol_bounds(placed)
        assert _symbol_bounds(displayed) == bounds, kind
        assert displayed.scene().sceneRect() == bounds.adjusted(-16, -16, 16, 16), kind
        # Library previews show ordinary pin dots that the canvas hides until wiring.
        if displayed.render_kind != "junction":
            for pin in displayed.pins.values():
                pin.hide()
        area = bounds.adjusted(-2, -2, 2, 2)
        assert _rasterize(canvas, area) == _rasterize(displayed.scene(), area), kind


def test_esp32_library_preview_matches_next_placed_reference(qtbot, tmp_path):
    window = _show(qtbot, tmp_path)
    kind = "yd-esp32-s3"
    window.place_component(kind, 120, 110)
    window.library.search.setText("ESP32-S3")
    tree = window.library.tree
    row = window.library._rows[kind]
    visible_row = tree.visualItemRect(row).intersected(tree.viewport().rect())
    qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=visible_row.center())
    preview = _preview(window)
    assert preview.isVisible()
    preview_properties = dict(_symbol(preview).component["properties"])
    window.place_component(kind, 570, 110)
    instance = window.project["components"][-1]
    assert preview_properties == instance["properties"]
    displayed = _symbol(preview)
    placed = window.scene.parts[instance["id"]]
    preview_legend = displayed.captions["legendOffset"]
    assert preview_legend.isVisible() and preview_legend.text() == placed.captions["legendOffset"].text() == "U2"
    assert _symbol_bounds(displayed) == _symbol_bounds(placed).translated(-placed.pos())
