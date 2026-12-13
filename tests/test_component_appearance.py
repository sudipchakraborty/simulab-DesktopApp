"""Exercise the native editor's visual styles and its older library files."""

from dataclasses import asdict, replace
import json

import pytest
from PySide6.QtCore import QLocale, QPointF, Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QGraphicsView, QLineEdit,
                               QListWidget, QPushButton, QTabWidget, QTableWidget, QToolButton, QWidget)

from simulab_desktop.components import ComponentLibrary, SYMBOL_UNITS_PER_MM, component_definition, make_component_design
from simulab_desktop.components.design import PIN_CAPTION_OFFSET_LIMIT, PinAppearance
from simulab_desktop.core.editing import connect
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.variants import GROUPED_N16R8_KIND
from simulab_desktop.ui.canvas import CircuitScene, ComponentItem
from simulab_desktop.ui.component_editor import ComponentEditor, ComponentEditorPanel
from simulab_desktop.ui.editor_preferences import EditorPreferences


def test_compact_editor_opens_with_live_appearance_controls(qtbot, tmp_path):
    panel = ComponentEditorPanel(ComponentLibrary(tmp_path, create_registry()), initial_kind="led", compact=True)
    qtbot.addWidget(panel)
    panel.resize(470, 560)
    panel.show()

    width = panel.findChild(QDoubleSpinBox, "componentDesignWidth")
    shape = panel.findChild(QComboBox, "componentDesignShape")
    assert width.isVisible() and shape.isVisible()
    appearance = panel.findChild(QTabWidget, "componentDesignTabs").currentWidget()
    viewport = appearance.viewport()
    for control in (width, shape):
        assert viewport.rect().contains(control.mapTo(viewport, control.rect().center()))
    width.setValue(326 / SYMBOL_UNITS_PER_MM)
    shape.setCurrentIndex(shape.findData("rectangle"))
    assert panel.preview._symbol.width == 326
    assert panel.preview._symbol.definition["symbol"]["shape"] == "rectangle"

    label_color = panel.findChild(QLineEdit, "componentDesignTextColor")
    appearance.ensureWidgetVisible(label_color)
    assert viewport.rect().contains(label_color.mapTo(viewport, label_color.rect().center()))


def test_appearance_strokes_update_preview_while_typing(qtbot, tmp_path):
    editor = ComponentEditor(ComponentLibrary(tmp_path, create_registry()), initial_kind="led")
    qtbot.addWidget(editor, before_close_func=QWidget.hide)
    editor.show()
    outline = editor.findChild(QDoubleSpinBox, "componentDesignOutlineWidth")
    outline.setLocale(QLocale.c())
    outline.setFocus()
    outline.selectAll()
    qtbot.keyClicks(outline, "0.203125")

    assert editor.panel.preview._symbol._outline_width == 3.25


def test_replaces_component_body_with_a_resizable_custom_drawing(qtbot, tmp_path):
    registry = create_registry()
    panel = ComponentEditorPanel(ComponentLibrary(tmp_path, registry), initial_kind="led", compact=True,
                                 preferences=EditorPreferences())
    qtbot.addWidget(panel)
    panel.show()

    panel.findChild(QLineEdit, "componentDesignName").setText("Open indicator")
    panel.findChild(QDoubleSpinBox, "componentDesignWidth").setValue(110 / SYMBOL_UNITS_PER_MM)
    height = panel.findChild(QDoubleSpinBox, "componentDesignHeight")
    assert height is not None
    panel.findChild(QCheckBox, "componentDesignAutoHeight").setChecked(False)
    height.setValue(96 / SYMBOL_UNITS_PER_MM)
    body = panel.findChild(QComboBox, "componentDesignShape")
    body.setCurrentIndex(body.findData("none"))
    assert (panel.preview._symbol.width, panel.preview._symbol.height) == (110, 96)

    def draw():
        dialog = panel.findChild(QDialog, "symbolDrawingDialog")
        try:
            view = dialog.findChild(QGraphicsView, "symbolDrawingView")
            assert dialog.findChild(QToolButton, "symbolToolSelect").isChecked()
            start = view.mapFromScene(QPointF(20, 20))
            end = view.mapFromScene(QPointF(90, 75))
            for tool in ("Rectangle", "Triangle"):
                dialog.findChild(QToolButton, f"symbolTool{tool}").click()
                assert view.viewport().cursor().shape() == Qt.CursorShape.CrossCursor
                qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
                qtbot.mouseMove(view.viewport(), pos=end)
                qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)

            shapes = dialog.findChild(QListWidget, "symbolDrawingShapes")
            assert shapes.count() == 2
            triangle = dialog.artwork[1]
            qtbot.mouseClick(view.viewport(), Qt.MouseButton.RightButton, pos=end)
            assert dialog.findChild(QToolButton, "symbolToolSelect").isChecked()
            assert view.viewport().cursor().shape() == Qt.CursorShape.ArrowCursor
            edge = view.mapFromScene(QPointF(dialog.artwork[0].points[0][0] * 110, 52))
            moved = view.mapFromScene(QPointF(42, 60))
            qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=edge)
            assert shapes.currentRow() == 0
            dialog.findChild(QToolButton, "removeSymbolShape").click()
            qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=moved)
            assert dialog.artwork == (triangle,)
            assert dialog.close()
        finally:
            if dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(0, draw)
    panel.findChild(QPushButton, "editComponentDrawing").click()
    assert [shape.kind for shape in panel.design().artwork] == ["polygon"]
    panel.findChild(QPushButton, "saveComponentDesign").click()
    restored = create_registry()
    assert not ComponentLibrary(tmp_path, restored).load()
    definition = restored.get("open-indicator")
    assert (definition["symbol"]["shape"], definition["symbol"]["height"]) == ("none", 96)
    assert [item["kind"] for item in definition["symbol"]["artwork"]] == ["polygon"]
    assert {pin["id"] for pin in definition["pins"]} == {"A", "K"}


