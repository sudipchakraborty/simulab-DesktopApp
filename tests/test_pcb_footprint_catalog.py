"""Verify the packaged footprint choices and their real KiCad geometry."""

import json

import pytest

from simulab_desktop.core.documents import new_workspace
from simulab_desktop.core.ports import LOGICAL_CONNECTION_KINDS
from simulab_desktop.core.registry import create_registry


_REFERENCE_PACKAGES = {
    "rgb-led-common-cathode": ("D", ("R", "K", "B", "G"), 1.27, (1.07, 1.8), 0.9),
    "led-bicolor-antiparallel": ("D", ("1", "2"), 2.54, (1.8, 1.8), 0.9),
    "led-bicolor-common-cathode": ("D", ("R", "K", "G"), 2.54, (1.8, 1.8), 0.9),
    "led-bicolor-common-anode": ("D", ("R", "A", "G"), 2.54, (1.8, 1.8), 0.9),
    "ldr": ("R", ("1", "2"), 3.0, (1.6, 1.6), 0.8),
    "magnetic-proximity-switch": ("SW", ("1", "2"), 18.8, (2.03, 1.14), 0),
}


def test_every_physical_catalog_part_has_a_complete_footprint_map():
    from simulab_desktop.footprints.catalog import footprint_catalog

    definitions = create_registry().definitions
    catalog = footprint_catalog()
    physical = {kind for kind, definition in definitions.items() if definition.get("kicadOnBoard") is not False}
    physical -= LOGICAL_CONNECTION_KINDS | {"serial-monitor", "debugger", "voltmeter", "ammeter"}
    assert set(catalog) == physical | {"ws2812-strip"}
    for kind, entry in catalog.items():
        model = "ws2812" if kind == "ws2812-strip" else kind
        pins = {pin["id"] for pin in definitions[model]["pins"] if not pin["electricalType"].startswith("virtual-")}
        assert set(entry.pins) == pins, kind
        assert entry.note and entry.label


@pytest.mark.parametrize("kind", sorted(_REFERENCE_PACKAGES))
def test_reference_package_is_automatic_and_explicit_mapping_wins(kind):
    from simulab_desktop.pcb.project import FootprintBinding, PcbProject, build_board_plan, pcb_parts

    reference, pin_order, *_ = _REFERENCE_PACKAGES[kind]
    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    component = registry.create(kind)
    circuit["components"] = [component]
    row, = pcb_parts(circuit, registry)
    assert row["suggested"] == row["catalog_binding"]
    assert row["suggested"].pins == {pin: (str(index),) for index, pin in enumerate(pin_order, 1)}
    assert row["catalog_profile"].evidence
    part, = build_board_plan(circuit, registry, PcbProject("Reference package"))["parts"]
    assert part["reference_prefix"] == reference
    assert part["footprint"] == row["suggested"].source

    custom_mapping = {pin: (str(index),) for index, pin in enumerate(reversed(pin_order), 1)}
    explicit = FootprintBinding("Test:Alternative", custom_mapping)
    project = PcbProject("Alternative package", bindings={component["id"]: explicit})
    override, = build_board_plan(circuit, registry, project)["parts"]
    assert override["footprint"] == explicit.source
    assert override["mapped_pads"] == [str(index) for index in range(1, len(pin_order) + 1)]


def test_connector_footprint_requires_explicit_assignment():
    from simulab_desktop.pcb.project import PcbProject, build_board_plan, pcb_parts

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    motor = registry.create("dc-motor")
    circuit["components"] = [motor]
    row = pcb_parts(circuit, registry)[0]
    assert row["catalog_mounting"] == "connector"
    assert row["suggested"] is None
    with pytest.raises(ValueError, match="Choose a footprint"):
        build_board_plan(circuit, registry, PcbProject("Motor"))
    plan = build_board_plan(circuit, registry, PcbProject("Motor", bindings={motor["id"]: row["catalog_binding"]}))
    assert plan["parts"][0]["mapped_pads"] == ["1", "2"]


