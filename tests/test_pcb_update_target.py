"""Verify guarded updates to an existing PCB project selected from the file dialog."""

import pytest
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFileDialog, QMessageBox

from simulab_desktop.core.documents import new_workspace
from simulab_desktop.core.registry import create_registry
from simulab_desktop.pcb.kicad import KiCadToolchain
from simulab_desktop.pcb.native_board import NativeBoardService
from simulab_desktop.pcb.project import (
    FootprintBinding, PcbProject, board_path_for, build_board_plan, load_pcb_project, save_pcb_project,
)
from simulab_desktop.ui.pcb_workspace import PcbWorkspace


@pytest.fixture
def setup(qtbot, tmp_path):
    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    circuit["components"] = [registry.create("resistor")]
    workspace = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=tmp_path,
                             footprint_directory=tmp_path)
    qtbot.addWidget(workspace)
    return workspace, circuit, tmp_path / "existing.simulab-pcb.json"


def test_existing_project_can_be_declined_then_updated_without_replacing_board(setup, qtbot, monkeypatch):
    workspace, circuit, manifest = setup
    service = NativeBoardService()
    if service.footprint_root is None:
        pytest.skip("Optional stock footprint files are unavailable.")
    monkeypatch.setattr(KiCadToolchain, "discover", lambda: pytest.fail("Native PCB update invoked KiCad."))

    resistor_id = circuit["components"][0]["id"]
    binding = FootprintBinding("Resistor_SMD:R_0805_2012Metric", {"1": ("1",), "2": ("2",)})
    settings = PcbProject("Existing project", 75, 60, {resistor_id: binding})
    save_pcb_project(manifest, settings)
    board = board_path_for(manifest)
    service.sync_board(board, build_board_plan(circuit, workspace.registry, settings))
    placed, = service.board_info(board)["footprint_locations"]
    service.edit_footprint(board, placed["uuid"], x=55, y=45, angle=90)
    original_board = board.read_bytes()
    original_manifest = manifest.read_bytes()
    circuit["components"].append(workspace.registry.create("led"))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(manifest), ""))

    answers = iter((QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes))
    prompts = []

    def answer(_parent, title, message, _buttons, default):
        prompts.append((title, message, default))
        return next(answers)

    monkeypatch.setattr(QMessageBox, "question", answer)
    update = workspace.findChild(QAction, "pcbUpdateFromSimulation")
    draft = workspace.project
    update.trigger()
    assert len(prompts) == 1 and "overwrite" in prompts[0][0].casefold()
    assert prompts[0][2] == QMessageBox.StandardButton.No
    assert workspace.board_path is None and workspace.project == draft
    assert board.read_bytes() == original_board and manifest.read_bytes() == original_manifest

    update.trigger()
    qtbot.waitUntil(lambda: workspace._task is None and workspace.status.text().startswith("PCB updated."),
                    timeout=120000)
    assert len(prompts) == 2 and workspace.board_path == board
    assert workspace.project == load_pcb_project(manifest) == settings
    placements = {part["id"]: part for part in service.board_info(board)["footprint_locations"]}
    assert set(placements) == {part["id"] for part in circuit["components"]}
    assert placements[resistor_id]["uuid"] == placed["uuid"]
    assert (placements[resistor_id]["x"], placements[resistor_id]["y"], placements[resistor_id]["angle"]) == (55, 45, 90)


def test_existing_settings_changed_during_confirmation_abort_update(setup, qtbot, monkeypatch):
    workspace, _circuit, manifest = setup
    save_pcb_project(manifest, PcbProject("Previous project"))
    changed = PcbProject("Changed by another editor")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(manifest), ""))

    def answer(*_args):
        save_pcb_project(manifest, changed)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", answer)
    monkeypatch.setattr(KiCadToolchain, "discover", object)
    workspace.findChild(QAction, "pcbUpdateFromSimulation").trigger()
    qtbot.waitUntil(lambda: "changed on disk" in workspace.status.text(), timeout=5000)
    assert workspace.board_path is None and not board_path_for(manifest).exists()
    assert load_pcb_project(manifest) == changed


@pytest.mark.parametrize("invalid_target", ("foreign manifest", "unmanaged board"))
def test_update_protects_files_that_are_not_a_saved_simulab_project(setup, monkeypatch, invalid_target):
    workspace, _circuit, manifest = setup
    path = manifest if invalid_target == "foreign manifest" else board_path_for(manifest)
    path.write_bytes(b"{}")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(manifest), ""))

    def unexpected_question(*_args):
        pytest.fail("An incompatible file should not be offered for overwrite")

    monkeypatch.setattr(QMessageBox, "question", unexpected_question)
    workspace.findChild(QAction, "pcbUpdateFromSimulation").trigger()
    assert workspace.board_path is None and path.read_bytes() == b"{}"
    assert "existing" in workspace.status.text().casefold() or "already uses" in workspace.status.text().casefold()
