"""Exercise the movable palette through the host's native placement workflow."""

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QAction, QPalette
from PySide6.QtWidgets import QMenu, QToolButton, QWidget

from simulab_desktop.core.netlist import build_nets
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.main_window import MainWindow
from simulab_desktop.ui.theme import no_connect_color


def test_quick_parts_opens_on_request_places_parts_and_restores_visibility(qtbot, tmp_path):
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    try:
        palette = window.findChild(QWidget, "quick-parts")
        action = window.findChild(QAction, "quick-parts-action")
        assert palette is not None and action is not None
        assert palette.isHidden() and not action.isChecked()
        workspace = next(item.menu() for item in window.menuBar().actions() if item.text() == "&Workspace")
        assert action in workspace.findChild(QMenu, "connection-tools").actions()
        view_menu = next(item.menu() for item in window.menuBar().actions() if item.text() == "&View")
        assert action in view_menu.actions()
        action.trigger()
        assert palette.isVisible() and action.isChecked() and palette.isWindow()
        assert palette.width() <= 275
        buttons = palette.findChildren(QToolButton)
        assert len({button.y() for button in buttons}) == 4
        assert {button.objectName() for button in buttons} >= {
            "quick-part-junction", "quick-part-no-connect", "quick-part-differential-pair",
        }
        assert all(not button.icon().isNull() and button.toolTip() for button in buttons)
        window.view.fit_sheet()

        for index, kind in enumerate((
            "power-vcc", "power-3v3", "power-5v", "power-12v", "power-ground", "power-earth",
            "power-analog-ground", "net-flag-right", "net-flag-left", "net-flag-bidirectional",
            "input-port", "output-port", "bidirectional-port", "net-label", "short-link", "voltage-probe",
            "test-pin", "resistor-zigzag", "resistor-rectangle", "capacitor-104",
        )):
            button = palette.findChild(QToolButton, f"quick-part-{kind}")
            assert button is not None and not button.icon().isNull()
            qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
            assert len(window.project["components"]) == index
            row, column = divmod(index, 8)
            point = window.view.mapFromScene(QPointF(320 + 100 * column, 115 + 210 * row))
            qtbot.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton, pos=point)
            assert window.project["components"][-1]["kind"] == kind
            assert palette.isVisible()

        palette.close()
        assert palette.isHidden() and not action.isChecked()
        action.trigger()
        position = palette.screen().availableGeometry().topLeft() + QPoint(65, 125)
        palette.move(position)
        window.dirty = False
        window.close()

        restored = MainWindow(create_registry(), data_dir=tmp_path, restore=True)
        qtbot.addWidget(restored)
        restored.show()
        try:
            restored_palette = restored.findChild(QWidget, "quick-parts")
            assert restored_palette.isVisible()
            assert (restored_palette.pos() - position).manhattanLength() < 12
            assert restored.findChild(QAction, "quick-parts-action").isChecked()
        finally:
            restored.dirty = False
            restored.close()
    finally:
        window.dirty = False
        window.close()


def test_escape_cancels_placement_with_quick_parts_focused(qtbot, tmp_path):
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    try:
        window.quick_parts_action.trigger()
        palette = window.quick_parts
        button = palette.findChild(QToolButton, "quick-part-power-3v3")
        palette.activateWindow()
        qtbot.waitUntil(palette.isActiveWindow)
        button.setFocus()
        qtbot.waitUntil(button.hasFocus)
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        assert button.hasFocus()
        assert window.view.cursor().shape() == Qt.CursorShape.CrossCursor

        qtbot.keyClick(button, Qt.Key.Key_Escape)

        assert palette.isVisible() and window.quick_parts_action.isChecked()
        assert window.view.cursor().shape() == Qt.CursorShape.ArrowCursor
        qtbot.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton,
                         pos=window.view.viewport().rect().center())
        assert not window.project["components"]
    finally:
        window.dirty = False
        window.close()


def test_toolbox_wiring_commands_apply_to_the_canvas(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.ui import main_window

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window, before_close_func=lambda app: setattr(app, "dirty", False))
    window.show()
    window.code_window.hide()
    window.quick_parts_action.trigger()
    window.place_component("resistor", 380, 220)
    window.place_component("resistor", 740, 220)
    first, second = window.project["components"]
    parts = window.scene.parts
    start, end = parts[first["id"]].pins["2"], parts[second["id"]].pins["1"]
    window.scene.connect_pins(start.endpoint, end.endpoint)
    window.view.fit_sheet()

    def use_tool(kind, point):
        button = window.quick_parts.findChild(QToolButton, f"quick-part-{kind}")
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton, pos=window.view.mapFromScene(point))

    center = (start.scenePos() + end.scenePos()) / 2
    use_tool("junction", center)
    assert len(window.project["wires"]) == 2
    assert window.project["components"][-1]["kind"] == "junction"

    use_tool("net-label", (start.scenePos() + center) / 2)
    label = next(part for part in window.project["components"] if part["kind"] == "net-label")
    assert any(label["id"] in (wire["from"]["componentId"], wire["to"]["componentId"])
               for wire in window.project["wires"])

    no_connect_button = window.quick_parts.findChild(QToolButton, "quick-part-no-connect")
    icon = no_connect_button.icon().pixmap(no_connect_button.iconSize()).toImage()
    ink = no_connect_color(window.quick_parts.palette().color(QPalette.ColorRole.Button))
    assert ink.red() > max(ink.green(), ink.blue())
    pixels = (icon.pixelColor(x, y) for y in range(icon.height()) for x in range(icon.width()))
    stroke = max(pixels, key=lambda color: color.alpha())
    assert stroke.alpha() > 128
    assert all(abs(channel - target) <= 2 for channel, target in zip(stroke.getRgb()[:3], ink.getRgb()[:3]))

    unused_pin = parts[first["id"]].pins["1"].scenePos()
    use_tool("no-connect", unused_pin)
    assert window.project["components"][0]["noConnectPins"] == ["1"]
    use_tool("no-connect", unused_pin)
    assert not window.project["components"][0].get("noConnectPins")

    monkeypatch.setattr(main_window, "prompt_differential_pair", lambda _parent: "USB")
    use_tool("differential-pair", QPointF(850, 400))
    assert [part["properties"]["netName"] for part in window.project["components"][-2:]] == ["USB_P", "USB_N"]
    assert window.quick_parts.isVisible()


