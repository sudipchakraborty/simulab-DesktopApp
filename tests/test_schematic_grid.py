"""Verify schematic grid rendering, profile settings and page-only color."""

from copy import deepcopy
import json

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QComboBox, QDialog
import pytest

from simulab_desktop.core import editing
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import CircuitScene, CircuitView
from simulab_desktop.ui.editor_preferences import editor_preferences
from simulab_desktop.ui.main_window import MainWindow
from simulab_desktop.ui.model_footprints import ModelFootprintEditor
from simulab_desktop.ui.schematic_grid import SchematicGridSettings, paint_schematic_grid
from simulab_desktop.ui.symbol_drawing import SymbolDrawingDialog
from simulab_desktop.ui.theme import DARK_WHITE_CANVAS, DARK_WHITE_PAGE, apply_theme, canvas_colors, canvas_theme


def _image(width=100, height=100):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    return image


def test_schematic_grid_draws_dots_or_lines_at_the_selected_spacing():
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


@pytest.mark.parametrize(("theme", "full_canvas"), [(DARK_WHITE_CANVAS, True), (DARK_WHITE_PAGE, False)])
def test_warm_schematic_grid_remains_visible_and_respects_page_surround(qapp, theme, full_canvas):
    scene = CircuitScene(create_registry())
    scene.set_schematic_grid(SchematicGridSettings(style="lines", spacing=40))
    image = _image()
    with canvas_theme(theme):
        colors = canvas_colors()
        page, grid, outside = map(QColor, (colors["page"], colors["grid"], colors["outside"]))
        painter = QPainter(image)
        try:
            painter.translate(50, 50)
            scene.drawBackground(painter, QRectF(-50, -50, 100, 100))
        finally:
            painter.end()

    assert 230 <= page.blue() < page.red() < 255
    assert max(grid.red(), grid.green(), grid.blue()) - min(grid.red(), grid.green(), grid.blue()) <= 16
    assert page.lightness() - grid.lightness() >= 22
    assert image.pixelColor(58, 58) == page
    assert image.pixelColor(90, 58) == grid
    if full_canvas:
        assert image.pixelColor(12, 12) == page
        assert image.pixelColor(10, 12) == grid
    else:
        assert outside.lightness() < 80
        assert image.pixelColor(12, 12) == image.pixelColor(10, 12) == outside


@pytest.mark.parametrize(("style", "minimum_gap"), [("lines", 15), ("dots", 11)])
def test_zoomed_out_grid_stays_readable_without_changing_snap_resolution(qapp, style, minimum_gap):
    scene = CircuitScene(create_registry())
    scene.set_schematic_grid(SchematicGridSettings(style=style, spacing=5))
    image = _image(180, 100)
    with canvas_theme(DARK_WHITE_CANVAS):
        page = QColor(canvas_colors()["page"])
        painter = QPainter(image)
        try:
            painter.translate(-110, -110)
            painter.scale(.55, .55)
            scene.drawBackground(painter, QRectF(200, 200, 330, 185))
        finally:
            painter.end()

    scanlines = [[x for x in range(2, 178) if image.pixelColor(x, y) != page]
                 for y in range(2, 98)]
    positions = max((row for row in scanlines if len(row) < 90), key=len)
    assert len(positions) >= 4
    assert all(minimum_gap <= right - left <= 32 for left, right in zip(positions, positions[1:]))
    assert scene.schematic_grid.snap_point((207, 208)) == (205, 210)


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
        warm_page = canvas_colors()["page"]
        image = _image()
        painter = QPainter(image)
        try:
            painter.translate(50, 50)
            window.scene.drawBackground(painter, QRectF(-50, -50, 100, 100))
        finally:
            painter.end()
        assert image.pixelColor(10, 10) == dark_surround
        assert image.pixelColor(58, 58) == QColor(warm_page)
        assert image.pixelColor(90, 58) == QColor(canvas_colors()["grid"])
        window.close()

        restored = MainWindow(registry, data_dir=tmp_path, restore=True)
        qtbot.addWidget(restored)
        try:
            assert restored.theme_actions["dark-white-page"].isChecked()
            assert restored.grid_style_group.checkedAction().data() == "lines"
            assert restored.grid_spacing_group.checkedAction().data() == 40
            assert QColor(canvas_colors()["outside"]) == dark_surround
            assert canvas_colors()["page"] == warm_page
        finally:
            restored.close()
    finally:
        window.close()
        apply_theme(qapp)


