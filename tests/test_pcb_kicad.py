"""Round-trip real KiCad board files, including export and routed-copper protection."""

import json
import subprocess
import sys
from xml.etree import ElementTree

import pytest


def test_kicad_command_does_not_wait_for_a_descendant_to_close_output():
    from simulab_desktop.pcb.kicad import _execute

    external = """
import subprocess, sys
subprocess.Popen([sys.executable, "-c", "import time; time.sleep(7)"], stdout=sys.stdout, stderr=sys.stderr)
print(sys.stdin.read(), end="")
"""
    assert _execute([sys.executable, "-c", external], payload="native worker request\n", timeout=5) == "native worker request\n"


@pytest.fixture(scope="module")
def kicad():
    from simulab_desktop.pcb.kicad import KiCadToolchain

    try:
        return KiCadToolchain.discover()
    except FileNotFoundError as error:
        pytest.skip(str(error))


def _plan(net="SIM_TEST"):
    return {
        "name": "LED carrier",
        "width": 60,
        "height": 40,
        "parts": [
            {"id": "led-1", "label": "LED", "kind": "led", "reference_prefix": "D",
             "footprint": "LED_THT:LED_D5.0mm", "pads": {"2": net}, "mapped_pads": ["1", "2"]},
            {"id": "resistor-1", "label": "220 Ω", "kind": "resistor", "reference_prefix": "R",
             "footprint": "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal",
             "pads": {"1": net}, "mapped_pads": ["1", "2"]},
        ],
        "warnings": [],
    }


def test_sync_globally_known_footprints_and_export_real_artifacts(kicad, tmp_path):
    board = tmp_path / "layout.kicad_pcb"
    assert kicad.sync_board(board, _plan())["added"] == 2
    assert kicad.board_info(board)["footprints"] == 2
    assert kicad.board_info(board)["width"] == pytest.approx(60, abs=0.1)
    svg = ElementTree.fromstring(kicad.render_svg(board, ("F.Cu", "F.SilkS", "Edge.Cuts")))
    assert svg.tag.endswith("svg")
    assert svg.attrib["width"].endswith("mm")
    x, y, view_width, view_height = map(float, svg.attrib["viewBox"].split())
    assert (x, y) == pytest.approx((-0.5, -0.5), abs=0.01)
    assert (view_width, view_height) == pytest.approx((61, 41), abs=0.1)
    assert len(svg) > 1
    assert "unconnected_items" in kicad.run_drc(board)
    destination = kicad.export_fabrication(board, tmp_path / "fab")
    assert any(path.suffix in {".gbr", ".gtl"} for path in destination.iterdir())
    assert any(path.suffix == ".drl" for path in destination.iterdir())


def test_small_board_placement_uses_package_geometry(kicad, tmp_path):
    board = tmp_path / "compact.kicad_pcb"
    plan = {**_plan(), "width": 30, "height": 20}
    plan["parts"].append({
        "id": "input", "label": "5V power input", "kind": "dc-supply", "reference_prefix": "J",
        "footprint": "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-3-2-5.08_1x02_P5.08mm_Horizontal",
        "pads": {}, "mapped_pads": ["1", "2"],
    })
    assert kicad.sync_board(board, plan)["warnings"] == []
    info = kicad.board_info(board)
    assert info["footprints"] == 3
    left, top, right, bottom = info["layout_bounds"]
    assert 40 < left < right < 70
    assert 40 < top < bottom < 60
    assert {entry["reference"] for entry in info["footprint_locations"]} == {"D1", "R1", "J1"}


def test_native_move_keeps_nets_and_rejects_outside_placement(kicad, tmp_path):
    board = tmp_path / "placement.kicad_pcb"
    kicad.sync_board(board, _plan())
    assert kicad.move_footprint(board, "D1", x=65, y=65, angle=90)
    moved = next(item for item in kicad.board_info(board)["footprint_locations"] if item["reference"] == "D1")
    assert (moved["x"], moved["y"], moved["angle"]) == pytest.approx((65, 65, 90))
    assert len(kicad.board_airwires(board).connections) == 1
    saved = board.read_bytes()
    assert not kicad.move_footprint(board, "D1", x=65, y=65, angle=90)
    with pytest.raises(ValueError, match="outside"):
        kicad.move_footprint(board, "D1", x=140, y=65, angle=90)
    assert board.read_bytes() == saved