def test_ds3231_module_uses_its_own_six_pin_socket_in_board_plan():
    from simulab_desktop.core.editing import connect
    from simulab_desktop.footprints.catalog import footprint_catalog
    from simulab_desktop.pcb.project import PcbProject, build_board_plan, pcb_parts

    catalog = footprint_catalog()
    profile = catalog["ds3231-module"]
    assert profile.mounting == "connector"
    assert profile.source == "Connector_PinSocket_2.54mm:PinSocket_1x06_P2.54mm_Vertical"
    assert profile.pins == {"32K": ("1",), "SQW": ("2",), "SCL": ("3",), "SDA": ("4",),
                            "VCC": ("5",), "GND": ("6",), "SCL2": ("3",), "SDA2": ("4",),
                            "VCC2": ("5",), "GND2": ("6",)}
    assert catalog["ds3231"].pins["VCC"] == ("1",)

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    module, header = registry.create("ds3231-module"), registry.create("terminal-4")
    circuit["components"] = [module, header]
    for pad, pin in enumerate(("SCL2", "SDA2", "VCC2", "GND2"), 1):
        circuit = connect(circuit, {"componentId": module["id"], "pinId": pin},
                          {"componentId": header["id"], "pinId": str(pad)}, registry)
    rows = {row["kind"]: row for row in pcb_parts(circuit, registry)}
    assert rows["ds3231-module"]["suggested"] is None
    selected = PcbProject("ZS-042 test", bindings={row["id"]: row["catalog_binding"] for row in rows.values()})
    parts = {part["kind"]: part for part in build_board_plan(circuit, registry, selected)["parts"]}
    rtc, carrier = parts["ds3231-module"], parts["terminal-4"]
    assert rtc["footprint"] == profile.source
    assert rtc["mapped_pads"] == ["1", "2", "3", "4", "5", "6"]
    assert rtc["pads"] == {str(pad + 2): carrier["pads"][str(pad)] for pad in range(1, 5)}


@pytest.mark.parametrize(("kind", "diameter"), [("pcb-hole-40mm", 40), ("pcb-hole-4mm", 4)])
def test_mounting_hole_uses_the_requested_drill_with_no_electrical_pads(kind, diameter):
    from simulab_desktop.footprints import load_footprint
    from simulab_desktop.footprints.catalog import footprint_catalog
    from simulab_desktop.pcb.project import PcbProject, build_board_plan, pcb_parts

    entry = footprint_catalog()[kind]
    assert entry.mounting == "mechanical" and not entry.pins
    footprint = load_footprint(entry.native_path())
    assert len(footprint.pads) == 1
    hole = footprint.pads[0]
    assert (hole.kind, hole.drill, hole.number, hole.pin_id) == ("mounting_hole", diameter, "", "")

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    circuit["components"] = [registry.create(kind)]
    row, = pcb_parts(circuit, registry)
    assert row["suggested"].source == entry.board_source
    part, = build_board_plan(circuit, registry, PcbProject("Mechanical test"))["parts"]
    assert part["reference_prefix"] == "H"
    assert part["mapped_pads"] == [] and part["pads"] == {}


def test_connector_profiles_map_every_supported_position():
    from simulab_desktop.footprints.catalog import footprint_catalog

    catalog = footprint_catalog()
    for family, last in (("terminal", 10), ("relimate", 20)):
        for count in range(2, last + 1):
            entry = catalog[f"{family}-{count}"]
            assert entry.pins == {str(pin): (str(pin),) for pin in range(1, count + 1)}


def test_display_common_pads_share_copper_and_pressed_keypad_contacts_remain_separate():
    from simulab_desktop.core.editing import connect
    from simulab_desktop.pcb.project import PcbProject, build_board_plan, pcb_parts

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    display, keypad, terminal = [registry.create(kind) for kind in ("fnd-common-anode", "keypad-4x4", "terminal-2")]
    keypad["properties"]["keys"] = "1"
    circuit["components"] = [display, keypad, terminal]
    for part, signal, pad in ((display, "COM", "1"), (keypad, "R1", "1"), (keypad, "C1", "2")):
        circuit = connect(circuit, {"componentId": part["id"], "pinId": signal},
                          {"componentId": terminal["id"], "pinId": pad}, registry)
    keypad_row = next(row for row in pcb_parts(circuit, registry) if row["id"] == keypad["id"])
    settings = PcbProject("Contact test", bindings={keypad["id"]: keypad_row["catalog_binding"]})
    pads = {part["id"]: part["pads"] for part in build_board_plan(circuit, registry, settings)["parts"]}
    assert pads[display["id"]]["3"] == pads[display["id"]]["8"] == pads[terminal["id"]]["1"]
    assert pads[keypad["id"]]["1"] == pads[terminal["id"]]["1"]
    assert pads[keypad["id"]]["5"] == pads[terminal["id"]]["2"]
    assert pads[keypad["id"]]["1"] != pads[keypad["id"]]["5"]


