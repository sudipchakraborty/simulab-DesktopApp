"""Verify the OEM YD-ESP32-S3 geometry and safe replacement of legacy bindings."""

from shutil import copyfile

import pytest

from simulab_desktop.components.yd_esp32_s3 import yd_esp32_s3_n16r8_definition
from simulab_desktop.core.documents import load_document, new_workspace, parse_document, save_document, serialize_document
from simulab_desktop.core.editing import connect
from simulab_desktop.core.netlist import build_nets
from simulab_desktop.core.registry import create_registry
from simulab_desktop.footprints import load_footprint
from simulab_desktop.footprints.catalog import footprint_catalog
from simulab_desktop.pcb.native_sync import resolve_footprint
from simulab_desktop.pcb.project import FootprintBinding, PcbProject, build_board_plan, pcb_parts
from test_pcb_kicad import _run_python, kicad


_KIND = "yd-esp32-s3"
_LEGACY = "Connector_PinHeader_2.54mm:PinHeader_2x22_P2.54mm_Vertical"
_PINS = {f"P{side}.{row}": (str(2 * (row - 1) + side),) for row in range(1, 23) for side in (1, 2)}
_N16R8 = "yd-esp32-s3-n16r8"
_GROUPED_N16R8 = "yd-esp32-s3-n16r8-grouped"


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


def test_n16r8_schematic_engine_and_pcb_share_the_manufacturer_header_pins(qtbot):
    from simulab_desktop.ui.component_symbol_view import ComponentSymbolView

    registry = create_registry()
    workspace = new_workspace(registry, _N16R8)
    board = workspace["circuit"]["components"][0]
    definition = registry.get(_N16R8)
    pins = {pin["id"]: pin for pin in definition["pins"]}
    assert {identity: pin["label"] for identity, pin in pins.items()} == {
        pin["id"]: pin["label"] for pin in registry.pins(_KIND)
    }
    assert board["properties"]["memoryVariant"] == "N16R8"

    view = ComponentSymbolView(schematic_presentation=True)
    qtbot.addWidget(view)
    view.set_component(board, definition)
    symbol = view._symbol
    assert symbol.pins["P1.1"].pos().y() == pytest.approx(symbol.pins["P2.1"].pos().y())
    assert symbol.pins["P2.1"].pos().y() < symbol.pins["P2.22"].pos().y()
    assert symbol.pins["DEBUG"].pos().x() < symbol.pins["CONSOLE"].pos().x()
    labels = {label.text() for label in symbol._pin_labels if label.isVisible()}
    expected = {"4 GPIO4", "13 GPIO3", "43 GPIO43 TX", "42 GPIO44 RX", "29 GPIO48 (RGB)",
                "34 GPIO37 (PSRAM)", "33 GPIO36 (PSRAM)", "32 GPIO35 (PSRAM)"}
    assert expected <= labels

    resistor = registry.create("resistor")
    workspace["circuit"]["components"].append(resistor)
    workspace["circuit"] = connect(workspace["circuit"], {"componentId": board["id"], "pinId": "P2.16"},
                                   {"componentId": resistor["id"], "pinId": "1"}, registry)
    reopened = parse_document(serialize_document(workspace, registry), registry)["circuit"]
    assert reopened["components"][0]["kind"] == _N16R8
    for projection in (registry.engine_project, registry.browser_project):
        mapped = projection(reopened)
        assert mapped["components"][0]["kind"] == _KIND
        assert mapped["components"][0]["properties"]["memoryVariant"] == "N16R8"
        assert mapped["wires"][0]["from"]["pinId"] == "P2.16"
    plan = build_board_plan(reopened, registry, PcbProject("N16R8 carrier", 110, 95))
    carrier = next(part for part in plan["parts"] if part["id"] == board["id"])
    assert carrier["footprint"] == f"SimuLabCatalog:{_N16R8}"
    assert carrier["pads"].keys() == {"29"}


