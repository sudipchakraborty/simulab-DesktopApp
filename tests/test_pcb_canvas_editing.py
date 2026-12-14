"""Exercise board-space edit requests through the native Qt canvas."""

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication

from simulab_desktop.pcb.kicad import BoardAirwires
from simulab_desktop.ui.editor_preferences import editor_preferences
from simulab_desktop.ui.pcb_drawing_tools import PcbDrawingTools
from simulab_desktop.ui.pcb_widgets import BoardPreview


SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="500" height="300" viewBox="0 0 50 30"/>'
FOOTPRINT = {"uuid": "physical-part", "reference": "R1", "x": 51.0, "y": 89.0, "bounds": (49, 87, 56, 91)}


@pytest.fixture
def board(qtbot):
    view = BoardPreview()
    qtbot.addWidget(view)
    view.resize(540, 340)
    view.show()
    return view


def _at(board, x, y, *, mirror=False):
    plot_x = 90 - x if mirror else x - 40
    return board.mapFromScene(QPointF(plot_x * 10, (y - 80) * 10))


@pytest.mark.parametrize("mirrored", [False, True])
def test_drag_uses_absolute_board_coordinates_with_zoom_and_mirror(board, qtbot, mirrored):
    board.set_plot(SVG, plot_origin=(40, 80), mirror=mirrored)
    board.set_footprints([FOOTPRINT])
    board.zoom_by(1.3)
    first = _at(board, 52, 88, mirror=mirrored)
    last = _at(board, 58, 93, mirror=mirrored)
    moved = []
    selected = []
    board.footprint_move_requested.connect(lambda *args: moved.append(args))
    board.footprint_selected.connect(selected.append)
    qtbot.mousePress(board.viewport(), Qt.MouseButton.LeftButton, pos=first)
    qtbot.mouseMove(board.viewport(), last)
    assert selected == ["physical-part"]
    assert not moved
    qtbot.mouseRelease(board.viewport(), Qt.MouseButton.LeftButton, pos=last)
    assert len(moved) == 1
    identity, x, y = moved[0]
    assert identity == "physical-part"
    assert (x, y) == pytest.approx((57, 94), abs=0.22)


