"""Verify autosaved copper search without calling the KiCad executable."""

import pytest

from simulab_desktop.pcb.native_autoroute import route_document
from simulab_desktop.pcb.native_connectivity import net_connections
from simulab_desktop.pcb.native_document import inspect_board, parse


def _crossing(*, keepout=False):
    pads = "".join(
        f'''(footprint "Test:F1" (layer "F.Cu") (at {x} {y}) (uuid "{net}{index}")
              (property "Reference" "{net}{index}")
              (pad "1" smd rect (at 0 0) (size 1.5 1.5) (layers "F.Cu" "F.Paste" "F.Mask")
                (net "{net}") (uuid "pad-{net}{index}")))'''
        for net, positions in (("H", ((13, 25), (37, 25))), ("V", ((25, 13), (25, 37))))
        for index, (x, y) in enumerate(positions, 1)
    )
    zone = '''(zone (layers "F.Cu" "B.Cu") (uuid "keepout")
            (keepout (tracks not_allowed) (vias not_allowed) (pads allowed) (footprints allowed))
            (polygon (pts (xy 11 11) (xy 39 11) (xy 39 39) (xy 11 39))))''' if keepout else ""
    return parse(f'''(kicad_pcb (version 20260206)
                    (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
                    (gr_rect (start 10 10) (end 40 40) (layer "Edge.Cuts") (uuid "outline"))
                    {pads}{zone})''')


def test_native_auto_router_crosses_without_shorting_and_preserves_an_already_routed_board():
    board = _crossing()
    result = route_document(board, {})
    assert result.changed and result.tracks_added >= 4 and result.vias_added == 2
    assert not net_connections(inspect_board(board))
    assert len(board.all("group")) == 2
    serialized = board.dump()
    assert not route_document(board, {}).changed
    assert board.dump() == serialized


def test_native_auto_router_preserves_board_when_blocked_by_keepout():
    board = _crossing(keepout=True)
    original = board.dump()
    with pytest.raises(ValueError, match="path|route"):
        route_document(board, {}, time_limit=1.)
    assert board.dump() == original


def test_native_auto_router_uses_grid_to_detour_around_copper_keepout():
    board = parse('''(kicad_pcb (version 20260206)
        (layers (0 "F.Cu" signal) (25 "Edge.Cuts" user))
        (gr_rect (start 10 10) (end 30 30) (layer "Edge.Cuts"))
        (footprint "Test:A" (layer "F.Cu") (at 12 20) (uuid "a")
          (pad "1" smd rect (at 0 0) (size 1.5 1.5) (layers "F.Cu") (net "A") (uuid "p1")))
        (footprint "Test:B" (layer "F.Cu") (at 28 20) (uuid "b")
          (pad "1" smd rect (at 0 0) (size 1.5 1.5) (layers "F.Cu") (net "A") (uuid "p2")))
        (zone (layer "F.Cu") (keepout (tracks not_allowed))
          (polygon (pts (xy 18 17) (xy 22 17) (xy 22 23) (xy 18 23)))))''')
    result = route_document(board, {})
    assert result.changed and result.vias_added == 0
    assert 16 < result.length_mm < 25
    assert not net_connections(inspect_board(board))
