"""Exercise native net flag resizing, naming and document persistence."""

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QLineEdit, QToolButton

from simulab_desktop.core.editing import connect
from simulab_desktop.core.netlist import build_nets
from simulab_desktop.core.ports import PORT_SYMBOL_SCALE, PORT_TEXT_SCALE
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui import port_symbols
from simulab_desktop.ui.main_window import MainWindow
from simulab_desktop.ui.theme import apply_theme, canvas_colors, schematic_selection_color


@pytest.fixture(params=("net-flag-right", "net-flag-left", "net-flag-bidirectional"))
def wired_flag(qtbot, tmp_path, request):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    window.show()
    window.code_window.hide()
    qtbot.waitExposed(window)
    window.place_component("resistor-rectangle", 210, 220)
    window.place_component(request.param, 440, 190)
    resistor, flag = window.project["components"]
    supply_pin = {"componentId": resistor["id"], "pinId": "2"}
    flag_pin = {"componentId": flag["id"], "pinId": "P"}
    window.commit_project(connect(window.project, supply_pin, flag_pin, registry))
    window.view.fit_sheet()
    return window, flag["id"], flag_pin


def _editor():
    return next((widget for widget in QApplication.allWidgets()
                 if isinstance(widget, QLineEdit) and widget.objectName() == "netFlagNameEdit" and widget.isVisible()), None)


def _text_rect(part):
    return port_symbols.net_flag_text_rect(part.port_kind, part.width,
                                           scale=port_symbols.port_symbol_scale(part.component))


def _drag_flag_handle(window, qtbot, part, dx):
    handle = getattr(part, "flag_resize_handle", None)
    assert handle is not None and handle.isVisible()
    start = handle.mapToScene(QPointF())
    stop = part.mapToScene(part.mapFromScene(start) + QPointF(dx, 0))
    view = window.view
    viewport = view.viewport()
    first, last = view.mapFromScene(start), view.mapFromScene(stop)
    assert viewport.rect().contains(first) and viewport.rect().contains(last)
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=first)
    qtbot.mouseMove(viewport, last)
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=last)
    QApplication.processEvents()
    if (editor := _editor()) is not None:
        qtbot.keyClick(editor, Qt.Key.Key_Escape)


def test_net_flag_handle_resizes_without_moving_its_terminal(wired_flag, qtbot, tmp_path):
    window, flag_id, flag_pin = wired_flag
    view, scene = window.view, window.scene
    part = scene.parts[flag_id]
    assert part.width == 44 and part.component["properties"]["netName"] == ""
    assert scene.pin_position(flag_pin) == part.mapToScene(QPointF(0, 17))
    pin_position = scene.pin_position(flag_pin)
    nets = build_nets(window.project, window.registry)
    original_wire, = window.project["wires"]

    click = view.mapFromScene(part.mapToScene(QPointF(22, 17)))
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=click)
    assert scene.selected_components() == [flag_id]
    _drag_flag_handle(window, qtbot, part, 100)
    expanded = scene.parts[flag_id]
    new_width = expanded.component["properties"]["netFlagWidth"]
    assert type(new_width) is int and new_width > 44
    assert expanded.width == new_width

    _drag_flag_handle(window, qtbot, expanded, -42)
    shrunk = scene.parts[flag_id]
    shrunk_width = shrunk.component["properties"]["netFlagWidth"]
    assert type(shrunk_width) is int and 44 <= shrunk_width < new_width
    assert shrunk.width == shrunk_width
    assert scene.pin_position(flag_pin) == pin_position
    wire, = window.project["wires"]
    assert wire == original_wire
    assert build_nets(window.project, window.registry) == nets

    path = tmp_path / "resized-flag.sml"
    assert window.save_to(path)
    window.undo()
    assert scene.parts[flag_id].width == new_width
    window.undo()
    assert scene.parts[flag_id].width == 44
    assert window.open_path(path, confirm=False)
    assert scene.parts[flag_id].width == shrunk_width
    assert scene.pin_position(flag_pin) == pin_position
    assert build_nets(window.project, window.registry) == nets


def test_enlarged_net_flag_drag_and_inline_editor_follow_scaled_outline(wired_flag, qtbot):
    window, flag_id, endpoint = wired_flag
    scene = window.scene
    scene.update_net_flag(flag_id, name="S3")
    part = scene.parts[flag_id]
    terminal = scene.pin_position(endpoint)
    scene.select_components([flag_id])
    window.inspector.fields[PORT_SYMBOL_SCALE].setValue(240)
    window.inspector.fields[PORT_TEXT_SCALE].setValue(230)
    window.inspector.apply_button.click()
    before = part.width
    tip = part.flag_resize_handle.scenePos()
    _drag_flag_handle(window, qtbot, part, 100)
    assert part.width - before == pytest.approx(100 / 2.4, abs=5)
    assert part.flag_resize_handle.scenePos().x() - tip.x() == pytest.approx(100, abs=12)
    click = window.view.mapFromScene(part.mapToScene(_text_rect(part).center()))
    viewport = window.view.viewport()
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=click)
    qtbot.mouseDClick(viewport, Qt.MouseButton.LeftButton, pos=click)
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=click)
    qtbot.waitUntil(lambda: _editor() is not None)
    editor = _editor()
    assert editor is not None and editor.font().pixelSize() == round(9 * 2.3)
    assert editor.text() == "S3"
    qtbot.keyClick(editor, Qt.Key.Key_Escape)
    assert scene.pin_position(endpoint) == terminal