def test_component_drawing_grid_tracks_and_updates_the_schematic_profile(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(ModelFootprintEditor, "_queue", lambda *args, **kwargs: None)
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    next(action for action in window.grid_style_group.actions() if action.data() == "lines").trigger()
    next(action for action in window.grid_spacing_group.actions() if action.data() == 40).trigger()
    window._open_component_workspace()
    component = window._component_workspace.component
    component.select_kind("led")
    draft = component.design()
    project = deepcopy(window.project)

    def check_open_dialog(dialog):
        style = dialog.findChild(QComboBox, "symbolGridStyle")
        spacing = dialog.findChild(QComboBox, "symbolGridResolution")
        assert style.currentData() == "lines"
        assert spacing.currentData() == 2.5
        assert dialog.view._snapped(QPointF(27, 42)) == QPointF(40, 40)

        next(action for action in window.grid_spacing_group.actions() if action.data() == 10).trigger()
        assert spacing.currentData() == 0.625
        assert dialog.view._snapped(QPointF(27, 42)) == QPointF(30, 40)
        style.setCurrentIndex(style.findData("dots"))
        spacing.setCurrentIndex(spacing.findData(5))
        assert dialog.view._snapped(QPointF(27, 42)) == QPointF(0, 80)
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(SymbolDrawingDialog, "exec", check_open_dialog)
    component._edit_drawing()
    grid = SchematicGridSettings("dots", 80)
    assert component.design() == draft
    assert window.project == project and not window.dirty
    assert window.scene.schematic_grid == grid
    assert component.grid_settings.schematic_grid == grid
    assert window.grid_spacing_group.checkedAction().data() == 80
    assert window.grid_style_group.checkedAction().data() == "dots"
    assert SchematicGridSettings.from_profile(json.loads((tmp_path / "settings.json").read_text())) == grid
    window.close()


def test_global_grid_resolution_refines_the_live_grid_and_restores_from_profile(qtbot, tmp_path, monkeypatch):
    registry = create_registry()
    preferences = editor_preferences()
    original_resolution = preferences.grid_resolution
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    project = deepcopy(window.project)

    def accept_resolution(dialog):
        control = dialog.findChild(QComboBox, "globalGridResolution")
        assert control.currentData() == 1
        control.setCurrentIndex(control.findData(5))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(QDialog, "exec", accept_resolution)
    try:
        window._edit_global_parameters()
        assert preferences.grid_resolution == 5
        assert window.scene.schematic_grid.spacing == 4
        next(action for action in window.grid_spacing_group.actions() if action.data() == 40).trigger()
        assert preferences.schematic_grid.spacing == 40
        assert window.scene.schematic_grid.spacing == 8
        assert window.project == project and not window.dirty
        assert json.loads((tmp_path / "settings.json").read_text())["gridResolution"] == 5
        window.close()

        restored = MainWindow(registry, data_dir=tmp_path, restore=True)
        qtbot.addWidget(restored)
        try:
            assert restored.scene.schematic_grid.spacing == 8
            assert restored.grid_spacing_group.checkedAction().data() == 40
        finally:
            restored.close()
    finally:
        window.close()
        preferences.set_grid_resolution(original_resolution)


def _move_pointer(view, position, buttons=Qt.MouseButton.NoButton):
    viewport = view.viewport()
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(position), QPointF(viewport.mapToGlobal(position)),
                        Qt.MouseButton.NoButton, buttons, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)


def _wire_grid_view(qtbot, scene):
    scene.set_schematic_grid(SchematicGridSettings(spacing=40))
    view = CircuitView(scene)
    qtbot.addWidget(view)
    view.resize(720, 500)
    with qtbot.waitExposed(view):
        view.show()
    view.centerOn(340, 230)
    view.begin_wiring_action("wire")
    return view


def _wire_path_points(path):
    return [(point.x, point.y) for point in map(path.elementAt, range(path.elementCount()))]


