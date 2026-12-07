"""Exercise disk-compatible copper zones and native geometry without external tools."""

import pytest

from simulab_desktop.pcb.native_copper_pour import discard_generated_zone_fills, pour_copper, refill_generated_zones
from simulab_desktop.pcb.native_document import inspect_board, parse, quoted


_BOARD = '''(kicad_pcb (version 20260206) (generator "test")
(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
(gr_rect (start 0 0) (end 100 60) (stroke (width 0.1) (type default)) (fill no) (layer "Edge.Cuts"))
(gr_circle (center 50 30) (end 53 30) (stroke (width 0.1) (type default)) (fill no) (layer "Edge.Cuts"))
(footprint "test:pad" (layer "F.Cu") (at 10 10)
  (pad "1" smd circle (at 0 0) (size 2 2) (layers "F.Cu") (net "GND")))
(footprint "test:pad" (layer "F.Cu") (at 80 45)
  (pad "2" smd roundrect (at 0 0 30) (size 3 1) (layers "F.Cu") (roundrect_rratio .25) (net "GND")))
(footprint "test:pad" (layer "F.Cu") (at 28 31)
  (pad "3" smd oval (at 0 0 45) (size 5 2) (layers "F.Cu") (net "SIG")))
(segment (start 48 10) (end 75 10) (width 1) (layer "F.Cu") (net "SIG"))
(segment (start 5 40) (end 95 40) (width 1) (layer "B.Cu") (net "SIG"))
)'''

_REQUEST = {"operation": "copper-pour", "points": [(0, 0), (100, 0), (100, 60), (0, 60)],
            "layer": "F.Cu", "net": "GND", "clearance": .3}


def _geometry(board):
    from shapely import make_valid, union_all
    from shapely.geometry import Polygon

    inspection = inspect_board(board)
    fills = inspection["design"]["zone_fills"]
    return union_all([make_valid(Polygon(fill["points"])) for fill in fills])


def test_copper_pour_connects_same_net_and_leaves_holes_and_other_layer_clear():
    from shapely.geometry import Point, box

    from simulab_desktop.pcb.native_connectivity import net_connections

    board = parse(_BOARD)
    assert "GND" in net_connections(inspect_board(board))
    outcome = pour_copper(board, inspect_board(board), _REQUEST, {})
    assert outcome["changed"] and outcome["filled_regions"] == 1
    reread = parse(board.dump())
    area = _geometry(reread)
    assert not area.covers(Point(50, 30))
    assert area.distance(Point(50, 30)) >= 3.249
    assert area.covers(Point(40, 40)), "Rear copper must not cut a front copper zone."
    assert not area.intersects(box(50, 9.25, 55, 10.75))
    assert not area.covers(Point(28, 31))
    assert not area.covers(Point(.1, .1))
    assert "GND" not in net_connections(inspect_board(reread))
    assert reread.all("zone")[0].get("fill").value() == "yes"


def test_copper_validation_rejects_unavailable_layers_crossed_outlines_and_orphans_atomically():
    cases = (({"layer": "In7.Cu"}, "copper layer"),
             ({"points": [(1, 1), (12, 12), (12, 1), (1, 12)]}, "simple polygon"),
             ({"points": [(8, 24), (17, 24), (17, 28), (8, 28)]}, "contact"))
    for override, message in cases:
        board = parse(_BOARD)
        with pytest.raises(ValueError, match=message):
            pour_copper(board, inspect_board(board), {**_REQUEST, **override}, {})
        assert board.dump() == _BOARD


def test_refill_updates_saved_copper_around_changed_geometry():
    from shapely.geometry import Point

    board = parse(_BOARD)
    pour_copper(board, inspect_board(board), _REQUEST, {})
    assert _geometry(board).covers(Point(44, 40))
    segment = board.all("segment")[0]
    segment.set("start", 40, 40)
    segment.set("end", 49, 40)
    outcome = refill_generated_zones(board, {})
    assert outcome["changed"] and outcome["zones"] == 1
    assert not _geometry(parse(board.dump())).covers(Point(44, 40))


