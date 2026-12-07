"""Verify local PCB synchronization without launching any KiCad executable."""

from pathlib import Path

import pytest


_MOD = b'''(footprint "Test_2" (version 20260206) (generator "test") (layer "F.Cu")
  (property "Reference" "REF**" (at 0 -2 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness .15))))
  (property "Value" "Test_2" (at 0 2 0) (layer "F.Fab") (effects (font (size 1 1) (thickness .15))))
  (fp_rect (start -1 -1) (end 3 1) (stroke (width .15) (type solid)) (fill no) (layer "F.SilkS"))
  (pad "1" thru_hole rect (at 0 0) (size 1.5 1.5) (drill .8) (layers "*.Cu" "*.Mask"))
  (pad "2" thru_hole circle (at 2 0) (size 1.5 1.5) (drill .8) (layers "*.Cu" "*.Mask")))'''


def _part(identity, reference, pads=None):
    return {"id": identity, "reference": reference, "reference_prefix": "R", "label": identity,
            "footprint": "Demo:Test_2", "pads": pads or {}, "mapped_pads": ["1", "2"]}


def _resolve(_source):
    return "Demo:Test_2", _MOD


def _plan(*parts, **options):
    return {"width": 60, "height": 45, "parts": list(parts), **options}


def test_native_sync_places_and_connects_parts_without_processes(monkeypatch):
    import subprocess

    from simulab_desktop.pcb.native_document import inspect_board
    from simulab_desktop.pcb.native_sync import sync_board

    def forbidden(*_args, **_options):
        pytest.fail("Native simulation update started an external process.")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    plan = _plan(_part("first", "R1", {"1": "SIG"}), _part("second", "R2", {"2": "SIG"}))
    board, stats = sync_board(None, plan, resolve=_resolve)
    initial = board.dump()
    assert stats["added"] == 2
    snapshot = inspect_board(board)
    assert snapshot["info"]["footprints"] == 2
    assert snapshot["design"]["outline"] == {"x": 40, "y": 40, "width": 60, "height": 45}
    assert [pad["net"] for pad in snapshot["design"]["pads"]].count("SIG") == 2
    _, no_op = sync_board(board, plan, resolve=_resolve)
    assert not any(no_op[key] for key in ("added", "updated", "removed"))
    assert board.dump() == initial


def test_native_sync_preserves_placement_and_blocks_removal_with_manual_copper():
    from simulab_desktop.pcb.native_document import parse
    from simulab_desktop.pcb.native_sync import sync_board

    first = _part("first", "R1", {"1": "SIG"})
    second = _part("second", "R2", {"2": "SIG"})
    board, _ = sync_board(None, _plan(first, second), resolve=_resolve)
    part = board.all("footprint")[0]
    identity = part.identity
    part.set("at", "58", "62", "90")
    board.items.append(parse('(segment (start 58 62) (end 55 65) (width .25) (layer "F.Cu") (net "SIG") '
                             '(uuid "b98666bf-196b-4d45-a791-bdbd6ea76951"))'))
    updated, stats = sync_board(board, _plan(first, second, _part("third", "R3")), resolve=_resolve)
    restored = next(row for row in updated.all("footprint") if row.identity == identity)
    assert [restored.get("at").number(index) for index in range(3)] == [58, 62, 90]
    assert stats["added"] == 1
    assert len(updated.all("footprint")) == 3
    assert updated.get("segment").dump() == board.get("segment").dump()
    original = updated.dump()
    with pytest.raises(ValueError, match="routed copper"):
        sync_board(updated, _plan(second, _part("third", "R3"), remove_ids=["first"]), resolve=_resolve)
    assert updated.dump() == original