def test_sync_recovers_unrouted_footprint_parked_outside_an_old_board(kicad, tmp_path):
    board = tmp_path / "old.kicad_pcb"
    plan = _plan()
    kicad.sync_board(board, plan)
    _run_python(kicad, """
import pcbnew as p, sys
b = p.LoadBoard(sys.argv[1])
b.FindFootprintByReference("R1").SetPosition(p.VECTOR2I(p.FromMM(140), p.FromMM(55)))
p.SaveBoard(sys.argv[1], b)
print("true")
""", board)
    updated = kicad.sync_board(board, plan)
    assert updated["updated"] == 1
    assert any("previously off-board" in warning for warning in updated["warnings"])
    assert kicad.board_info(board)["layout_bounds"][2] < 100
    assert len(kicad.board_airwires(board).connections) == 1


def test_named_schematic_net_produces_a_ratline_until_its_pads_are_routed(kicad, tmp_path, monkeypatch):
    from simulab_desktop.core.documents import new_workspace
    from simulab_desktop.core.editing import connect
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.pcb.project import PcbProject, build_board_plan

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    for kind, identity in (("resistor", "a"), ("resistor", "b"), ("resistor", "spare"),
                           ("output-port", "sender"), ("input-port", "receiver")):
        part = registry.create(kind)
        part["id"] = identity
        if identity in {"sender", "receiver"}:
            part["properties"]["netName"] = "SENSE"
        circuit["components"].append(part)
    for first, second in (("a", "sender"), ("b", "receiver")):
        circuit = connect(circuit, {"componentId": first, "pinId": "1"},
                          {"componentId": second, "pinId": "P"}, registry)
    plan = build_board_plan(circuit, registry, PcbProject("Ratline test", 65, 45))
    parts = {part["id"]: part for part in plan["parts"]}
    assert parts["a"]["pads"]["1"] == parts["b"]["pads"]["1"]
    assert parts["spare"]["pads"] == {}
    board = tmp_path / "ratlines.kicad_pcb"
    kicad.sync_board(board, plan)
    monkeypatch.setattr(type(kicad), "_read_drc", lambda *_args: pytest.fail("Pad-connected groups need no DRC fallback"))
    before = board.read_bytes()
    unrouted = kicad.board_airwires(board)
    assert len(unrouted.connections) == 1
    assert board.read_bytes() == before

    route = """
import json, pcbnew as p, sys
b = p.LoadBoard(sys.argv[1])
pads = [pad for footprint in b.GetFootprints() for pad in footprint.Pads() if pad.GetNetCode() > 0]
start, finish = [pad.GetPosition() for pad in pads]
tip = p.VECTOR2I((start.x + finish.x) // 2, (start.y + finish.y) // 2)
tracks = list(b.GetTracks())
if tracks:
    tracks[0].SetEnd(finish)
else:
    track = p.PCB_TRACK(b)
    track.SetStart(start)
    track.SetEnd(tip)
    track.SetLayer(p.F_Cu)
    track.SetWidth(p.FromMM(.25))
    track.SetNet(pads[0].GetNet())
    b.Add(track)
p.SaveBoard(sys.argv[1], b)
print(json.dumps([[p.ToMM(point.x), p.ToMM(point.y)] for point in (start, finish, tip)]))
"""
    start, finish, tip = _run_python(kicad, route, board)
    assert sorted(unrouted.connections[0]) == [pytest.approx(point) for point in sorted([start, finish])]
    partial = kicad.board_airwires(board)
    assert len(partial.connections) == 1
    assert sorted(partial.connections[0]) == [pytest.approx(point) for point in sorted([tip, finish])]
    _run_python(kicad, route, board)
    assert not kicad.board_airwires(board).connections


def _run_python(kicad, script, board):
    result = subprocess.run([str(kicad.python), "-c", script, str(board)], capture_output=True,
                            encoding="utf-8", check=True, timeout=30)
    return json.loads(result.stdout)


def test_board_sync_applies_schematic_references_to_managed_footprints(kicad, tmp_path):
    board = tmp_path / "annotated.kicad_pcb"
    plan = _plan()
    kicad.sync_board(board, plan)
    plan["parts"][0]["reference"] = "R1"
    plan["parts"][1]["reference"] = "D1"
    assert kicad.sync_board(board, plan)["updated"] == 2
    info = _run_python(kicad, """
import json, pcbnew as p, sys
board = p.LoadBoard(sys.argv[1])
print(json.dumps({footprint.GetReference(): footprint.GetValue() for footprint in board.GetFootprints()}))
""", board)
    assert info == {"R1": "LED", "D1": "220 Ω"}


