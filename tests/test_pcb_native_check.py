"""Verify the native board report checks geometry, copper and connectivity in process."""

from simulab_desktop.pcb.native_document import inspect_board, parse


_BOARD = '''(kicad_pcb
  (version 20260206)
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
  (gr_rect (start 0 0) (end 30 20) (stroke (width .05) (type default)) (layer "Edge.Cuts"))
  (footprint "Test:Pad" (layer "F.Cu") (at 5 5) (uuid "footprint-a")
    (property "Reference" "J1")
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "SIGNAL") (uuid "first")))
  (footprint "Test:Pad" (layer "F.Cu") (at 24 5) (uuid "footprint-b")
    (property "Reference" "J2")
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "SIGNAL") (uuid "last")))
  (segment (start 5 5) (end 14 5) (width .1) (layer "F.Cu") (net "SIGNAL") (uuid "thin"))
  (segment (start 10 4) (end 10 6) (width .3) (layer "F.Cu") (net "OTHER") (uuid "overlap"))
  (segment (start 8 4) (end 8 6) (width .3) (layer "B.Cu") (net "ISOLATED") (uuid "rear"))
  (via (at 29.99 16) (size .3) (drill .4) (layers "F.Cu" "B.Cu") (net "TEST") (uuid "bad-via")))'''


def test_local_check_reports_board_limits_same_layer_clearance_and_unrouted_nets():
    from simulab_desktop.pcb.native_check import check_document

    inspection = inspect_board(parse(_BOARD))
    project = {"board": {"design_settings": {"rules": {"min_track_width": .15, "min_copper_edge_clearance": .25}}}}
    result = check_document(inspection, project)

    by_type = {}
    for issue in result["violations"]:
        by_type.setdefault(issue["type"], set()).update(row["uuid"] for row in issue["items"])
    assert by_type["track_width"] == {"thin"}
    assert by_type["clearance"] == {"thin", "overlap"}
    assert "bad-via" in by_type["copper_edge_clearance"]
    assert "bad-via" in by_type["drill_out_of_range"]
    assert any(row["net"] == "SIGNAL" for row in result["unconnected_items"])
    assert "custom" in result["scope"].lower()


def test_outline_validation_does_not_invent_copper_errors_for_missing_outline():
    from simulab_desktop.pcb.native_check import check_document

    root = parse(_BOARD)
    root.items.remove(root.get("gr_rect"))
    result = check_document(inspect_board(root), {})
    types = {row["type"] for row in result["violations"]}
    assert "invalid_outline" in types
    assert "copper_edge_clearance" not in types
