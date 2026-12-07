"""Verify that one-click PCB updates replace only owned routes in a staged board."""

import pytest

from simulab_desktop.pcb.generation import generate_board
from simulab_desktop.pcb.kicad import KiCadToolchain


def test_generate_board_can_reroute_a_changed_net_without_losing_board(tmp_path, monkeypatch):
    try:
        kicad = KiCadToolchain.discover()
    except FileNotFoundError as error:
        pytest.skip(str(error))

    def plan(net):
        return {"name": "Transactional copper", "width": 30, "height": 20, "warnings": [], "parts": [
            {"id": identity, "kind": "resistor", "label": reference, "reference": reference,
             "reference_prefix": "R", "mapped_pads": ["1", "2"], "pads": {pad: net},
             "footprint": "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal"}
            for identity, reference, pad in (("resistor-1", "R1", "2"), ("resistor-2", "R2", "1"))
        ]}

    board = tmp_path / "automatic.kicad_pcb"
    too_small = tmp_path / "too-small.kicad_pcb"
    with pytest.raises(ValueError, match="does not fit"):
        generate_board(kicad, too_small, {**plan("BEFORE"), "width": 5})
    assert not too_small.exists()
    synced, routed = generate_board(kicad, board, plan("BEFORE"))
    assert synced["added"] == 2 and routed.tracks_added > 0
    original = board.read_bytes()
    _, repeated = generate_board(kicad, board, plan("BEFORE"))
    assert not repeated.changed and board.read_bytes() == original

    from simulab_desktop.pcb import autorouting

    def fail_to_route(_toolchain, staged):
        assert b'"AFTER"' in staged.read_bytes()
        raise ValueError("No viable route")

    with monkeypatch.context() as temporary:
        temporary.setattr(autorouting, "route_board", fail_to_route)
        with pytest.raises(ValueError, match="No viable route"):
            generate_board(kicad, board, plan("AFTER"))
    assert board.read_bytes() == original

    synced, rerouted = generate_board(kicad, board, plan("AFTER"))
    assert synced["updated"] == 2 and rerouted.tracks_added > 0
    assert b'SimuLab Auto Route: AFTER' in board.read_bytes()
    assert b'SimuLab Auto Route: BEFORE' not in board.read_bytes()
    assert not kicad.board_airwires(board).connections
