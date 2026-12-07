"""Verify native PCB assignment edits survive project save and reopen."""

from shutil import copy2

from PySide6.QtCore import QPoint, QTimer, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QLabel, QLineEdit, QListWidget,
                               QMenu, QMenuBar, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QToolBar)
import pytest


def test_pcb_commands_and_print_options_are_in_the_workspace_menu(qtbot, tmp_path):
    from simulab_desktop.core.documents import new_workspace
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    workspace = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=tmp_path,
                             footprint_directory=tmp_path)
    qtbot.addWidget(workspace)
    workspace.show()
    bar = workspace.findChild(QMenuBar, "pcbMenuBar")
    assert bar is not None and bar.isVisible()
    menus = {item.text().replace("&", ""): item.menu() for item in bar.actions()}
    assert tuple(menus) == ("File", "Board", "Edit", "Route", "Footprints", "View", "Fabrication")
    for menu, commands in {
        "File": {"pcbPrintPreview", "pcbPrint", "pcbExportPdf"},
        "Board": {"pcbCreateFromSimulation", "pcbUpdateFromSimulation", "pcbEditInKiCad", "pcbResizeOutline"},
        "Edit": {"pcbUndo", "pcbRedo", "pcbFootprintProperties", "pcbRotateFootprint", "pcbFlipFootprint"},
        "Route": {"pcbAiRoute", "pcbManualRoute", "pcbTrackProperties", "pcbDeleteTrack"},
        "View": {"pcbRefreshPreview", "pcbFitPreview", "pcbFitLayout", "pcbShowInspector"},
        "Fabrication": {"pcbRunDrc", "pcbExportFabrication"},
    }.items():
        assert commands <= {action.objectName() for action in menus[menu].actions()}
        for name in commands:
            assert workspace.findChild(QPushButton, name) is None
    assert not workspace.findChild(QAction, "pcbPrintPreview").isEnabled()
    assert workspace.findChild(QToolBar, "pcbCommandBar") is None
    show_inspector = workspace.findChild(QAction, "pcbShowInspector")
    show_inspector.trigger()
    assert workspace.inspector.isHidden()
    show_inspector.trigger()
    assert workspace.inspector.isVisible()

    setup = next(action.menu() for action in menus["File"].actions() if action.text() == "Page Setup")
    choices = {action.text(): action.menu() for action in setup.actions()}
    for menu, option in (("Paper", "A3"), ("Orientation", "Portrait"), ("Scale", "Fit to page")):
        next(action for action in choices[menu].actions() if action.text() == option).trigger()
    options = workspace._print_options()
    assert options.paper == "A3" and not options.landscape and not options.actual_size


def test_pcb_workspace_can_maximize_minimize_and_reopen_from_service(qtbot, tmp_path):
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.ui.main_window import MainWindow

    owner = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(owner)
    owner.show()
    owner._open_pcb_workspace()
    workspace = owner._pcb_workspace
    assert workspace.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint
    assert workspace.windowFlags() & Qt.WindowType.WindowMinimizeButtonHint
    assert workspace.parentWidget() is owner and workspace.isWindow() and not workspace.isModal()

    workspace.showMaximized()
    qtbot.waitUntil(workspace.isMaximized)
    workspace.showNormal()
    qtbot.waitUntil(lambda: not workspace.isMaximized() and workspace.isVisible())
    workspace.showMinimized()
    qtbot.waitUntil(workspace.isMinimized)
    assert owner.isVisible() and not owner.isMinimized()
    owner._open_pcb_workspace()
    qtbot.waitUntil(lambda: not workspace.isMinimized() and workspace.isVisible())
    assert owner._pcb_workspace is workspace


def test_update_creates_board_with_the_yd_module_footprint(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.core.documents import load_document
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.paths import resource_path
    from simulab_desktop.pcb.kicad import KiCadToolchain
    from simulab_desktop.pcb.project import load_pcb_project
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    try:
        toolchain = KiCadToolchain.discover()
    except (OSError, RuntimeError, ValueError) as error:
        pytest.skip(f"KiCad toolchain unavailable: {error}")
    registry = create_registry()
    circuit = load_document(resource_path("examples") / "esp32s3-gpio4.json", registry)["circuit"]
    workspace = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=tmp_path, footprint_directory=tmp_path)
    qtbot.addWidget(workspace)
    workspace.show()
    manifest = tmp_path / "gpio4.simulab-pcb.json"
    board = tmp_path / "gpio4.kicad_pcb"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(manifest), ""))
    warnings = []

    def answer(_parent, _title, message, *_args):
        warnings.append(message)
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", answer)
    update = workspace.findChild(QAction, "pcbUpdateFromSimulation")
    update.trigger()
    qtbot.waitUntil(lambda: board.is_file() and update.isEnabled(), timeout=60000)
    assert workspace.preview_stack.currentWidget() is workspace.preview
    assert not warnings and "SimuLab:VCC-GND_YD-ESP32-S3_V1.4" in board.read_text(encoding="utf-8")
    controller = next(part for part in circuit["components"] if part["kind"] == "yd-esp32-s3")
    assert controller["id"] not in load_pcb_project(manifest).bindings
    assert controller["id"] in toolchain.board_info(board)["managed_ids"]


