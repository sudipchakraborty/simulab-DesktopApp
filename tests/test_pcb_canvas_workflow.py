"""Verify that native PCB canvas gestures update an actual saved KiCad board."""

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFileDialog

from simulab_desktop.core import editing
from simulab_desktop.core.documents import new_workspace
from simulab_desktop.core.registry import create_registry
from simulab_desktop.pcb import kicad
from simulab_desktop.pcb.native_board import NativeBoardService
from simulab_desktop.ui.pcb_workspace import PcbWorkspace


def test_canvas_moves_rotates_and_undoes_board_created_from_simulation(qtbot, tmp_path, monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("The native PCB workflow must not launch KiCad.")

    monkeypatch.setattr(kicad.KiCadToolchain, "discover", forbidden)
    monkeypatch.setattr(kicad, "_execute", forbidden)
    service = NativeBoardService()

    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    resistor, led = registry.create("resistor"), registry.create("led")
    circuit["components"] = [resistor, led]
    circuit = editing.connect(circuit, {"componentId": resistor["id"], "pinId": "2"},
                              {"componentId": led["id"], "pinId": "A"}, registry)
    manifest = tmp_path / "canvas.simulab-pcb.json"
    board = tmp_path / "canvas.kicad_pcb"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(manifest), ""))
    workspace = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=tmp_path,
                             footprint_directory=tmp_path)
    qtbot.addWidget(workspace)
    workspace.show()

    def ready(message):
        assert workspace._task is None, workspace.status.text()
        assert workspace._shown_revision, workspace.status.text()
        assert workspace.status.text().startswith(message), workspace.status.text()

    def resistor_placement():
        return next(part for part in service.board_info(board)["footprint_locations"] if part["id"] == resistor["id"])

    try:
        workspace.findChild(QAction, "pcbUpdateFromSimulation").trigger()
        qtbot.waitUntil(lambda: ready("PCB updated"))
        assert workspace.preview_stack.currentWidget() is workspace.preview
        original = resistor_placement()
        original_bytes = board.read_bytes()
        reference = original["reference"]
        view = workspace.preview
        workspace.findChild(QAction, "pcbFitPreview").trigger()

        def at(x, y):
            return view.mapFromScene(view._board_to_scene.map(QPointF(x, y)))

        x, y = original["x"], original["y"]
        start = at(x, y)
        end = at(x + 15, y + 12)
        assert view.viewport().rect().contains(start) and view.viewport().rect().contains(end)
        qtbot.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
        qtbot.mouseMove(view.viewport(), end)
        qtbot.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
        qtbot.waitUntil(lambda: ready(f"Moved {reference}"))
        moved = resistor_placement()
        assert (moved["x"], moved["y"]) == pytest.approx((x + 15, y + 12), abs=0.3)
        before_rotation = board.read_bytes()

        qtbot.keyClick(view, Qt.Key.Key_R)
        qtbot.waitUntil(lambda: ready(f"Rotated {reference}"))
        rotated = resistor_placement()
        assert rotated["angle"] % 360 == pytest.approx((original["angle"] + 90) % 360)
        assert (rotated["x"], rotated["y"]) == pytest.approx((moved["x"], moved["y"]))
        assert rotated["uuid"] == moved["uuid"] == original["uuid"]
        assert len(service.board_airwires(board).connections) == 1
        undo = workspace.findChild(QAction, "pcbUndo")
        undo.trigger()
        qtbot.waitUntil(lambda: ready(f"Undid Rotate {reference}"))
        assert board.read_bytes() == before_rotation
        undo.trigger()
        qtbot.waitUntil(lambda: ready(f"Undid Move {reference}"))
        assert board.read_bytes() == original_bytes
    finally:
        workspace.hide()
