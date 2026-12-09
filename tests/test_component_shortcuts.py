"""Verify the desktop menu bar and the Components placement workflow."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QToolBar

from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.main_window import MainWindow


def test_menu_bar_uses_workspace_menus_and_components_places_variants(qtbot, tmp_path):
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    try:
        menubar = window.menuBar()
        actions = menubar.actions()
        assert [action.text().replace("&", "") for action in actions] == [
            "File", "Workspace", "Edit", "View", "Editor", "Tools", "Service", "Simulation", "Update PCB", "Support", "Help",
        ]
        assert window.findChild(QToolBar, "component-shortcuts") is None
        assert len({menubar.actionGeometry(action).top() for action in actions}) == 1
        assert all(menubar.rect().contains(menubar.actionGeometry(action)) for action in actions)
        assert window.centralWidget().geometry().top() == menubar.geometry().bottom() + 1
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
            "capacitors": {"capacitor", "capacitor-104", "capacitor-nonpolar-nested", "capacitor-electrolytic",
                           "capacitor-electrolytic-parallel", "capacitor-electrolytic-chamfered",
                           "capacitor-electrolytic-nested"},
        }
        tree = window.library.tree
        categories = {tree.topLevelItem(index).text(0).casefold(): tree.topLevelItem(index)
                      for index in range(tree.topLevelItemCount())}
        for slug, kinds in expected.items():
            group = categories[slug]
            assert kinds <= {group.child(index).data(0, Qt.ItemDataRole.UserRole)
                             for index in range(group.childCount())}

        window.library.search.setText("blue led")
        assert window.library.visible_kinds() == ["led-blue"]
        group = categories["optoelectronics"]
        blue = next(group.child(index) for index in range(group.childCount())
                    if group.child(index).data(0, Qt.ItemDataRole.UserRole) == "led-blue")
        position = tree.visualItemRect(blue).center()
        assert not window.project["components"]
        qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=position)
        qtbot.mouseDClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=position)
        component, = window.project["components"]
        assert component["kind"] == "led-blue"
    finally:
        window.dirty = False
        window.close()