def test_import_kicad_library_and_assign_a_saved_copy(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.core.documents import new_workspace
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.pcb.kicad import KiCadToolchain
    from simulab_desktop.pcb.project import load_pcb_project
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    try:
        toolchain = KiCadToolchain.discover()
    except (OSError, RuntimeError, ValueError) as error:
        pytest.skip(f"KiCad toolchain unavailable: {error}")
    if toolchain.footprint_root is None:
        pytest.skip("KiCad stock footprints are unavailable")
    stock = toolchain.footprint_root / "LED_THT.pretty"
    library = tmp_path / "MyLEDs.pretty"
    library.mkdir()
    for name in ("LED_D3.0mm.kicad_mod", "LED_D5.0mm.kicad_mod"):
        copy2(stock / name, library / name)

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    led = registry.create("led")
    circuit["components"] = [led]
    workspace = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=tmp_path / "boards",
                             footprint_directory=tmp_path / "app-footprints")
    qtbot.addWidget(workspace)
    workspace.show()
    menu = workspace.findChild(QMenu, "pcbFootprintLibrary")
    actions = {action.text(): action for action in menu.actions()}
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(library))
    actions["Import KiCad Library…"].trigger()
    qtbot.waitUntil(lambda: "Imported 2" in workspace.status.text(), timeout=60000)
    assert workspace.project.bindings == {}
    library.rename(tmp_path / "original-library-moved")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(stock / "LED_D5.0mm.kicad_mod"), ""))
    actions["Import KiCad Footprint…"].trigger()
    qtbot.waitUntil(lambda: "Imported 1" in workspace.status.text(), timeout=60000)

    def choose():
        dialog = workspace.findChild(QDialog, "pcbImportedFootprints")
        try:
            search = dialog.findChild(QLineEdit, "pcbImportedFootprintFilter")
            search.setText("D3.0mm")
            choices = dialog.findChild(QListWidget, "pcbImportedFootprintList")
            assert [choices.item(index).text() for index in range(choices.count())
                    if not choices.item(index).isHidden()] == ["MyLEDs / LED_D3.0mm"]
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        finally:
            if dialog and dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(0, choose)
    actions["Assign Imported Footprint…"].trigger()
    binding = workspace.project.bindings[led["id"]]
    assert binding.source.endswith("LED_D3.0mm.kicad_mod") and not binding.pins

    mapping = workspace.findChild(QTableWidget, "pcbPinMapping")
    for row in range(mapping.rowCount()):
        pin = mapping.item(row, 0).data(Qt.ItemDataRole.UserRole)
        mapping.item(row, 2).setText({"A": "2", "K": "1"}[pin])
    manifest = tmp_path / "boards" / "imported.simulab-pcb.json"
    board = manifest.with_name("imported.kicad_pcb")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(manifest), ""))
    update = workspace.findChild(QAction, "pcbUpdateFromSimulation")
    update.trigger()
    qtbot.waitUntil(lambda: board.is_file() and update.isEnabled(), timeout=60000)
    assert workspace.preview_stack.currentWidget() is workspace.preview
    assert load_pcb_project(manifest).bindings[led["id"]].pins == {"A": ("2",), "K": ("1",)}
    assert 'LED_D3.0mm' in board.read_text(encoding="utf-8")


def test_pcb_workspace_saves_exact_pad_mapping(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.core.documents import new_workspace
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.pcb.project import PcbProject, load_pcb_project, save_pcb_project
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    component = registry.create("led")
    circuit["components"] = [component]
    window = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=tmp_path, footprint_directory=tmp_path)
    qtbot.addWidget(window)
    window.show()
    try:
        inventory = window.findChild(QListWidget, "pcbComponentList")
        assert inventory.count() == 1
        inventory.setCurrentRow(0)
        source = window.findChild(QLineEdit, "pcbFootprintSource")
        source.setText("LED_SMD:LED_0603_1608Metric")
        mapping = window.findChild(QTableWidget, "pcbPinMapping")
        assert all(not mapping.item(row, 2).text() for row in range(mapping.rowCount()))
        for row in range(mapping.rowCount()):
            pin_id = mapping.item(row, 0).data(Qt.ItemDataRole.UserRole)
            mapping.setItem(row, 2, QTableWidgetItem({"A": "2", "K": "1"}[pin_id]))

        manifest = tmp_path / "control.simulab-pcb.json"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(manifest), ""))
        window.findChild(QAction, "pcbSave").trigger()
        project = load_pcb_project(manifest)
        binding = project.bindings[component["id"]]
        assert binding.source == "LED_SMD:LED_0603_1608Metric"
        assert binding.pins == {"A": ("2",), "K": ("1",)}

        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(manifest), ""))
        window.findChild(QAction, "pcbOpen").trigger()
        assert window.findChild(QLineEdit, "pcbFootprintSource").text() == binding.source
        assert window.findChild(QListWidget, "pcbComponentList").count() == 1

        external = PcbProject("Edited externally")
        save_pcb_project(manifest, external)
        window.findChild(QLineEdit, "pcbBoardName").setText("Outdated local edit")
        window.findChild(QAction, "pcbSave").trigger()
        assert load_pcb_project(manifest) == external
        assert "reopen" in window.findChild(QLabel, "pcbStatus").text().casefold()
    finally:
        window.hide()