def test_grouped_n16r8_saves_independently_and_reuses_electrical_and_pcb_models(tmp_path):
    registry = create_registry()
    original_definition = registry.get(_N16R8)
    expected_original = yd_esp32_s3_n16r8_definition(registry.get(_KIND))
    grouped_definition = registry.get(_GROUPED_N16R8)
    assert original_definition["symbol"] == expected_original["symbol"]
    assert original_definition["pins"] == expected_original["pins"]
    assert grouped_definition["symbol"] != original_definition["symbol"]
    electrical_fields = ("id", "label", "electricalType", "enginePinId", "padNumber", "padNumbers")
    assert [tuple(pin.get(field) for field in electrical_fields) for pin in grouped_definition["pins"]] == [
        tuple(pin.get(field) for field in electrical_fields) for pin in original_definition["pins"]
    ]

    workspace = new_workspace(registry, _GROUPED_N16R8)
    circuit = workspace["circuit"]
    grouped = circuit["components"][0]
    original = registry.create(_N16R8, 900, 0)
    circuit["components"].append(original)
    nets = build_nets(circuit, registry)
    terminal_groups = {}
    for controller in (original, grouped):
        terminal_groups[controller["id"]] = {
            frozenset(pin["pinId"] for pin in net["endpoints"])
            for net in nets if all(pin["componentId"] == controller["id"] for pin in net["endpoints"])
        }
    assert terminal_groups[original["id"]] == terminal_groups[grouped["id"]]
    assert sum(map(len, terminal_groups[grouped["id"]])) == 46

    for position, pin_id in enumerate(("P1.4", "P1.5"), start=1):
        load = registry.create("resistor", -100, 40 * position)
        circuit["components"].append(load)
        circuit = connect(circuit, {"componentId": grouped["id"], "pinId": pin_id},
                          {"componentId": load["id"], "pinId": "1"}, registry)
    workspace["circuit"] = circuit
    path = tmp_path / "grouped-controller.sml"
    save_document(path, workspace, registry)
    reopened = load_document(path, create_registry())["circuit"]
    by_id = {part["id"]: part for part in reopened["components"]}
    assert by_id[grouped["id"]]["kind"] == _GROUPED_N16R8
    assert by_id[original["id"]]["kind"] == _N16R8
    assert reopened["wires"] == circuit["wires"]
    for projection in (registry.engine_project, registry.browser_project):
        mapped = projection(reopened)
        by_id = {part["id"]: part for part in mapped["components"]}
        assert by_id[grouped["id"]]["kind"] == by_id[original["id"]]["kind"] == _KIND
        assert by_id[grouped["id"]]["properties"]["memoryVariant"] == "N16R8"
        assert mapped["wires"] == reopened["wires"]

    project = PcbProject("Grouped N16R8 carrier", 110, 95)
    plan = build_board_plan(reopened, registry, project)
    carrier = next(part for part in plan["parts"] if part["id"] == grouped["id"])
    reference = footprint_catalog()[_N16R8]
    grouped_footprint = footprint_catalog()[_GROUPED_N16R8]
    assert grouped_footprint.pins == reference.pins
    assert grouped_footprint.native_path() == reference.native_path()
    assert carrier["footprint"] == reference.board_source
    assert set(carrier["mapped_pads"]) == {str(number) for number in range(1, 45)}
    assert carrier["pads"].keys() == {"4", "5"}
    assert carrier["pads"]["4"] != carrier["pads"]["5"]


def test_grouped_n16r8_is_discoverable_and_shows_functional_groups(qtbot):
    from PySide6.QtCore import QRectF

    from simulab_desktop.ui.component_symbol_view import ComponentSymbolView
    from simulab_desktop.ui.panels import LibraryPanel
    from simulab_desktop.ui.symbol_artwork import symbol_artwork_path

    registry = create_registry()
    library = LibraryPanel(registry)
    qtbot.addWidget(library)
    library.search.setText("n16r8")
    assert {_N16R8, _GROUPED_N16R8} <= set(library.visible_kinds())
    library.search.setText("n16r8 grouped")
    assert library.visible_kinds() == [_GROUPED_N16R8]

    component = registry.create(_GROUPED_N16R8)
    view = ComponentSymbolView(schematic_presentation=True)
    qtbot.addWidget(view)
    view.set_component(component, registry.get(_GROUPED_N16R8))
    symbol = view._symbol
    bounds = QRectF(0, 0, symbol.width, symbol.height)
    captions = {primitive["text"] for primitive in symbol._artwork if primitive["kind"] == "text"
                and not symbol_artwork_path(bounds, primitive).isEmpty()}
    assert {"DEBUG", "MODBUS", "I2S", "CD4067 MUX", "SPI / MICROSD", "PWM", "PROGRAM UPLOAD",
            "RESERVED FOR PSRAM", "I2C", "NATIVE USB"} <= captions
    reset, tx, rx, modbus = (symbol.pins[pin].pos().y() for pin in ("P1.3", "P1.4", "P1.5", "P1.6"))
    assert 0 < rx - tx < min(tx - reset, modbus - rx)
    assert any(
        reset < box.top() < tx < rx < box.bottom() < modbus and box.right() < bounds.center().x()
        for box in (symbol_artwork_path(bounds, primitive).boundingRect() for primitive in symbol._artwork
                    if primitive["kind"] in ("rectangle", "polyline"))
    )
    labels = {label.text() for label in symbol._pin_labels if label.isVisible()}
    assert {"4 GPIO4 / UART1 TX", "5 GPIO5 / UART1 RX", "42 GPIO44 / UART0 RX", "43 GPIO43 / UART0 TX"} <= labels


