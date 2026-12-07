"""Exercise saved manual copper and outline changes with KiCad's own parser."""

import pytest

from simulab_desktop.pcb.design_edits import delete_track, edit_track, inspect_design, resize_outline, route_between_pads
from simulab_desktop.pcb.kicad import KiCadToolchain, _execute


@pytest.fixture(scope="module")
def kicad():
    try:
        return KiCadToolchain.discover()
    except FileNotFoundError as error:
        pytest.skip(str(error))


@pytest.fixture
def layout(kicad, tmp_path):
    board = tmp_path / "manual.kicad_pcb"
    script = """
import sys
import pcbnew as p

board = p.BOARD()
def point(x, y):
    return p.VECTOR2I(p.FromMM(x), p.FromMM(y))

outline = p.PCB_SHAPE(board)
outline.SetShape(p.SHAPE_T_RECT)
outline.SetLayer(p.Edge_Cuts)
outline.SetStart(point(10, 10))
outline.SetEnd(point(40, 40))
board.Add(outline)

signal = p.NETINFO_ITEM(board, "SIG")
board.Add(signal)
ground = p.NETINFO_ITEM(board, "GND")
board.Add(ground)
for reference, x, y, net in (("J1", 15, 15, signal), ("J2", 25, 15, signal), ("J3", 20, 24, ground)):
    footprint = p.FOOTPRINT(board)
    footprint.SetReference(reference)
    footprint.SetPosition(point(x, y))
    footprint.Reference().SetVisible(False)
    footprint.Value().SetVisible(False)
    pad = p.PAD(footprint)
    pad.SetNumber("1")
    pad.SetAttribute(p.PAD_ATTRIB_PTH)
    pad.SetShape(p.PAD_SHAPE_CIRCLE)
    pad.SetSize(point(1.5, 1.5))
    pad.SetDrillSize(point(.8, .8))
    pad.SetLayerSet(p.PAD.PTHMask())
    pad.SetPosition(point(x, y))
    pad.SetNet(net)
    footprint.Add(pad)
    board.Add(footprint)
assert p.SaveBoard(sys.argv[1], board)
"""
    _execute([kicad.python, "-c", script, board])
    return board


def test_route_edit_and_remove_real_copper(kicad, layout):
    initial = inspect_design(kicad, layout)
    assert len(initial["pads"]) == 3
    start, end = [row["uuid"] for row in initial["pads"] if row["net"] == "SIG"]
    assert len(kicad.board_airwires(layout).connections) == 1
    routed = route_between_pads(kicad, layout, start=start, end=end, layer="B.Cu", width=.25,
                                waypoints=((15, 18), (25, 18)), expected_revision=initial["revision"])
    assert routed["changed"] and routed["tracks_added"] == 3
    assert not kicad.board_airwires(layout).connections
    after = inspect_design(kicad, layout)
    segment = next(row for row in after["tracks"] if row["start"][1] == row["end"][1] == 18)
    assert segment["net"] == "SIG" and segment["layer"] == "B.Cu"

    _execute([kicad.python, "-c", """
import sys
import pcbnew as p
b = p.LoadBoard(sys.argv[1])
t = next(t for t in b.GetTracks() if t.m_Uuid.AsString() == sys.argv[2])
g = p.PCB_GROUP(b)
g.SetName("SimuLab Auto Route: SIG")
b.Add(g)
g.AddItem(t)
assert p.SaveBoard(sys.argv[1], b)
""", layout, segment["uuid"]])
    original = layout.read_bytes()
    with pytest.raises(ValueError, match=r"[Cc]onnect|dangling"):
        edit_track(kicad, layout, uuid=segment["uuid"], layer="F.Cu")
    assert layout.read_bytes() == original
    assert edit_track(kicad, layout, uuid=segment["uuid"], width=.4)["changed"]
    assert "SimuLab Auto Route: SIG" not in layout.read_text(encoding="utf-8")
    assert next(row for row in inspect_design(kicad, layout)["tracks"] if row["uuid"] == segment["uuid"])["width"] == .4
    assert delete_track(kicad, layout, uuid=segment["uuid"])["changed"]
    assert len(inspect_design(kicad, layout)["tracks"]) == 2
    assert len(kicad.board_airwires(layout).connections) == 1


def test_rectangular_resize_and_invalid_manual_routes_preserve_board(kicad, layout):
    initial = inspect_design(kicad, layout)
    assert initial["outline"] == {"x": 10, "y": 10, "width": 30, "height": 30}
    start, end = [entry["uuid"] for entry in initial["pads"] if entry["net"] == "SIG"]
    other, = [entry["uuid"] for entry in initial["pads"] if entry["net"] == "GND"]
    original = layout.read_bytes()
    with pytest.raises(ValueError, match="same net"):
        route_between_pads(kicad, layout, start=start, end=other, layer="F.Cu", width=.25)
    with pytest.raises(ValueError, match="inside"):
        route_between_pads(kicad, layout, start=start, end=end, layer="F.Cu", width=.25, waypoints=((45, 15),))
    with pytest.raises(ValueError, match="KiCad rejected"):
        route_between_pads(kicad, layout, start=start, end=end, layer="F.Cu", width=.25, waypoints=((20, 24),))
    with pytest.raises(ValueError, match="outside"):
        resize_outline(kicad, layout, width=6, height=6)
    assert layout.read_bytes() == original
    assert resize_outline(kicad, layout, width=35, height=26, expected_revision=initial["revision"])["changed"]
    outline = inspect_design(kicad, layout)["outline"]
    assert outline == {"x": 10, "y": 10, "width": 35, "height": 26}
    revised = layout.read_bytes()
    with pytest.raises(ValueError, match="changed"):
        resize_outline(kicad, layout, width=36, height=26, expected_revision=initial["revision"])
    assert layout.read_bytes() == revised


