"""Exercise the desktop category menus and canvas placement together."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QToolBar

from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.main_window import MainWindow


def test_category_shortcuts_offer_variants_and_place_from_the_menu(qtbot, tmp_path):
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    try:
        menubar = window.menuBar()
        actions = menubar.actions()
        shortcuts = actions[-8:]
        assert [action.text().replace("&", "") for action in shortcuts] == [
            "Optoelectronics", "Relays", "Switches", "Resistors", "Power",
            "Controllers", "More", "Wiring",
        ]
        assert window.findChild(QToolBar, "component-shortcuts") is None
        assert len({menubar.actionGeometry(action).top() for action in actions}) == 1
        assert all(menubar.rect().contains(menubar.actionGeometry(action)) for action in actions)
        assert window.centralWidget().geometry().top() == menubar.geometry().bottom() + 1
        assert "junction" in {action.data() for action in shortcuts[-1].menu().actions()}
        expected = {
            "optoelectronics": {
                "led", "led-red", "led-blue", "led-green", "led-orange", "ws2812", "rgb-led-common-cathode",
                "led-bicolor-antiparallel", "led-bicolor-common-cathode", "led-bicolor-common-anode",
                "ir-emitter", "ir-detector", "ldr", "lcd1602", "lcd1604", "fnd-common-anode",
                "fnd-common-cathode", "p10-panel", "p15-panel",
            },
            "relays": {"relay-spdt", "relay-dpdt", "relay-spst-12v", "relay"},
            "switches": {"switch-spst", "switch-spdt", "switch-dpdt", "switch-push-to-on", "switch-toggle",
                         "magnetic-proximity-switch"},
            "resistors": {"resistor-rectangle", "resistor-zigzag"},
        }
        all_visible = set(window.library.visible_kinds())
        for slug, kinds in expected.items():
            menu = next(action.menu() for action in shortcuts if action.text().casefold() == slug)
            assert kinds <= {action.data() for action in menu.actions()}
            assert kinds <= all_visible

        optics = shortcuts[0]
        menu = optics.menu()
        qtbot.mouseClick(menubar, Qt.MouseButton.LeftButton, pos=menubar.actionGeometry(optics).center())
        qtbot.waitUntil(menu.isVisible)
        blue = next(action for action in menu.actions() if action.data() == "led-blue")
        qtbot.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(blue).center())
        assert not window.project["components"]
        viewport = window.view.viewport()
        location = viewport.rect().center() + QPoint(55, 15)
        target = window.view.mapToScene(location)
        qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=location)
        component, = window.project["components"]
        assert component["kind"] == "led-blue"
        assert abs(component["position"]["x"] - target.x()) < 2
        assert abs(component["position"]["y"] - target.y()) < 2

        blue.trigger()
        qtbot.keyClick(window.view, Qt.Key.Key_Escape)
        qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=viewport.rect().center())
        assert len(window.project["components"]) == 1
    finally:
        window.dirty = False
        window.close()
