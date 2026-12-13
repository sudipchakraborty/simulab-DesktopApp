"""Visual component designs preserve the runtime model and survive app restarts."""

from dataclasses import replace

import pytest

from simulab_desktop.core.documents import new_workspace, parse_document, serialize_document
from simulab_desktop.core.editing import connect
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.variants import GROUPED_N16R8_KIND


def test_saved_design_wires_by_model_pin_and_reopens_with_custom_identity(tmp_path):
    from simulab_desktop.components import ComponentLibrary, PinDesign, make_component_design

    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    design = replace(
        make_component_design("panel-led", "led", library.models["led"]),
        name="Panel LED",
        pins=(PinDesign("K", "Return", "left"), PinDesign("A", "Signal", "right")),
        properties={"color": "#22bb66"},
        width=270,
        body_color="#123456",
        shape="rectangle",
    )
    library.save(design)
    definition = registry.get("panel-led")
    assert [(pin["id"], pin["displayLabel"], pin["side"]) for pin in definition["pins"]] == [
        ("K", "Return", "left"), ("A", "Signal", "right")
    ]
    assert definition["symbol"] == {"width": 270, "bodyColor": "#123456", "shape": "rectangle"}

    workspace = new_workspace(registry)
    board = registry.create("uno")
    led = registry.create("panel-led")
    workspace["circuit"]["components"] = [board, led]
    workspace["circuit"] = connect(
        workspace["circuit"],
        {"componentId": board["id"], "pinId": "D13"},
        {"componentId": led["id"], "pinId": "A"},
        registry,
    )

    reopened_registry = create_registry()
    reopened_library = ComponentLibrary(tmp_path, reopened_registry)
    assert not reopened_library.load()
    assert reopened_library.designs["panel-led"] == design
    reopened = parse_document(serialize_document(workspace, registry), reopened_registry)
    assert reopened["circuit"]["components"][1]["kind"] == "panel-led"
    engine = reopened_registry.engine_project(reopened["circuit"])
    assert engine["components"][1]["kind"] == "led"
    assert engine["components"][1]["properties"] == {"color": "#22bb66"}
    assert engine["wires"][0]["to"]["pinId"] == "A"


def test_editing_definition_preserves_placed_values_and_rejects_a_model_change(tmp_path):
    from simulab_desktop.components import ComponentLibrary, make_component_design

    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    original = make_component_design("my-resistor", "resistor", library.models["resistor"])
    library.save(original)
    existing = registry.create(original.kind)
    edited = replace(original, name="New resistor name", properties={"resistanceOhms": 470})
    library.save(edited)
    assert existing["properties"]["resistanceOhms"] == 220
    assert registry.create(original.kind)["properties"]["resistanceOhms"] == 470

    changed_model = make_component_design(original.kind, "led", library.models["led"])
    with pytest.raises(ValueError, match="model"):
        library.save(changed_model)
    with pytest.raises(ValueError, match="resistanceOhms"):
        library.save(replace(edited, properties={"resistanceOhms": False}))
    with pytest.raises(ValueError, match="resistanceOhms"):
        library.save(replace(edited, properties={"resistanceOhms": -5}))
    assert registry.get(original.kind)["engineKind"] == "resistor"
    fresh = ComponentLibrary(tmp_path, create_registry())
    assert not fresh.load()
    assert fresh.designs[original.kind] == edited


