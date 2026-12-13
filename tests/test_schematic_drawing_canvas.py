"""Exercise native annotation gestures independently of their host window."""

import pytest

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter
from PySide6.QtWidgets import QApplication

from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.schematic_drawings import normalize_schematic_drawing
from simulab_desktop.ui.canvas import CircuitScene, CircuitView
from simulab_desktop.ui.schematic_export import snapshot_schematic_sheet
from simulab_desktop.ui.schematic_grid import SchematicGridSettings


LEFT = Qt.MouseButton.LeftButton


def _canvas(qtbot):
    scene = CircuitScene(create_registry())
    scene.set_schematic_grid(SchematicGridSettings(spacing=20))
    view = CircuitView(scene)
    qtbot.addWidget(view)
    view.resize(640, 480)
    with qtbot.waitExposed(view):
        view.show()
    view.centerOn(260, 180)
    return scene, view


def _point(view, x, y):
    return view.mapFromScene(QPointF(x, y))


def _drag_to(view, point):
    viewport = view.viewport()
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(point), QPointF(viewport.mapToGlobal(point)),
                        Qt.MouseButton.NoButton, LEFT, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)


@pytest.mark.parametrize(("kind", "last_point"), (("rectangle", [180, 140]), ("line", [180, 140]),
                                                   ("circle", [180, 160])))
def test_shape_drag_snaps_previews_and_applies_latest_style(qtbot, kind, last_point):
    scene, view = _canvas(qtbot)
    created, modes = [], []
    view.drawingCreated.connect(created.append)
    view.schematicDrawingToolChanged.connect(modes.append)
    view.start_schematic_drawing(kind, {"strokeColor": "#324455"})
    start, end = _point(view, 83, 65), _point(view, 181, 145)
    qtbot.mousePress(view.viewport(), LEFT, pos=start)
    _drag_to(view, end)
    assert view._drawing_preview.drawing["points"] == [[80, 60], last_point]
    view.update_schematic_drawing_style({"strokeColor": "#a23456", "lineWidth": 3, "lineStyle": "dashed"})
    assert view._drawing_preview.drawing["style"]["strokeColor"] == "#a23456"
    assert not scene.project.get("drawings") and not created
    qtbot.mouseRelease(view.viewport(), LEFT, pos=end)
    committed = normalize_schematic_drawing({**created[0], "id": "test-shape"})
    assert committed["points"] == [[80, 60], last_point]
    assert committed["style"]["lineStyle"] == "dashed"
    assert modes == [kind, ""] and view._drawing_preview is None


def test_polygon_finish_and_right_click_cancel_and_text_placement(qtbot):
    scene, view = _canvas(qtbot)
    created = []
    view.drawingCreated.connect(created.append)
    viewport = view.viewport()
    view.start_schematic_drawing("polygon", {})
    for xy in ((82, 78), (179, 80)):
        qtbot.mouseClick(viewport, LEFT, pos=_point(view, *xy))
    qtbot.keyClick(view, Qt.Key.Key_Return)
    assert not created
    qtbot.mouseDClick(viewport, LEFT, pos=_point(view, 179, 161))
    assert created[0]["points"] == [[80, 80], [180, 80], [180, 160]]
    view.start_schematic_drawing("rectangle", {})
    qtbot.mouseClick(viewport, LEFT, pos=_point(view, 100, 100))
    qtbot.mouseClick(viewport, Qt.MouseButton.RightButton, pos=_point(view, 100, 100))
    assert len(created) == 1 and view._drawing_gesture is None
    view.start_schematic_drawing("text", {})
    placement = _point(view, 205, 177)
    qtbot.mouseClick(viewport, LEFT, pos=placement)
    assert len(created) == 1 and view._drawing_gesture.kind == "text"
    view.update_schematic_drawing_style({"fontSize": 26}, text="Signal A\nSignal B")
    qtbot.mouseClick(viewport, LEFT, pos=placement)
    assert created[-1]["text"] == "Signal A\nSignal B"
    assert created[-1]["points"] == [[200, 180]]
    assert created[-1]["style"]["fontSize"] == 26
    assert not scene.project.get("drawings")


def test_graphic_fill_selection_drag_and_export_use_committed_geometry(qtbot):
    scene, view = _canvas(qtbot)
    rectangle = normalize_schematic_drawing({"id": "frame", "kind": "rectangle", "points": [[80, 80], [180, 160]]})
    scene.set_project({**scene.project, "drawings": [rectangle]})
    graphic = scene.drawings["frame"]
    assert not graphic.contains(QPointF(50, 40))
    rectangle["style"].update(filled=True, fillColor="#ee77bb")
    scene.set_project({**scene.project, "drawings": [rectangle]})
    assert graphic.contains(QPointF(50, 40))
    edits = []
    scene.project_edited.connect(edits.append)
    start, end = _point(view, 130, 120), _point(view, 173, 147)
    qtbot.mousePress(view.viewport(), LEFT, pos=start)
    _drag_to(view, end)
    assert scene.selected_schematic_drawings() == ["frame"]
    assert graphic.pos() == QPointF(120, 100) and not edits
    qtbot.mouseRelease(view.viewport(), LEFT, pos=end)
    assert len(edits) == 1
    assert edits[0]["drawings"][0]["points"] == [[120, 100], [220, 180]]
    snapshot = snapshot_schematic_sheet(scene, show_grid=False)
    assert not snapshot.selected_schematic_drawings()
    image = QImage(240, 200, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    try:
        snapshot.render(painter, QRectF(image.rect()), QRectF(0, 0, 240, 200))
    finally:
        painter.end()
    assert image.pixelColor(169, 141) == QColor("#ee77bb")
