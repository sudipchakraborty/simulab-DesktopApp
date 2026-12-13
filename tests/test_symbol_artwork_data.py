"""Exercise stored schematic drawings through the editor library and registry."""

from dataclasses import asdict, replace
import json

import pytest

from simulab_desktop.components import SYMBOL_DIMENSION_MAX, ComponentLibrary, component_definition, make_component_design
from simulab_desktop.core.registry import create_registry


def _write_artwork_design(directory, **symbol_overrides):
    library = ComponentLibrary(directory, create_registry())
    design = make_component_design("diode-drawing", "led", library.models["led"])
    data = asdict(design)
    data["pins"] = [
        {"pin_id": "A", "label": "Supply", "side": "top"},
        {"pin_id": "K", "label": "Return", "side": "bottom"},
    ]
    data.update(width=90, height=72, shape="none", artwork=[
        {"kind": "polygon", "points": [[0.1, 0.2], [0.9, 0.2], [0.5, 0.8]],
         "stroke": "#881122", "fill": "", "width": 2.5, "channel": "R"},
        {"kind": "line", "points": [[0.1, 0.8], [0.9, 0.8]]},
    ])
    data.update(symbol_overrides)
    path = directory / "diode-drawing.simulab-component.json"
    path.write_text(json.dumps({"schemaVersion": 1, "design": data}), encoding="utf-8")


def test_editable_drawing_round_trips_with_no_body_and_stable_vertical_pin_ids(tmp_path):
    _write_artwork_design(tmp_path)
    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    assert library.load() == []

    symbol = registry.get("diode-drawing")["symbol"]
    assert (symbol["width"], symbol["height"], symbol["shape"]) == (90, 72, "none")
    assert symbol["artwork"] == [
        {"kind": "polygon", "points": [[0.1, 0.2], [0.9, 0.2], [0.5, 0.8]],
         "stroke": "#881122", "fill": "", "width": 2.5, "channel": "R"},
        {"kind": "line", "points": [[0.1, 0.8], [0.9, 0.8]], "stroke": "", "fill": "", "width": 1.8},
    ]
    assert [(pin["id"], pin["side"]) for pin in registry.get("diode-drawing")["pins"]] == [
        ("A", "top"), ("K", "bottom"),
    ]
    design = library.designs["diode-drawing"]
    assert design.artwork[0].points[2] == (0.5, 0.8)
    library.save(design)

    reopened_registry = create_registry()
    reopened = ComponentLibrary(tmp_path, reopened_registry)
    assert reopened.load() == []
    assert reopened.designs["diode-drawing"] == design
    assert reopened_registry.get("diode-drawing")["symbol"] == symbol


def test_open_paths_and_text_are_preserved_in_the_component_library(tmp_path):
    artwork = [
        {"kind": "polyline", "points": [[.1, .4], [.2, .6], [.3, .4]], "stroke": "#f11076"},
        {"kind": "text", "points": [[.4, .2], [.8, .5]], "text": "ANODE", "stroke": "#2667f6"},
    ]
    _write_artwork_design(tmp_path, artwork=artwork)
    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    assert library.load() == []
    saved_artwork = registry.get("diode-drawing")["symbol"]["artwork"]
    assert [record["kind"] for record in saved_artwork] == ["polyline", "text"]
    assert "text" not in saved_artwork[0]
    assert saved_artwork[1]["text"] == "ANODE"
    library.save(library.designs["diode-drawing"])
    restored_registry = create_registry()
    assert ComponentLibrary(tmp_path, restored_registry).load() == []
    assert restored_registry.get("diode-drawing")["symbol"]["artwork"] == saved_artwork


@pytest.mark.parametrize(("overrides", "expected_error"), [
    ({"height": 25}, "Symbol height"),
    ({"height": SYMBOL_DIMENSION_MAX + 1}, "Symbol height"),
    ({"width": SYMBOL_DIMENSION_MAX + 1}, "Symbol width"),
    ({"body_bounds": [0.8, 0.2, 0.2, 0.9]}, "Symbol body bounds"),
    ({"artwork": [{"kind": "line", "points": [[0.5, float("nan")], [0.9, 0.8]]}]}, "coordinates"),
    ({"artwork": [{"kind": "polygon", "points": [[0.1, 0.2], [0.9, 0.8]]}]}, "points"),
    ({"artwork": [{"kind": "ellipse", "points": [[0.1, 0.2], [0.9, 0.8]], "fill": "red"}]}, "#RRGGBB"),
    ({"artwork": [{"kind": "line", "points": [[0.1, 0.2], [0.9, 0.8]], "channel": "ultraviolet"}]}, "channel"),
])
def test_malformed_symbol_geometry_is_reported_without_installing_the_design(tmp_path, overrides, expected_error):
    _write_artwork_design(tmp_path, **overrides)
    library = ComponentLibrary(tmp_path, create_registry())
    notices = library.load()
    assert any(expected_error in message for message in notices)
    assert library.designs == {}


def test_design_seed_uses_model_symbol_and_pin_metadata_without_mutating_the_model(tmp_path):
    library = ComponentLibrary(tmp_path, create_registry())
    model = library.models["led"]
    model["pins"][0].update(displayLabel="IN", side="top")
    model["symbol"] = {
        "width": 70, "height": 50, "shape": "none", "leadLength": 10.5,
        "artwork": [{"kind": "line", "points": [[0.2, 0.1], [0.4, 0.9]]}],
    }
    design = make_component_design("custom-diode", "led", model)
    assert (design.width, design.height, design.shape, design.lead_length) == (70, 50, "none", 10.5)
    assert (design.pins[0].pin_id, design.pins[0].label, design.pins[0].side) == ("A", "IN", "top")
    assert design.artwork[0].points == ((0.2, 0.1), (0.4, 0.9))
    model["symbol"]["artwork"][0]["points"][0][0] = 0.9
    assert design.artwork[0].points[0] == (0.2, 0.1)


def test_rgb_preset_seeds_three_independently_colorable_diodes_and_a_common_return(tmp_path):
    library = ComponentLibrary(tmp_path, create_registry())
    model = library.models["rgb-led-common-cathode"]
    design = make_component_design("rgb-indicator", "rgb-led-common-cathode", model)

    assert design.shape == "none"
    assert [(pin.pin_id, pin.side) for pin in design.pins] == [
        ("R", "top"), ("G", "top"), ("B", "top"), ("K", "bottom"),
    ]
    diodes = [primitive for primitive in design.artwork if primitive.kind == "polygon" and primitive.channel]
    assert [(diode.channel, diode.points[2][0]) for diode in diodes] == [("R", 0.25), ("G", 0.5), ("B", 0.75)]
    assert len({diode.stroke for diode in diodes}) == 3
    assert any(
        primitive.kind == "line" and primitive.points[-1] == (0.5, 1.0)
        for primitive in design.artwork
    )

    library.save(design)
    assert library.designs["rgb-indicator"].artwork == design.artwork


def test_rgb_symbol_variant_rejects_forward_voltage_outside_model_limits(tmp_path):
    library = ComponentLibrary(tmp_path, create_registry())
    model = library.models["rgb-led-common-cathode"]
    design = make_component_design("rgb-indicator", "rgb-led-common-cathode", model)
    with pytest.raises(ValueError, match="redForwardVoltageV"):
        component_definition(replace(design, properties={**design.properties, "redForwardVoltageV": -1}), model)
