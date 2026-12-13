"""Exercise native drawing properties, config persistence and schematic output."""

import json

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QColorDialog, QToolButton

from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.main_window import MainWindow
from simulab_desktop.ui.schematic_drawing_properties import DRAWING_PROPERTIES_SETTING
from simulab_desktop.ui.schematic_export import export_schematic


def _canvas_click(qtbot, window, x, y):
    view = window.view
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(QPointF(x, y)))


def _draw_from_tool(qtbot, window, kind):
    button = window.quick_parts.findChild(QToolButton, f"quick-part-{kind}")
    assert button.isVisible()
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert window.properties_stack.currentWidget() is window.drawing_properties


def test_drawing_properties_persist_styles_and_export_the_selected_fill(qtbot, tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    window = MainWindow(create_registry(), data_dir=profile, restore=False)
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    window.show()
    window.code_window.hide()
    qtbot.waitExposed(window)
    window.view.fit_sheet()
    electrical_content = window._circuit_content(window.project)
    _draw_from_tool(qtbot, window, "rectangle")
    _canvas_click(qtbot, window, 100, 100)
    _canvas_click(qtbot, window, 220, 160)
    rectangle, = window.project["drawings"]
    assert rectangle["kind"] == "rectangle"
    assert window.scene.selected_schematic_drawings() == [rectangle["id"]]
    assert rectangle["style"]["filled"] is False

    properties = window.drawing_properties
    colors = iter([QColor("#1e60ab"), QColor("#f5cc59")])
    monkeypatch.setattr(QColorDialog, "getColor", lambda *_: next(colors))
    qtbot.mouseClick(properties.stroke, Qt.MouseButton.LeftButton)
    properties.fill_mode.setCurrentIndex(properties.fill_mode.findData(True))
    qtbot.mouseClick(properties.fill, Qt.MouseButton.LeftButton)
    properties.line_style.setCurrentIndex(properties.line_style.findData("dashed"))
    properties.width.setValue(2.5)

    saved_style = window.project["drawings"][0]["style"]
    assert saved_style == {"strokeColor": "#1e60ab", "fillColor": "#f5cc59", "filled": True,
                           "lineWidth": 2.5, "lineStyle": "dashed", "fontSize": 12}
    assert window._circuit_content(window.project) == electrical_content
    assert json.loads((profile / "settings.json").read_text(encoding="utf-8"))[DRAWING_PROPERTIES_SETTING] == saved_style

    png = tmp_path / "schematic.png"
    export_schematic(window.scene, png, "png")
    assert QImage(str(png)).pixelColor(140, 130) == QColor("#f5cc59")
    window.undo()
    assert window.project["drawings"][0]["style"]["lineWidth"] != 2.5
    window.redo()
    assert window.project["drawings"][0]["style"] == saved_style
    assert window.save_to(tmp_path / "drawing.sml")
    assert window.close()

    restored = MainWindow(create_registry(), data_dir=profile)
    qtbot.addWidget(restored, before_close_func=lambda widget: setattr(widget, "dirty", False))
    restored.show()
    restored.code_window.hide()
    qtbot.waitExposed(restored)
    restored.view.fit_sheet()
    assert restored.project["drawings"][0]["style"] == saved_style
    _draw_from_tool(qtbot, restored, "circle")
    _canvas_click(qtbot, restored, 320, 180)
    _canvas_click(qtbot, restored, 380, 240)
    assert restored.project["drawings"][-1]["kind"] == "circle"
    assert restored.project["drawings"][-1]["style"] == saved_style


def test_schematic_text_content_size_duplication_and_removal(qtbot, tmp_path):
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    window.show()
    window.code_window.hide()
    qtbot.waitExposed(window)
    window.view.fit_sheet()
    _draw_from_tool(qtbot, window, "text")
    properties = window.drawing_properties
    assert properties.text.isVisible() and not properties.fill_mode.isVisible()
    qtbot.keyClicks(properties.text, "Sensor input")
    properties.font_size.setValue(27)
    _canvas_click(qtbot, window, 320, 180)
    label, = window.project["drawings"]
    assert label["text"] == "Sensor input"
    assert label["style"]["fontSize"] == 27

    properties.text.selectAll()
    qtbot.keyClicks(properties.text, "Analog sensor")
    qtbot.keyPress(properties.text, Qt.Key.Key_Return)
    assert window.project["drawings"][0]["text"] == "Analog sensor"
    window._canvas_command("copy")
    window._canvas_command("paste")
    first, copy = window.project["drawings"]
    assert copy["id"] != first["id"] and copy["points"] != first["points"]
    assert copy["style"] == first["style"]
    assert window.scene.selected_schematic_drawings() == [copy["id"]]
    window._canvas_command("delete")
    assert window.project["drawings"] == [first]
    window.undo()
    assert window.project["drawings"] == [first, copy]