def test_library_exports_each_geometry_and_uses_all_real_pad_numbers(tmp_path):
    from simulab_desktop.footprints.catalog import export_footprint_library
    from simulab_desktop.pcb.kicad import KiCadToolchain
    from simulab_desktop.pcb.project import FootprintBinding, PcbProject, build_board_plan, pcb_parts

    try:
        kicad = KiCadToolchain.discover()
    except (OSError, ValueError) as error:
        pytest.skip(f"KiCad is unavailable: {error}")
    assert kicad.footprint_root is not None
    bundle = export_footprint_library(tmp_path / "catalog", kicad.footprint_root)
    library = bundle / "SimuLab.pretty"
    mappings = json.loads((bundle / "pin-maps.json").read_text(encoding="utf-8"))["footprints"]
    assert len(list(library.glob("*.kicad_mod"))) == len(mappings)
    assert (bundle / "README.md").is_file()
    for kind, (_, pin_order, pitch, size, drill) in _REFERENCE_PACKAGES.items():
        geometry = kicad.preview_footprint(library / mappings[kind]["file"])
        pads = sorted(geometry["editable_pads"], key=lambda pad: pad["number"])
        assert [pad["number"] for pad in pads] == [str(number) for number in range(1, len(pin_order) + 1)]
        start = pads[0]["x"]
        assert [pad["x"] - start for pad in pads] == pytest.approx([step * pitch for step in range(len(pin_order))])
        assert [(pad["width"], pad["height"]) for pad in pads] == [size] * len(pin_order)
        assert [(pad["drill_width"], pad["drill_height"]) for pad in pads] == [(drill, drill)] * len(pin_order)

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    strip = registry.create("ws2812")
    strip["properties"]["count"] = 8
    circuit["components"] = [registry.create(kind) for kind in mappings if kind != "ws2812-strip"] + [strip]
    bindings = {}
    for row in pcb_parts(circuit, registry):
        kind = "ws2812-strip" if row["id"] == strip["id"] else row["kind"]
        entry = mappings[kind]
        bindings[row["id"]] = FootprintBinding(str(library / entry["file"]), {pin: tuple(pads) for pin, pads in entry["pins"].items()})
    plan = build_board_plan(circuit, registry, PcbProject("Catalog check", 480, 300, bindings))
    parts_by_kind = {part["kind"]: part for part in plan["parts"] if part["id"] != strip["id"]}
    assert parts_by_kind["relay"]["reference_prefix"] == "J"
    assert parts_by_kind["relay-dpdt"]["reference_prefix"] == "K"
    assert parts_by_kind["switch-dpdt"]["reference_prefix"] == "SW"
    board = tmp_path / "catalog.kicad_pcb"
    assert kicad.sync_board(board, plan)["added"] == len(mappings)
    assert kicad.board_info(board)["footprints"] == len(mappings)


def test_new_parts_select_exact_package_and_preserve_separate_contact_nets():
    from simulab_desktop.core.editing import connect
    from simulab_desktop.footprints.catalog import footprint_catalog
    from simulab_desktop.pcb.project import PcbProject, build_board_plan, pcb_parts

    registry = create_registry()
    catalog = footprint_catalog()
    circuit = new_workspace(registry)["circuit"]
    variants = {
        **dict.fromkeys(("led-red", "led-blue", "led-green", "led-orange", "ws2812"), "D"),
        **dict.fromkeys(("resistor-rectangle", "resistor-zigzag", "resistor-220", "resistor-470", "resistor-1000"), "R"),
        **dict.fromkeys(("relay-spdt", "relay-dpdt", "relay-spst-12v"), "K"),
        **dict.fromkeys(("switch-spst", "switch-spdt", "switch-dpdt", "switch-push-to-on", "switch-toggle"), "SW"),
        "relay": "J",
        "dc-supply": "J",
    }
    assert set(variants) <= set(catalog)
    circuits_parts = {kind: registry.create(kind) for kind in variants}
    circuit["components"] = list(circuits_parts.values())
    switches = circuits_parts["switch-dpdt"]
    switches["properties"]["pressed"] = True
    relay = circuits_parts["relay-dpdt"]
    for pin in ("COM1", "NO1", "NC1", "COM2", "NO2", "NC2"):
        circuit = connect(circuit, {"componentId": switches["id"], "pinId": pin},
                          {"componentId": relay["id"], "pinId": pin}, registry)

    rows = pcb_parts(circuit, registry)
    assert all(row["catalog_binding"].pins == dict(catalog[row["kind"]].pins) for row in rows)
    assert {row["kind"] for row in rows if row["suggested"] is None} == {"relay", "dc-supply"}
    settings = PcbProject("Variant PCB", bindings={row["id"]: row["catalog_binding"] for row in rows})
    plan = build_board_plan(circuit, registry, settings)
    parts = {part["kind"]: part for part in plan["parts"]}
    assert {kind: part["reference_prefix"] for kind, part in parts.items()} == variants
    assert len(set(parts["switch-dpdt"]["pads"].values())) == 6
    assert len(set(parts["relay-dpdt"]["pads"].values())) == 6

    # A changed simulation coil may still use the catalog geometry by explicit selection.
    next(part for part in circuit["components"] if part["id"] == relay["id"])["properties"]["ratedVoltage"] = 24
    relay_row = next(row for row in pcb_parts(circuit, registry) if row["id"] == relay["id"])
    assert relay_row["suggested"] is None and relay_row["catalog_binding"] is not None