def test_pcb_workspace_asks_before_removing_placed_simulation_parts(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.core.documents import new_workspace
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.pcb.project import PcbProject
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    board = tmp_path / "existing.kicad_pcb"
    board.write_bytes(b"existing-board")
    manifest = tmp_path / "existing.simulab-pcb.json"
    window = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=tmp_path, footprint_directory=tmp_path)
    qtbot.addWidget(window)
    window._apply_project(PcbProject("Existing"), manifest, board)
    window.show()

    class ExistingBoard:
        def board_info(self, path):
            assert path == board
            return {"managed_ids": ["simulator-a"]}

        def sync_board(self, path, _plan):
            path.write_bytes(b"changed-board")
            return {}

    questions = []

    def decline(*args):
        questions.append(args[2])
        return QMessageBox.StandardButton.No

    window._toolchain = ExistingBoard()
    monkeypatch.setattr(QMessageBox, "question", decline)
    update = window.findChild(QAction, "pcbUpdateFromSimulation")
    try:
        update.trigger()
        status = window.findChild(QLabel, "pcbStatus")
        qtbot.waitUntil(lambda: "canceled" in status.text().casefold(), timeout=3000)
        assert len(questions) == 1 and "remove" in questions[0].casefold()
        assert board.read_bytes() == b"existing-board"
        assert not manifest.exists()
    finally:
        window.hide()