def test_canvas_placement_shortcuts_and_escape_for_an_unlocked_part(board, qtbot):
    board.set_plot(SVG, airwires=BoardAirwires((40, 80), ()))
    board.set_footprints([FOOTPRINT])
    rotated, flipped, moves = [], [], []
    board.footprint_rotate_requested.connect(lambda *args: rotated.append(args))
    board.footprint_flip_requested.connect(flipped.append)
    board.footprint_move_requested.connect(lambda *args: moves.append(args))
    start = _at(board, 51, 89)
    qtbot.mouseClick(board.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.keyClick(board, Qt.Key.Key_R)
    qtbot.keyClick(board, Qt.Key.Key_R, Qt.KeyboardModifier.ShiftModifier)
    qtbot.keyClick(board, Qt.Key.Key_F)
    assert rotated == [("physical-part", 90), ("physical-part", -90)]
    assert flipped == ["physical-part"]
    last = start + QPoint(65, 22)
    qtbot.mousePress(board.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(board.viewport(), last)
    qtbot.keyClick(board, Qt.Key.Key_Escape)
    qtbot.mouseRelease(board.viewport(), Qt.MouseButton.LeftButton, pos=last)
    assert not moves
    for lock in ("locked", "group_locked"):
        board.set_footprints([{**FOOTPRINT, lock: True}])
        qtbot.keyClick(board, Qt.Key.Key_F)
    assert flipped == ["physical-part"]


@pytest.mark.parametrize("dragged", [False, True])
def test_space_rotates_held_footprint_and_commits_once_on_release(board, qtbot, dragged):
    board.set_plot(SVG, plot_origin=(40, 80))
    board.set_footprints([{**FOOTPRINT, "angle": 30}])
    transforms, moves = [], []
    board.footprint_transform_requested.connect(lambda *args: transforms.append(args))
    board.footprint_move_requested.connect(lambda *args: moves.append(args))
    start = _at(board, 52, 88)
    end = _at(board, 57, 93) if dragged else start
    qtbot.mousePress(board.viewport(), Qt.MouseButton.LeftButton, pos=start)
    if dragged:
        qtbot.mouseMove(board.viewport(), end)
    qtbot.keyClick(board, Qt.Key.Key_Space)
    ghost = board._placement_ghost
    assert ghost is not None and ghost.isVisible()
    first_preview = ghost.path().boundingRect()
    assert first_preview.width() / first_preview.height() == pytest.approx(4 / 7)
    center = board._board_to_scene.map(QPointF(56, 95.5) if dragged else QPointF(51, 90.5))
    assert first_preview.center().toTuple() == pytest.approx(center.toTuple(), abs=1.5)
    repeat = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier, " ", True)
    QApplication.sendEvent(board, repeat)
    assert ghost.path().boundingRect() == first_preview
    qtbot.keyClick(board, Qt.Key.Key_Space)
    assert ghost.path().boundingRect().width() / ghost.path().boundingRect().height() == pytest.approx(7 / 4)
    assert not transforms and not moves
    qtbot.mouseRelease(board.viewport(), Qt.MouseButton.LeftButton, pos=end)
    assert board._placement_ghost is None and not moves
    assert len(transforms) == 1
    identity, x, y, angle = transforms[0]
    assert identity == "physical-part"
    assert angle == 210
    assert (x, y) == pytest.approx((56, 94) if dragged else (51, 89), abs=0.15)


@pytest.mark.parametrize("lock", [None, "locked", "group_locked"])
def test_cancel_or_lock_prevents_space_rotation(board, qtbot, lock):
    board.set_plot(SVG, plot_origin=(40, 80))
    board.set_footprints([{**FOOTPRINT, "angle": 30, **({lock: True} if lock else {})}])
    transforms = []
    board.footprint_transform_requested.connect(lambda *args: transforms.append(args))
    point = _at(board, 51, 89)
    qtbot.mousePress(board.viewport(), Qt.MouseButton.LeftButton, pos=point)
    qtbot.keyClick(board, Qt.Key.Key_Space)
    assert (board._placement_ghost is None) == bool(lock)
    if not lock:
        qtbot.keyClick(board, Qt.Key.Key_Escape)
    qtbot.mouseRelease(board.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert board._placement_ghost is None and not transforms


def test_four_space_presses_return_to_original_placement(board, qtbot):
    board.set_plot(SVG, plot_origin=(40, 80))
    board.set_footprints([{**FOOTPRINT, "angle": 30}])
    edits = []
    board.footprint_transform_requested.connect(lambda *args: edits.append(args))
    board.footprint_move_requested.connect(lambda *args: edits.append(args))
    point = _at(board, 51, 89)
    qtbot.mousePress(board.viewport(), Qt.MouseButton.LeftButton, pos=point)
    for _ in range(4):
        qtbot.keyClick(board, Qt.Key.Key_Space)
    qtbot.mouseRelease(board.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert not edits


def test_route_sketch_gates_other_nets_and_emits_one_saved_route_request(board, qtbot):
    board.set_plot(SVG, airwires=BoardAirwires((40, 80), ()), mirror=True)
    board.set_route_pads([
        {"uuid": "first", "number": "1", "reference": "R1", "net": "sense", "x": 50, "y": 90},
        {"uuid": "other", "number": "1", "reference": "J1", "net": "gnd", "x": 60, "y": 90},
        {"uuid": "last", "number": "1", "reference": "U1", "net": "sense", "x": 70, "y": 94},
    ])
    requests, prompts = [], []
    board.route_requested.connect(lambda *args: requests.append(args))
    board.routing_prompt.connect(prompts.append)
    board.set_route_mode(True)
    for x, y in ((50, 90), (60, 90), (55, 96), (70, 94)):
        qtbot.mouseClick(board.viewport(), Qt.MouseButton.LeftButton, pos=_at(board, x, y, mirror=True))
    assert any("different net" in prompt for prompt in prompts)
    assert len(requests) == 1
    first, last, waypoints = requests[0]
    assert (first, last) == ("first", "last")
    assert len(waypoints) == 1
    assert waypoints[0] == pytest.approx((55, 96), abs=0.15)


def test_global_grid_resolution_updates_an_active_board_route_and_keeps_exact_pad_anchors(board, qtbot):
    preferences = editor_preferences()
    previous_resolution = preferences.grid_resolution
    try:
        preferences.set_grid_resolution(1)
        board.set_plot(SVG, plot_origin=(40, 80), mirror=True)
        board.zoom_by(1.013)
        first, last = (50.0003, 90.0003), (70.0003, 94.0003)
        board.set_route_pads([
            {"uuid": "first", "net": "sense", "x": first[0], "y": first[1]},
            {"uuid": "last", "net": "sense", "x": last[0], "y": last[1]},
        ])
        board.set_route_mode(True)
        viewport = board.viewport()
        qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=board._viewport_point(*first))
        assert board.route_in_progress()

        near_corner = board._viewport_point(55, 96)
        for offset in range(1, 8):
            corner = near_corner + QPoint(offset, 0)
            unsnapped = board.board_coordinates(corner).toTuple()
            base = tuple(round(value, 3) for value in unsnapped)
            fine = tuple(round(value * 4000) / 4000 for value in unsnapped)
            if fine != base:
                break
        assert fine != base
        pointer_move = QMouseEvent(QEvent.Type.MouseMove, QPointF(corner), QPointF(viewport.mapToGlobal(corner)),
                                   Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, pointer_move)
        route = board._route_ghosts["F.Cu"]
        expected_start = board._board_to_scene.map(QPointF(*first))
        assert route.path().elementAt(0).x == pytest.approx(expected_start.x())
        assert route.path().elementAt(0).y == pytest.approx(expected_start.y())
        assert route.path().currentPosition() == board._board_to_scene.map(QPointF(*base))

        preferences.set_grid_resolution(4)
        assert route.path().currentPosition() == board._board_to_scene.map(QPointF(*fine))
        with qtbot.waitSignal(board.route_requested) as request:
            qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=corner)
            qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=board._viewport_point(*last))
        assert request.args == ["first", "last", (fine,)]
    finally:
        preferences.set_grid_resolution(previous_resolution)


