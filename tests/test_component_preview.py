"""Exercise preview from real canvas and library selections."""

from PySide6.QtCore import QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QDialog, QGraphicsView, QLabel

from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.sheets import project_sheets
from simulab_desktop.ui.canvas import ComponentItem
from simulab_desktop.ui.component_preview import preview_position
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


def test_canvas_preview_tracks_edits_and_reopens_on_repeat_click(qtbot, tmp_path):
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
    click_position = click_lcd()
    preview = _preview(window)
    assert preview is not None and preview.isVisible() and not preview.isModal()
    assert _symbol(preview).component["id"] == lcd
    _assert_preview_beside(preview, click_position)
    assert window.view.hasFocus()

    edited = {**window.scene.parts[lcd].component, "rotation": 90, "properties": {"leadLength": 35}}
    window._edit_component(edited)
    assert _symbol(preview).rotation() == 90
    assert _image(preview).sceneRect().contains(_image(preview).scene().itemsBoundingRect())

    preview.close()
    assert not preview.isVisible() and window.scene.selected_components() == [lcd]
    click_position = click_lcd()
    assert preview.isVisible() and _symbol(preview).component["id"] == lcd
    _assert_preview_beside(preview, click_position)

    try:
        window._set_theme("light")
        assert _image(preview).backgroundBrush().color() == QColor(canvas_colors()["page"])
    finally:
        window._set_theme("dark")
    window.scene.select_components([lcd, resistor])
    assert not preview.isVisible()
    window.scene.select_components([lcd])
    assert not preview.isVisible()
    click_lcd()
    assert preview.isVisible()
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