def test_body_resize_cancel_and_apply_round_trip_with_fixed_terminals(qtbot, tmp_path):
    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    panel = ComponentEditorPanel(library, initial_kind="led", compact=True, preferences=EditorPreferences())
    qtbot.addWidget(panel)
    panel.show()
    panel.findChild(QLineEdit, "componentDesignName").setText("Resizable indicator")
    style = panel.findChild(QComboBox, "componentDesignShape")
    style.setCurrentIndex(style.findData("rectangle"))
    initial = panel.design()
    symbol = panel.preview._symbol
    right, bottom = 180, 120  # Nearest 20-unit grid intersection to the drag target below.
    expected_bounds = (0, 0, round(right / symbol.width, 6), round(bottom / symbol.height, 6))
    terminals = {pin_id: pin.pos() for pin_id, pin in panel.preview._symbol.pins.items()}

    def edit_body(accept):
        dialog = panel.findChild(QDialog, "symbolDrawingDialog")
        try:
            view = dialog.findChild(QGraphicsView, "symbolDrawingView")
            assert dialog.findChild(QListWidget, "symbolDrawingShapes").currentItem().text() == "Symbol body"
            width, height = view.symbol_size().toTuple()
            start = view.mapFromScene(QPointF(width, height))
            finish = view.mapFromScene(QPointF(.8 * width, .9 * height))
            qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
            qtbot.mouseMove(view.viewport(), pos=finish)
            qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=finish)
            assert dialog.body_bounds == expected_bounds
            if accept:
                assert dialog.close()
        finally:
            if dialog.isVisible():
                dialog.reject()

    edit = panel.findChild(QPushButton, "editComponentDrawing")
    QTimer.singleShot(0, lambda: edit_body(False))
    edit.click()
    assert panel.design() == initial

    QTimer.singleShot(0, lambda: edit_body(True))
    edit.click()
    assert panel.design().body_bounds == expected_bounds
    assert panel.preview._symbol._body_rect.right() == pytest.approx(right, abs=0.0001)
    assert {pin_id: pin.pos() for pin_id, pin in panel.preview._symbol.pins.items()} == terminals
    panel.findChild(QPushButton, "saveComponentDesign").click()

    reopened = create_registry()
    loaded = ComponentLibrary(tmp_path, reopened)
    assert loaded.load() == []
    assert loaded.designs[initial.kind].body_bounds == expected_bounds
    item = ComponentItem(reopened.create(initial.kind), reopened.get(initial.kind), None)
    assert item._body_rect.right() == pytest.approx(right, abs=0.0001)
    assert item._leads["K"].line().p1().x() == pytest.approx(right, abs=0.0001)
    assert {pin_id: pin.pos() for pin_id, pin in item.pins.items()} == terminals