@pytest.mark.parametrize(("kind", "model", "engine", "pin_id"), [
    (GROUPED_N16R8_KIND, GROUPED_N16R8_KIND, "yd-esp32-s3", "P1.1"),
    ("led", "led", "led", "A"),
    ("led-red", "led", "led", "A"),
])
def test_stock_symbol_updates_reopen_under_existing_id_and_preserve_wires_and_footprint(
    tmp_path, kind, model, engine, pin_id,
):
    from simulab_desktop.components import ComponentLibrary, PinDesign, SymbolPrimitive, make_component_design
    from simulab_desktop.pcb.project import pcb_parts

    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    before = registry.get(kind)
    workspace = new_workspace(registry)
    part, peer = registry.create(kind), registry.create("uno")
    workspace["circuit"]["components"] = [part, peer]
    workspace["circuit"] = connect(workspace["circuit"], {"componentId": part["id"], "pinId": pin_id},
                                   {"componentId": peer["id"], "pinId": "D13"}, registry)
    pcb_before = pcb_parts(workspace["circuit"], registry)[0]
    runtime_before = registry.engine_project(workspace["circuit"])

    draft = make_component_design(kind, model, before)
    geometry = SymbolPrimitive("line", ((.15, .15), (.3, .25)), stroke="#8a0e28")
    extra_pin = PinDesign("note-77", "Note", "left", drawn_position=(-1, 1),
                          schematic_only=True, schematic_number="77")
    changed = replace(draft, artwork=(*draft.artwork, geometry), pins=(*draft.pins, extra_pin))
    with pytest.raises(ValueError, match="already registered"):
        library.save(changed)
    library.save(changed, update_stock=True)

    reopened = create_registry()
    fresh = ComponentLibrary(tmp_path, reopened)
    assert not fresh.load()
    assert fresh.designs[kind] == changed
    assert reopened.stock_definitions[kind] == before
    updated = reopened.get(kind)
    assert updated["name"] == before["name"]
    assert updated["defaultProperties"] == before["defaultProperties"]
    assert updated.get("engineKind") == before.get("engineKind")
    assert updated["symbol"]["artwork"][-1]["stroke"] == geometry.stroke
    assert updated["pins"][-1]["schematicOnly"] is True
    assert len(list(tmp_path.glob("*.simulab-component.json"))) == 1

    circuit = parse_document(serialize_document(workspace, registry), reopened)["circuit"]
    assert circuit["components"][0]["kind"] == kind and circuit["wires"] == workspace["circuit"]["wires"]
    runtime = reopened.engine_project(circuit)
    assert runtime["components"][0]["kind"] == engine
    assert runtime["wires"] == runtime_before["wires"]
    pcb_after = pcb_parts(circuit, reopened)[0]
    for key in ("kind", "pins", "suggested", "catalog_binding"):
        assert pcb_after[key] == pcb_before[key]

    # Later saves of the library entry preserve ownership without another opt-in.
    final = replace(changed, body_color="#e4e6e8")
    fresh.save(final)
    latest = ComponentLibrary(tmp_path, create_registry())
    assert not latest.load()
    assert latest.designs[kind] == final


def test_stock_override_rejects_plugin_ids_and_electrical_changes_before_writing(tmp_path):
    from simulab_desktop.components import ComponentLibrary, make_component_design
    from simulab_desktop.components.design import KiCadPinPresentation

    registry = create_registry()
    registry.register("plugin-led", registry.get("led"))
    library = ComponentLibrary(tmp_path, registry)
    led = make_component_design("led", "led", library.models["led"])
    with pytest.raises(ValueError, match="bundled editable"):
        library.save(replace(led, kind="plugin-led"), update_stock=True)
    with pytest.raises(ValueError, match="electrical model"):
        library.save(replace(led, model="resistor"), update_stock=True)
    changed_pad = KiCadPinPresentation(("900",), "passive", None, None, True, True)
    with pytest.raises(ValueError, match="PCB pad mappings"):
        library.save(replace(led, pins=(replace(led.pins[0], kicad=changed_pad), led.pins[1])), update_stock=True)
    assert not list(tmp_path.glob("*.simulab-component.json"))


def test_incompatible_design_leaves_builtin_and_plugin_definitions_intact(tmp_path):
    from simulab_desktop.components import ComponentLibrary, make_component_design

    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    registry.register("Team-Part", registry.get("led"))
    draft = make_component_design("proper-led", "led", library.models["led"])
    with pytest.raises(ValueError, match="pin"):
        library.save(replace(draft, pins=(draft.pins[0],)))
    for kind in ("led", "team-part", "con"):
        with pytest.raises(ValueError):
            library.save(replace(draft, kind=kind))
    assert registry.get("Team-Part")["name"] == "LED"
    assert registry.get("led")["name"] == "LED"
    assert not list(tmp_path.glob("*.simulab-component.json"))