def test_native_sync_clears_affected_generated_copper_and_keeps_other_tracks():
    from simulab_desktop.pcb.native_document import inspect_board, parse
    from simulab_desktop.pcb.native_sync import sync_board

    first = _part("first", "R1", {"1": "OLD"})
    second = _part("second", "R2", {"2": "OLD"})
    board, _ = sync_board(None, _plan(first, second), resolve=_resolve)
    owned = "a1062511-7a59-419a-93e7-78403110852e"
    unowned = "4c6e4866-435d-40b0-8baf-8b4a770fb2da"
    board.items.extend([
        parse(f'(segment (start 50 60) (end 55 65) (width .25) (layer "F.Cu") (net "OLD") (uuid "{owned}"))'),
        parse(f'(segment (start 60 60) (end 65 65) (width .25) (layer "F.Cu") (net "MANUAL") (uuid "{unowned}"))'),
        parse(f'(group "SimuLab Auto Route: OLD" (uuid "dc41c12d-9466-4177-8d4f-6e08f9e5ef55") (members "{owned}"))'),
    ])
    plan = _plan(dict(first, pads={"1": "NEW"}), dict(second, pads={"2": "NEW"}), replace_automatic_routes=True)
    updated, stats = sync_board(board, plan, resolve=_resolve)
    assert stats["updated"] == 2
    assert "Cleared 1" in " ".join(stats["warnings"])
    assert not updated.all("group")
    assert [item.identity for item in updated.all("segment")] == [unowned]
    assert [pad["net"] for pad in inspect_board(updated)["design"]["pads"]].count("NEW") == 2


def test_native_sync_keeps_legacy_numeric_net_table_and_standalone_footprint_pads(tmp_path):
    from simulab_desktop.pcb.native_document import parse
    from simulab_desktop.pcb.native_sync import inspect_footprints, sync_board

    module = Path(tmp_path) / "Test_2.kicad_mod"
    module.write_bytes(_MOD)
    assert inspect_footprints(module.parent, (module.stem,)) == {"Test_2": ("1", "2")}
    legacy = parse('''(kicad_pcb (version 20241229) (generator "test")
       (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
       (net 3 "KEEP")
       (gr_rect (start 40 40) (end 100 85) (stroke (width .05) (type solid)) (fill none) (layer "Edge.Cuts")))''')
    updated, _ = sync_board(legacy, _plan(_part("first", "R1", {"1": "SIG"})), resolve=_resolve)
    assert updated.get("version").value() == "20241229"
    assert [(row.value(0), row.value(1)) for row in updated.all("net")] == [("3", "KEEP"), ("4", "SIG")]
    assert updated.all("footprint")[0].all("pad")[0].get("net").value(1) == "SIG"


def test_native_sync_preserves_back_side_pose_and_pcb_reference_on_footprint_replacement():
    from simulab_desktop.pcb.native_document import footprint_property, inspect_board, quoted
    from simulab_desktop.pcb.native_edits import reorient_footprint
    from simulab_desktop.pcb.native_sync import sync_board

    simple = _part("first", "R1")
    board, _ = sync_board(None, _plan(simple), resolve=_resolve)
    original = board.get("footprint")
    reorient_footprint(original, 65, 65, 90, "back")
    for row in original.all("property"):
        if row.value() == "Reference":
            row.items[1] = quoted("R100")
    wider = dict(simple, footprint="Demo:Wider")
    updated, stats = sync_board(board, _plan(wider), resolve=lambda source: (
        source, _MOD.replace(b'(at 2 0)', b'(at 3 0)').replace(b'(end 3 1)', b'(end 4 1)'),
    ))
    placement, = inspect_board(updated)["info"]["footprint_locations"]
    assert stats["updated"] == 1
    assert (placement["x"], placement["y"], placement["angle"], placement["side"]) == (65, 65, 90, "back")
    assert placement["uuid"] == original.identity
    assert footprint_property(updated.get("footprint"), "Reference") == "R100"


def test_native_sync_can_use_embedded_placement_when_stock_library_is_unavailable():
    from simulab_desktop.pcb.native_document import footprint_property
    from simulab_desktop.pcb.native_sync import sync_board

    part = _part("first", "R1")
    board, _ = sync_board(None, _plan(part), resolve=_resolve)

    def unavailable(_source):
        raise FileNotFoundError("Optional library is unavailable")

    updated, stats = sync_board(board, _plan(dict(part, label="Custom value")), resolve=unavailable)
    original = board.get("footprint")
    result = updated.get("footprint")
    assert stats["updated"] == 1
    assert footprint_property(result, "Value") == "Custom value"
    assert [row.dump() for row in result.all("pad")] == [row.dump() for row in original.all("pad")]
