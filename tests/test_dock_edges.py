"""Native mouse and layout coverage for the side-panel divider controls."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QToolButton

from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.main_window import MainWindow


def _show_workspace(qtbot, data_dir, *, restore=False):
    window = MainWindow(create_registry(), data_dir=data_dir, restore=restore)
    qtbot.addWidget(window, before_close_func=lambda app: setattr(app, "dirty", False))
    window.resize(1120, 760)
    window.move(90, 80)
    window.show()
    window.code_window.hide()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    return window


def _edge(window, side):
    control = window.findChild(QToolButton, f"dock-edge-{side}")
    assert control is not None
    return control


def test_hidden_panels_free_canvas_and_controls_appear_at_hovered_edge(qtbot, tmp_path):
    window = _show_workspace(qtbot, tmp_path)
    viewport = window.view.viewport()
    left, right = _edge(window, "left"), _edge(window, "right")
    qtbot.waitUntil(lambda: left.isVisible() and right.isVisible())
    original_width = viewport.width()

    qtbot.mouseClick(left, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.docks["library"].isHidden() and left.isHidden())
    qtbot.mouseClick(right, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.docks["inspector"].isHidden() and right.isHidden())
    assert viewport.width() > original_width
    assert window.view.width() == window.centralWidget().width() == window.contentsRect().width()

    center = viewport.rect().center()
    # Give Windows time to deliver the center move before returning to the edge.
    qtbot.mouseMove(viewport, center)
    qtbot.wait(50)
    qtbot.mouseMove(viewport, QPoint(15, 20))
    qtbot.waitUntil(left.isVisible)
    assert abs(left.geometry().center().y() - viewport.mapTo(window, center).y()) <= 1
    assert right.isHidden()
    qtbot.mouseMove(viewport, QPoint(15, center.y()))
    assert left.isVisible()
    qtbot.mouseMove(viewport, center)
    qtbot.waitUntil(left.isHidden)

    scrollbar = window.view.verticalScrollBar()
    mouse_target = scrollbar if scrollbar.isVisible() else viewport
    qtbot.mouseMove(mouse_target, QPoint(mouse_target.width() - 8, mouse_target.rect().center().y()))
    qtbot.waitUntil(right.isVisible)
    qtbot.mouseClick(right, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.docks["inspector"].isVisible())
    assert window.docks["library"].isHidden()
    qtbot.mouseMove(viewport, QPoint(15, viewport.rect().center().y()))
    qtbot.waitUntil(left.isVisible)
    qtbot.mouseClick(left, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.docks["library"].isVisible())
    assert window.docks["inspector"].isVisible()


def test_dock_state_restores_and_view_menu_still_shows_panels(qtbot, tmp_path):
    window = _show_workspace(qtbot, tmp_path)
    left, right = _edge(window, "left"), _edge(window, "right")
    qtbot.waitUntil(lambda: left.isVisible() and right.isVisible())
    qtbot.mouseClick(left, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(right, Qt.MouseButton.LeftButton)
    assert window.docks["library"].isHidden() and window.docks["inspector"].isHidden()
    window.close()

    restored = _show_workspace(qtbot, tmp_path, restore=True)
    library, inspector = restored.docks["library"], restored.docks["inspector"]
    assert library.isHidden() and inspector.isHidden()
    viewport = restored.view.viewport()
    qtbot.mouseMove(viewport, viewport.rect().center())
    qtbot.waitUntil(lambda: _edge(restored, "left").isHidden() and _edge(restored, "right").isHidden())
    menu = next(action.menu() for action in restored.menuBar().actions() if action.text() == "&View")
    assert library.toggleViewAction() in menu.actions()
    library.toggleViewAction().trigger()
    qtbot.waitUntil(lambda: library.isVisible() and _edge(restored, "left").isVisible())
    assert inspector.isHidden()
    next(action for action in menu.actions() if action.text() == "Restore panels").trigger()
    qtbot.waitUntil(lambda: inspector.isVisible() and _edge(restored, "right").isVisible())
