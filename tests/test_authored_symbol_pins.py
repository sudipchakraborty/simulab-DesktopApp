"""Preserve new schematic terminals without fabricating model pins or PCB pads."""

from dataclasses import replace

import pytest

from simulab_desktop.components import ComponentLibrary, PinDesign, make_component_design
from simulab_desktop.components.design import KiCadPinPresentation, component_definition
from simulab_desktop.components.kicad_import import bind_kicad_model
from simulab_desktop.core.controller_islands import ControllerIslands
from simulab_desktop.core.documents import new_workspace, parse_document, serialize_document
from simulab_desktop.core.editing import connect
from simulab_desktop.core.registry import create_registry
from simulab_desktop.pcb.project import footprint_component_catalog, pcb_parts
from simulab_desktop.services.kicad_roundtrip import apply_symbol_edit, stage_symbol_edit


def _endpoint(part, pin_id):
    return {"componentId": part["id"], "pinId": pin_id}


def _authored_pin():
    return PinDesign("user-pin-3", "A copy", "left", lead_length=80.0, drawn_position=(-.4, 1.4),
                     schematic_only=True, schematic_number="3")


def test_authored_pin_connections_reopen_and_stay_out_of_physical_projections(tmp_path):
    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    seed = make_component_design("extra-pin-led", "led", library.models["led"])
    new_pin = _authored_pin()
    design = replace(seed, pins=(*seed.pins, new_pin))
    library.save(design)

    reopened_registry = create_registry()
    reopened_library = ComponentLibrary(tmp_path, reopened_registry)
    assert reopened_library.load() == []
    assert reopened_library.designs[design.kind] == design
    definition = reopened_registry.get(design.kind)
    assert definition["pins"][:-1] == component_definition(seed, library.models["led"])["pins"]
    new_definition = definition["pins"][-1]
    assert new_definition["id"] == new_pin.pin_id
    assert new_definition["schematicOnly"] is True
    assert new_definition["symbolPinNumber"] == "3"
    assert not {"padNumber", "padNumbers", "enginePinId"} & new_definition.keys()

    workspace = new_workspace(reopened_registry)
    left = reopened_registry.create("uno")
    right = reopened_registry.create("uno")
    led = reopened_registry.create(design.kind)
    workspace["circuit"]["components"] = [left, right, led]
    project = connect(workspace["circuit"], _endpoint(left, "D13"), _endpoint(led, "A"), reopened_registry)
    project = connect(project, _endpoint(right, "D13"), _endpoint(led, new_pin.pin_id), reopened_registry)
    workspace["circuit"] = project
    circuit = parse_document(serialize_document(workspace, reopened_registry), reopened_registry)["circuit"]
    assert len(circuit["wires"]) == 2
    engine = reopened_registry.engine_project(circuit)
    assert len(engine["wires"]) == 1
    assert engine["wires"][0]["to"] == _endpoint(led, "A")
    assert engine["components"][-1]["kind"] == "led"

    islands = ControllerIslands(circuit, {left["id"]: "avr", right["id"]: "avr"}, reopened_registry.pins)
    assert {part["id"] for part in islands.project_for(left["id"])["components"]} == {left["id"], led["id"]}
    assert islands.project_for(right["id"])["wires"] == []

    catalog = footprint_component_catalog(reopened_registry.definitions)
    assert [pin["id"] for pin in catalog[design.kind]["pins"]] == [pin.pin_id for pin in seed.pins]
    part = next(row for row in pcb_parts(circuit, reopened_registry) if row["id"] == led["id"])
    assert {pin["id"]: pin["used"] for pin in part["pins"]} == {"A": True, "K": False}


def test_imported_symbol_authoring_preserves_kicad_and_model_mappings(tmp_path):
    registry = create_registry()
    library = ComponentLibrary(tmp_path / "library", registry)
    model = library.models["led"]
    seed = make_component_design("imported-led", "led", model)
    imported = replace(seed, model="", properties={}, width=160, height=120, shape="rectangle", pins=(
        PinDesign("1", "A", "left", kicad=KiCadPinPresentation(("1",), "passive", (.1, .4), (.3, .4), True, True)),
        PinDesign("2", "K", "right", kicad=KiCadPinPresentation(("2",), "passive", (.9, .6), (.7, .6), True, True)),
    ))
    library.save(imported)
    new_pin = _authored_pin()
    design = replace(imported, pins=(*imported.pins, new_pin))
    library.save(design)

    with pytest.raises(ValueError, match="number 1 is already in use"):
        library.save(replace(imported, pins=(*imported.pins, replace(new_pin, schematic_number="1"))))
    modeled = bind_kicad_model(design, "led", model, {"1": "A", "2": "K"})
    assert modeled.pins[-1] == new_pin
    assert {pin["id"]: pin["padNumber"] for pin in component_definition(modeled, model)["pins"][:-1]} == {"A": "1", "K": "2"}

    edit = stage_symbol_edit(tmp_path, design, registry.get(imported.kind))
    source = edit.item_file.read_text(encoding="utf-8")
    assert '(number "3"' not in source
    edit.item_file.write_text(source.replace('(name "A"', '(name "Signal"'), encoding="utf-8")
    updated = apply_symbol_edit(edit, design)
    assert updated.pins[0].label == "Signal"
    assert updated.pins[-1] == new_pin
