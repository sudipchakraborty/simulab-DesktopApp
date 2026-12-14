"""Exercise the selected schematic drawing's resize handles through Qt gestures."""

import pytest

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent
from PySide6.QtWidgets import QApplication

from simulab_desktop.core.documents import load_document
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.schematic_drawings import normalize_schematic_drawing
from simulab_desktop.ui.canvas import CircuitScene, CircuitView
from simulab_desktop.ui.main_window import MainWindow
from simulab_desktop.ui.schematic_export import export_schematic
from simulab_desktop.ui.schematic_grid import SchematicGridSettings


LEFT = Qt.MouseButton.LeftButton
RECTANGLE = [[80, 80], [200, 160]]
CIRCLE = [[80, 80], [200, 200]]
POLYGON = [[80, 80], [140, 80], [200, 120], [120, 160]]


def _drawing(kind, points):
    return normalize_schematic_drawing({
        "id": "outline", "kind": kind, "points": points,
        "style": {"filled": True, "fillColor": "#e2a95b", "strokeColor": "#43597a"},
    })


def _canvas(qtbot, drawing):
    scene = CircuitScene(create_registry())
    scene.set_schematic_grid(SchematicGridSettings(spacing=20))
    scene.set_project({**scene.project, "drawings": [drawing]})
    view = CircuitView(scene)
    qtbot.addWidget(view)
    view.resize(640, 480)
    with qtbot.waitExposed(view):
        view.show()
    view.centerOn(220, 220)
    qtbot.mouseClick(view.viewport(), LEFT, pos=view.mapFromScene(QPointF(140, 110)))
    assert scene.selected_schematic_drawings() == [drawing["id"]]
    return scene, view


def _begin_resize(qtbot, view, start, finish):
    viewport = view.viewport()
    qtbot.mousePress(viewport, LEFT, pos=view.mapFromScene(QPointF(*start)))
    end = view.mapFromScene(QPointF(*finish))
    move = QMouseEvent(QEvent.Type.MouseMove, QPointF(end), QPointF(viewport.mapToGlobal(end)),
                       Qt.MouseButton.NoButton, LEFT, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, move)
    return end


@pytest.mark.parametrize(("start", "finish", "expected"), [
    pytest.param((80, 80), (42, 37), [[40, 40], [200, 160]], id="northwest"),
    pytest.param((140, 80), (159, 37), [[80, 40], [200, 160]], id="north"),
    pytest.param((200, 80), (243, 37), [[80, 40], [240, 160]], id="northeast"),
    pytest.param((200, 120), (243, 143), [[80, 80], [240, 160]], id="east"),
    pytest.param((200, 160), (243, 197), [[80, 80], [240, 200]], id="southeast"),
    pytest.param((140, 160), (159, 197), [[80, 80], [200, 200]], id="south"),
    pytest.param((80, 160), (42, 197), [[40, 80], [200, 200]], id="southwest"),
    pytest.param((80, 120), (42, 143), [[40, 80], [200, 160]], id="west"),
])
def test_all_eight_rectangle_handles_snap_and_commit_one_edit(qtbot, start, finish, expected):
    drawing = _drawing("rectangle", RECTANGLE)
    scene, view = _canvas(qtbot, drawing)
    edits = []
    scene.project_edited.connect(edits.append)

    end = _begin_resize(qtbot, view, start, finish)
    resized = {**drawing, "points": expected}
    assert scene.drawings[drawing["id"]].drawing == resized
    assert scene.project["drawings"] == [drawing]
    assert not edits

    qtbot.mouseRelease(view.viewport(), LEFT, pos=end)
    assert len(edits) == 1
    assert edits[0]["drawings"] == [resized]


def test_rectangle_handle_uses_the_subdivided_canvas_grid(qtbot):
    drawing = _drawing("rectangle", RECTANGLE)
    scene, view = _canvas(qtbot, drawing)
    scene.set_schematic_grid(SchematicGridSettings(spacing=20).with_resolution(10))
    end = _begin_resize(qtbot, view, (200, 160), (243, 197))
    resized = {**drawing, "points": [[80, 80], [244, 196]]}
    assert scene.drawings[drawing["id"]].drawing == resized
    qtbot.mouseRelease(view.viewport(), LEFT, pos=end)
    assert scene.project["drawings"] == [resized]


@pytest.mark.parametrize(("kind", "points", "start", "finish", "expected"), [
    pytest.param("circle", CIRCLE, (200, 140), (243, 161), [[80, 60], [240, 220]], id="round-side"),
    pytest.param("circle", CIRCLE, (200, 200), (243, 237), [[80, 80], [240, 240]], id="round-corner"),
    pytest.param("polygon", POLYGON, (200, 120), (258, 146),
                 [[80, 80], [170, 80], [260, 120], [140, 160]], id="polygon-affine"),
])
def test_circle_stays_round_and_polygon_retains_its_vertices(qtbot, kind, points, start, finish, expected):
    drawing = _drawing(kind, points)
    scene, view = _canvas(qtbot, drawing)
    edits = []
    scene.project_edited.connect(edits.append)
    end = _begin_resize(qtbot, view, start, finish)
    qtbot.mouseRelease(view.viewport(), LEFT, pos=end)

    assert [edit["drawings"] for edit in edits] == [[{**drawing, "points": expected}]]


@pytest.mark.parametrize("cancel", ["escape", "right-click"])
def test_cancel_resize_restores_geometry_without_emitting_an_edit(qtbot, cancel):
    drawing = _drawing("rectangle", RECTANGLE)
    scene, view = _canvas(qtbot, drawing)
    edits = []
    scene.project_edited.connect(edits.append)
    end = _begin_resize(qtbot, view, (200, 160), (245, 197))
    assert scene.drawings[drawing["id"]].drawing != drawing

    if cancel == "escape":
        qtbot.keyClick(view, Qt.Key.Key_Escape)
    else:
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.RightButton, pos=end)
    qtbot.mouseRelease(view.viewport(), LEFT, pos=end)

    assert scene.drawings[drawing["id"]].drawing == drawing
    assert scene.project["drawings"] == [drawing]
    assert not edits


def test_resize_round_trips_through_undo_saved_workspace_and_export(qtbot, tmp_path):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path / "profile", restore=False)
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    window.show()
    window.code_window.hide()
    qtbot.waitExposed(window)
    window.view.fit_sheet()
    drawing = _drawing("rectangle", [[100, 120], [220, 200]])
    window.commit_project({**window.project, "drawings": [drawing]})
    window.scene.select_schematic_drawings([drawing["id"]])
    end = _begin_resize(qtbot, window.view, (220, 200), (321, 262))
    qtbot.mouseRelease(window.view.viewport(), LEFT, pos=end)
    resized = {**drawing, "points": [[100, 120], [320, 260]]}
    assert window.project["drawings"] == [resized]
    assert window.scene.selected_schematic_drawings() == [drawing["id"]]

    window.undo()
    assert window.project["drawings"] == [drawing]
    window.redo()
    assert window.project["drawings"] == [resized]
    path = tmp_path / "resized.sml"
    assert window.save_to(path)
    assert load_document(path, registry)["circuit"]["drawings"] == [resized]

    png = tmp_path / "resized.png"
    export_schematic(window.scene, png, "png", source=QRectF(0, 0, 400, 320))
    assert QImage(str(png)).pixelColor(270, 230) == QColor(drawing["style"]["fillColor"])
