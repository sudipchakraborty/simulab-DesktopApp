"""Exercise the native PCB path with external KiCad execution disabled."""

from uuid import uuid4

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QAction


def sample_board():
    left, right, first, second = (str(uuid4()) for _ in range(4))
    return f'''(kicad_pcb (version 20260206) (generator "test")
 (general (thickness 1.6))
 (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
 (setup (pad_to_mask_clearance 0))
 (gr_rect (start 5 5) (end 65 55) (stroke (width 0.05) (type solid)) (fill none) (layer "Edge.Cuts") (uuid "{uuid4()}"))
 (footprint "local:R" (layer "F.Cu") (at 15 15) (uuid "{left}")
   (property "Reference" "R1" (at 0 -2) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))
   (pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (drill 0.7) (layers "*.Cu" "*.Mask") (net "SIG") (uuid "{first}")))
 (footprint "local:R" (layer "F.Cu") (at 38 25) (uuid "{right}")
   (property "Reference" "R2" (at 0 -2) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))
   (pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (drill 0.7) (layers "*.Cu" "*.Mask") (net "SIG") (uuid "{second}")))
)
''', (left, right, first, second)


def forbid_kicad(monkeypatch):
    from simulab_desktop.pcb import kicad

    def forbidden(*_args, **_kwargs):
        raise AssertionError("The routine PCB operation attempted to invoke KiCad.")

    monkeypatch.setattr(kicad, "_execute", forbidden)
    monkeypatch.setattr(kicad.KiCadToolchain, "discover", forbidden)


