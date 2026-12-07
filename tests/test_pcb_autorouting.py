"""Drive the offline router through real KiCad boards, connectivity and rules."""

from pathlib import Path
import subprocess

import pytest

from simulab_desktop.pcb.autorouting import route_board
from simulab_desktop.pcb.kicad import KiCadToolchain


@pytest.fixture(scope="module")
def kicad():
    try:
        return KiCadToolchain.discover()
    except FileNotFoundError as error:
        pytest.skip(str(error))


def _run_python(kicad, script, board):
    result = subprocess.run(
        [str(kicad.python), "-c", script, str(board)],
        capture_output=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _crossing_board(kicad, path, *, keepout=False):
    _run_python(kicad, f"""
import pcbnew as p
import sys
b = p.BOARD()
point = lambda x, y: p.VECTOR2I(p.FromMM(x), p.FromMM(y))
def layer_set(*layers):
    result = p.LSET()
    for layer in layers:
        result.AddLayer(layer)
    return result
edge = p.PCB_SHAPE(b)
edge.SetShape(p.SHAPE_T_RECT)
edge.SetLayer(p.Edge_Cuts)
edge.SetStart(point(10, 10))
edge.SetEnd(point(40, 40))
b.Add(edge)
for net_name, points in (("H", [(13, 25), (37, 25)]), ("V", [(25, 13), (25, 37)])):
    net = p.NETINFO_ITEM(b, net_name)
    b.Add(net)
    for index, (x, y) in enumerate(points, 1):
        footprint = p.FOOTPRINT(b)
        footprint.SetReference(f"{{net_name}}{{index}}")
        footprint.SetPosition(point(x, y))
        footprint.Reference().SetVisible(False)
        footprint.Value().SetVisible(False)
        pad = p.PAD(footprint)
        pad.SetNumber("1")
        pad.SetShape(p.PAD_SHAPE_RECT)
        pad.SetAttribute(p.PAD_ATTRIB_SMD)
        pad.SetSize(point(1.5, 1.5))
        pad.SetLayerSet(layer_set(p.F_Cu, p.F_Paste, p.F_Mask))
        pad.SetPosition(point(x, y))
        pad.SetNet(net)
        footprint.Add(pad)
        b.Add(footprint)
if {keepout}:
    zone = p.ZONE(b)
    zone.SetIsRuleArea(True)
    zone.SetDoNotAllowVias(True)
    zone.SetDoNotAllowTracks(True)
    zone.SetLayerSet(layer_set(p.F_Cu, p.B_Cu))
    outline = zone.Outline()
    outline.NewOutline()
    for x, y in ((11, 11), (39, 11), (39, 39), (11, 39)):
        outline.Append(p.FromMM(x), p.FromMM(y))
    b.Add(zone)
assert p.SaveBoard(sys.argv[1], b)
""", path)


def test_local_router_routes_crossing_nets_and_is_idempotent(kicad, tmp_path):
    board = tmp_path / "crossing.kicad_pcb"
    _crossing_board(kicad, board)
    assert len(kicad.board_airwires(board).connections) == 2
    result = route_board(kicad, board)
    assert result.changed and result.tracks_added >= 2 and result.unrouted == 0
    assert result.vias_added == 2 and result.errors == 0
    assert 48 <= result.length_mm < 90
    assert not kicad.board_airwires(board).connections
    assert not [row for row in kicad.run_drc(board)["violations"] if row["severity"] == "error"]
    assert "SimuLab Auto Route: " in board.read_text(encoding="utf-8")
    routed = board.read_bytes()
    assert route_board(kicad, board).changed is False
    assert board.read_bytes() == routed


def test_local_router_preserves_board_when_connector_cannot_be_routed(kicad, tmp_path):
    board = tmp_path / "blocked.kicad_pcb"
    _crossing_board(kicad, board, keepout=True)
    original = board.read_bytes()
    with pytest.raises(ValueError, match="route|path|connection"):
        route_board(kicad, board)
    assert board.read_bytes() == original


def test_local_router_aborts_if_rules_change_while_planning(kicad, tmp_path, monkeypatch):
    board = tmp_path / "concurrent.kicad_pcb"
    _crossing_board(kicad, board)
    original = board.read_bytes()
    run_drc = KiCadToolchain.run_drc

    def changed_rules(toolchain, path):
        report = run_drc(toolchain, path)
        if Path(path).parent != board.parent:
            board.with_suffix(".kicad_dru").write_text("(version 1)\n", encoding="utf-8")
        return report

    monkeypatch.setattr(KiCadToolchain, "run_drc", changed_rules)
    with pytest.raises(ValueError, match="changed"):
        route_board(kicad, board)
    assert board.read_bytes() == original
