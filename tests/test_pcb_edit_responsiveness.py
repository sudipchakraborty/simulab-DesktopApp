"""Pin interactive PCB feedback while a background KiCad edit is in progress."""

from types import SimpleNamespace
from threading import Event

from PySide6.QtGui import QAction
import pytest

from simulab_desktop.core.documents import new_workspace
from simulab_desktop.core.registry import create_registry
from simulab_desktop.pcb.kicad import BoardAirwires, KiCadToolchain, _digest
from simulab_desktop.ui.pcb_workspace import PcbWorkspace


_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="80mm" height="60mm" viewBox="0 0 80 60"/>'


@pytest.fixture
def workspace_board(qtbot, tmp_path):
    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    workspace = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=tmp_path,
                             footprint_directory=tmp_path)
    qtbot.addWidget(workspace)
    workspace.show()
    board = tmp_path / "board.kicad_pcb"
    board.write_bytes(b"original")
    workspace._board = board
    workspace._shown_revision = _digest(board)
    workspace.preview.set_plot(_SVG, plot_origin=(0, 0))
    return workspace, board


def test_pending_placement_moves_again_before_validation_and_reverts_on_failure(qtbot, workspace_board):
    workspace, board = workspace_board
    workspace._design = {"pads": [{"reference": "R1", "x": 10., "y": 20., "size": (1., 1.)}]}
    workspace._show_placements([{"uuid": "resistor", "reference": "R1", "x": 10., "y": 20.,
                                 "angle": 0., "bounds": [9., 19., 11., 21.], "side": "front"}])
    workspace._select_placement("resistor")
    workspace._update_controls()
    calls = []
    finish = Event()

    def edit(_board, _identity, **options):
        calls.append(options)
        if not finish.wait(10):
            raise RuntimeError("The test did not release the background edit.")
        raise ValueError("KiCad rejected the PCB edit: test clearance violation")

    workspace._toolchain = SimpleNamespace(edit_footprint=edit)
    try:
        workspace._move_on_canvas("resistor", 30., 40.)
        qtbot.waitUntil(lambda: len(calls) == 1)
        assert workspace.preview._footprints["resistor"]["x"] == 30.
        assert len(workspace.preview._pending_artwork._items) == 3
        assert workspace.progress.height() <= 3
        turn = workspace.findChild(QAction, "pcbRotateFootprint")
        assert turn.isEnabled()
        turn.trigger()
        assert workspace.preview._footprints["resistor"]["angle"] == 90.
        assert not workspace.findChild(QAction, "pcbExportFabrication").isEnabled()
    finally:
        finish.set()

    qtbot.waitUntil(lambda: "test clearance violation" in workspace.status.text())
    assert workspace.preview._footprints["resistor"]["x"] == 10.
    assert workspace.preview._footprints["resistor"]["angle"] == 0.
    assert not workspace.preview._pending_artwork._items
    assert len(calls) == 1
    assert board.read_bytes() == b"original"


def test_manual_routes_queue_against_the_last_committed_board_revision(qtbot, workspace_board, monkeypatch):
    from simulab_desktop.pcb import design_edits

    workspace, board = workspace_board
    pads = [{"uuid": name, "reference": name, "number": "1", "label": name, "x": x, "y": y,
             "net": "signal", "layers": ("F.Cu", "B.Cu")}
            for name, x, y in (("A", 10, 10), ("B", 20, 10), ("C", 20, 20))]
    workspace._design = {"pads": pads}
    workspace.preview.set_route_pads(pads)
    workspace._toolchain = SimpleNamespace(
        preview_snapshot=lambda _board: ({}, {"pads": pads}, BoardAirwires((0, 0), ()), "", ""),
        render_svg=lambda *_args, **_kwargs: _SVG,
    )
    workspace._update_controls()
    action = workspace.findChild(QAction, "pcbManualRoute")
    action.trigger()
    started, finish = Event(), Event()
    persisted = []

    def route(_toolchain, path, *, start, end, expected_revision, **_options):
        assert expected_revision == _digest(path)
        if not persisted:
            started.set()
            assert finish.wait(10)
        path.write_text(f"{start} to {end}", encoding="utf-8")
        persisted.append((start, end, _digest(path)))
        return {"changed": True, "revision": _digest(path), "tracks_added": 1, "layer": "F.Cu"}

    monkeypatch.setattr(design_edits, "route_between_pads", route)
    try:
        workspace.preview.route_requested.emit("A", "B", ())
        qtbot.waitUntil(started.is_set)
        assert action.isEnabled()
        workspace.preview.route_requested.emit("B", "C", ())
        assert len(workspace.preview._pending_artwork._items) == 2
        assert not persisted
        workspace.preview._route_start = pads[0]
    finally:
        finish.set()

    qtbot.waitUntil(lambda: len(persisted) == 2 and workspace._task is None)
    assert workspace.preview.route_in_progress()
    workspace._end_manual_route()
    qtbot.waitUntil(lambda: workspace.status.text() == "Added 1 copper segment on F.Cu.")
    assert [row[:2] for row in persisted] == [("A", "B"), ("B", "C")]
    assert len(workspace._undo) == 2
    assert workspace._shown_revision == persisted[-1][2]
    assert not workspace.preview._pending_artwork._items


def test_checked_edit_reuses_only_the_matching_drc_baseline(tmp_path, monkeypatch):
    from pathlib import Path
    import shutil

    board = tmp_path / "layout.kicad_pcb"
    rules = board.with_suffix(".kicad_dru")
    board.write_text("original", encoding="utf-8")
    rules.write_text("initial rules", encoding="utf-8")
    toolchain = KiCadToolchain(tmp_path, tmp_path, tmp_path)
    checked = []

    def drc(_toolchain, source):
        checked.append((source.read_text(encoding="utf-8"), source.with_suffix(".kicad_dru").read_text(encoding="utf-8")))
        return {"violations": []}

    def edit(_toolchain, request, **_kwargs):
        Path(request["output"]).write_text(request["marker"], encoding="utf-8")
        return {"changed": True}

    monkeypatch.setattr(KiCadToolchain, "run_drc", drc)
    monkeypatch.setattr(KiCadToolchain, "_board_worker", edit)
    toolchain._apply_board_edit(board, {"marker": "first"})
    toolchain._apply_board_edit(board, {"marker": "second"})
    assert checked == [("original", "initial rules"), ("first", "initial rules"), ("second", "initial rules")]

    real_copy = shutil.copyfile

    def race(source, destination):
        if source == rules:
            rules.write_text("racing rules", encoding="utf-8")
        return real_copy(source, destination)

    with monkeypatch.context() as late:
        late.setattr(shutil, "copyfile", race)
        with pytest.raises(ValueError, match="rules changed while staging"):
            toolchain._apply_board_edit(board, {"marker": "failed"})
    assert board.read_text(encoding="utf-8") == "second"
    assert len(checked) == 3

    toolchain._apply_board_edit(board, {"marker": "third"})
    assert checked[-2:] == [("second", "racing rules"), ("third", "racing rules")]
