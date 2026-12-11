"""Exercise PCB generation and PDF export from the native menus."""

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QLabel, QMenu, QMessageBox
import pytest

from simulab_desktop.core import editing
from simulab_desktop.core.registry import create_registry


@pytest.fixture(autouse=True)
def disable_kicad_execution(monkeypatch):
    from simulab_desktop.pcb import kicad

    def unexpected(*_args, **_kwargs):
        pytest.fail("The native PCB workflow invoked KiCad.")

    monkeypatch.setattr(kicad.KiCadToolchain, "discover", unexpected)
    monkeypatch.setattr(kicad, "_execute", unexpected)


def test_create_pcb_from_tools_routes_the_powered_led(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.pcb.native_board import NativeBoardService
    from simulab_desktop.ui.main_window import MainWindow
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    service = NativeBoardService()
    if service.footprint_root is None:
        pytest.skip("Optional stock footprint files are unavailable.")

    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    errors = []
    monkeypatch.setattr(PcbWorkspace, "_show_error", lambda self, message: errors.append(message))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: pytest.fail("One click opened a file dialog"))
    try:
        for kind, x, y in (("power-5v", 100, 90), ("led", 180, 130),
                           ("resistor", 280, 130), ("power-ground", 360, 200)):
            window.place_component(kind, x, y)
        power, led, resistor, ground = window.project["components"]
        circuit = window.project
        for part, pin, other, terminal in ((power, "P", led, "A"), (led, "K", resistor, "1"),
                                           (resistor, "2", ground, "P")):
            circuit = editing.connect(circuit, {"componentId": part["id"], "pinId": pin},
                                      {"componentId": other["id"], "pinId": terminal}, window.registry)
        window.commit_project(circuit)
        window.findChild(QAction, "createPcbFromSimulation").trigger()
        workspace = window.findChild(PcbWorkspace, "pcbWorkspace")
        def generated():
            if errors:
                return
            assert workspace.board_path is not None, workspace.status.text()
            assert workspace.preview.isVisible() and workspace._task is None, workspace.status.text()

        qtbot.waitUntil(generated, timeout=15000)
        assert not errors, errors
        board = workspace.board_path
        assert board.is_file()
        assert service.board_info(board)["footprints"] == 3
        assert not service.board_airwires(board).connections
        drc = service.run_drc(board)
        assert not [issue for issue in drc["violations"] if issue["severity"] == "error"]
        assert b"(segment" in board.read_bytes()
    finally:
        window.dirty = False
        window.close()


def _show_schematic(qtbot, registry, data_dir, *, restore=False):
    from simulab_desktop.ui.main_window import MainWindow

    window = MainWindow(registry, data_dir=data_dir, restore=restore)
    qtbot.addWidget(window, before_close_func=lambda app: setattr(app, "dirty", False))
    window.show()
    window.code_window.hide()
    return window


def _update_from_menu_bar(qtbot, window, service, footprint_count, errors):
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    action = next((item for item in window.menuBar().actions() if item.text().replace("&", "") == "Update PCB"),
                  None)
    assert action is not None and action.menu() is None and action.isEnabled()
    action.trigger()
    workspace, = [widget for widget in window.findChildren(PcbWorkspace, "pcbWorkspace") if widget.isVisible()]
    assert not workspace.isModal()

    def ready():
        if errors:
            return True
        board = workspace.board_path
        return (board is not None and workspace._task is None and workspace.preview.isVisible()
                and service.board_info(board)["footprints"] == footprint_count)

    qtbot.waitUntil(ready, timeout=30000)
    assert not errors, errors
    return workspace.board_path


