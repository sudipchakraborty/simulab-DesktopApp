"""Exercise the movable palette through the host's native placement workflow."""

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QToolButton, QWidget

from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.main_window import MainWindow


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

    use_tool("no-connect", parts[first["id"]].pins["1"].scenePos())
    assert window.project["components"][0]["noConnectPins"] == ["1"]

    monkeypatch.setattr(main_window, "prompt_differential_pair", lambda _parent: "USB")
    use_tool("differential-pair", QPointF(850, 400))
    assert [part["properties"]["netName"] for part in window.project["components"][-2:]] == ["USB_P", "USB_N"]
    assert window.quick_parts.isVisible()