def test_existing_positions_and_copper_survive_safe_sync(kicad, tmp_path):
    board = tmp_path / "layout.kicad_pcb"
    kicad.sync_board(board, _plan())
    place_and_route = """
import json, sys, pcbnew as p
board = p.LoadBoard(sys.argv[1])
led = board.FindFootprintByReference("D1")
led.SetPosition(p.VECTOR2I(p.FromMM(66),p.FromMM(62)))
led.SetOrientationDegrees(90)
start = led.FindPadByNumber("2")
end = board.FindFootprintByReference("R1").FindPadByNumber("1")
track = p.PCB_TRACK(board)
track.SetStart(start.GetPosition())
track.SetEnd(end.GetPosition())
track.SetLayer(p.F_Cu)
track.SetWidth(p.FromMM(.25))
track.SetNet(start.GetNet())
board.Add(track)
extra = p.NETINFO_ITEM(board, "MANUAL_CONNECTION")
board.Add(extra)
led.FindPadByNumber("1").SetNet(extra)
p.SaveBoard(sys.argv[1], board)
print(json.dumps({"x": led.GetX(), "angle": led.GetOrientationDegrees(), "uuid": led.m_Uuid.AsString()}))
"""
    expected = _run_python(kicad, place_and_route, board)
    unsigned = board.read_bytes()
    kicad.sync_board(board, _plan())
    state = _run_python(kicad, """
import json, sys, pcbnew as p
b = p.LoadBoard(sys.argv[1])
f = b.FindFootprintByReference("D1")
print(json.dumps({"x": f.GetX(), "angle": f.GetOrientationDegrees(), "uuid": f.m_Uuid.AsString(),
                  "track_net": next(iter(b.GetTracks())).GetNetname(), "spare_net": f.FindPadByNumber("1").GetNetname()}))
""", board)
    assert state == {**expected, "track_net": "SIM_TEST", "spare_net": "MANUAL_CONNECTION"}
    assert board.read_bytes() == unsigned
    previous = board.read_bytes()
    with pytest.raises(ValueError, match="routed|copper"):
        kicad.sync_board(board, _plan("SIM_CHANGED"))
    assert board.read_bytes() == previous


def test_pad_numbers_and_kiCad_lock_are_checked_before_writing(kicad, tmp_path):
    board = tmp_path / "layout.kicad_pcb"
    broken = _plan()
    broken["parts"][0]["mapped_pads"] = ["3"]
    with pytest.raises(ValueError, match="pad"):
        kicad.sync_board(board, broken)
    assert not board.exists()
    kicad.sync_board(board, _plan())
    original = board.read_bytes()
    (tmp_path / f"~{board.name}.lck").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="open|lock"):
        kicad.sync_board(board, _plan())
    assert board.read_bytes() == original


def test_sync_requires_matching_authorization_before_removing_managed_footprints(kicad, tmp_path):
    board = tmp_path / "layout.kicad_pcb"
    kicad.sync_board(board, _plan())
    original = board.read_bytes()
    assert kicad.board_info(board)["managed_ids"] == ["led-1", "resistor-1"]

    retained = _plan()
    retained["parts"].pop(0)
    with pytest.raises(ValueError, match="Confirm.*removal"):
        kicad.sync_board(board, retained)
    assert board.read_bytes() == original

    retained["remove_ids"] = ["led-1", "resistor-1"]
    with pytest.raises(ValueError, match="Confirm.*removal"):
        kicad.sync_board(board, retained)
    assert board.read_bytes() == original

    retained["remove_ids"] = ["led-1"]
    assert kicad.sync_board(board, retained)["removed"] == 1
    assert kicad.board_info(board)["managed_ids"] == ["resistor-1"]
    assert kicad.board_info(board)["footprints"] == 1

    remaining = board.read_bytes()
    retained["parts"].clear()
    with pytest.raises(ValueError, match="Confirm.*removal"):
        kicad.sync_board(board, retained)
    assert board.read_bytes() == remaining

    retained["remove_ids"] = ["resistor-1"]
    assert kicad.sync_board(board, retained)["removed"] == 1
    assert kicad.board_info(board)["managed_ids"] == []
    assert kicad.board_info(board)["width"] == pytest.approx(60, abs=0.1)