def test_n16r8_reference_pad_shapes_spacing_and_export():
    from simulab_desktop.pcb.native_document import parse

    entry = footprint_catalog()[_N16R8]
    package = load_footprint(entry.native_path())
    assert (package.body_width, package.body_height) == (27.94, 57.15)
    assert len(package.pads) == 44
    for pad in package.pads:
        side, row_text = pad.pin_id.split(".")
        row = int(row_text)
        assert pad.number == str(row if side == "P1" else 45 - row)
        assert entry.pins[pad.pin_id] == (pad.number,)
        assert pad.x == (-12.5 if side == "P1" else 12.5)
        assert pad.y == pytest.approx(-26.67 + (row - 1) * 2.54)
        assert (pad.kind, pad.width, pad.height, pad.drill) == ("through_hole", 3.81, 1.9812, 1.2192)
        assert pad.shape == ("roundrect" if pad.number == "1" else "oval")
        if pad.number == "1":
            assert pad.corner_ratio == 0.15

    source, exported = resolve_footprint(entry.board_source)
    assert source == "SimuLab:YD-ESP32-S3-N16R8_V1.3"
    module = parse(exported.decode())
    pads = {pad.value(): pad for pad in module.all("pad")}
    assert len(pads) == 44
    assert (pads["1"].value(2), pads["44"].value(2)) == ("roundrect", "oval")
    assert pads["1"].get("roundrect_rratio").number(0) == 0.15
    assert [pads["44"].get("size").number(index) for index in range(2)] == [3.81, 1.9812]
    assert not module.all("segment")


@pytest.mark.parametrize("kind", [_N16R8, _GROUPED_N16R8], ids=["original", "grouped"])
def test_n16r8_external_kicad_reads_carrier_and_connected_pads(kicad, tmp_path, kind):
    registry = create_registry()
    circuit = new_workspace(registry, kind)["circuit"]
    controller, resistor = circuit["components"][0], registry.create("resistor")
    circuit["components"].append(resistor)
    circuit = connect(circuit, {"componentId": controller["id"], "pinId": "P2.22"},
                      {"componentId": resistor["id"], "pinId": "1"}, registry)
    board = tmp_path / "n16r8.kicad_pcb"
    plan = build_board_plan(circuit, registry, PcbProject("N16R8 carrier", 110, 95))
    assert kicad.sync_board(board, plan)["added"] == 2
    result = _run_python(kicad, """
import json, pcbnew as p, sys
board = p.LoadBoard(sys.argv[1])
module = next(part for part in board.GetFootprints() if len(list(part.Pads())) == 44)
pads = {pad.GetNumber(): pad for pad in module.Pads()}
assert pads['1'].GetShape() == p.PAD_SHAPE_ROUNDRECT
assert abs(pads['1'].GetRoundRectRadiusRatio() - 0.15) < 1e-6
assert pads['2'].GetShape() == p.PAD_SHAPE_OVAL
assert pads['44'].GetShape() == p.PAD_SHAPE_OVAL
assert pads['23'].GetNetCode() > 0
assert {pads[number].GetNetCode() for number in ('22', '23', '24', '44')} == {pads['23'].GetNetCode()}
assert not list(board.GetTracks())
first, right, last = (pads[number].GetPosition() for number in ('1', '44', '22'))
print(json.dumps([p.ToMM(right.x-first.x), p.ToMM(last.y-first.y)]))
""", board)
    assert result == pytest.approx([25.00, 53.34])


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