def test_provisional_edit_clears_only_managed_fills_and_leaves_outlines():
    from simulab_desktop.pcb.native_clearance import NativeClearance, routing_rules

    board = parse(_BOARD)
    pour_copper(board, inspect_board(board), _REQUEST, {})
    own = board.all("zone")[0]
    other = parse(own.dump())
    other.set("name", quoted("Imported zone"))
    other.set("layer", quoted("B.Cu"))
    for fill in other.all("filled_polygon"):
        fill.set("layer", quoted("B.Cu"))
    board.items.append(other)
    unchanged = other.dump()
    rules = routing_rules({}, "SIG")

    geometry = NativeClearance(inspect_board(board)["design"])
    assert geometry.hits((43, 37), (45, 37), ("F.Cu",), "SIG", .1, rules)
    assert discard_generated_zone_fills(board)
    assert own.get("polygon") is not None and own.get("filled_polygon") is None
    assert other.dump() == unchanged
    geometry = NativeClearance(inspect_board(board)["design"])
    assert not geometry.hits((43, 37), (45, 37), ("F.Cu",), "SIG", .1, rules)
    assert refill_generated_zones(board, {})["filled_regions"] == 1


def test_pour_writes_numeric_legacy_net_fields():
    legacy = _BOARD.replace("(version 20260206)", "(version 20241229) (net 1 \"GND\") (net 2 \"SIG\")")
    legacy = legacy.replace('(net "GND")', '(net 1 "GND")').replace('(net "SIG")', '(net 2 "SIG")')
    board = parse(legacy)
    pour_copper(board, inspect_board(board), _REQUEST, {})
    zone = board.get("zone")
    assert zone.get("net").value() == "1"
    assert zone.get("net_name").value() == "GND"


def test_isolated_copper_does_not_join_or_cover_existing_nets():
    from shapely.geometry import Point

    from simulab_desktop.pcb.native_connectivity import net_connections

    board = parse(_BOARD)
    before = net_connections(inspect_board(board))
    outcome = pour_copper(board, inspect_board(board), {**_REQUEST, "net": ""}, {})
    assert outcome["changed"] and outcome["filled_regions"] == 1
    copper = _geometry(parse(board.dump()))
    assert copper.covers(Point(15, 15)) and not copper.covers(Point(10, 10))
    assert net_connections(inspect_board(board)) == before


def test_file_transaction_refills_after_pad_move_and_keeps_noop_bytes(tmp_path, monkeypatch):
    from shapely.geometry import Point

    from simulab_desktop.pcb.native_board import NativeBoardService

    board_path = tmp_path / "clearance.kicad_pcb"
    identity = "324ee0f7-4b8a-4c89-a6ad-8477e750289c"
    board = _BOARD.replace('(layer "F.Cu") (at 28 31)', f'(layer "F.Cu") (at 28 31) (uuid "{identity}")')
    board_path.write_text(board, encoding="utf-8")
    service = NativeBoardService()

    def external_call(*_args, **_kwargs):
        pytest.fail("Native copper edits cannot launch external processes")

    monkeypatch.setattr("subprocess.Popen", external_call)
    assert service.apply_canvas_edit(board_path, _REQUEST)["changed"]
    stored = board_path.read_bytes()
    assert not _geometry(parse(stored.decode())).covers(Point(28, 31))
    assert not service.edit_footprint(board_path, identity, x=28.)["changed"]
    assert board_path.read_bytes() == stored
    assert service.edit_footprint(board_path, identity, x=38.)["changed"]
    copper = _geometry(parse(board_path.read_text(encoding="utf-8")))
    assert copper.covers(Point(28, 31))
    assert not copper.covers(Point(38, 31))


def test_copper_pour_settings_dialog_supplies_selected_inputs(qtbot):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QComboBox, QDialog

    from simulab_desktop.ui.pcb_copper_pour import copper_pour_options

    def select():
        dialog = QApplication.activeModalWidget()
        if not isinstance(dialog, QDialog) or dialog.objectName() != "pcbCopperPourOptions":
            return
        net = dialog.findChild(QComboBox, "pcbCopperPourNet")
        net.setCurrentIndex(net.findData("SIG"))
        dialog.accept()

    QTimer.singleShot(0, select)
    design = inspect_board(parse(_BOARD))["design"]
    settings = copper_pour_options(None, design, preferred_layer="B.Cu")
    assert settings == {"net": "SIG", "layer": "B.Cu", "clearance": .2}