def test_manual_layer_change_creates_a_via_and_unroute_removes_the_net(kicad, layout):
    from simulab_desktop.pcb.design_edits import unroute_net

    initial = inspect_design(kicad, layout)
    start, end = [pad["uuid"] for pad in initial["pads"] if pad["net"] == "SIG"]
    initial_bytes = layout.read_bytes()
    with pytest.raises(ValueError, match="waypoint"):
        route_between_pads(kicad, layout, start=start, end=end, layer="F.Cu", width=.3,
                           waypoints=((20, 15),), transitions=((1, "B.Cu"),))
    assert layout.read_bytes() == initial_bytes

    result = route_between_pads(kicad, layout, start=start, end=end, layer="F.Cu", width=.3,
                                waypoints=((20, 15),), transitions=((0, "B.Cu"),))
    assert result["tracks_added"] == 2
    assert result["vias_added"] == 1
    assert not kicad.board_airwires(layout).connections
    routed = inspect_design(kicad, layout)
    assert {track["layer"] for track in routed["tracks"]} == {"F.Cu", "B.Cu"}
    assert "(via" in layout.read_text(encoding="utf-8")

    removed = unroute_net(kicad, layout, uuid=routed["tracks"][0]["uuid"], expected_revision=routed["revision"])
    assert removed["removed_tracks"] == 2
    assert removed["removed_vias"] == 1
    assert not inspect_design(kicad, layout)["tracks"]
    assert len(kicad.board_airwires(layout).connections) == 1


def test_workspace_route_controls_save_copper_and_unroute_with_undo(qtbot, kicad, layout, monkeypatch):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QMessageBox

    from simulab_desktop.core.documents import new_workspace
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    workspace = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=layout.parent,
                             footprint_directory=layout.parent)
    qtbot.addWidget(workspace)
    workspace.show()
    assert workspace.open_board(layout)
    controls = workspace.route_controls
    preview = workspace.preview

    def ready(message):
        qtbot.waitUntil(lambda: workspace._task is None, timeout=120000)
        assert workspace._shown_revision, workspace.status.text()
        assert workspace.status.text().startswith(message), workspace.status.text()

    def click(x, y):
        point = preview.mapFromScene(preview._board_to_scene.map(QPointF(x, y)))
        qtbot.mouseClick(preview.viewport(), Qt.MouseButton.LeftButton, pos=point)

    try:
        ready("Right-drag to pan")
        assert controls.isVisible() and controls.layer.currentText() == "F.Cu"
        controls.width.set_value_mm(.34)
        preview.setFocus()
        qtbot.keyClick(preview, Qt.Key.Key_X)
        assert controls.route.isChecked()
        click(15, 15)
        controls.layer.setCurrentText("B.Cu")
        assert controls.via.isChecked()
        click(20, 15)
        assert not controls.via.isChecked()
        click(25, 15)
        ready("Added")
        saved = layout.read_bytes()
        settings = inspect_design(kicad, layout)
        assert {track["layer"] for track in settings["tracks"]} == {"F.Cu", "B.Cu"}
        assert all(track["width"] == pytest.approx(.34) for track in settings["tracks"])
        assert "(via" in layout.read_text(encoding="utf-8")

        qtbot.keyClick(preview, Qt.Key.Key_Escape)
        click(17.5, 15)
        unroute = workspace.findChild(QAction, "pcbUnrouteNet")
        assert unroute.isEnabled()
        monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
        unroute.trigger()
        ready("Unrouted SIG")
        assert workspace._airwire_count == 1
        assert not inspect_design(kicad, layout)["tracks"]
        workspace.findChild(QAction, "pcbUndo").trigger()
        ready("Undid Unroute SIG")
        assert layout.read_bytes() == saved
    finally:
        workspace.hide()


def test_history_retries_temporary_windows_file_sharing_without_overwriting_external_changes(tmp_path, monkeypatch):
    import os

    from simulab_desktop.pcb.edit_history import BoardEdit

    board = tmp_path / "history.kicad_pcb"
    board.write_bytes(b"valid unroute snapshot")
    entry = BoardEdit(b"valid route snapshot", board.read_bytes(), (None, None), "Unroute SIG")
    replace = os.replace
    attempts = []

    def locked_once(source, destination):
        attempts.append(destination)
        if len(attempts) == 1:
            error = PermissionError("temporarily opened without share-delete")
            error.winerror = 5
            raise error
        replace(source, destination)

    monkeypatch.setattr(os, "replace", locked_once)
    entry.restore(board, undo=True)
    assert attempts == [board, board]
    assert board.read_bytes() == entry.before

    def concurrent_edit(source, destination):
        attempts.append(destination)
        destination.write_bytes(b"external edit")
        error = PermissionError("temporarily opened without share-delete")
        error.winerror = 32
        raise error

    monkeypatch.setattr(os, "replace", concurrent_edit)
    with pytest.raises(ValueError, match="changed during"):
        entry.restore(board, undo=False)
    assert attempts == [board, board, board]
    assert board.read_bytes() == b"external edit"