def test_independent_editors_do_not_overwrite_unsynced_library_files(tmp_path):
    from simulab_desktop.components import ComponentLibrary, make_component_design

    first = ComponentLibrary(tmp_path, create_registry())
    second = ComponentLibrary(tmp_path, create_registry())
    draft = make_component_design("indicator-a", "led", first.models["led"])
    first.save(draft)
    with pytest.raises(ValueError, match="another|already"):
        second.save(replace(draft, name="Duplicate"))
    assert not second.load()
    first.save(replace(draft, name="Saved by first editor"))
    with pytest.raises(ValueError, match="changed"):
        second.save(replace(draft, name="Stale edit"))
    fresh = ComponentLibrary(tmp_path, create_registry())
    assert not fresh.load()
    assert fresh.designs[draft.kind].name == "Saved by first editor"


def test_load_reports_bad_design_and_keeps_other_entries_available(tmp_path):
    from simulab_desktop.components import ComponentLibrary, make_component_design

    writer = ComponentLibrary(tmp_path, create_registry())
    design = make_component_design("working-led", "led", writer.models["led"])
    writer.save(design)
    filename = "bad-file.simulab-component.json"
    (tmp_path / filename).write_text('{"schemaVersion":"unknown"}', encoding="utf-8")
    reader = ComponentLibrary(tmp_path, create_registry())
    messages = reader.load()
    assert len(messages) == 1
    assert filename in messages[0]
    assert reader.designs == {design.kind: design}


def test_runtime_fixed_model_defaults_cannot_be_changed_by_the_editor(tmp_path):
    from simulab_desktop.components import ComponentLibrary, editable_model_properties, make_component_design

    library = ComponentLibrary(tmp_path, create_registry())
    for model, field, attempted in (
        ("uno", "clockHz", 8000000),
        ("nano", "clockHz", 8000000),
        ("mega2560", "clockHz", 8000000),
        ("yd-esp32-s3", "boardRevision", "Other"),
        ("h-bridge", "maxCurrentA", 9),
        ("relay", "ratingA", 5),
    ):
        definition = library.models[model]
        design = make_component_design(f"custom-{model}", model, definition)
        assert field not in editable_model_properties(model, definition)
        with pytest.raises(ValueError, match=field):
            library.save(replace(design, properties={**design.properties, field: attempted}))

    relay_model = library.models["relay"]
    assert "ratingV" in editable_model_properties("relay", relay_model)
    relay = make_component_design("custom-relay", "relay", relay_model)
    library.save(replace(relay, properties={**relay.properties, "ratingV": 27.5}))
    assert library.designs["custom-relay"].properties["ratingV"] == 27.5


def test_rtc_epoch_is_compatible_with_the_native_runtime_date_parser(tmp_path):
    from simulab_desktop.components import ComponentLibrary, make_component_design

    library = ComponentLibrary(tmp_path, create_registry())
    design = make_component_design("custom-rtc", "ds3231", library.models["ds3231"])
    with pytest.raises(ValueError, match="epoch"):
        library.save(replace(design, properties={**design.properties, "epoch": "2026-W06-1"}))
    with pytest.raises(ValueError, match="epoch"):
        library.save(replace(design, properties={**design.properties, "epoch": "2026-01-01T12:00+00:60"}))
    with pytest.raises(ValueError, match="epoch"):
        library.save(replace(design, properties={**design.properties, "epoch": "2000-01-01T03:00:00+05:30"}))
    epoch = "2026-01-01T12:00:47.531+05:30"
    library.save(replace(design, properties={**design.properties, "epoch": epoch}))
    assert library.designs[design.kind].properties["epoch"] == epoch
