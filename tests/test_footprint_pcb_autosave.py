"""Verify guarded autosaves and reopenable draft recovery in both physical editors."""

from dataclasses import replace

import pytest
from PySide6.QtWidgets import QFileDialog

from simulab_desktop.core.documents import new_workspace
from simulab_desktop.core.registry import create_registry
from simulab_desktop.footprints import Footprint, Pad, load_footprint, save_footprint
from simulab_desktop.footprints.files import (FOOTPRINT_DRAFT_SUFFIX, load_footprint_draft,
                                             load_footprint_snapshot, save_footprint_draft, save_footprint_snapshot)
from simulab_desktop.pcb.project import PcbProject, board_path_for, load_pcb_project, save_pcb_project
from simulab_desktop.ui.footprint_editor import FootprintEditorPanel
from simulab_desktop.ui.pcb_workspace import PcbWorkspace


def _footprint():
    return Footprint("LED", "led", (Pad(number="1", pin_id="A"),))


def _footprint_editor(qtbot, directory):
    editor = FootprintEditorPanel({"led": {"name": "LED", "category": "Lights", "pins": [{"id": "A", "label": "Anode"}]}},
                                  directory=directory, initial_kind="led")
    qtbot.addWidget(editor)
    return editor


def _pcb(qtbot, directory):
    registry = create_registry()
    circuit = new_workspace(registry)["circuit"]
    workspace = PcbWorkspace(registry, circuit_provider=lambda: circuit, directory=directory,
                             footprint_directory=directory, recovery_directory=directory / "drafts")
    qtbot.addWidget(workspace)
    return workspace


def test_footprint_recovery_file_preserves_incomplete_edits_without_becoming_a_library_part(tmp_path):
    draft = replace(_footprint(), name="", pads=(Pad(number="1"), Pad(number="1")))
    path = tmp_path / f"draft{FOOTPRINT_DRAFT_SUFFIX}"
    save_footprint_draft(path, draft)
    assert load_footprint_draft(path) == draft
    with pytest.raises(ValueError, match="footprint fields"):
        load_footprint(path)


def test_guarded_footprint_save_refuses_to_replace_a_changed_file(tmp_path):
    path = tmp_path / "led.simulab-footprint.json"
    save_footprint(path, _footprint())
    original, revision = load_footprint_snapshot(path)
    external = replace(original, description="Other editor")
    save_footprint(path, external)
    with pytest.raises(ValueError, match="changed on disk"):
        save_footprint_snapshot(path, replace(original, description="Local editor"), expected_revision=revision)
    assert load_footprint(path) == external


def test_native_footprint_autosaves_named_file_and_restores_conflicting_draft(qtbot, tmp_path, monkeypatch):
    editor = _footprint_editor(qtbot, tmp_path)
    path = tmp_path / "led.simulab-footprint.json"
    save_footprint(path, _footprint())
    editor.show_document(load_footprint(path), path)
    editor.description.setText("First local edit")
    assert editor.autosave() is None
    assert load_footprint(path).description == "First local edit"
    assert not editor.has_unsaved_changes()

    save_footprint(path, replace(_footprint(), description="Other editor"))
    editor.description.setText("Second local edit")
    assert "changed on disk" in editor.autosave()
    recovery, = (tmp_path / "drafts").glob(f"*{FOOTPRINT_DRAFT_SUFFIX}")
    assert load_footprint(path).description == "Other editor"
    assert editor.has_unsaved_changes()
    restored = _footprint_editor(qtbot, tmp_path)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(recovery), ""))
    restored._open(recovery=True)
    assert restored.footprint().description == "Second local edit"
    assert restored.has_unsaved_changes()


def test_autosave_recovers_an_edit_to_a_managed_footprint_without_changing_the_assignment_source(qtbot, tmp_path):
    editor = _footprint_editor(qtbot, tmp_path)
    path = tmp_path / "model-footprints" / "assigned.simulab-footprint.json"
    original = _footprint()
    save_footprint(path, original)
    editor.show_document(original, path)
    editor.description.setText("Draft for the assigned footprint")

    assert editor.autosave() is None
    recovery, = (tmp_path / "drafts").glob(f"*{FOOTPRINT_DRAFT_SUFFIX}")
    assert load_footprint(path) == original
    assert load_footprint_draft(recovery).description == "Draft for the assigned footprint"


def test_pcb_autosave_uses_known_manifest_and_recovery_on_conflict(qtbot, tmp_path):
    workspace = _pcb(qtbot, tmp_path)
    manifest = tmp_path / "existing.simulab-pcb.json"
    project = PcbProject("Original")
    save_pcb_project(manifest, project)
    assert workspace.open_board(manifest, preview=False)
    workspace.name.setText("First local edit")
    assert workspace.autosave() is None
    assert load_pcb_project(manifest).name == "First local edit"

    save_pcb_project(manifest, replace(project, name="Other editor"))
    workspace.name.setText("Second local edit")
    assert "changed on disk" in workspace.autosave()
    recovery, = (tmp_path / "drafts").glob("*.simulab-pcb.json")
    assert load_pcb_project(manifest).name == "Other editor"
    restored = _pcb(qtbot, tmp_path)
    assert restored.open_board(recovery, preview=False)
    assert restored.project.name == "Second local edit"


def test_pcb_recovery_keeps_companion_and_prior_snapshot_on_failed_write(qtbot, tmp_path, monkeypatch):
    from simulab_desktop.ui import pcb_workspace

    workspace = _pcb(qtbot, tmp_path)
    source = tmp_path / "original.kicad_pcb"
    original = b"(kicad_pcb (version 20250114) (generator pcbnew))\n"
    source.write_bytes(original)
    assert workspace.open_board(source, preview=False)
    workspace.name.setText("Recover this board")
    assert workspace.autosave() is None
    recovery, = (tmp_path / "drafts").glob("*.simulab-pcb.json")
    assert board_path_for(recovery).read_bytes() == original

    source.write_bytes(original.replace(b"pcbnew", b"simulab"))
    workspace.name.setText("Save this next generation")

    def broken_save(*_args):
        raise OSError("Disk write failed")

    monkeypatch.setattr(pcb_workspace, "save_pcb_project", broken_save)
    assert workspace.autosave() == "Disk write failed"
    assert list(recovery.parent.glob("*.simulab-pcb.json")) == [recovery]
    assert list(recovery.parent.glob("*.kicad_pcb")) == [board_path_for(recovery)]
    assert board_path_for(recovery).read_bytes() == original
    assert load_pcb_project(recovery).name == "Recover this board"