def test_rgb_template_switches_to_the_reference_drawing_and_keeps_real_pins(qtbot, tmp_path):
    library = ComponentLibrary(tmp_path, create_registry())
    editor = ComponentEditorPanel(library, initial_kind="led", compact=True)
    qtbot.addWidget(editor)
    editor.show()

    models = editor.findChild(QComboBox, "componentDesignModel")
    models.setCurrentIndex(models.findData("rgb-led-common-cathode"))
    assert editor.design().shape == "none"
    assert {shape.channel for shape in editor.design().artwork if shape.channel} == {"R", "G", "B"}
    pins = editor.findChild(QTableWidget, "componentDesignPins")
    assert [(pins.item(row, 0).text(), pins.cellWidget(row, 2).currentData()) for row in range(pins.rowCount())] == [
        ("R", "top"), ("G", "top"), ("B", "top"), ("K", "bottom"),
    ]
    editor.findChild(QLineEdit, "componentDesignName").setText("Custom RGB indicator")
    editor.findChild(QPushButton, "saveComponentDesign").click()
    assert library.designs["custom-rgb-indicator"].model == "rgb-led-common-cathode"


def test_saved_editor_appearance_changes_the_preview_and_placed_symbol(qtbot, tmp_path):
    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    editor = ComponentEditor(library, initial_kind="led")
    qtbot.addWidget(editor, before_close_func=lambda dialog: dialog.hide())
    editor.show()
    editor.findChild(QLineEdit, "componentDesignName").setText("Custom indicator")
    editor.findChild(QLineEdit, "componentDesignBodyColor").setText("#102030")
    editor.findChild(QLineEdit, "componentDesignOutlineColor").setText("#213243")
    editor.findChild(QLineEdit, "componentDesignLeadColor").setText("#a1b2c3")
    editor.findChild(QLineEdit, "componentDesignTextColor").setText("#f1e2d3")
    editor.findChild(QDoubleSpinBox, "componentDesignOutlineWidth").setValue(3.2 / SYMBOL_UNITS_PER_MM)
    editor.findChild(QDoubleSpinBox, "componentDesignLeadWidth").setValue(4.5 / SYMBOL_UNITS_PER_MM)
    editor.findChild(QDoubleSpinBox, "componentDesignLeadLength").setValue(21.5 / SYMBOL_UNITS_PER_MM)
    expected = {"outlineColor": "#213243", "leadColor": "#a1b2c3", "textColor": "#f1e2d3",
                "outlineWidth": 3.2, "leadWidth": 4.5, "leadLength": 21.5}
    assert expected.items() <= editor.panel.preview._symbol.definition["symbol"].items()
    qtbot.mouseClick(editor.findChild(QPushButton, "saveComponentDesign"), Qt.MouseButton.LeftButton)

    reopened_registry = create_registry()
    assert not ComponentLibrary(tmp_path, reopened_registry).load()
    component = reopened_registry.create("custom-indicator")
    item = ComponentItem(component, reopened_registry.get("custom-indicator"), None)
    assert expected.items() <= item.definition["symbol"].items()
    assert item.pins["A"].pos().x() == -21.5
    assert item._leads["A"].pen().widthF() == pytest.approx(4.5)
    assert item._leads["A"].pen().color().name() == "#a1b2c3"


def test_old_component_appearance_files_load_with_their_original_style(tmp_path):
    library = ComponentLibrary(tmp_path, create_registry())
    design = make_component_design("classic-led", "led", library.models["led"])
    fields = ("kind", "model", "name", "pins", "properties", "category", "description", "width", "body_color", "shape")
    old = asdict(design)
    (tmp_path / "classic-led.simulab-component.json").write_text(
        json.dumps({"schemaVersion": 1, "design": {key: old[key] for key in fields}}), encoding="utf-8")
    assert not library.load()
    assert library.designs[design.kind] == design


def test_pin_appearance_persists_with_original_terminal_and_pad_identity(qapp, tmp_path):
    library = ComponentLibrary(tmp_path, create_registry())
    template = library.authoring_models[GROUPED_N16R8_KIND]
    draft = make_component_design("styled-esp32", GROUPED_N16R8_KIND, template)
    appearance = PinAppearance(stroke="#ac4621", width=9, label_size=14, number_size=12,
                               number="TX-1", text_color="#125cad", lead_gap=21, name_gap=17)
    pin_id = "P1.4"
    draft = replace(draft, pins=tuple(
        replace(pin, label="Debug output", appearance=appearance) if pin.pin_id == pin_id else pin
        for pin in draft.pins
    ))
    library.save(draft)

    registry = create_registry()
    reopened = ComponentLibrary(tmp_path, registry)
    assert not reopened.load()
    assert reopened.designs[draft.kind] == draft
    definition = registry.get(draft.kind)
    pin = next(pin for pin in definition["pins"] if pin["id"] == pin_id)
    original = next(pin for pin in template["pins"] if pin["id"] == pin_id)
    assert pin["padNumbers"] == original["padNumbers"] == ("4",)
    assert pin["electricalType"] == original["electricalType"]

    item = ComponentItem(registry.create(draft.kind), definition, None, schematic_presentation=False)
    assert item.pins[pin_id].endpoint["pinId"] == pin_id
    for refresh in (False, True):
        if refresh:
            item.refresh_theme()
        lead = item._leads[pin_id]
        assert lead.pen().widthF() == 9
        assert lead.pen().color().name() == "#ac4621"
        labels = {label.text(): label for label in item._pin_labels}
        assert labels["Debug output"].font().pointSizeF() == 14
        assert labels["TX-1"].font().pointSizeF() == 12
        assert labels["TX-1"].brush().color().name() == "#125cad"
        inner, _, _ = item.editable_pin_lead(pin_id)
        number = labels["TX-1"].mapRectToParent(labels["TX-1"].boundingRect())
        name = labels["Debug output"].mapRectToParent(labels["Debug output"].boundingRect())
        assert number.left() - inner.x() == pytest.approx(21)
        assert name.left() - number.right() == pytest.approx(17)