def test_net_flag_inline_name_commits_on_enter_and_escape_discards_the_draft(wired_flag, qtbot, tmp_path):
    window, flag_id, flag_pin = wired_flag
    view, scene = window.view, window.scene
    terminal = scene.pin_position(flag_pin)
    original_wire, = window.project["wires"]

    def edit_name():
        flag = scene.parts[flag_id]
        text_center = _text_rect(flag).center()
        point = view.mapFromScene(flag.mapToScene(text_center))
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
        qtbot.mouseDClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
        qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
        qtbot.waitUntil(lambda: _editor() is not None)
        return _editor()

    part = scene.parts[flag_id]
    assert part.width == 44
    if part.port_kind == "net-flag-left":
        # At this zoom the resize node overlaps the center of the unnamed left flag.
        view.resetTransform()
        view.scale(.27, .27)
        view.centerOn(terminal)
    editor = edit_name()
    assert editor.text() == ""
    assert editor.font().pixelSize() == 17
    # Enter the text through the canvas to exercise its Space and Delete shortcuts while editing.
    qtbot.keyClicks(view, "Spi CS")
    assert editor.text() == "Spi CS"
    editor.setCursorPosition(3)
    qtbot.keyClick(view, Qt.Key.Key_Delete)
    qtbot.keyClicks(view, "_")
    assert editor.text() == "Spi_CS"
    qtbot.keyClick(view, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: _editor() is None)
    named = scene.parts[flag_id]
    assert named.component["properties"]["netName"] == "Spi_CS"
    named_width = named.width
    value = named.captions.get("valueOffset")
    assert value is None or not value.isVisible()

    editor = edit_name()
    assert editor.text() == "Spi_CS"
    editor.selectAll()
    qtbot.keyClicks(view, "Discard_This_Pending_Flag_Name")
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: _editor() is None)
    assert scene.parts[flag_id].component["properties"]["netName"] == "Spi_CS"
    assert scene.parts[flag_id].width == named_width

    path = tmp_path / "named-flag.sml"
    assert window.save_to(path)
    window.undo()
    assert scene.parts[flag_id].component["properties"]["netName"] == ""
    assert scene.parts[flag_id].width == 44
    editor = edit_name()
    qtbot.keyClicks(view, "Unsaved_Draft")
    assert editor.text() == "Unsaved_Draft"
    assert window.open_path(path, confirm=False)
    assert _editor() is None
    restored = scene.parts[flag_id]
    assert restored.component["properties"]["netName"] == "Spi_CS"
    assert restored.width == named_width
    value = restored.captions.get("valueOffset")
    assert value is None or not value.isVisible()
    assert scene.pin_position(flag_pin) == terminal
    wire, = window.project["wires"]
    assert wire == original_wire


@pytest.mark.parametrize("kind", ("net-flag-right", "net-flag-left", "net-flag-bidirectional"))
def test_net_flag_name_is_visible_while_typing_on_a_white_page(kind, qtbot, qapp, tmp_path):
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    window.show()
    window.code_window.hide()
    qtbot.waitExposed(window)
    view = window.view
    window.theme_actions["dark-white-page"].trigger()
    try:
        assert window.quick_parts_action.isChecked()
        button = window.quick_parts.findChild(QToolButton, f"quick-part-{kind}")
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        view.fit_sheet()
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(QPointF(440, 190)))
        flag, = window.project["components"]
        assert flag["kind"] == kind
        flag_id = flag["id"]

        part = window.scene.parts[flag_id]
        view.resetTransform()
        view.centerOn(part)
        point = view.mapFromScene(part.mapToScene(_text_rect(part).center()))
        qtbot.mouseDClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
        qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
        qtbot.waitUntil(lambda: _editor() is not None)
        editor = _editor()
        qtbot.keyClicks(view, "SDA_BUS")
        assert editor.text() == "SDA_BUS"

        image = editor.grab().toImage()
        page = QColor(canvas_colors()["page"])
        ink = window.editor_preferences.schematic_colors.color("labels", page)
        pixels = [image.pixelColor(x, y) for x in range(image.width()) for y in range(image.height())]
        assert pixels[0] == page
        assert sum(color == ink for color in pixels) > 2

        qtbot.keyClick(view, Qt.Key.Key_Return)
        qtbot.waitUntil(lambda: _editor() is None)
        named = window.scene.parts[flag_id]
        assert named.component["properties"]["netName"] == "SDA_BUS"
        assert named.isSelected()
        text_rect = _text_rect(named)
        viewport_rect = view.mapFromScene(named.mapRectToScene(text_rect)).boundingRect()

        def text_pixels(color):
            image = view.viewport().grab(viewport_rect).toImage()
            return sum(image.pixelColor(x, y) == color for x in range(image.width()) for y in range(image.height()))

        assert text_pixels(schematic_selection_color()) > 2
        window.scene.clearSelection()
        assert text_pixels(ink) > 2
    finally:
        apply_theme(qapp)
