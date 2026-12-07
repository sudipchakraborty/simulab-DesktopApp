"""Visual component designs preserve the runtime model and survive app restarts."""

from dataclasses import replace

import pytest

from simulab_desktop.core.documents import new_workspace, parse_document, serialize_document
from simulab_desktop.core.editing import connect
from simulab_desktop.core.registry import create_registry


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