def test_unplaced_pin_round_trips_and_preserves_existing_wire_anchor(qapp, tmp_path):
    registry = create_registry()
    template = registry.get(GROUPED_N16R8_KIND)
    draft = make_component_design("unplaced-terminal", GROUPED_N16R8_KIND, template)
    pin_id = "P1.4"
    draft = replace(draft, pins=tuple(
        replace(pin, appearance=PinAppearance(placed=False)) if pin.pin_id == pin_id else pin
        for pin in draft.pins
    ))
    ComponentLibrary(tmp_path, registry).save(draft)

    registry = create_registry()
    reopened = ComponentLibrary(tmp_path, registry)
    assert reopened.load() == []
    assert reopened.designs[draft.kind] == draft
    component = registry.create(draft.kind, 300, 100)
    other = registry.create("led", 100, 120)
    component["properties"]["showPinLabels"] = True
    scene = CircuitScene(registry)
    scene.set_project({**scene.project, "components": [component, other]})
    symbol = scene.parts[component["id"]]
    terminal = symbol.pins[pin_id]
    anchor = terminal.scenePos()

    assert not symbol.is_pin_placed(pin_id) and not terminal.isVisible()
    assert not terminal.can_show_connection_cue() and pin_id not in symbol._leads
    assert all(owner != pin_id for owner, _ in symbol.editable_pin_captions())
    assert scene.attachment_at(anchor) is None
    assert terminal.definition["padNumbers"] == ("4",)

    target = {"componentId": other["id"], "pinId": "A"}
    scene.set_project(connect(scene.project, terminal.endpoint, target, registry))
    assert scene.pin_position(terminal.endpoint) == anchor
    assert scene.project["wires"][0]["from"] == terminal.endpoint
    assert len(scene.wires) == 1


def test_pin_caption_gap_uses_visible_name_and_keeps_automatic_layout(qapp):
    registry = create_registry()
    base = registry.get(GROUPED_N16R8_KIND)
    base_item = ComponentItem(registry.create(GROUPED_N16R8_KIND), base, None, schematic_presentation=False)
    number = "44"
    pin_id = next(pin["id"] for pin in base["pins"] if pin.get("padNumber") == number)

    overrides = {"lead_gap": 15, "name_gap": 8, "show_number": False}
    edited = {**base, "pins": [dict(pin, drawnPinAppearance=overrides) if pin["id"] == pin_id else pin
                              for pin in base["pins"]]}
    item = ComponentItem(registry.create(GROUPED_N16R8_KIND), edited, None, schematic_presentation=False)

    def captions(part, selected):
        return [(label.text(), label.mapRectToParent(label.boundingRect()))
                for owner, label in part.editable_pin_captions() if (owner == pin_id) == selected]

    ((name, bounds),) = captions(item, True)
    inner, _, inward = item.editable_pin_lead(pin_id)
    assert name == "GND"
    assert inward.x() == -1
    assert inner.x() - bounds.right() == pytest.approx(15)
    assert captions(item, False) == captions(base_item, False)


@pytest.mark.parametrize("authored_length", (None, 0))
def test_pin_orientation_preserves_inset_or_hidden_lead_length(qapp, authored_length):
    registry = create_registry()
    component = registry.create("led")
    model = registry.get("led")
    draft = replace(make_component_design("offset-body-led", "led", model), body_bounds=(.15, .12, .85, .88))
    source_pin = replace(draft.pins[0], lead_length=authored_length)

    def renderer(pin):
        design = replace(draft, pins=(pin, *draft.pins[1:]))
        return ComponentItem(component, component_definition(design, model), None, schematic_presentation=False)

    original = renderer(source_pin)
    rotated = renderer(replace(source_pin, appearance=PinAppearance(direction=(0, 1))))
    pin_id = source_pin.pin_id
    start, end, inward = original.editable_pin_lead(pin_id)
    inner, endpoint, direction = rotated.editable_pin_lead(pin_id)
    magnitude = (start - end).manhattanLength()
    assert (magnitude > 0) is (authored_length is None)
    assert endpoint == end and direction == QPointF(0, 1)
    assert inner == end + direction * magnitude
    assert rotated.pin_baseline_direction(pin_id) == inward
    assert all(label.sceneBoundingRect().top() > inner.y()
               for owner, label in rotated.editable_pin_captions() if owner == pin_id)


