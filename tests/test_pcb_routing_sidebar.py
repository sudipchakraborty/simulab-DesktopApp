"""Exercise the PCB routing sidebar and its draggable midpoint toggle."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QToolButton

from simulab_desktop.core.documents import new_workspace
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.pcb_workspace import PcbWorkspace


def test_routing_controls_collapse_left_and_reopen_from_center_tab(qtbot, tmp_path):
    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    window = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=tmp_path,
                          footprint_directory=tmp_path)
    qtbot.addWidget(window)
    window.resize(1030, 620)
    window.show()

    splitter = window.route_sidebar
    controls = window.route_controls
    tab = splitter.handle(1).findChild(QToolButton, "sidebarMidpointToggle")
    assert splitter.widget(0).isAncestorOf(controls)
    assert splitter.widget(0).isAncestorOf(window.drawing_tools)
    assert splitter.widget(1) is window.preview_stack
    assert controls.mapTo(window, QPoint()).x() < window.preview_stack.mapTo(window, QPoint()).x()
    assert abs(tab.geometry().center().y() - splitter.handle(1).rect().center().y()) <= 1
    expanded_width, canvas_width = splitter.sizes()
    assert expanded_width > 0

    qtbot.mouseClick(tab, Qt.MouseButton.LeftButton)
    assert splitter.sizes()[0] == 0
    assert splitter.sizes()[1] > canvas_width
    assert tab.isVisible() and tab.accessibleName() == "Show PCB tools"
    assert window.inspector.isVisible()

    qtbot.mouseClick(tab, Qt.MouseButton.MiddleButton)
    assert splitter.sizes()[0] == expanded_width
    assert tab.accessibleName() == "Hide PCB tools"

    center = tab.rect().center()
    qtbot.mousePress(tab, Qt.MouseButton.LeftButton, pos=center)
    qtbot.mouseMove(tab, center + QPoint(32, 0))
    qtbot.mouseRelease(tab, Qt.MouseButton.LeftButton, pos=center)
    assert splitter.sizes()[0] > expanded_width

    qtbot.mousePress(tab, Qt.MouseButton.LeftButton, pos=center)
    qtbot.mouseMove(tab, center - QPoint(500, 0))
    qtbot.mouseRelease(tab, Qt.MouseButton.LeftButton, pos=center)
    assert splitter.sizes()[0] == 0
    assert tab.isVisible()

    qtbot.mousePress(tab, Qt.MouseButton.LeftButton, pos=center)
    qtbot.mouseMove(tab, center + QPoint(expanded_width + 16, 0))
    qtbot.mouseRelease(tab, Qt.MouseButton.LeftButton, pos=center)
    assert splitter.sizes()[0] > 0