def test_footprint_context_selects_the_part_and_disabled_editing_blocks_requests(board, qtbot):
    board.set_plot(SVG, plot_origin=(40, 80))
    board.set_footprints([FOOTPRINT])
    selected, context, edited = [], [], []
    board.footprint_selected.connect(selected.append)
    board.footprint_context_requested.connect(lambda *args: context.append(args))
    board.footprint_move_requested.connect(lambda *args: edited.append(args))
    point = _at(board, 51, 89)
    qtbot.mouseClick(board.viewport(), Qt.MouseButton.RightButton, pos=point)
    assert selected == ["physical-part"]
    assert context == [("physical-part", board.viewport().mapToGlobal(point))]
    board.set_editing_enabled(False)
    qtbot.mousePress(board.viewport(), Qt.MouseButton.LeftButton, pos=point)
    qtbot.mouseMove(board.viewport(), point + QPoint(60, 40))
    qtbot.mouseRelease(board.viewport(), Qt.MouseButton.LeftButton, pos=point + QPoint(60, 40))
    assert not edited


def test_track_picking_uses_real_segments_and_footprints_take_precedence(board, qtbot):
    board.set_plot(SVG, plot_origin=(40, 80), mirror=True)
    board.set_footprints([FOOTPRINT])
    board.set_tracks([{"uuid": "real-track", "start": [50, 88], "end": [76, 99], "width": 0.35, "layer": "F.Cu"}])
    parts, tracks = [], []
    board.footprint_selected.connect(parts.append)
    board.track_selected.connect(tracks.append)
    qtbot.mouseClick(board.viewport(), Qt.MouseButton.LeftButton, pos=_at(board, 52, 89, mirror=True))
    assert parts == ["physical-part"] and not tracks
    qtbot.mouseClick(board.viewport(), Qt.MouseButton.LeftButton, pos=_at(board, 63, 93.5, mirror=True))
    assert parts[-1] is None and tracks == ["real-track"]
    assert board._track_highlight is not None
    qtbot.mouseClick(board.viewport(), Qt.MouseButton.LeftButton, pos=_at(board, 75, 86, mirror=True))
    assert tracks[-1] is None and board._track_highlight is None


@pytest.mark.parametrize("mirrored", [False, True])
def test_dragging_track_previews_and_emits_one_board_displacement(board, qtbot, mirrored):
    board.set_plot(SVG, plot_origin=(40, 80), mirror=mirrored)
    track = {"uuid": "moving-track", "start": [50, 88], "end": [76, 99], "width": .25, "layer": "F.Cu"}
    board.set_tracks([track])
    events = []
    board.track_move_requested.connect(lambda *args: events.append(args))
    start, end = _at(board, 63, 93.5, mirror=mirrored), _at(board, 67, 97.5, mirror=mirrored)
    viewport = board.viewport()
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(viewport, end)
    assert board._track_ghost is not None and board._track_ghost.isVisible()
    assert events == []
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    assert board._track_ghost is None
    identity, dx, dy = events.pop()
    assert identity == track["uuid"] and (dx, dy) == pytest.approx((4, 4), abs=.15)
    assert events == []

    board.set_tracks([{**track, "locked": True}])
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(viewport, end)
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    assert board._track_ghost is None and events == []


