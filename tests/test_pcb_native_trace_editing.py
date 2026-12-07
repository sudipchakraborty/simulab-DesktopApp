"""Verify native rerouting and draggable track transactions on saved PCB files."""

from uuid import uuid4

import pytest

from simulab_desktop.pcb.design_edits import route_between_pads
from simulab_desktop.pcb.native_board import NativeBoardService


def _id():
    return str(uuid4())


def _footprint(identity, pad, name, x, y, net):
    return f'''(footprint "test:Pad" (layer "F.Cu") (at {x} {y}) (uuid "{identity}")
    (property "Reference" "{name}" (at 0 -2) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))
    (pad "1" thru_hole circle (at 0 0) (size 1.6 1.6) (drill 0.7) (layers "*.Cu" "*.Mask")
    (net "{net}") (uuid "{pad}")))'''


@pytest.fixture
def routed_board(tmp_path, monkeypatch):
    from simulab_desktop.pcb import kicad

    def unexpected(*_args, **_kwargs):
        pytest.fail("Native PCB changes attempted to call KiCad.")

    monkeypatch.setattr(kicad, "_execute", unexpected)
    board = tmp_path / "layout.kicad_pcb"
    moving = _id()
    pads = [_id() for _ in range(4)]
    rows = [_footprint(moving, pads[0], "J1", 17, 22, "SIG"), _footprint(_id(), pads[1], "J2", 47, 22, "SIG"),
            _footprint(_id(), pads[2], "J3", 18, 47, "KEEP"), _footprint(_id(), pads[3], "J4", 51, 47, "KEEP")]
    board.write_text(f'''(kicad_pcb (version 20260206) (generator "test")
    (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (17 "Dwgs.User" user) (25 "Edge.Cuts" user))
    (gr_rect (start 5 5) (end 70 62) (stroke (width 0.05) (type solid)) (fill none) (layer "Edge.Cuts") (uuid "{_id()}"))
    {' '.join(rows)})''', encoding="utf-8")
    service = NativeBoardService()
    route_between_pads(service, board, start=pads[0], end=pads[1], width=.25, layer="F.Cu",
                       waypoints=((23, 25), (31, 17), (41, 22)))
    route_between_pads(service, board, start=pads[2], end=pads[3], width=.25, layer="F.Cu")
    return service, board, moving


def _segments(service, board, net):
    return [track for track in service.preview_snapshot(board)[1]["tracks"] if track["net"] == net]


def test_repeated_footprint_moves_rebuild_a_clean_path(routed_board):
    service, board, moving = routed_board
    unrelated = _segments(service, board, "KEEP")
    for x, y in ((19, 24), (21, 26), (23, 22), (22, 20), (20, 22)):
        assert service.edit_footprint(board, moving, x=x, y=y)["changed"]
        assert len(_segments(service, board, "SIG")) <= 2
        assert not service.board_airwires(board).connections
        assert _segments(service, board, "KEEP") == unrelated


def test_dragging_track_displaces_selected_segment_with_connected_ends(routed_board):
    from simulab_desktop.pcb.design_edits import move_track

    service, board, _ = routed_board
    track = next(item for item in _segments(service, board, "SIG") if tuple(item["start"]) == (23, 25))
    unrelated = _segments(service, board, "KEEP")
    assert move_track(service, board, uuid=track["uuid"], dx=2., dy=4.)["changed"]
    shifted = next(item for item in _segments(service, board, "SIG") if item["uuid"] == track["uuid"])
    assert tuple(shifted["start"]) == (25, 29)
    assert tuple(shifted["end"]) == (33, 21)
    assert shifted["width"] == track["width"] and shifted["layer"] == track["layer"]
    assert not service.board_airwires(board).connections
    assert _segments(service, board, "KEEP") == unrelated


def test_sidebar_draws_and_pours_native_polygon_on_the_board(qtbot, routed_board):
    from PySide6.QtCore import QPointF, QTimer, Qt
    from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QPushButton

    from simulab_desktop.core.documents import new_workspace
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.pcb.native_document import load_board
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    service, board, _ = routed_board
    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    window = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=board.parent,
                          footprint_directory=board.parent, board_service=service)
    qtbot.addWidget(window)
    window.resize(1080, 700)
    window.show()
    assert window.open_board(board)
    qtbot.waitUntil(lambda: window._task is None and window._shown_revision is not None)
    preview = window.preview
    preview.fit_plot()

    def click(x, y):
        point = preview.mapFromScene(preview._board_to_scene.map(QPointF(x, y)))
        qtbot.mouseClick(preview.viewport(), Qt.MouseButton.LeftButton, pos=point)

    window.findChild(QPushButton, "pcbDraw_rectangle").click()
    click(35, 33)
    click(47, 39)
    qtbot.waitUntil(lambda: window._task is None and "Rectangle" in window.status.text())
    assert [item.get("layer").value() for item in load_board(board).all("gr_rect")] == ["Edge.Cuts", "Dwgs.User"]

    window.findChild(QPushButton, "pcbDraw_pour").click()
    for point in ((13, 12), (53, 12), (53, 33), (13, 33)):
        click(*point)

    def accept_sig():
        dialog = window.findChild(QDialog, "pcbCopperPourOptions")
        try:
            dialog.findChild(QComboBox, "pcbCopperPourNet").setCurrentText("SIG")
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        finally:
            if dialog and dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(0, accept_sig)
    qtbot.keyClick(preview, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: window._task is None and window.status.text().startswith("Poured SIG"))
    zone, = load_board(board).all("zone")
    assert zone.get("layer").value() == "F.Cu"
    assert zone.all("filled_polygon")
    assert not service.board_airwires(board).connections