def test_menu_bar_update_pcb_creates_then_updates_the_same_board(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.pcb.native_board import NativeBoardService
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    service = NativeBoardService()
    if service.footprint_root is None:
        pytest.skip("Optional stock footprint files are unavailable.")

    registry = create_registry()
    data_dir = tmp_path / "profile"
    schematic_path = tmp_path / "indicator.simulab.json"
    errors = []
    monkeypatch.setattr(PcbWorkspace, "_show_error", lambda _self, message: errors.append(message))
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *_args, **_kwargs: pytest.fail("Update PCB opened a file dialog"))

    window = _show_schematic(qtbot, registry, data_dir)
    window.place_component("resistor", 240, 200)
    resistor, = window.project["components"]
    window.save_to(schematic_path)
    board = _update_from_menu_bar(qtbot, window, service, 1, errors)
    assert board.is_file()
    info = service.board_info(board)
    placed, = info["footprint_locations"]
    assert placed["id"] == resistor["id"]
    x, y = info["plot_origin"]
    x += info["width"] / 2
    y += info["height"] / 2
    assert service.edit_footprint(board, placed["uuid"], x=x, y=y, angle=90)["changed"]

    window.place_component("led", 470, 210)
    _, led = window.project["components"]
    window.commit_project(editing.connect(window.project, {"componentId": resistor["id"], "pinId": "2"},
                                          {"componentId": led["id"], "pinId": "A"}, registry))
    assert _update_from_menu_bar(qtbot, window, service, 2, errors) == board
    assert len(service.board_airwires(board).connections) == 1
    updated = next(part for part in service.board_info(board)["footprint_locations"] if part["id"] == resistor["id"])
    assert (updated["uuid"], updated["x"], updated["y"], updated["angle"]) == (placed["uuid"], x, y, 90)
    window.save_to(schematic_path)
    assert window.close()

    reopened = _show_schematic(qtbot, registry, data_dir)
    assert reopened.open_path(schematic_path, confirm=False)
    reopened.place_component("resistor", 350, 350)
    assert _update_from_menu_bar(qtbot, reopened, service, 3, errors) == board
    assert {part["id"] for part in service.board_info(board)["footprint_locations"]} == {
        part["id"] for part in reopened.project["components"]
    }
    assert list(board.parent.glob("*.kicad_pcb")) == [board]

    first_board_contents = board.read_bytes()
    reopened.save_to(schematic_path)
    reopened.new_project()
    reopened.place_component("led", 290, 140)
    reopened.save_to(tmp_path / "other.simulab.json")
    other_board = _update_from_menu_bar(qtbot, reopened, service, 1, errors)
    assert other_board != board
    assert board.read_bytes() == first_board_contents
    other_placement, = service.board_info(other_board)["footprint_locations"]
    assert other_placement["id"] == reopened.project["components"][0]["id"]


