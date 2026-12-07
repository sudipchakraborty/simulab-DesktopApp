"""Verify real KiCad footprint placement, board-side and copper edits."""

import subprocess
from uuid import UUID

import pytest

from simulab_desktop.pcb.kicad import KiCadToolchain, _digest


@pytest.fixture(scope="module")
def kicad():
    try:
        return KiCadToolchain.discover()
    except FileNotFoundError as error:
        pytest.skip(str(error))


@pytest.fixture
def indicator(kicad, tmp_path):
    board = tmp_path / "indicator.kicad_pcb"
    plan = {"name": "Indicator", "width": 60, "height": 40, "parts": [
        {"id": "led", "label": "LED", "kind": "led", "reference": "D1", "reference_prefix": "D",
         "footprint": "LED_THT:LED_D5.0mm", "pads": {"2": "SIGNAL"}, "mapped_pads": ["1", "2"]},
        {"id": "resistor", "label": "220 ohm", "kind": "resistor", "reference": "R1", "reference_prefix": "R",
         "footprint": "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal",
         "pads": {"1": "SIGNAL"}, "mapped_pads": ["1", "2"]},
    ]}
    kicad.sync_board(board, plan)
    return board, plan


def _led(kicad, board):
    return next(part for part in kicad.board_info(board)["footprint_locations"] if part["id"] == "led")


def test_footprint_edits_persist_with_stable_identity_and_named_net(kicad, indicator):
    board, plan = indicator
    led = _led(kicad, board)
    identity = str(UUID(led["uuid"]))
    assert led["side"] == "front"
    assert kicad.board_info(board)["plot_origin"] == list(kicad.board_airwires(board).plot_origin)

    assert kicad.edit_footprint(board, identity, x=65, y=65, angle=90, side="back",
                               reference="D7", value="Indicator", locked=True)["changed"]
    moved = _led(kicad, board)
    assert (moved["x"], moved["y"], moved["angle"]) == pytest.approx((65, 65, 90))
    assert (moved["uuid"], moved["side"], moved["reference"], moved["value"], moved["locked"]) == (
        identity, "back", "D7", "Indicator", True,
    )
    assert len(kicad.board_airwires(board).connections) == 1

    before = board.read_bytes()
    with pytest.raises(ValueError, match="locked"):
        kicad.edit_footprint(board, identity, x=70)
    kicad.sync_board(board, plan)
    assert board.read_bytes() == before
    with pytest.raises(ValueError, match="changed"):
        kicad.edit_footprint(board, identity, locked=False, expected_revision="0" * 64)
    assert kicad.edit_footprint(board, identity, locked=False, expected_revision=_digest(board))["changed"]
    assert not _led(kicad, board)["locked"]


def test_footprint_in_locked_kicad_group_rejects_changes(kicad, indicator):
    board, _ = indicator
    lock_script = """
import pcbnew as p, sys
board = p.LoadBoard(sys.argv[1])
group = p.PCB_GROUP(board)
group.SetName('Locked assembly')
group.SetLocked(True)
board.Add(group)
group.AddItem(board.FindFootprintByReference('D1'))
p.SaveBoard(sys.argv[1], board)
"""
    subprocess.run([str(kicad.python), "-c", lock_script, str(board)], check=True, timeout=30)
    led = _led(kicad, board)
    assert led["group_locked"]
    before = board.read_bytes()
    with pytest.raises(ValueError, match="locked group"):
        kicad.edit_footprint(board, led["uuid"], angle=90)
    assert board.read_bytes() == before


def test_rotation_at_a_generated_board_edge_brings_footprint_inside(kicad, indicator):
    board, _ = indicator
    original = next(item for item in kicad.board_info(board)["footprint_locations"] if item["reference"] == "R1")
    before = board.read_bytes()
    with pytest.raises(ValueError, match="outside the board"):
        kicad.edit_footprint(board, original["uuid"], x=original["x"], y=original["y"], angle=90)
    assert board.read_bytes() == before

    assert kicad.edit_footprint(board, original["uuid"], angle=90)["changed"]
    rotated = next(item for item in kicad.board_info(board)["footprint_locations"] if item["reference"] == "R1")
    assert rotated["uuid"] == original["uuid"]
    assert rotated["angle"] == pytest.approx(90)
    assert rotated["x"] == pytest.approx(original["x"])
    assert rotated["y"] > original["y"]
    assert min(rotated["bounds"]) > 40
    assert len(kicad.board_airwires(board).connections) == 1


def test_routed_footprint_edit_clears_only_unlocked_simulab_copper(kicad, indicator):
    board, _ = indicator
    led = _led(kicad, board)
    track_script = """
import pcbnew as p, sys
board = p.LoadBoard(sys.argv[1])
first = board.FindFootprintByReference('D1').FindPadByNumber('2')
second = board.FindFootprintByReference('R1').FindPadByNumber('1')
track = p.PCB_TRACK(board)
track.SetStart(first.GetPosition())
track.SetEnd(second.GetPosition())
track.SetWidth(p.FromMM(0.25))
track.SetLayer(p.F_Cu)
track.SetNet(first.GetNet())
board.Add(track)
if sys.argv[2] == 'automatic':
    group = p.PCB_GROUP(board)
    board.Add(group)
    group.SetName('SimuLab Auto Route: SIGNAL')
    group.AddItem(track)
p.SaveBoard(sys.argv[1], board)
"""
    baseline = board.read_bytes()
    subprocess.run([str(kicad.python), "-c", track_script, str(board), "manual"], check=True, timeout=30)
    manual = board.read_bytes()
    with pytest.raises(ValueError, match="manual"):
        kicad.edit_footprint(board, led["uuid"], x=65, y=65)
    assert board.read_bytes() == manual
    board.write_bytes(baseline)
    subprocess.run([str(kicad.python), "-c", track_script, str(board), "automatic"], check=True, timeout=30)
    assert not kicad.board_airwires(board).connections
    assert kicad.edit_footprint(board, led["uuid"], x=65, y=65) == {"changed": True, "removed_tracks": 1}
    assert len(kicad.board_airwires(board).connections) == 1
