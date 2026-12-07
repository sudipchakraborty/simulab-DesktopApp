"""Exercise named rail integration and placement from the main menu."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QMainWindow

from simulab_desktop.core.documents import new_workspace
from simulab_desktop.core.editing import connect, delete_components
from simulab_desktop.core.ports import port_net_name
from simulab_desktop.core.registry import create_registry
from test_runtime import Bridge


def test_named_rails_span_sheets_and_use_a_fallback_only_without_the_explicit_source():
    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    assert {
        kind: port_net_name(registry.create(kind))
        for kind in ("power-5v", "power-12v", "power-ground", "power-vcc")
    } == {"power-5v": "5V", "power-12v": "12V", "power-ground": "GND", "power-vcc": "VCC"}

    project["sheets"] = [
        {"id": "source", "name": "Source", "width": 1200, "height": 800},
        {"id": "load", "name": "Load", "width": 1200, "height": 800},
    ]
    for identity, kind, sheet in (
        ("source", "dc-supply", "source"),
        ("source-positive", "power-5v", "source"),
        ("source-ground", "power-ground", "source"),
        ("load-positive", "power-5v", "load"),
        ("load-ground", "power-ground", "load"),
        ("resistor", "resistor", "load"),
        ("lamp", "led", "load"),
    ):
        part = registry.create(kind)
        part.update(id=identity, sheetId=sheet)
        if identity == "source":
            part["properties"]["voltage"] = .5
        project["components"].append(part)
    for source, source_pin, target, target_pin in (
        ("source", "POS", "source-positive", "P"),
        ("source", "NEG", "source-ground", "P"),
        ("load-positive", "P", "resistor", "1"),
        ("resistor", "2", "lamp", "A"),
        ("lamp", "K", "load-ground", "P"),
    ):
        project = connect(project, {"componentId": source, "pinId": source_pin},
                          {"componentId": target, "pinId": target_pin}, registry)
    bridge = Bridge()
    try:
        reply = bridge.command("solve-dc", project=registry.engine_project(project))
        assert reply["type"] == "dc-snapshot", reply
        assert reply["projection"]["ledStates"]["lamp"] is False
        fallback = delete_components(project, {"source"})
        reply = bridge.command("solve-dc", project=registry.engine_project(fallback))
        assert reply["type"] == "dc-snapshot", reply
        assert reply["projection"]["ledStates"]["lamp"] is True
        exported = registry.browser_project(fallback)
        assert "desktopDevices" not in exported
        assert all(part["kind"] == "junction" for part in exported["components"] if part["id"].startswith("source-"))
    finally:
        bridge.close()


def test_connection_menu_emits_each_placement_request(qtbot):
    from simulab_desktop.ui.connection_tools import ConnectionTools

    owner = QMainWindow()
    menubar = owner.menuBar()
    menubar.addMenu("Help")
    tools = ConnectionTools(menubar)
    menubar.addMenu(tools)
    qtbot.addWidget(owner)
    owner.show()
    assert menubar.actions()[-1] is tools.menuAction()
    assert not tools.isVisible() and not owner.findChildren(QDialog)

    for kind in ("input-port", "output-port", "bidirectional-port", "power-5v",
                 "power-12v", "power-ground", "power-vcc"):
        qtbot.mouseClick(menubar, Qt.MouseButton.LeftButton,
                         pos=menubar.actionGeometry(tools.menuAction()).center())
        qtbot.waitUntil(tools.isVisible)
        action = next(item for item in tools.actions() if item.data() == kind)
        assert not action.icon().isNull()
        with qtbot.waitSignal(tools.place_requested, timeout=1000) as request:
            qtbot.mouseClick(tools, Qt.MouseButton.LeftButton, pos=tools.actionGeometry(action).center())
        assert request.args == [kind]
        assert not tools.isVisible()
