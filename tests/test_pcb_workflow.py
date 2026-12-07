"""Exercise PCB generation and PDF export from the native Tools menu."""

from PySide6.QtCore import QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QLabel, QMenu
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


def test_tools_menu_syncs_simulation_to_editable_kicad_and_exports_pdf(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.pcb.native_board import NativeBoardService
    from simulab_desktop.ui.main_window import MainWindow

    if NativeBoardService().footprint_root is None:
        pytest.skip("Optional stock footprint files are unavailable.")
    window = MainWindow(create_registry(), data_dir=tmp_path, restore=False)
    qtbot.addWidget(window)
    window.show()
    workspace = None
    try:
        menu = window.findChild(QMenu, "tools-menu")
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

        action.trigger()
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
