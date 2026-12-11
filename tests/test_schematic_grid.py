"""Verify schematic grid rendering, profile settings and page-only color."""

from copy import deepcopy

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import CircuitScene, CircuitView
from simulab_desktop.ui.main_window import MainWindow
from simulab_desktop.ui.theme import apply_theme, canvas_colors


def _image(width=100, height=100):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    return image


def test_schematic_grid_draws_dots_or_lines_at_the_selected_spacing():
    from simulab_desktop.ui.schematic_grid import SchematicGridSettings, paint_schematic_grid

    for style in ("dots", "lines"):
        image = _image()
        painter = QPainter(image)
        try:
            paint_schematic_grid(painter, QRectF(14, 14, 72, 72), QColor("black"),
                                 SchematicGridSettings(style=style, spacing=10))
        finally:
            painter.end()
        assert image.pixelColor(20, 30) == QColor("black")
        assert image.pixelColor(30, 30) == QColor("black")
        assert (image.pixelColor(30, 35) == QColor("black")) == (style == "lines")
        assert image.pixelColor(10, 30) == QColor("white")
        assert image.pixelColor(30, 90) == QColor("white")
        assert image.pixelColor(25, 35) == QColor("white")


def test_view_grid_choices_and_dark_white_page_restore_from_profile(qtbot, qapp, tmp_path):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    dark_widgets = qapp.palette()
    dark_surround = QColor(canvas_colors()["outside"])
    original = deepcopy(window.project)
    try:
        next(action for action in window.grid_style_group.actions() if action.data() == "lines").trigger()
        next(action for action in window.grid_spacing_group.actions() if action.data() == 40).trigger()
        window.theme_actions["dark-white-page"].trigger()
        assert qapp.palette() == dark_widgets
        assert window.project == original and not window.dirty
        assert window.scene.schematic_grid.style == "lines"
        assert window.scene.schematic_grid.spacing == 40
        image = _image()
        painter = QPainter(image)
        try:
            painter.translate(50, 50)
            window.scene.drawBackground(painter, QRectF(-50, -50, 100, 100))
        finally:
            painter.end()
        assert image.pixelColor(10, 10) == dark_surround
        assert image.pixelColor(58, 58) == QColor("white")
        assert image.pixelColor(90, 58) == QColor(canvas_colors()["grid"])
        window.close()

        restored = MainWindow(registry, data_dir=tmp_path, restore=True)
        qtbot.addWidget(restored)
        try:
            assert restored.theme_actions["dark-white-page"].isChecked()
            assert restored.grid_style_group.checkedAction().data() == "lines"
            assert restored.grid_spacing_group.checkedAction().data() == 40
            assert QColor(canvas_colors()["outside"]) == dark_surround
            assert canvas_colors()["page"] == "#ffffff"
        finally:
            restored.close()
    finally:
        window.close()
        apply_theme(qapp)


def _move_drag_pointer(view, position):
    viewport = view.viewport()
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(position), QPointF(viewport.mapToGlobal(position)),
                        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)


def test_component_drag_snaps_live_to_active_grid_and_saves_one_edit(qtbot, tmp_path):
    window = MainWindow(create_registry(), data_dir=tmp_path / "profile", restore=False)
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    with qtbot.waitExposed(window):
        window.show()
    window.code_window.hide()
    view = window.view
    view.resetTransform()
    view.centerOn(340, 230)
    original = QPointF(113, 107)
    window.place_component("resistor", original.x(), original.y())
    part, = window.scene.parts.values()
    identifier = part.component["id"]
    attempted_offset = QPointF(43, 29)
    position_changes = []
    window.scene.project_edited.connect(position_changes.append)

    start = view.mapFromScene(part.mapToScene(part.boundingRect().center()))
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    assert part.pos() == original and not position_changes
    for spacing, snapped in ((20, QPointF(160, 140)), (40, QPointF(160, 120))):
        next(action for action in window.grid_spacing_group.actions() if action.data() == spacing).trigger()
        part = window.scene.parts[identifier]
        if spacing == 40:
            view.scale(1.25, 1.25)
            view.centerOn(part)
        start = view.mapFromScene(part.mapToScene(part.boundingRect().center()))
        drop = view.mapFromScene(view.mapToScene(start) + attempted_offset)
        position_changes.clear()
        qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
        _move_drag_pointer(view, drop)
        assert part.pos() == snapped
        assert window.project["components"][0]["position"] == {"x": original.x(), "y": original.y()}
        assert not position_changes
        qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=drop)

        committed, = position_changes
        assert committed["components"][0]["position"] == {"x": snapped.x(), "y": snapped.y()}
        if spacing == 40:
            path = tmp_path / "snapped.simulab.json"
            assert window.save_to(path)
            assert window.open_path(path, confirm=False)
            assert window.scene.parts[identifier].pos() == snapped
        else:
            window.undo()
            assert window.scene.parts[identifier].pos() == original


def test_dragging_a_selected_illustration_snaps_the_group_to_its_component(qtbot):
    registry = create_registry()
    artwork = QPixmap(36, 28)
    artwork.fill(QColor("blue"))
    scene = CircuitScene(registry, image_loader=lambda _asset: artwork)
    component = registry.create("resistor", 113, 107)
    illustration = {
        "id": "illustration",
        "asset": f"images/{'0' * 64}.png",
        "position": {"x": 320, "y": 193},
        "width": 36,
        "height": 28,
    }
    scene.set_project({**scene.project, "components": [component], "images": [illustration]})
    part = scene.parts[component["id"]]
    image = scene.images[illustration["id"]]
    part.setSelected(True)
    image.setSelected(True)
    view = CircuitView(scene)
    qtbot.addWidget(view)
    view.resize(720, 500)
    with qtbot.waitExposed(view):
        view.show()
    view.centerOn(250, 180)
    center = image.sceneBoundingRect().center()
    start, drop = view.mapFromScene(center), view.mapFromScene(center + QPointF(43, 29))

    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    _move_drag_pointer(view, drop)
    assert part.pos() == QPointF(160, 140)
    assert image.pos() == QPointF(367, 226)
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=drop)
    assert part.pos() == QPointF(113, 107)
    assert image.pos() == QPointF(320, 193)
    assert scene.project["images"][0]["position"] == illustration["position"]

    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    _move_drag_pointer(view, drop)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=drop)
    assert scene.project["components"][0]["position"] == {"x": 160, "y": 140}
    assert scene.project["images"][0]["position"] == {"x": 367, "y": 226}

    scene.clearSelection()
    center = image.sceneBoundingRect().center()
    start, drop = view.mapFromScene(center), view.mapFromScene(center + QPointF(33, 17))
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    _move_drag_pointer(view, drop)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=drop)
    assert scene.project["images"][0]["position"] == {"x": 400, "y": 243}
    assert scene.project["components"][0]["position"] == {"x": 160, "y": 140}