def test_wire_tool_draws_a_free_route_and_connects_to_a_named_port(qtbot, tmp_path):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window, before_close_func=lambda app: setattr(app, "dirty", False))
    window.show()
    window.code_window.hide()
    window.quick_parts_action.trigger()
    window.place_component("input-port", 740, 420)
    port = window.project["components"][0]
    window.view.fit_sheet()
    wire_tool = window.quick_parts.findChild(QToolButton, "quick-part-wire")
    assert wire_tool is not None and not wire_tool.icon().isNull()

    def click(position, button=Qt.MouseButton.LeftButton):
        qtbot.mouseClick(window.view.viewport(), button, pos=window.view.mapFromScene(position))

    qtbot.mouseClick(wire_tool, Qt.MouseButton.LeftButton)
    assert window.view.cursor().shape() == Qt.CursorShape.CrossCursor
    part = window.scene.parts[port["id"]]
    for location in (part.pins["P"].scenePos(), part.captions["legendOffset"].sceneBoundingRect().center()):
        qtbot.mouseMove(window.view.viewport(), window.view.mapFromScene(location))
        assert window.view.viewport().cursor().shape() == Qt.CursorShape.CrossCursor
    start, corner, end = QPointF(350, 230), QPointF(580, 230), QPointF(580, 420)
    for location in (start, corner, end):
        click(location)
    assert window.scene.wiring and not window.project["wires"]
    click(QPointF(650, 460), Qt.MouseButton.RightButton)
    assert not window.scene.wiring and window.view.cursor().shape() == Qt.CursorShape.ArrowCursor

    first_node, second_node = window.project["components"][1:]
    assert first_node["kind"] == second_node["kind"] == "junction"
    wire, = window.project["wires"]
    assert wire["from"]["componentId"] == first_node["id"] and wire["to"]["componentId"] == second_node["id"]
    assert wire["routingPoints"] == [{"x": second_node["position"]["x"], "y": first_node["position"]["y"]}]

    qtbot.mouseClick(wire_tool, Qt.MouseButton.LeftButton)
    click(window.scene.parts[second_node["id"]].pins["J"].scenePos())
    click(window.scene.parts[port["id"]].pins["P"].scenePos())
    endpoints = [wire["from"], wire["to"], {"componentId": port["id"], "pinId": "P"}]
    assert any(all(endpoint in net["endpoints"] for endpoint in endpoints)
               for net in build_nets(window.project, registry))
    assert window.view.cursor().shape() == Qt.CursorShape.CrossCursor
    click(QPointF(650, 460), Qt.MouseButton.RightButton)
    assert window.view.cursor().shape() == Qt.CursorShape.ArrowCursor


def test_wire_tool_drags_from_a_wire_and_can_cancel_an_open_draft(qtbot, tmp_path):
    registry = create_registry()
    window = MainWindow(registry, data_dir=tmp_path, restore=False)
    qtbot.addWidget(window, before_close_func=lambda app: setattr(app, "dirty", False))
    window.show()
    window.code_window.hide()
    window.place_component("resistor", 330, 330)
    window.place_component("resistor", 720, 330)
    first, second = window.project["components"]
    source = window.scene.parts[first["id"]].pins["2"]
    target = window.scene.parts[second["id"]].pins["1"]
    window.scene.connect_pins(source.endpoint, target.endpoint)
    window.view.fit_sheet()
    view = window.view
    view.begin_wiring_action("wire")
    middle = view.mapFromScene((source.scenePos() + target.scenePos()) / 2)
    end = view.mapFromScene(QPointF(550, 490))
    qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=middle)
    qtbot.mouseMove(view.viewport(), end)
    qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
    tap, free_end = [part for part in window.project["components"] if part["kind"] == "junction"]
    assert len(window.project["wires"]) == 3
    assert any(all(endpoint in net["endpoints"] for endpoint in (source.endpoint, target.endpoint,
               {"componentId": tap["id"], "pinId": "J"}, {"componentId": free_end["id"], "pinId": "J"}))
               for net in build_nets(window.project, registry))

    committed = window.project
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(QPointF(680, 460)))
    assert window.scene.wiring
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    assert not window.scene.wiring and window.project == committed
    assert view.cursor().shape() == Qt.CursorShape.ArrowCursor
