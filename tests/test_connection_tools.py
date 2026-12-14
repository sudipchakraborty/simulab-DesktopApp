"""Exercise named rail integration and placement from the main menu."""

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow, QMenu

from simulab_desktop.core.documents import new_workspace
from simulab_desktop.core.editing import connect, delete_components
from simulab_desktop.core.ports import PORT_SCALE_DEFAULT, PORT_SCALE_PROPERTIES, port_net_name
from simulab_desktop.core.registry import create_registry
from test_runtime import Bridge


def _compact_port(kind):
    port = create_registry().create(kind)
    port["properties"].update(dict.fromkeys(PORT_SCALE_PROPERTIES, PORT_SCALE_DEFAULT))
    return port


def test_direction_icons_have_the_reference_stems(qtbot):
    from simulab_desktop.ui.port_symbols import port_icon

    for kind, expected in (
        ("input-port", (True, False)),
        ("output-port", (True, False)),
        ("bidirectional-port", (True, True)),
    ):
        icon = port_icon(kind, QColor("black")).pixmap(28, 18).toImage()
        assert tuple(icon.pixelColor(x, 9).alpha() > 0 for x in (4, 22)) == expected, kind


def test_schematic_input_arrowheads_face_left_with_only_a_left_stem(qtbot):
    from simulab_desktop.ui.port_symbols import paint_port

    image = QImage(44, 34, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        paint_port(painter, _compact_port("input-port"), show_caption=False)
    finally:
        painter.end()
    assert all(image.pixelColor(x, 17).alpha() for x in range(13))
    assert image.pixelColor(21, 17).alpha()
    assert all(image.pixelColor(x, 11).alpha() for x in (17, 26))
    assert not any(image.pixelColor(x, 17).alpha() for x in range(15, 19))
    assert not any(image.pixelColor(x, 17).alpha() for x in range(24, 44))


def test_schematic_output_stem_ends_at_the_first_arrowhead(qtbot):
    from simulab_desktop.ui.port_symbols import paint_port

    image = QImage(44, 34, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        paint_port(painter, _compact_port("output-port"), show_caption=False)
    finally:
        painter.end()
    assert all(image.pixelColor(x, 17).alpha() for x in range(30))
    assert image.pixelColor(30, 17).alpha() and image.pixelColor(38, 17).alpha()
    assert not any(image.pixelColor(x, 17).alpha() for x in range(33, 36))


def test_supply_symbols_draw_a_short_stem_without_moving_the_pin(qtbot):
    from simulab_desktop.ui.port_symbols import paint_port, port_icon, port_layout

    for kind in ("power-vcc", "power-3v3", "power-5v", "power-12v"):
        assert port_layout(kind) == (84, 62, 42, 62)
        image = QImage(84, 64, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            paint_port(painter, _compact_port(kind), show_caption=False)
        finally:
            painter.end()
        assert all(image.pixelColor(x, 44).alpha() for x in range(30, 55)), kind
        assert all(image.pixelColor(42, y).alpha() for y in range(44, 62)), kind
        assert not image.pixelColor(42, 42).alpha(), kind
        assert not image.pixelColor(36, 50).alpha(), kind

        icon = port_icon(kind, QColor("black")).pixmap(28, 18).toImage()
        bar_y = next(y for y in range(icon.height()) if icon.pixelColor(10, y).alpha() > 127)
        tip_y = max(y for y in range(icon.height()) if icon.pixelColor(14, y).alpha() > 127)
        assert all(icon.pixelColor(x, bar_y).alpha() for x in range(10, 19)), kind
        assert 6 <= tip_y - bar_y <= 8, kind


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
    assert [action.text().replace("&", "") for action in tools.actions()[:3]] == ["IN(I)", "OUT(O)", "BI(B)"]

    for kind in ("input-port", "output-port", "bidirectional-port", "power-3v3", "power-5v",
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


def test_sheet_connector_placement_and_navigation_follow_saved_net_names(qtbot, tmp_path):
    from simulab_desktop.ui.main_window import MainWindow

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    window.code_window.hide()
    try:
        window.commit_project({**window.project, "sheets": [
            {"id": identity, "name": name, "width": 1200, "height": 800}
            for identity, name in (("sheet-1", "Controller"), ("sheet-2", "Indicators"), ("sheet-3", "Inputs"))
        ]})
        connector_menu = window.findChild(QMenu, "add-sheet-connector")
        assert connector_menu is not None

        def place_connector(sheet_id, kind, name, position):
            window._show_sheet(sheet_id)
            next(action for action in connector_menu.actions() if action.data() == kind).trigger()
            viewport_position = window.view.mapFromScene(position)
            assert window.view.viewport().rect().contains(viewport_position)
            qtbot.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton, pos=viewport_position)
            identifier, = window.scene.selected_components()
            window.inspector.fields["netName"].setText(name)
            qtbot.mouseClick(window.inspector.apply_button, Qt.MouseButton.LeftButton)
            return identifier

        sender = place_connector("sheet-1", "output-port", "ENABLE", QPointF(400, 200))
        match = place_connector("sheet-2", "input-port", "ENABLE", QPointF(500, 250))
        place_connector("sheet-3", "input-port", "enable", QPointF(500, 250))
        path = tmp_path / "connectors.sml"
        assert window.save_to(path)
        assert window.open_path(path, confirm=False)
        window._show_sheet("sheet-1")
        item = window.scene.parts[sender]
        assert "Indicators" in item.toolTip()
        assert "Inputs" not in item.toolTip()
        destinations = []

        def follow_match():
            popup = QApplication.activePopupWidget()
            if not isinstance(popup, QMenu):
                return
            try:
                match_menu = popup.findChild(QMenu, "matching-connector-sheets")
                if match_menu is not None:
                    destinations.extend(action.text() for action in match_menu.actions())
                    match_menu.actions()[0].trigger()
            finally:
                popup.close()

        QTimer.singleShot(100, follow_match)
        qtbot.mouseClick(window.view.viewport(), Qt.MouseButton.RightButton,
                         pos=window.view.mapFromScene(item.sceneBoundingRect().center()))
        assert destinations == ["Indicators"]
        assert window.scene.sheet_id == "sheet-2"
        assert window.scene.selected_components() == [match]
        assert not window.dirty
    finally:
        window.dirty = False
        window.close()


def test_3v3_named_rail_has_a_physical_power_entry_when_needed():
    from simulab_desktop.pcb.project import PcbProject, build_board_plan

    registry = create_registry()
    project = new_workspace(registry)["circuit"]
    for identity, kind in (("positive", "power-3v3"), ("return", "power-ground"), ("load", "resistor")):
        part = registry.create(kind)
        part["id"] = identity
        project["components"].append(part)
    for source, destination in (("positive", "1"), ("return", "2")):
        project = connect(project, {"componentId": source, "pinId": "P"},
                          {"componentId": "load", "pinId": destination}, registry)

    plan = build_board_plan(project, registry, PcbProject("3.3 V supply"))
    parts = {part["id"]: part for part in plan["parts"]}
    assert set(parts) == {"load", "simulab-power-entry-3.3v"}
    assert parts["simulab-power-entry-3.3v"]["pads"] == parts["load"]["pads"]
    assert len(set(parts["load"]["pads"].values())) == 2
    assert any("Pad 1 is 3.3V and pad 2 is GND" in warning for warning in plan["warnings"])
