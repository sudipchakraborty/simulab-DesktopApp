"""Board text and geometry used by the local editor."""

from simulab_desktop.pcb.native_document import inspect_board, parse, quoted


def test_native_document_preserves_untouched_bytes_around_edits():
    original = '\ufeff(kicad_pcb\r\n\t(footprint "library:part" (at 4 5) (private "a\\\\b"))\r\n\t(unknown (data "a\\\"b"))\r\n)\r\n'
    board = parse(original)
    assert board.dump() == original
    fp = board.get("footprint")
    fp.get("at").items[0] = "8"
    fp.items[0] = quoted("other:part")
    expected = original.replace('"library:part"', '"other:part"').replace('(at 4 5)', '(at 8 5)')
    assert board.dump() == expected


def test_geometry_resolves_rotation_layers_nets_and_nested_lock():
    board = parse('''(kicad_pcb
      (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
      (net 1 "SIGNAL")
      (gr_rect (start 0 0) (end 20 15) (stroke (width .05) (type default)) (layer "Edge.Cuts") (uuid "edge"))
      (footprint "Test:TwoPin" (at 10 8 90) (layer "F.Cu") (uuid "part")
        (property "Reference" "R1")
        (pad "1" thru_hole circle (at 2 0 90) (size 1.5 1.5) (drill .6) (layers "*.Cu" "*.Mask")
          (net 1 "SIGNAL") (uuid "p1"))
        (pad "2" smd rect (at 0 2 90) (size 2 1) (layers "F.Cu" "F.Paste" "F.Mask")
          (net "SIGNAL") (uuid "p2")))
      (segment (start 10 6) (end 8 6) (width .25) (layer "B.Cu") (net 1) (uuid "track"))
      (via (at 8 6) (size .6) (drill .3) (layers "F.Cu" "B.Cu") (net "SIGNAL") (uuid "via"))
      (group "outer" (locked yes) (uuid "outer") (members "inner"))
      (group "inner" (uuid "inner") (members "part" "track")))''')
    layout = inspect_board(board)
    assert layout["info"]["copper_layers"] == ["F.Cu", "B.Cu"]
    assert layout["info"]["footprint_locations"][0]["group_locked"]
    design = layout["design"]
    assert design["outline"] == {"x": 0, "y": 0, "width": 20, "height": 15}
    one, two = design["pads"]
    assert (one["x"], one["y"], one["layers"], one["net"], one["drill"]) == (10, 6, ("F.Cu", "B.Cu"), "SIGNAL", (.6, .6))
    assert (two["x"], two["y"], two["layers"], two["net"]) == (12, 8, ("F.Cu",), "SIGNAL")
    assert design["tracks"][0]["locked"] and design["tracks"][0]["net"] == "SIGNAL"
    assert design["vias"][0]["layers"] == ("F.Cu", "B.Cu")