def test_pcb_create_menu_uses_stock_connector_and_updates_editable_inspector(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.core.documents import new_workspace
    from simulab_desktop.core.registry import create_registry
    from simulab_desktop.pcb import autorouting, design_edits
    from simulab_desktop.pcb.kicad import BoardAirwires
    from simulab_desktop.pcb.project import load_pcb_project
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    supply = registry.create("dc-supply")
    circuit["components"] = [supply]
    footprint_uuid = "27ba6c46-99ff-4c73-af70-693cb7de9088"
    placed = {"id": supply["id"], "uuid": footprint_uuid, "reference": "J1", "value": "DC supply",
              "x": 6, "y": 7, "angle": 90, "bounds": [5, 6, 13, 12]}
    renders = []
    moves = []
    routes = []

    class Toolchain:
        def board_info(self, path):
            assert path.is_file()
            return {"layout_bounds": placed["bounds"], "footprint_locations": [placed]}

        def preview_snapshot(self, path):
            return self.board_info(path), {"pads": pads, "tracks": ()}, self.board_airwires(path), "", ""

        def render_svg(self, _path, layers, **_kwargs):
            renders.append(layers)
            return (b'<svg xmlns="http://www.w3.org/2000/svg" width="80mm" height="60mm" viewBox="0 0 80 60">'
                    b'<path d="M 5 6 H 13 V 12 H 5 Z" stroke="black" fill="none"/></svg>')

        def board_airwires(self, _path):
            return BoardAirwires((0, 0), ())

        def edit_footprint(self, path, identity, *, expected_revision, include_revision, **edits):
            moves.append((path, identity, edits))
            assert expected_revision
            path.write_text("edited board", encoding="utf-8")
            return {"changed": True}

        def generate_board(self, path, plan, *, expected_revision):
            assert expected_revision is None
            part, = plan["parts"]
            assert part["id"] == supply["id"] and "TerminalBlock_Phoenix" in part["footprint"]
            path.write_text("saved board", encoding="utf-8")
            return {"added": 1}, routed

        def route_board(self, _path, *, expected_revision):
            assert expected_revision
            return routed

    routed = autorouting.RoutingResult(2, 0, 0, 0, 4.0, True)

    def no_dialog(*_args, **_kwargs):
        pytest.fail("The automatic catalog workflow must run without a dialog.")

    pads = [
        {"uuid": identity, "label": identity, "number": number, "reference": "J1", "net": "Test",
         "x": x, "y": 8, "layers": ("F.Cu", "B.Cu")}
        for identity, number, x in (("first", "1", 6), ("second", "2", 11))
    ]

    def add_route(_toolchain, path, *, include_revision, **options):
        routes.append(options)
        path.write_text("routed board", encoding="utf-8")
        return {"changed": True, "tracks_added": 2, "layer": options["layer"]}

    monkeypatch.setattr(design_edits, "route_between_pads", add_route)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", no_dialog)
    monkeypatch.setattr(QMessageBox, "question", no_dialog)
    existing = tmp_path / "Untitled PCB.kicad_pcb"
    existing.write_text("previous board", encoding="utf-8")
    window = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=tmp_path, footprint_directory=tmp_path,
                          board_service=Toolchain())
    qtbot.addWidget(window)
    window.show()

    create = window.findChild(QAction, "pcbCreateFromSimulation")
    route = window.findChild(QAction, "pcbAiRoute")
    assert create.isEnabled() and not route.isEnabled()
    create.trigger()
    qtbot.waitUntil(lambda: window.status.text().startswith("Created"), timeout=5000)
    assert window.board_path == tmp_path / "Untitled PCB 2.kicad_pcb"
    assert existing.read_text(encoding="utf-8") == "previous board"
    saved = load_pcb_project(tmp_path / "Untitled PCB 2.simulab-pcb.json")
    assert saved.bindings[supply["id"]].pins == {"POS": ("1",), "NEG": ("2",)}
    assert "off-board" in window._details
    assert route.isEnabled() and "B.Cu" in renders[-1]
    assert "B.Cu" not in window._selected_layers(interactive=False)

    scale = window.preview.transform().m11()
    window.preview.fit_plot()
    assert window.preview.transform().m11() < scale
    assert window.placements.item(0).text() == "J1  ·  DC supply"
    window.placements.setCurrentRow(0)
    assert window.preview._outline_item is not None

    window.inspector.setCurrentIndex(2)
    back = window.findChild(QCheckBox, "pcbVisibleLayer_B.Cu")
    qtbot.mouseClick(back, Qt.MouseButton.LeftButton, pos=QPoint(8, back.height() // 2))
    assert not back.isChecked()
    assert window.preview_stack.currentWidget() is window.preview
    qtbot.waitUntil(lambda: len(renders) == 2 and route.isEnabled(), timeout=5000)
    assert "B.Cu" not in renders[-1]
    assert window.preview._outline_item is not None

    route.trigger()
    qtbot.waitUntil(lambda: "2 track segments" in window.status.text() and window.status.text().startswith("2"), timeout=5000)
    assert "0 unrouted connections" in window.status.text()

    window.inspector.setCurrentWidget(window.board_tab)
    move = window.findChild(QPushButton, "pcbMoveFootprint")
    assert move.isEnabled()

    def set_position():
        dialog = window.findChild(QDialog, "pcbMoveFootprintDialog")
        try:
            x_field = dialog.findChild(QDoubleSpinBox, "pcbMoveFootprint_x")
            x_field.set_value_mm(11.25)
            dialog.findChild(QDoubleSpinBox, "pcbMoveFootprint_angle").setValue(45)
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        finally:
            if dialog and dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(0, set_position)
    qtbot.mouseClick(move, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.status.text() == "Edited J1.", timeout=5000)
    assert moves == [(window.board_path, footprint_uuid, {"x": 11.25, "angle": 45})]
    assert window.placements.currentItem().text() == "J1  ·  DC supply"
    undo = window.findChild(QAction, "pcbUndo")
    assert undo.isEnabled()
    undo.trigger()
    qtbot.waitUntil(lambda: window.status.text() == "Undid Edit J1.", timeout=5000)
    assert window.board_path.read_text(encoding="utf-8") == "saved board"
    window.findChild(QAction, "pcbRedo").trigger()
    qtbot.waitUntil(lambda: window.status.text() == "Redid Edit J1.", timeout=5000)
    assert window.board_path.read_text(encoding="utf-8") == "edited board"

    manual = window.findChild(QAction, "pcbManualRoute")
    manual.trigger()
    assert manual.isChecked()
    window.preview.route_requested.emit("first", "second", ((8, 9),))
    qtbot.waitUntil(lambda: window.status.text() == "Added 2 copper segments on F.Cu.", timeout=5000)
    assert len(routes) == 1 and routes[0]["expected_revision"]
    assert {key: value for key, value in routes[0].items() if key != "expected_revision"} == {
        "start": "first", "end": "second", "waypoints": ((8, 9),), "width": 0.2, "layer": "F.Cu",
    }
    manual.trigger()
    window.board_path.write_text("external change", encoding="utf-8")
    undo.trigger()
    qtbot.waitUntil(lambda: "design rules changed" in window.status.text(), timeout=5000)
    assert window.board_path.read_text(encoding="utf-8") == "external change"