@pytest.mark.parametrize("lead_gap", [None, 15])
def test_pin_caption_offsets_round_trip_and_leave_the_lead_fixed(qapp, tmp_path, lead_gap):
    registry = create_registry()
    library = ComponentLibrary(tmp_path, registry)
    template = library.authoring_models[GROUPED_N16R8_KIND]
    draft = make_component_design("positioned-esp32", GROUPED_N16R8_KIND, template)
    pin_id = next(pin["id"] for pin in template["pins"] if pin.get("padNumber") == "44")

    def with_appearance(appearance):
        return replace(draft, pins=tuple(replace(pin, appearance=appearance) if pin.pin_id == pin_id else pin
                                         for pin in draft.pins))

    base = component_definition(with_appearance(PinAppearance(lead_gap=lead_gap)), template)
    component = registry.create(GROUPED_N16R8_KIND)
    component["properties"]["showPinLabels"] = True
    original = ComponentItem(component, base, None)
    editable = ComponentItem(component, base, None, split_pin_captions=True)
    if lead_gap is None:
        assert [label.text() for owner, label in original.editable_pin_captions() if owner == pin_id] == ["44 GND"]

    appearance = PinAppearance(lead_gap=lead_gap, number_offset=(-16.5, -14), name_offset=(5, 7.25))
    styled = with_appearance(appearance)
    library.save(styled)
    reopened_registry = create_registry()
    reopened = ComponentLibrary(tmp_path, reopened_registry)
    assert not reopened.load()
    saved_pin = next(pin for pin in reopened.designs[styled.kind].pins if pin.pin_id == pin_id)
    assert saved_pin.appearance == appearance

    component = reopened_registry.create(styled.kind)
    component["properties"]["showPinLabels"] = True
    placed = ComponentItem(component, reopened_registry.get(styled.kind), None)
    assert placed.pins[pin_id].definition["padNumbers"] == ("44",)
    assert placed.editable_pin_lead(pin_id) == editable.editable_pin_lead(pin_id)

    def parts(item):
        return {role: label for owner, role, label in item.editable_pin_caption_parts() if owner == pin_id}

    original_parts, placed_parts = parts(editable), parts(placed)
    for role, text, offset in (("number", "44", appearance.number_offset), ("name", "GND", appearance.name_offset)):
        assert placed_parts[role].text() == text
        assert placed_parts[role].pos() - original_parts[role].pos() == QPointF(*offset)


@pytest.mark.parametrize("offset", [(1,), (True, 0), (float("nan"), 0), (0, PIN_CAPTION_OFFSET_LIMIT + 1)])
def test_pin_caption_offsets_require_two_bounded_coordinates(offset):
    with pytest.raises(ValueError, match="Pin caption offsets"):
        PinAppearance(number_offset=offset)


def test_terminal_gap_fields_commit_exact_values_in_display_units(qtbot):
    from simulab_desktop.ui.symbol_terminal_properties import SymbolTerminalProperties

    inspector = SymbolTerminalProperties()
    qtbot.addWidget(inspector)
    inspector.show_pin("GPIO", PinAppearance(), number="1", endpoint=(0, 0), limits=((0, 100), (0, 100)),
                       can_reset_position=False, colors={"stroke": "#000000", "text_color": "#000000"},
                       font_sizes={"label_size": 8, "number_size": 8})
    inspector.show()
    edits = []
    inspector.appearance_changed.connect(edits.append)
    inspector.set_unit("mil")
    for field_name, text in (("symbolPinLeadGap", "50"), ("symbolPinNameGap", "0")):
        field = inspector.findChild(QDoubleSpinBox, field_name)
        field.setLocale(QLocale.c())
        field.setFocus()
        field.selectAll()
        qtbot.keyClicks(field, text)
        if field_name == "symbolPinLeadGap":
            assert not edits
        qtbot.keyClick(field, Qt.Key.Key_Return)
    assert edits == [{"lead_gap": 1.27 * SYMBOL_UNITS_PER_MM}, {"name_gap": 0.0}]