def test_fine_grid_straightens_a_wire_to_an_off_grid_pin_when_moving_the_port(qtbot):
    registry = create_registry()
    scene = CircuitScene(registry)
    view = _wire_grid_view(qtbot, scene)
    view.cancel_pending_interaction()
    scene.set_schematic_grid(SchematicGridSettings(spacing=20).with_resolution(10))
    port = registry.create("input-port", 220, 170)
    port["properties"]["flipHorizontal"] = True
    resistor = registry.create("resistor", 450, 113.3)
    start_pin = {"componentId": port["id"], "pinId": "P"}
    end_pin = {"componentId": resistor["id"], "pinId": "1"}
    project = editing.connect({**scene.project, "components": [port, resistor]}, start_pin, end_pin, registry)
    scene.set_project(project)
    part = scene.parts[port["id"]]
    wire, = scene.wires.values()
    assert len(wire._route) > 2

    tip = scene.pin_position(start_pin)
    fixed = scene.pin_position(end_pin)
    body = part.sceneBoundingRect().center()
    press = view.mapFromScene(body)
    drop = view.mapFromScene(body + QPointF(24, fixed.y() - tip.y()))
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=press)
    _move_pointer(view, drop, Qt.MouseButton.LeftButton)
    aligned = scene.pin_position(start_pin)
    assert aligned.y() == pytest.approx(fixed.y())
    assert _wire_path_points(wire.path()) == [aligned.toTuple(), fixed.toTuple()]
    assert scene.project == project
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=drop)

    committed, = scene.wires.values()
    assert _wire_path_points(committed.path()) == [aligned.toTuple(), fixed.toTuple()]
    assert scene.project["wires"][0]["to"] == end_pin


def test_fine_grid_applies_to_open_connections_and_existing_wire_stretches(qtbot):
    scene = CircuitScene(create_registry())
    view = _wire_grid_view(qtbot, scene)
    scene.set_schematic_grid(SchematicGridSettings(spacing=40).with_resolution(10))
    viewport = view.viewport()
    start, end = (view.mapFromScene(point) for point in (QPointF(111, 107), QPointF(301, 109)))
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    _move_pointer(view, end, Qt.MouseButton.LeftButton)
    assert _wire_path_points(scene._draft.path()) == [(112, 108), (300, 108)]
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    view.cancel_pending_interaction()

    start = view.mapFromScene(QPointF(204, 108))
    end = view.mapFromScene(QPointF(204, 119))
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    _move_pointer(view, end, Qt.MouseButton.LeftButton)
    stretched = _wire_path_points(scene._draft.path())
    assert stretched == [(112, 108), (112, 120), (300, 120), (300, 108)]
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    wire, = scene.wires.values()
    assert _wire_path_points(wire.path()) == stretched


def test_wire_tool_snaps_open_start_bend_preview_and_end_to_the_grid(qtbot):
    scene = CircuitScene(create_registry())
    view = _wire_grid_view(qtbot, scene)
    viewport = view.viewport()
    start, bend, end = (view.mapFromScene(point) for point in
                        (QPointF(107, 111), QPointF(273, 108), QPointF(294, 232)))
    edits = []
    scene.project_edited.connect(edits.append)

    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=bend)
    _move_pointer(view, end)
    assert _wire_path_points(scene._draft.path()) == [
        (120, 120), (280, 120), (280, 240),
    ]
    assert not edits

    qtbot.mouseDClick(viewport, Qt.MouseButton.LeftButton, pos=end)
    project, = edits
    start_node, end_node = project["components"]
    assert start_node["position"] == {"x": 120, "y": 120}
    assert end_node["position"] == {"x": 280, "y": 240}
    wire, = project["wires"]
    assert wire["routingPoints"] == [{"x": 280, "y": 120}]


