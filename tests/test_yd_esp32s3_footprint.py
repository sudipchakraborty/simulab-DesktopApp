"""Verify the OEM YD-ESP32-S3 geometry and safe replacement of legacy bindings."""

from shutil import copyfile

import pytest

from simulab_desktop.core.documents import new_workspace
from simulab_desktop.core.editing import connect
from simulab_desktop.core.registry import create_registry
from simulab_desktop.footprints import load_footprint
from simulab_desktop.footprints.catalog import footprint_catalog
from simulab_desktop.pcb.project import FootprintBinding, PcbProject, build_board_plan, pcb_parts
from test_pcb_kicad import _run_python, kicad


_KIND = "yd-esp32-s3"
_LEGACY = "Connector_PinHeader_2.54mm:PinHeader_2x22_P2.54mm_Vertical"
_PINS = {f"P{side}.{row}": (str(2 * (row - 1) + side),) for row in range(1, 23) for side in (1, 2)}


def _carrier():
    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    controller, resistor = registry.create(_KIND), registry.create("resistor")
    circuit["components"] = [controller, resistor]
    circuit = connect(circuit, {"componentId": controller["id"], "pinId": "P1.4"},
                      {"componentId": resistor["id"], "pinId": "1"}, registry)
    return registry, circuit, controller["id"]


def test_stock_yd_esp32s3_matches_the_oem_v14_carrier_drawing():
    entry = footprint_catalog()[_KIND]
    assert entry.mounting == "direct"
    assert entry.board_source == f"SimuLabCatalog:{_KIND}"
    assert entry.pins == _PINS
    footprint = load_footprint(entry.native_path())
    assert (footprint.body_width, footprint.body_height) == (27.94, 57.15)
    assert len(footprint.pads) == 44
    pads = {pad.pin_id: pad for pad in footprint.pads}
    assert pads.keys() == _PINS.keys()
    for side in (1, 2):
        for row in range(1, 23):
            pad = pads[f"P{side}.{row}"]
            assert pad.x == (-12.70 if side == 1 else 12.70)
            assert pad.y == pytest.approx(-26.67 + (row - 1) * 2.54)
            assert pad.number == _PINS[pad.pin_id][0]
            assert (pad.kind, pad.width, pad.height, pad.drill) == ("through_hole", 1.5, 1.5, 0.9)
            assert pad.shape == ("rect" if row == 1 else "circle")


def test_legacy_binding_is_retained_until_use_catalog_footprint_is_clicked(qtbot, tmp_path):
    from simulab_desktop.ui.pcb_widgets import FootprintAssignments

    registry, circuit, identity = _carrier()
    legacy = FootprintBinding(_LEGACY, _PINS)
    project = PcbProject("Existing carrier", bindings={identity: legacy})
    current = build_board_plan(circuit, registry, project)
    assert next(part for part in current["parts"] if part["id"] == identity)["footprint"] == _LEGACY

    assignments = FootprintAssignments(tmp_path)
    qtbot.addWidget(assignments)
    assignments.set_parts(pcb_parts(circuit, registry), project.bindings)
    assert assignments.source.text() == _LEGACY
    assert assignments.suggest.text() == "Use Catalog Footprint"
    assignments.suggest.click()
    assert assignments.source.text() == f"SimuLabCatalog:{_KIND}"
    assert assignments.bindings[identity].pins == _PINS
    assert project.bindings[identity] == legacy


def test_kicad_refuses_replacing_a_routed_legacy_module_and_builds_new_carrier(kicad, tmp_path):
    registry, circuit, identity = _carrier()
    legacy = PcbProject("Existing carrier", 110, 95, {identity: FootprintBinding(_LEGACY, _PINS)})
    existing = tmp_path / "legacy.kicad_pcb"
    assert kicad.sync_board(existing, build_board_plan(circuit, registry, legacy))["added"] == 2
    unrouted = tmp_path / "unrouted.kicad_pcb"
    copyfile(existing, unrouted)
    _run_python(kicad, """
import json, pcbnew as p, sys
board = p.LoadBoard(sys.argv[1])
module_pad, resistor_pad = [pad for part in board.GetFootprints() for pad in part.Pads() if pad.GetNetCode() > 0]
track = p.PCB_TRACK(board)
track.SetStart(module_pad.GetPosition())
track.SetEnd(resistor_pad.GetPosition())
track.SetLayer(p.F_Cu)
track.SetWidth(p.FromMM(.25))
track.SetNet(module_pad.GetNet())
board.Add(track)
p.SaveBoard(sys.argv[1], board)
print(json.dumps(True))
""", existing)
    routed_bytes = existing.read_bytes()
    corrected = build_board_plan(circuit, registry, PcbProject("Corrected carrier", 110, 95))
    with pytest.raises(ValueError, match="routed copper"):
        kicad.sync_board(existing, corrected)
    assert existing.read_bytes() == routed_bytes
    assert kicad.sync_board(unrouted, corrected)["updated"] == 1

    new_board = tmp_path / "corrected.kicad_pcb"
    assert kicad.sync_board(new_board, corrected)["added"] == 2
    lengths = _run_python(kicad, """
import json, pcbnew as p, sys
board = p.LoadBoard(sys.argv[1])
module = next(part for part in board.GetFootprints() if len(list(part.Pads())) == 44)
first = module.FindPadByNumber('1').GetPosition()
right = module.FindPadByNumber('2').GetPosition()
last = module.FindPadByNumber('43').GetPosition()
print(json.dumps([p.ToMM(right.x-first.x), p.ToMM(last.y-first.y)]))
""", new_board)
    assert lengths == pytest.approx([25.40, 53.34])