def test_menu_bar_update_pcb_finds_a_legacy_board_by_its_simulation_links(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.pcb.native_board import NativeBoardService
    from simulab_desktop.pcb.project import PcbProject, board_path_for, build_board_plan, save_pcb_project
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    service = NativeBoardService()
    if service.footprint_root is None:
        pytest.skip("Optional stock footprint files are unavailable.")

    registry = create_registry()
    data_dir = tmp_path / "profile"
    window = _show_schematic(qtbot, registry, data_dir)
    window.place_component("resistor", 240, 200)
    window.save_to(tmp_path / "schematic.simulab.json")

    manifest = data_dir / "pcb" / "Previously generated.simulab-pcb.json"
    manifest.parent.mkdir(exist_ok=True)
    pcb_project = PcbProject("Previously generated", 75, 60)
    save_pcb_project(manifest, pcb_project)
    board = board_path_for(manifest)
    service.sync_board(board, build_board_plan(window.project, registry, pcb_project))
    original, = service.board_info(board)["footprint_locations"]

    errors = []
    monkeypatch.setattr(PcbWorkspace, "_show_error", lambda _self, message: errors.append(message))
    window.place_component("led", 460, 300)
    assert _update_from_menu_bar(qtbot, window, service, 2, errors) == board
    assert list(board.parent.glob("*.kicad_pcb")) == [board]
    assert any(part["uuid"] == original["uuid"] for part in service.board_info(board)["footprint_locations"])


def test_menu_bar_update_pcb_reuses_board_for_recovered_unsaved_schematic(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.pcb.native_board import NativeBoardService
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    service = NativeBoardService()
    if service.footprint_root is None:
        pytest.skip("Optional stock footprint files are unavailable.")

    registry = create_registry()
    errors = []
    monkeypatch.setattr(PcbWorkspace, "_show_error", lambda _self, message: errors.append(message))
    window = _show_schematic(qtbot, registry, tmp_path)
    window.place_component("resistor", 240, 200)
    original, = window.project["components"]
    board = _update_from_menu_bar(qtbot, window, service, 1, errors)

    # Replace every component before reopening so an ID-overlap search cannot identify the PCB.
    window.commit_project(editing.delete_components(window.project, {original["id"]}))
    window.place_component("led", 460, 300)
    replacement, = window.project["components"]
    window.dirty = False
    assert window.close()

    reopened = _show_schematic(qtbot, registry, tmp_path, restore=True)
    assert reopened.file_path is None
    assert [part["id"] for part in reopened.project["components"]] == [replacement["id"]]
    prompts = []

    def confirm_footprint_removal(_parent, title, _message, _buttons, _default):
        assert title == "Remove linked footprints?"
        prompts.append(title)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm_footprint_removal)
    assert _update_from_menu_bar(qtbot, reopened, service, 1, errors) == board
    assert len(prompts) == 1
    assert service.board_info(board)["managed_ids"] == [replacement["id"]]
    assert list(board.parent.glob("*.kicad_pcb")) == [board]


@pytest.mark.parametrize("copy_kind", ("save-as", "saved-import", "recovered-import"))
def test_menu_bar_update_pcb_keeps_reopened_copy_separate(qtbot, tmp_path, monkeypatch, copy_kind):
    from simulab_desktop.pcb.native_board import NativeBoardService
    from simulab_desktop.ui.pcb_workspace import PcbWorkspace

    service = NativeBoardService()
    if service.footprint_root is None:
        pytest.skip("Optional stock footprint files are unavailable.")

    registry = create_registry()
    profile = tmp_path / "profile"
    original_path = tmp_path / "original.simulab.json"
    copy_path = tmp_path / "copy.simulab.json"
    errors = []
    monkeypatch.setattr(PcbWorkspace, "_show_error", lambda _self, message: errors.append(message))
    window = _show_schematic(qtbot, registry, profile)
    window.place_component("resistor", 240, 200)
    component, = window.project["components"]
    window.save_to(original_path)
    original_board = _update_from_menu_bar(qtbot, window, service, 1, errors)
    original_contents = original_board.read_bytes()

    if copy_kind != "save-as":
        assert window.open_path(original_path, confirm=False, as_copy=True)
    if copy_kind != "recovered-import":
        window.save_to(copy_path)
    window.dirty = False
    assert window.close()

    restore = copy_kind == "recovered-import"
    reopened = _show_schematic(qtbot, registry, profile, restore=restore)
    if not restore:
        assert reopened.open_path(copy_path, confirm=False)
    assert reopened.project["components"][0]["id"] == component["id"]
    reopened.place_component("led", 460, 300)
    copy_board = _update_from_menu_bar(qtbot, reopened, service, 2, errors)
    assert copy_board != original_board
    assert original_board.read_bytes() == original_contents


def test_service_menu_syncs_simulation_to_editable_kicad_and_exports_pdf(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.pcb.native_board import NativeBoardService
    from simulab_desktop.ui.main_window import MainWindow

    if NativeBoardService().footprint_root is None:
        pytest.skip("Optional stock footprint files are unavailable.")
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    workspace = None
    try:
        menu = window.findChild(QMenu, "service-menu")
        assert menu is not None
        action = next((action for action in menu.actions() if action.text() == "PCB Design"), None)
        assert action is not None and action.isVisible() and action.isEnabled()

        window.place_component("resistor", 440, 100)
        window.place_component("led", 700, 100)
        resistor, led = window.project["components"]
        window.commit_project(editing.connect(
            window.project,
            {"componentId": resistor["id"], "pinId": "2"},
            {"componentId": led["id"], "pinId": "A"},
            window.registry,
        ))

        menu_bar = window.menuBar()
        qtbot.mouseClick(menu_bar, Qt.MouseButton.LeftButton, pos=menu_bar.actionGeometry(menu.menuAction()).center())
        qtbot.waitUntil(menu.isVisible)
        qtbot.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        workspace = window.findChild(QDialog, "pcbWorkspace")
        assert workspace is not None and workspace.isVisible() and not workspace.isModal()
        manifest = tmp_path / "indicator.simulab-pcb.json"
        board = tmp_path / "indicator.kicad_pcb"
        pdf = tmp_path / "indicator.pdf"
        filenames = iter((manifest, pdf))
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(next(filenames)), ""))
        workspace.findChild(QAction, "pcbUpdateFromSimulation").trigger()
        export = workspace.findChild(QAction, "pcbExportPdf")
        qtbot.waitUntil(lambda: board.is_file() and export.isEnabled(), timeout=15000)
        assert manifest.is_file()
        content = board.read_text(encoding="utf-8")
        assert "(kicad_pcb" in content and "LED_D5.0mm" in content and "DIN0207" in content
        assert "1 unrouted connection" in workspace.findChild(QLabel, "pcbPlotSize").text()

        export.trigger()
        qtbot.waitUntil(pdf.is_file, timeout=30000)
        assert pdf.read_bytes().startswith(b"%PDF-")

        def change_routing_defaults():
            dialog = workspace.findChild(QDialog, "pcbRoutingDefaultsDialog")
            try:
                dialog.findChild(QDoubleSpinBox, "pcbRouting_track_width").setValue(0.48)
                dialog.findChild(QDoubleSpinBox, "pcbRouting_clearance").setValue(0.31)
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
            finally:
                if dialog and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, change_routing_defaults)
        workspace.findChild(QAction, "pcbRoutingDefaults").trigger()
        from simulab_desktop.pcb.routing import RoutingDefaults, read_routing_defaults

        assert read_routing_defaults(board)[0] == RoutingDefaults(0.48, 0.31)
    finally:
        if workspace is not None:
            workspace.hide()
        window.dirty = False
        window.close()
