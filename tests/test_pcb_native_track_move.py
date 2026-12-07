"""Exercise PCB track dragging through the native workspace and board service."""

from threading import Event
from uuid import uuid4
from xml.etree.ElementTree import fromstring

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QAction

from simulab_desktop.core.documents import new_workspace
from simulab_desktop.core.registry import create_registry
from simulab_desktop.pcb import kicad
from simulab_desktop.pcb.design_edits import move_track
from simulab_desktop.pcb.native_board import NativeBoardService, NativeDragSnapshot
from simulab_desktop.pcb.native_connectivity import net_connections
from simulab_desktop.pcb.native_document import load_board
from simulab_desktop.pcb.native_edits import new_track
from simulab_desktop.ui.pcb_workspace import PcbWorkspace
from simulab_desktop.ui.pcb_widgets import BoardPreview


@pytest.fixture
def connected_track(tmp_path, monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("Dragging a trace must use the native PCB service.")

    monkeypatch.setattr(kicad, "_execute", forbidden)
    monkeypatch.setattr(kicad.KiCadToolchain, "discover", forbidden)
    path = tmp_path / "trace-drag.kicad_pcb"
    stationary = str(uuid4())
    moving = str(uuid4())
    path.write_text(f'''(kicad_pcb (version 20260206) (generator "test")
 (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
 (gr_rect (start 5 5) (end 65 55) (stroke (width 0.05) (type solid)) (fill none) (layer "Edge.Cuts") (uuid "{uuid4()}"))
 (footprint "test:J" (layer "F.Cu") (at 12 18) (uuid "{uuid4()}")
   (pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (drill .7) (layers "*.Cu" "*.Mask") (net "SIG") (uuid "{uuid4()}")))
 (footprint "test:J" (layer "F.Cu") (at 46 21) (uuid "{uuid4()}")
   (pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (drill .7) (layers "*.Cu" "*.Mask") (net "SIG") (uuid "{uuid4()}")))
 (segment (start 12 18) (end 19 21) (width .3) (layer "F.Cu") (net "SIG") (uuid "{stationary}"))
 (segment (start 19 21) (end 46 21) (width .3) (layer "F.Cu") (net "SIG") (uuid "{moving}"))
 (segment (start 20 37) (end 45 37) (width .3) (layer "F.Cu") (net "KEEP") (uuid "{uuid4()}"))
)
''', encoding="utf-8", newline="")
    return path, moving, stationary


def test_drag_track_from_canvas_and_undo_exact_bytes(connected_track, qtbot, tmp_path):
    path, moving, stationary = connected_track
    original = path.read_bytes()
    service = NativeBoardService()
    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    window = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=tmp_path,
                          footprint_directory=tmp_path, board_service=service)
    qtbot.addWidget(window)
    window.show()
    assert window.open_board(path)
    qtbot.waitUntil(lambda: bool(window._shown_revision) and window._task is None)
    preview = window.preview
    frames = _catch_drag_frames(preview)
    start, intermediate, end = (_at(preview, x, y) for x, y in ((30, 21), (30, 24), (31, 26)))
    qtbot.mousePress(preview.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(preview.viewport(), intermediate)
    qtbot.waitUntil(lambda: len(frames) == 1)
    _assert_connected_copper_frame(frames[0], (46, 21))
    qtbot.mouseMove(preview.viewport(), end)
    qtbot.waitUntil(lambda: len(frames) == 2)
    _assert_connected_copper_frame(frames[1], (46, 21))
    assert frames[0] != frames[1] and not preview._plot_item.isVisible()
    assert preview._track_ghost is None
    assert path.read_bytes() == original
    qtbot.mouseRelease(preview.viewport(), Qt.MouseButton.LeftButton, pos=end)
    qtbot.waitUntil(lambda: window.status.text().startswith("Moved copper segment"))
    assert window._airwire_count == 0
    tracks = {item["uuid"]: item for item in service.preview_snapshot(path)[1]["tracks"]}
    assert tracks[moving]["start"] == pytest.approx((20, 26), abs=.15)
    assert tracks[moving]["end"] == pytest.approx((47, 26), abs=.15)
    assert tracks[stationary]["start"] == (12, 18)
    assert tracks[stationary]["end"] == (19, 21)

    window.findChild(QAction, "pcbUndo").trigger()
    qtbot.waitUntil(lambda: window._task is None and path.read_bytes() == original)


def _at(preview, x, y):
    return preview.mapFromScene(preview._board_to_scene.map(QPointF(x, y)))


def _catch_drag_frames(preview):
    frames = []
    display = preview._live_route._display

    def capture(svg):
        display(svg)
        if svg is not None:
            frames.append(svg)

    preview._live_route._display = capture
    return frames


def _assert_connected_copper_frame(svg, last_point):
    ns = {"s": "http://www.w3.org/2000/svg"}
    copper = fromstring(svg).find(".//s:g[@data-layer='F.Cu']", ns)
    tracks = []
    for path in copper.findall("s:path", ns):
        points = path.get("d", "").split()
        if len(points) != 6 or points[3] != "L":
            continue
        first, last = tuple(map(float, points[1:3])), tuple(map(float, points[4:6]))
        if first[1] != 37 or last[1] != 37:  # The unrelated KEEP net.
            tracks.append({"start": first, "end": last, "width": .3, "layer": "F.Cu", "net": "SIG"})
    assert tracks
    assert ((19, 21), (46, 21)) not in [(row["start"], row["end"]) for row in tracks]
    pads = [{"net": "SIG", "x": x, "y": y, "layers": ("F.Cu",), "size": (1.6, 1.6), "shape": "circle"}
            for x, y in ((12, 18), last_point)]
    assert not net_connections({"info": {"copper_layers": ("F.Cu", "B.Cu")},
                                "design": {"pads": pads, "tracks": tracks}})


def test_drag_footprint_visibly_reroutes_before_release(connected_track, qtbot, tmp_path):
    path, _, _ = connected_track
    original = path.read_bytes()
    service = NativeBoardService()
    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    view = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=tmp_path,
                        footprint_directory=tmp_path, board_service=service)
    qtbot.addWidget(view)
    view.show()
    assert view.open_board(path)
    qtbot.waitUntil(lambda: bool(view._shown_revision) and view._task is None)
    preview = view.preview
    frames = _catch_drag_frames(preview)
    start, end = (_at(preview, x, y) for x, y in ((46, 21), (48, 27)))
    qtbot.mousePress(preview.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(preview.viewport(), end)
    qtbot.waitUntil(lambda: len(frames) == 1)
    edits = preview._live_route._displayed["properties"]
    _assert_connected_copper_frame(frames[0], (edits["x"], edits["y"]))
    assert path.read_bytes() == original and not preview._plot_item.isVisible()
    qtbot.mouseRelease(preview.viewport(), Qt.MouseButton.LeftButton, pos=end)
    qtbot.waitUntil(lambda: view._task is None and path.read_bytes() != original)
    assert not service.board_airwires(path).connections


@pytest.mark.parametrize("cancelled", [False, True])
def test_finished_drag_discards_a_late_connected_frame(connected_track, qtbot, monkeypatch, cancelled):
    from hashlib import sha256

    path, _, _ = connected_track
    saved = path.read_bytes()
    service = NativeBoardService()
    layers = ("F.Cu", "Edge.Cuts")
    preview = BoardPreview()
    qtbot.addWidget(preview)
    preview.show()
    _, design, airwires, *_ = service.preview_snapshot(path)
    preview.set_plot(service.render_svg(path, layers), airwires=airwires)
    preview.set_tracks(design["tracks"])
    preview.set_drag_preview_source(path, sha256(saved).hexdigest(), layers)
    frames = _catch_drag_frames(preview)
    requests = []
    preview.track_move_requested.connect(lambda *args: requests.append(args))
    start, first, final = (_at(preview, x, y) for x, y in ((30, 21), (30, 24), (31, 26)))
    qtbot.mousePress(preview.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(preview.viewport(), first)
    qtbot.waitUntil(lambda: len(frames) == 1)
    started, resume = Event(), Event()
    render = NativeDragSnapshot.render

    def delay_frame(snapshot, *args, **kwargs):
        started.set()
        assert resume.wait(3)
        return render(snapshot, *args, **kwargs)

    monkeypatch.setattr(NativeDragSnapshot, "render", delay_frame)
    try:
        qtbot.mouseMove(preview.viewport(), final)
        qtbot.waitUntil(started.is_set)
        if cancelled:
            qtbot.keyClick(preview, Qt.Key.Key_Escape)
        qtbot.mouseRelease(preview.viewport(), Qt.MouseButton.LeftButton, pos=final)
        assert preview._plot_item.isVisible() == cancelled
    finally:
        resume.set()
    qtbot.waitUntil(lambda: preview._live_route._task is None)
    assert len(frames) == 1 and preview._plot_item.isVisible() == cancelled
    assert len(requests) == (0 if cancelled else 1)
    if not cancelled:
        preview.set_plot(service.render_svg(path, layers), airwires=airwires)
        assert preview._plot_item.isVisible()
    assert path.read_bytes() == saved


def test_repeated_drag_replaces_generated_links_and_rejects_clearance_violation(connected_track):
    path, moving, stationary = connected_track
    # Recreate the native service on every move to prove persisted ownership.
    for _ in range(4):
        service = NativeBoardService()
        assert move_track(service, path, uuid=moving, dx=0, dy=2)["reconnected_leads"] == 2
        assert not service.board_airwires(path).connections
        snapshot = service.preview_snapshot(path)[1]
        assert len(snapshot["tracks"]) <= 7
        groups = [group for group in load_board(path).all("group") if group.value().startswith("SimuLab Track Links:")]
        assert len(groups) == 1
        assert stationary not in groups[0].get("members").items
    before = path.read_bytes()
    with pytest.raises(ValueError, match="clearance"):
        move_track(service, path, uuid=moving, dx=0, dy=8)
    assert path.read_bytes() == before


def test_drag_track_reconnects_its_middle_branch_without_moving_locked_copper(connected_track):
    path, moving, _ = connected_track
    document = load_board(path)
    branch = new_track(document, (31., 21.), (31., 31.), "F.Cu", "SIG", .3)
    branch.set("locked", "yes")
    path.write_text(document.dump(), encoding="utf-8", newline="")
    old_branch = next(item.dump() for item in load_board(path).all("segment") if item.identity == branch.identity)
    service = NativeBoardService()
    assert not service.board_airwires(path).connections
    assert move_track(service, path, uuid=moving, dx=0, dy=-5)["reconnected_leads"] == 3
    assert not service.board_airwires(path).connections
    new_branch = next(item.dump() for item in load_board(path).all("segment") if item.identity == branch.identity)
    assert new_branch == old_branch
    before = path.read_bytes()
    with pytest.raises(ValueError, match="Unlock"):
        move_track(service, path, uuid=branch.identity, dx=2, dy=0)
    assert path.read_bytes() == before