def test_right_drag_keeps_route_active_and_stationary_right_click_cancels(board, qtbot):
    board.set_plot(SVG, plot_origin=(40, 80))
    pad = {"uuid": "start", "reference": "R1", "number": "1", "net": "SIG", "x": 51, "y": 89}
    board.set_route_pads([pad])
    board.set_route_mode(True)
    viewport = board.viewport()
    center = _at(board, 51, 89)
    end = center + QPoint(45, 28)
    assert viewport.cursor().shape() == Qt.CursorShape.CrossCursor
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=center)
    assert board.route_in_progress()
    qtbot.mousePress(viewport, Qt.MouseButton.RightButton, pos=center)
    qtbot.mouseMove(viewport, end)
    assert viewport.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    qtbot.mouseRelease(viewport, Qt.MouseButton.RightButton, pos=end)
    assert board.route_in_progress()
    assert viewport.cursor().shape() == Qt.CursorShape.CrossCursor
    qtbot.mouseClick(viewport, Qt.MouseButton.RightButton, pos=end)
    assert not board.route_in_progress()
    assert not board.route_mode_active()
    assert viewport.cursor().shape() == Qt.CursorShape.ArrowCursor


@pytest.mark.parametrize(("kind", "modifiers", "expected"), (
    ("line", Qt.KeyboardModifier.ShiftModifier, ((51, 89), (57, 89))),
    ("rectangle", Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier, ((45, 83), (57, 95))),
    ("circle", Qt.KeyboardModifier.NoModifier, ((54, 92), (57, 92))),
    ("circle", Qt.KeyboardModifier.ControlModifier, ((51, 89), (57, 92))),
))
def test_drawing_constraints_apply_to_preview_and_commit(board, qtbot, kind, modifiers, expected):
    board.set_plot(SVG, plot_origin=(40, 80))
    requests = []
    drawing = PcbDrawingTools(board, lambda label, request: requests.append(request))
    qtbot.addWidget(drawing)
    drawing.set_ready(True)
    drawing.activate(kind)
    view = board.viewport()
    assert view.cursor().shape() == Qt.CursorShape.CrossCursor
    first, last = _at(board, 51, 89), _at(board, 57, 92)
    qtbot.mousePress(view, Qt.MouseButton.LeftButton, modifiers, pos=first)
    qtbot.mouseMove(view, last)
    assert drawing._ghost is not None and not requests
    qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, modifiers, pos=last)
    assert view.cursor().shape() == Qt.CursorShape.ArrowCursor
    assert len(requests) == 1
    for point, target in zip(requests[0]["points"], expected):
        assert point == pytest.approx(target, abs=.16)


def test_routing_45_degree_corners_can_be_undone_and_via_changes_the_layer(board, qtbot):
    board.set_plot(SVG, plot_origin=(40, 80))
    board.set_route_pads([
        {"uuid": "first", "number": "1", "reference": "R1", "net": "sense", "x": 50, "y": 90,
         "layers": ["F.Cu"]},
        {"uuid": "last", "number": "1", "reference": "U1", "net": "sense", "x": 70, "y": 94,
         "layers": ["B.Cu"]},
    ])
    completed, stopped = [], []
    board.layered_route_requested.connect(lambda *args: completed.append(args))
    board.route_mode_ended.connect(lambda: stopped.append(True))
    board.set_route_options("F.Cu", .45, "45", ("F.Cu", "B.Cu"))
    board.set_route_mode(True)

    def click(x, y):
        qtbot.mouseClick(board.viewport(), Qt.MouseButton.LeftButton, pos=_at(board, x, y))

    click(50, 90)
    click(70, 94)
    assert not completed
    click(56, 95)
    qtbot.keyClick(board, Qt.Key.Key_Backspace)
    qtbot.keyClick(board, Qt.Key.Key_V)
    click(62, 93)
    click(70, 94)

    start, end, options = completed[0]
    assert (start, end) == ("first", "last")
    assert options["layer"] == "F.Cu" and options["width"] == .45
    (index, layer), = options["transitions"]
    assert layer == "B.Cu"
    assert options["waypoints"][index] == pytest.approx((62, 93), abs=.15)
    points = [(50, 90), *options["waypoints"], (70, 94)]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        assert min(dx, dy, abs(dx - dy)) < .002
    qtbot.keyClick(board, Qt.Key.Key_Escape)
    assert stopped == [True]


def test_canvas_route_menu_delete_and_locked_track_guard(board, qtbot):
    board.set_plot(SVG, plot_origin=(40, 80))
    track = {"uuid": "selected-track", "start": [50, 88], "end": [76, 99], "width": .25, "layer": "F.Cu"}
    board.set_tracks([track])
    context, removed = [], []
    board.track_context_requested.connect(lambda *args: context.append(args))
    board.track_delete_requested.connect(lambda: removed.append(True))
    point = _at(board, 63, 93.5)
    qtbot.mouseClick(board.viewport(), Qt.MouseButton.RightButton, pos=point)
    assert context == [("selected-track", board.viewport().mapToGlobal(point))]
    qtbot.keyClick(board, Qt.Key.Key_Delete)
    assert removed == [True]
    board.set_tracks([{**track, "locked": True}])
    qtbot.keyClick(board, Qt.Key.Key_Delete)
    assert removed == [True]
