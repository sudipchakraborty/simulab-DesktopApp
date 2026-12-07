"""Exercise the native editor's visual styles and its older library files."""

from dataclasses import asdict
import json

import pytest
from PySide6.QtCore import QLocale, QPointF, Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QGraphicsView, QLineEdit,
                               QListWidget, QPushButton, QTabWidget, QTableWidget, QToolButton, QWidget)

from simulab_desktop.components import ComponentLibrary, SYMBOL_UNITS_PER_MM, make_component_design
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.canvas import ComponentItem
from simulab_desktop.ui.component_editor import ComponentEditor, ComponentEditorPanel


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
    panel = ComponentEditorPanel(ComponentLibrary(tmp_path, registry), initial_kind="led", compact=True)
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
            assert dialog.findChild(QToolButton, "symbolToolLine").isChecked()
            start = view.mapFromScene(QPointF(20, 20))
            end = view.mapFromScene(QPointF(90, 75))
            for tool in ("Rectangle", "Triangle"):
                dialog.findChild(QToolButton, f"symbolTool{tool}").click()
                assert view.viewport().cursor().shape() == Qt.CursorShape.ArrowCursor
                qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
                qtbot.mouseMove(view.viewport(), pos=end)
                qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)

            shapes = dialog.findChild(QListWidget, "symbolDrawingShapes")
            assert shapes.count() == 2
            triangle = dialog.artwork[1]
            dialog.findChild(QToolButton, "symbolToolSelect").click()
            edge = view.mapFromScene(QPointF(dialog.artwork[0].points[0][0] * 110, 52))
            moved = view.mapFromScene(QPointF(42, 60))
            qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=edge)
            assert shapes.currentRow() == 0
            dialog.findChild(QToolButton, "removeSymbolShape").click()
            qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=moved)
            assert dialog.artwork == (triangle,)
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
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
    panel = ComponentEditorPanel(library, initial_kind="led", compact=True)
    qtbot.addWidget(panel)
    panel.show()
    panel.findChild(QLineEdit, "componentDesignName").setText("Resizable indicator")
    style = panel.findChild(QComboBox, "componentDesignShape")
    style.setCurrentIndex(style.findData("rectangle"))
    initial = panel.design()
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
            assert dialog.body_bounds == (0, 0, .8, .9)
            if accept:
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        finally:
            if dialog.isVisible():
                dialog.reject()

    edit = panel.findChild(QPushButton, "editComponentDrawing")
    QTimer.singleShot(0, lambda: edit_body(False))
    edit.click()
    assert panel.design() == initial

    QTimer.singleShot(0, lambda: edit_body(True))
    edit.click()
    assert panel.design().body_bounds == (0, 0, .8, .9)
    assert panel.preview._symbol._body_rect.right() == pytest.approx(initial.width * .8)
    assert {pin_id: pin.pos() for pin_id, pin in panel.preview._symbol.pins.items()} == terminals
    panel.findChild(QPushButton, "saveComponentDesign").click()

    reopened = create_registry()
    loaded = ComponentLibrary(tmp_path, reopened)
    assert loaded.load() == []
    assert loaded.designs[initial.kind].body_bounds == (0, 0, .8, .9)
    item = ComponentItem(reopened.create(initial.kind), reopened.get(initial.kind), None)
    assert item._body_rect.right() == pytest.approx(initial.width * .8)
    assert item._leads["K"].line().p1().x() == pytest.approx(initial.width * .8)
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