def test_strip_uses_connector_and_tactile_model_keeps_only_permanent_pairs(tmp_path):
    from simulab_desktop.core.netlist import build_nets
    from simulab_desktop.pcb.project import FootprintBinding, PcbProject, build_board_plan, pcb_parts

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    pixel = registry.create("ws2812")
    circuit["components"] = [pixel]
    direct = pcb_parts(circuit, registry)[0]["suggested"]
    assert direct is not None
    pixel["properties"]["count"] = 4
    row = pcb_parts(circuit, registry)[0]
    assert row["catalog_mounting"] == "connector" and row["suggested"] is None
    with pytest.raises(ValueError, match="strip connector"):
        build_board_plan(circuit, registry, PcbProject("Strip", bindings={pixel["id"]: direct}))
    (tmp_path / "pin-maps.json").write_text("{}", encoding="utf-8")
    exported_pixel = FootprintBinding(str(tmp_path / "SimuLab.pretty" / "ws2812.kicad_mod"), direct.pins)
    with pytest.raises(ValueError, match="strip connector"):
        build_board_plan(circuit, registry, PcbProject("Strip", bindings={pixel["id"]: exported_pixel}))

    tactile = registry.create("tactile-switch")
    tactile["properties"]["pressed"] = True
    circuit["components"] = [tactile]
    pairs = {frozenset(p["pinId"] for p in net["endpoints"]) for net in build_nets(circuit, registry)}
    assert pairs == {frozenset({"1A", "1B"}), frozenset({"2A", "2B"})}


def test_bulk_catalog_assignment_preserves_existing_bindings(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMenu, QMessageBox

    from simulab_desktop.pcb.project import FootprintBinding, pcb_parts
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    led, motor, servo, relay, altered = (
        registry.create(kind) for kind in ("led", "dc-motor", "servo", "relay-dpdt", "relay-dpdt")
    )
    altered["properties"]["ratedVoltage"] = 12
    circuit["components"] = [led, motor, servo, relay, altered]
    window = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=tmp_path, footprint_directory=tmp_path)
    qtbot.addWidget(window)
    original = {led["id"]: FootprintBinding("LED_SMD:LED_0603_1608Metric", {"A": ("2",), "K": ("1",)}),
                servo["id"]: FootprintBinding(excluded=True)}
    window.assignments.set_parts(pcb_parts(circuit, registry), original)
    menu = window.findChild(QMenu, "pcbFootprintLibrary")
    action = next(action for action in menu.actions() if "Assign Unassigned" in action.text())
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Cancel)
    action.trigger()
    assert window.assignments.bindings == original
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    action.trigger()
    assignments = window.assignments.bindings
    assert assignments[led["id"]] == original[led["id"]]
    assert assignments[servo["id"]] == original[servo["id"]]
    assert assignments[motor["id"]].pins == {"POS": ("1",), "NEG": ("2",)}
    assert relay["id"] in assignments and altered["id"] not in assignments
    window.assignments.parts.setCurrentRow(4)
    assert "modeled coil differs" in window.assignments.hint.text()
    assert window.assignments.suggest.isEnabled()
