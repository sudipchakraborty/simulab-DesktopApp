"""Verify editable red/green symbols and the bounds of their two electrical dies."""

from dataclasses import replace
import json

import pytest
from PySide6.QtWidgets import QLineEdit

from simulab_desktop.components import ComponentLibrary, SymbolPrimitive, component_definition, make_component_design
from simulab_desktop.core.documents import parse_project
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.component_editor import ComponentEditorPanel
from simulab_desktop.ui.panels import LibraryPanel
from simulab_desktop.ui.symbol_drawing import SymbolDrawingDialog


def test_two_die_draft_exposes_only_its_declared_led_channels(qtbot):
    kind = "led-bicolor-common-cathode"
    model = {
        "name": "Red and green LED", "category": "LEDs",
        "pins": [{"id": identity, "electricalType": "passive"} for identity in ("R", "G", "K")],
        "ledJunctions": {"G": ["G", "K"], "R": ["R", "K"]},
        "defaultProperties": {"redForwardVoltageV": 1.8, "greenForwardVoltageV": 2.2,
                              "forwardResistanceOhms": 10, "minimumVisibleCurrentMa": .1},
    }
    draft = make_component_design("two-die-test", kind, model)
    artwork = (SymbolPrimitive("ellipse", ((.2, .2), (.6, .6))),)
    definition = component_definition(replace(draft, artwork=artwork), model)
    instance = {"id": "lamp", "kind": draft.kind, "label": draft.name, "rotation": 0, "properties": draft.properties}
    drawing = SymbolDrawingDialog(instance, definition, artwork)
    qtbot.addWidget(drawing)
    drawing.show()
    assert drawing.channel.isVisible()
    assert [drawing.channel.itemText(i) for i in range(drawing.channel.count())] == ["None", "Red", "Green"]
    drawing.channel.setCurrentText("Green")
    assert drawing.artwork[0].channel == "G"


@pytest.mark.parametrize(("kind", "pins"), [
    ("led-bicolor-antiparallel", {"1", "2"}),
    ("led-bicolor-common-cathode", {"R", "G", "K"}),
    ("led-bicolor-common-anode", {"R", "G", "A"}),
])
def test_bicolor_model_can_save_a_draft_and_reopen_with_two_dies(qtbot, tmp_path, kind, pins):
    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    editor = ComponentEditorPanel(library, initial_kind="led", compact=True)
    qtbot.addWidget(editor)
    editor.models.setCurrentIndex(editor.models.findData(kind))
    assert editor.design().model == kind
    assert {pin.pin_id for pin in editor.design().pins} == pins
    assert {shape.channel for shape in editor.design().artwork if shape.channel} == {"R", "G"}

    red = editor.findChild(QLineEdit, "componentDesignProperty_redForwardVoltageV")
    assert (red.validator().bottom(), red.validator().top()) == (.1, 24)
    assert editor.findChild(QLineEdit, "componentDesignProperty_blueForwardVoltageV") is None
    editor.name.setText("Workbench red green")
    red.setText("1.93")
    editor.save_button.click()

    reopened = create_registry()
    reopened_library = ComponentLibrary(tmp_path, reopened)
    assert reopened_library.load() == []
    draft = reopened_library.designs["workbench-red-green"]
    assert draft.model == kind and draft.properties["redForwardVoltageV"] == 1.93
    assert reopened.get(draft.kind)["designatorPrefix"] == "L"
    assert {pin["id"] for pin in reopened.pins(draft.kind)} == pins

    invalid = replace(draft, properties={**draft.properties, "greenForwardVoltageV": 25})
    with pytest.raises(ValueError, match="greenForwardVoltageV"):
        reopened_library.save(invalid)
    instance = reopened.create(draft.kind)
    instance["properties"]["forwardResistanceOhms"] = 0
    project = {"schemaVersion": "1.4.0", "name": "LED test", "components": [instance], "wires": []}
    with pytest.raises(ValueError, match="forwardResistanceOhms"):
        parse_project(json.dumps(project), reopened)


def test_components_search_accepts_all_bicolor_spellings(qtbot):
    library = LibraryPanel(create_registry())
    qtbot.addWidget(library)
    for query in ("bi-colour", "bicolour", "bi-color", "bicolor"):
        library.search.setText(query)
        visible = {kind for kind, row in library._rows.items() if not row.isHidden()}
        assert visible == {"led-bicolor-antiparallel", "led-bicolor-common-cathode", "led-bicolor-common-anode"}