@pytest.mark.parametrize("style", ["orthogonal", "diagonal"])
def test_automatic_wire_elbows_follow_grid_and_reopen_at_preview_positions(qtbot, style):
    registry = create_registry()
    scene = CircuitScene(registry)
    scene.set_wire_routing(style)
    view = _wire_grid_view(qtbot, scene)
    viewport = view.viewport()
    start, end = view.mapFromScene(QPointF(112, 110)), view.mapFromScene(QPointF(317, 193))
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=start)
    _move_pointer(view, end)

    points = _wire_path_points(scene._draft.path())
    assert points[0] == (120, 120) and points[-1] == (320, 200) and len(points) > 2
    for x, y in points:
        assert (x, y) == pytest.approx((round(x / 40) * 40, round(y / 40) * 40))
    diagonal_segments = [(abs(x2 - x1), abs(y2 - y1))
                         for (x1, y1), (x2, y2) in zip(points, points[1:]) if x1 != x2 and y1 != y2]
    if style == "orthogonal":
        assert not diagonal_segments
    else:
        assert diagonal_segments and all(dx == pytest.approx(dy) for dx, dy in diagonal_segments)

    qtbot.mouseDClick(viewport, Qt.MouseButton.LeftButton, pos=end)
    reopened = CircuitScene(registry)
    reopened.set_project(scene.project)
    wire, = reopened.wires.values()
    saved_points = _wire_path_points(wire.path())
    assert len(saved_points) == len(points)
    for saved, preview in zip(saved_points, points, strict=True):
        assert saved == pytest.approx(preview)


def test_wire_tool_snaps_open_drag_endpoint_and_keeps_wire_and_pin_attachments(qtbot):
    registry = create_registry()
    scene = CircuitScene(registry)
    left = registry.create("resistor", 65, 103)
    right = registry.create("resistor", 470, 103)
    port = registry.create("input-port", 505, 273)
    scene.set_project({**scene.project, "components": [left, right, port]})
    source_pin = scene.parts[left["id"]].pins["2"]
    scene.connect_pins(source_pin.endpoint, scene.parts[right["id"]].pins["1"].endpoint)

    view = _wire_grid_view(qtbot, scene)
    viewport = view.viewport()
    wire_y = source_pin.scenePos().y()
    assert wire_y % 40 != 0
    start = view.mapFromScene(QPointF(293, wire_y))
    end = view.mapFromScene(QPointF(334, 259))
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    _move_pointer(view, end, Qt.MouseButton.LeftButton)
    assert scene._draft.path().currentPosition() == QPointF(320, 240)
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)

    tap, free_end = [part for part in scene.project["components"] if part["kind"] == "junction"]
    assert (tap["position"]["x"], tap["position"]["y"]) == pytest.approx((view.mapToScene(start).x(), wire_y))
    assert free_end["position"] == {"x": 320, "y": 240}
    assert len(scene.project["wires"]) == 3

    open_pin = scene.parts[free_end["id"]].pins["J"]
    target_pin = scene.parts[port["id"]].pins["P"]
    assert target_pin.scenePos().y() % 40 != 0
    target = view.mapFromScene(target_pin.scenePos())
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=view.mapFromScene(open_pin.scenePos()))
    _move_pointer(view, target)
    assert scene._draft.path().currentPosition() == target_pin.scenePos()
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=target)
    wire = scene.project["wires"][-1]
    assert wire["from"] == open_pin.endpoint
    assert wire["to"] == target_pin.endpoint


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
        _move_pointer(view, drop, Qt.MouseButton.LeftButton)
        assert part.pos() == snapped
        assert window.project["components"][0]["position"] == {"x": original.x(), "y": original.y()}
        assert not position_changes
        qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=drop)

        committed, = position_changes
        assert committed["components"][0]["position"] == {"x": snapped.x(), "y": snapped.y()}
        if spacing == 40:
            path = tmp_path / "snapped.sml"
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
    _move_pointer(view, drop, Qt.MouseButton.LeftButton)
    assert part.pos() == QPointF(160, 140)
    assert image.pos() == QPointF(367, 226)
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=drop)
    assert part.pos() == QPointF(113, 107)
    assert image.pos() == QPointF(320, 193)
    assert scene.project["images"][0]["position"] == illustration["position"]

    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    _move_pointer(view, drop, Qt.MouseButton.LeftButton)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=drop)
    assert scene.project["components"][0]["position"] == {"x": 160, "y": 140}
    assert scene.project["images"][0]["position"] == {"x": 367, "y": 226}

    scene.clearSelection()
    center = image.sceneBoundingRect().center()
    start, drop = view.mapFromScene(center), view.mapFromScene(center + QPointF(33, 17))
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
    _move_pointer(view, drop, Qt.MouseButton.LeftButton)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=drop)
    assert scene.project["images"][0]["position"] == {"x": 400, "y": 243}
    assert scene.project["components"][0]["position"] == {"x": 160, "y": 140}
