"""Verify routing defaults persist in the actual KiCad project format."""

import json
import subprocess

import pytest

from simulab_desktop.pcb.kicad import KiCadToolchain
from simulab_desktop.pcb.routing import RoutingDefaults, read_routing_defaults, save_routing_defaults


def test_routing_defaults_preserve_existing_classes_and_reject_stale_writes(tmp_path):
    board = tmp_path / "design.kicad_pcb"
    board.write_bytes(b"board-geometry")
    project = board.with_suffix(".kicad_pro")
    keep = {"name": "Power", "track_width": 1.2, "clearance": 0.4}
    project.write_text(json.dumps({"board": {"design_settings": {"rules": {"min_track_width": 0.18}}},
                                   "net_settings": {"classes": [keep], "untouched": 2}}), encoding="utf-8")
    current, revision = read_routing_defaults(board)
    assert current == RoutingDefaults()
    with pytest.raises(ValueError, match="board minimum"):
        save_routing_defaults(board, RoutingDefaults(0.15, 0.34), revision)
    expected = RoutingDefaults(0.67, 0.34)
    assert save_routing_defaults(board, expected, revision) == project
    saved = json.loads(project.read_text(encoding="utf-8"))
    assert saved["net_settings"]["classes"] == [keep, {"name": "Default", "track_width": 0.67, "clearance": 0.34}]
    assert saved["net_settings"]["untouched"] == 2 and board.read_bytes() == b"board-geometry"
    assert read_routing_defaults(board)[0] == expected
    with pytest.raises(ValueError, match="changed on disk"):
        save_routing_defaults(board, RoutingDefaults(0.7, 0.4), revision)


def test_ki_cad_drc_reads_saved_routing_clearance(tmp_path):
    try:
        toolchain = KiCadToolchain.discover()
    except (OSError, RuntimeError, ValueError) as error:
        pytest.skip(f"KiCad unavailable: {error}")
    board = tmp_path / "parallel.kicad_pcb"
    script = """
import pcbnew as p
import sys
board = p.BOARD()
for name, y in [('NET_A', 10), ('NET_B', 10.45)]:
    net = p.NETINFO_ITEM(board, name)
    board.Add(net)
    track = p.PCB_TRACK(board)
    track.SetStart(p.VECTOR2I(p.FromMM(10), p.FromMM(y)))
    track.SetEnd(p.VECTOR2I(p.FromMM(20), p.FromMM(y)))
    track.SetWidth(p.FromMM(0.2))
    track.SetLayer(p.F_Cu)
    track.SetNet(net)
    board.Add(track)
assert p.SaveBoard(sys.argv[1], board)
"""
    subprocess.run([str(toolchain.python), "-c", script, str(board)], capture_output=True, check=True, timeout=40)
    original = board.read_bytes()
    save_routing_defaults(board, RoutingDefaults(0.67, 0.34), None)
    report = toolchain.run_drc(board)
    error, = [item for item in report["violations"] if item["type"] == "clearance"]
    assert "0.3400 mm" in error["description"] and "0.2500 mm" in error["description"]
    assert board.read_bytes() == original