def test_native_canvas_moves_routes_unroutes_and_undoes_without_kicad(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.core.documents import new_workspace
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    original, (left, _, first, second) = sample_board()
    board = tmp_path / "native.kicad_pcb"
    board.write_text(original, encoding="utf-8", newline="")
    forbid_kicad(monkeypatch)
    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    workspace = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=tmp_path, footprint_directory=tmp_path)
    qtbot.addWidget(workspace)
    workspace.show()
    assert workspace.open_board(board)

    def ready():
        assert workspace._task is None
        assert workspace._shown_revision, workspace.status.text()

    qtbot.waitUntil(ready)
    assert workspace._airwire_count == 1
    preview = workspace.preview
    start = preview.mapFromScene(preview._board_to_scene.map(QPointF(15, 15)))
    end = preview.mapFromScene(preview._board_to_scene.map(QPointF(23, 17)))
    qtbot.mousePress(preview.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(preview.viewport(), end)
    qtbot.mouseRelease(preview.viewport(), Qt.MouseButton.LeftButton, pos=end)
    qtbot.waitUntil(ready)
    assert workspace._saved_placements[left]["x"] == pytest.approx(23, abs=.3)
    moved = board.read_bytes()

    manual = workspace.findChild(QAction, "pcbManualRoute")
    manual.trigger()
    preview.route_requested.emit(first, second, ())
    qtbot.waitUntil(ready)
    assert workspace._airwire_count == 0
    assert len(workspace._design["tracks"]) == 1
    route = board.read_bytes()
    assert b'(net "SIG")' in route

    workspace.tracks.setCurrentRow(0)
    workspace.findChild(QAction, "pcbDeleteTrack").trigger()
    qtbot.waitUntil(ready)
    assert workspace._airwire_count == 1
    workspace.findChild(QAction, "pcbUndo").trigger()
    qtbot.waitUntil(ready)
    assert board.read_bytes() == route
    workspace.findChild(QAction, "pcbUndo").trigger()
    qtbot.waitUntil(ready)
    assert board.read_bytes() == moved


def test_local_editor_rejects_stale_revisions_and_offboard_copper(tmp_path, monkeypatch):
    from simulab_desktop.pcb.design_edits import route_between_pads
    from simulab_desktop.pcb.native_board import NativeBoardService

    original, (left, _, first, second) = sample_board()
    board = tmp_path / "native.kicad_pcb"
    board.write_text(original, encoding="utf-8", newline="")
    forbid_kicad(monkeypatch)
    service = NativeBoardService()
    with pytest.raises(ValueError, match="changed"):
        service.edit_footprint(board, left, x=22, expected_revision="0" * 64)
    with pytest.raises(ValueError, match="outline|edge"):
        route_between_pads(service, board, start=first, end=second, layer="F.Cu", width=.25,
                           waypoints=((0., 0.),))
    assert board.read_bytes() == original.encode()


def test_native_flip_and_multilayer_routing_preserve_pad_geometry(tmp_path, monkeypatch):
    from simulab_desktop.pcb.design_edits import route_between_pads, unroute_net
    from simulab_desktop.pcb.native_board import NativeBoardService
    from simulab_desktop.pcb.native_document import load_board

    original, (left, _, first, second) = sample_board()
    shifted = original.replace('(at 0 0) (size 1.6', '(at 1 -2) (size 1.6', 1)
    board = tmp_path / "native.kicad_pcb"
    board.write_text(shifted, encoding="utf-8", newline="")
    forbid_kicad(monkeypatch)
    service = NativeBoardService()
    assert service.edit_footprint(board, left, side="back")["changed"]
    actual = load_board(board).all("footprint")[0]
    assert tuple(actual.get("pad").get("at").number(i) for i in range(3)) == (1, 2, 0)
    assert actual.get("property").get("effects").get("justify").value() == "mirror"
    assert not service.edit_footprint(board, left, side="back")["changed"]

    result = route_between_pads(service, board, start=first, end=second, layer="B.Cu", width=.34,
                                waypoints=((26., 20.),), transitions=((0, "F.Cu"),))
    assert result["tracks_added"] == 2 and result["vias_added"] == 1
    design = service.preview_snapshot(board)[1]
    assert {track["layer"] for track in design["tracks"]} == {"F.Cu", "B.Cu"}
    assert not service.board_airwires(board).connections
    removed = unroute_net(service, board, uuid=design["tracks"][0]["uuid"])
    assert removed["removed_tracks"] == 2 and removed["removed_vias"] == 1
    assert len(service.board_airwires(board).connections) == 1


def test_moving_a_manually_routed_pad_rebuilds_its_path(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.core.documents import new_workspace
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.pcb.design_edits import route_between_pads
    from simulab_desktop.pcb.native_board import NativeBoardService
    from simulab_desktop.pcb.native_document import load_board
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    original, (left, _, first, second) = sample_board()
    board = tmp_path / "routed.kicad_pcb"
    board.write_text(original, encoding="utf-8", newline="")
    forbid_kicad(monkeypatch)
    service = NativeBoardService()
    route_between_pads(service, board, start=first, end=second, layer="F.Cu", width=.34,
                       waypoints=((27., 20.),))
    routed_bytes = board.read_bytes()

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    workspace = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=tmp_path,
                             footprint_directory=tmp_path, board_service=service)
    qtbot.addWidget(workspace)
    workspace.show()
    assert workspace.open_board(board)
    qtbot.waitUntil(lambda: workspace._task is None and bool(workspace._shown_revision))
    preview = workspace.preview
    to_viewport = lambda x, y: preview.mapFromScene(preview._board_to_scene.map(QPointF(x, y)))
    first_point, new_point = to_viewport(15., 15.), to_viewport(21., 24.)
    qtbot.mousePress(preview.viewport(), Qt.MouseButton.LeftButton, pos=first_point)
    qtbot.mouseMove(preview.viewport(), new_point)
    qtbot.mouseRelease(preview.viewport(), Qt.MouseButton.LeftButton, pos=new_point)
    qtbot.waitUntil(lambda: workspace._task is None and not workspace._board_edit_active)
    assert workspace.status.text().startswith("Moved R1."), workspace.status.text()
    assert workspace._saved_placements[left]["x"] == pytest.approx(21., abs=.3)
    assert workspace._airwire_count == 0
    assert len(load_board(board).all("segment")) <= 2
    assert set(track["width"] for track in service.preview_snapshot(board)[1]["tracks"]) == {.34}

    moved_bytes = board.read_bytes()
    placement = workspace._saved_placements[left]
    hold = to_viewport(placement["x"], placement["y"])
    qtbot.mousePress(preview.viewport(), Qt.MouseButton.LeftButton, pos=hold)
    qtbot.keyClick(preview, Qt.Key.Key_Space)
    qtbot.keyClick(preview, Qt.Key.Key_Space)
    assert board.read_bytes() == moved_bytes
    qtbot.mouseRelease(preview.viewport(), Qt.MouseButton.LeftButton, pos=hold)
    qtbot.waitUntil(lambda: workspace.status.text().startswith("Rotated R1."))
    assert workspace._saved_placements[left]["angle"] % 360 == 180
    assert workspace._airwire_count == 0

    workspace.findChild(QAction, "pcbUndo").trigger()
    qtbot.waitUntil(lambda: workspace.status.text() == "Undid Rotate R1.")
    assert board.read_bytes() == moved_bytes
    workspace.findChild(QAction, "pcbUndo").trigger()
    qtbot.waitUntil(lambda: workspace.status.text() == "Undid Move R1.")
    assert board.read_bytes() == routed_bytes


def test_move_reconnects_all_branch_pads_and_respects_explicit_copper_locks(tmp_path, monkeypatch):
    from simulab_desktop.pcb.design_edits import route_between_pads
    from simulab_desktop.pcb.native_board import NativeBoardService
    from simulab_desktop.pcb.native_clearance import NativeClearance
    from simulab_desktop.pcb.native_document import load_board, parse
    from simulab_desktop.pcb.native_edits import new_track

    original, (left, _, first, second) = sample_board()
    board = tmp_path / "branch.kicad_pcb"
    board.write_text(original, encoding="utf-8", newline="")
    forbid_kicad(monkeypatch)
    service = NativeBoardService()
    route_between_pads(service, board, start=first, end=second, layer="F.Cu", width=.25)
    doc = load_board(board)
    doc.items.append(parse(f'''(footprint "local:R" (layer "F.Cu") (at 26.5 33) (uuid "{uuid4()}")
     (property "Reference" "J3" (at 0 -2) (layer "F.SilkS") (effects (font (size 1 1) (thickness .15))))
     (pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (drill .7) (layers "*.Cu" "*.Mask") (net "SIG") (uuid "{uuid4()}")))'''))
    new_track(doc, (26.5, 20.), (26.5, 33.), "F.Cu", "SIG", .25)
    board.write_text(doc.dump(), encoding="utf-8", newline="")

    assert service.edit_footprint(board, left, x=16, y=23)["rerouted_nets"] == 1
    doc = load_board(board)
    assert not service.board_airwires(board).connections

    design = service.preview_snapshot(board)[1]
    pad = next(pad for pad in design["pads"] if pad["uuid"] == first)
    attached = NativeClearance(design).connected_copper(pad)
    next(track for track in doc.all("segment") if track.identity in attached).set("locked", "yes")
    board.write_text(doc.dump(), encoding="utf-8", newline="")
    locked = board.read_bytes()
    with pytest.raises(ValueError, match="locked copper"):
        service.edit_footprint(board, left, x=19, y=21)
    assert board.read_bytes() == locked
