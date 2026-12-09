"""Native widget regression for the Properties dock and independent source window."""

from PySide6.QtCore import Qt

from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.main_window import MainWindow


def test_properties_dock_and_menu_reopen_same_independent_editor(qtbot, tmp_path):
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    floating = window.code_window
    floating.close()
    try:
        properties = window.docks["inspector"].widget()
        assert properties.currentWidget() is window.sheet_properties
        assert properties.indexOf(window.inspector) >= 0
        assert not floating.isVisible()
        menu_bar = window.menuBar()
        menus = {action.text().replace("&", ""): action.menu() for action in menu_bar.actions()}

        def choose(menu_name, action_text):
            menu = menus[menu_name]
            action = next(item for item in menu.actions() if item.text() == action_text)
            position = menu_bar.actionGeometry(menu.menuAction()).center()
            qtbot.mouseClick(menu_bar, Qt.MouseButton.LeftButton, pos=position)
            qtbot.waitUntil(menu.isVisible)
            qtbot.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
            qtbot.waitUntil(floating.isVisible)

        choose("Editor", "Internal Code Editor")
        assert floating.isWindow() and not floating.isModal()
        assert window.code.window() is floating
        assert window.code_action.isChecked()

        editor = window.code.editors["sketch.ino"]
        editor.appendPlainText("// preserved source")
        with qtbot.waitSignal(floating.visibilityChanged, check_params_cb=lambda visible: not visible):
            floating.close()
        assert not window.code_action.isChecked()
        choose("View", "Code Editor")
        assert "preserved source" in editor.toPlainText()
    finally:
        window.dirty = False
        window.close()
