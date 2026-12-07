"""Exercise reusable component mappings without mutating the PCB project format."""

import pytest

from simulab_desktop.core import editing
from simulab_desktop.core.documents import new_workspace
from simulab_desktop.core.registry import create_registry
from simulab_desktop.footprints import Footprint, Pad, save_footprint
from simulab_desktop.footprints.catalog import footprint_catalog
from simulab_desktop.pcb.footprint_assignments import ComponentFootprintAssignments
from simulab_desktop.pcb.project import FootprintBinding, PcbProject, build_board_plan, pcb_parts


def test_assignment_persists_and_validates_real_native_pads(tmp_path):
    directory = tmp_path / "assignments"
    store = ComponentFootprintAssignments(directory)
    custom = tmp_path / "LED.simulab-footprint.json"
    save_footprint(custom, Footprint("LED", "led", (Pad(number="7", pin_id="A"), Pad(number="8", pin_id="K", x=3))))
    binding = FootprintBinding(str(custom), {"A": ("8",), "K": ("7",)})
    store.save("led", binding, pin_ids=("A", "K"))
    assert ComponentFootprintAssignments(directory).get("led") == binding
    assert store.bindings() == {"led": binding}
    assert store.get("resistor") is None

    for invalid, error in (
        (FootprintBinding(str(custom), {"A": ("9",)}), "absent"),
        (FootprintBinding(str(custom), {"X": ("8",)}), "Unknown simulator pins"),
        (FootprintBinding(str(custom), {"A": ("7",), "K": ("7",)}), "multiple simulator pins"),
    ):
        with pytest.raises(ValueError, match=error):
            store.save("led", invalid, pin_ids=("A", "K"))
    assert store.get("led") == binding
    with pytest.raises(ValueError, match="component kind"):
        store.save("resistor", FootprintBinding(str(custom)), pin_ids=("1", "2"))


def test_pcb_resolves_local_default_after_explicit_instance_assignments(tmp_path):
    registry = create_registry()
    led, resistor = (registry.create(kind) for kind in ("led", "resistor"))
    circuit = new_workspace(registry)["circuit"]
    for component in (led, resistor):
        circuit = editing.add_component(circuit, component, registry)
    circuit = editing.connect(circuit, {"componentId": led["id"], "pinId": "A"},
                              {"componentId": resistor["id"], "pinId": "2"}, registry)
    custom = tmp_path / "LED.simulab-footprint.json"
    save_footprint(custom, Footprint("LED", "led", (Pad(number="7", pin_id="A"), Pad(number="8", pin_id="K", x=3))))
    local = FootprintBinding(str(custom), {"A": ("8",)})
    defaults = {"led": local}
    row = next(row for row in pcb_parts(circuit, registry, default_bindings=defaults) if row["kind"] == "led")
    assert row["suggested"] == row["saved_binding"] == local
    board = build_board_plan(circuit, registry, PcbProject("Defaults"), default_bindings=defaults)
    parts = {part["kind"]: part for part in board["parts"]}
    assert parts["led"]["footprint"] == str(custom)
    assert parts["led"]["pads"] == {"8": parts["resistor"]["pads"]["2"]}
    with pytest.raises(ValueError, match="Map the connected pins"):
        build_board_plan(circuit, registry, PcbProject("Unmapped"),
                         default_bindings={"led": FootprintBinding(str(custom))})

    explicit = FootprintBinding("LED_THT:LED_D5.0mm", {"A": ("2",), "K": ("1",)})
    for override in (explicit, FootprintBinding(excluded=True)):
        project = PcbProject("Explicit", bindings={led["id"]: override})
        board = build_board_plan(circuit, registry, project, default_bindings=defaults)
        placed = {part["kind"]: part["footprint"] for part in board["parts"]}
        assert placed.get("led") == (None if override.excluded else explicit.source)


def test_aliased_kicad_pads_preserve_internal_ties_and_reject_distinct_nets(tmp_path):
    registry = create_registry()
    switch, resistor = (registry.create(kind) for kind in ("tactile-switch", "resistor"))
    circuit = new_workspace(registry)["circuit"]
    for component in (switch, resistor):
        circuit = editing.add_component(circuit, component, registry)
    profile = footprint_catalog()["tactile-switch"]
    store = ComponentFootprintAssignments(tmp_path / "assignments")
    store.save("tactile-switch", FootprintBinding(profile.board_source, dict(profile.pins)),
               pin_ids=profile.pins, pad_numbers=("1", "2"))
    circuit = editing.connect(circuit, {"componentId": switch["id"], "pinId": "1A"},
                              {"componentId": resistor["id"], "pinId": "1"}, registry)
    plan = build_board_plan(circuit, registry, PcbProject("Internal alias"), default_bindings=store.bindings())
    parts = {part["kind"]: part for part in plan["parts"]}
    assert parts["tactile-switch"]["pads"] == {"1": parts["resistor"]["pads"]["1"]}
    wrong = {**profile.pins, "2A": ("1",)}
    store.save("tactile-switch", FootprintBinding(profile.board_source, wrong),
               pin_ids=profile.pins, pad_numbers=("1", "2"))
    circuit = editing.connect(circuit, {"componentId": switch["id"], "pinId": "2A"},
                              {"componentId": resistor["id"], "pinId": "2"}, registry)
    with pytest.raises(ValueError, match="pins on different nets"):
        build_board_plan(circuit, registry, PcbProject("Conflicting alias"), default_bindings=store.bindings())


def test_saved_catalog_connector_still_requires_confirmation(tmp_path):
    registry = create_registry()
    part = registry.create("dc-supply")
    circuit = editing.add_component(new_workspace(registry)["circuit"], part, registry)
    profile = footprint_catalog()["dc-supply"]
    saved = FootprintBinding(profile.board_source, dict(profile.pins))
    store = ComponentFootprintAssignments(tmp_path / "assignments")
    with pytest.raises(ValueError, match="pad numbers"):
        store.save(part["kind"], saved, pin_ids=profile.pins)
    store.save(part["kind"], saved, pin_ids=profile.pins,
               pad_numbers={pad for pads in profile.pins.values() for pad in pads})
    defaults = store.bindings()
    rows = pcb_parts(circuit, registry, default_bindings=defaults)
    assert len(rows) == 1 and rows[0]["suggested"] is None
    assert rows[0]["catalog_binding"] == rows[0]["saved_binding"] == saved
    with pytest.raises(ValueError, match="Choose a footprint"):
        build_board_plan(circuit, registry, PcbProject("Needs confirmation"), default_bindings=defaults)
    explicit = PcbProject("Confirmed", bindings={part["id"]: rows[0]["catalog_binding"]})
    assert build_board_plan(circuit, registry, explicit, default_bindings=defaults)["parts"][0]["footprint"] == saved.source

    local_file = tmp_path / "Power Connector.simulab-footprint.json"
    local_pins = {pin: (str(index),) for index, pin in enumerate(profile.pins, 1)}
    local_pads = tuple(Pad(number=pads[0], x=3 * index) for index, pads in enumerate(local_pins.values()))
    save_footprint(local_file, Footprint("Power Connector", part["kind"], local_pads))
    local = FootprintBinding(str(local_file), local_pins)
    store.save(part["kind"], local, pin_ids=profile.pins)
    rows = pcb_parts(circuit, registry, default_bindings=store.bindings())
    assert rows[0]["suggested"] is None and rows[0]["catalog_binding"] == local
    assert rows[0]["catalog_label"] == local_file.name
