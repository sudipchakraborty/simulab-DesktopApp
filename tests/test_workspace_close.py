"""Exercise saved-file closing and recovery through the native desktop window."""

from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QFileDialog, QMessageBox

from simulab_desktop.core import documents
from simulab_desktop.core.documents import load_document, new_workspace, save_document
from simulab_desktop.core.registry import create_registry
from simulab_desktop.pcb.project import PcbProject, load_pcb_project, save_pcb_project
from simulab_desktop.ui import main_window


@pytest.fixture
def make_window(qtbot, tmp_path):
    def create(*, restore=False):
        registry = create_registry()
        window = main_window.MainWindow(registry, data_dir=tmp_path / "profile", restore=restore)
        qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
        window.show()
        window.code_window.hide()
        return window

    return create


@pytest.fixture
def cancelled_questions(monkeypatch):
    questions = []

    def cancel(_parent, title, message, _buttons, _default):
        questions.append((title, message))
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", cancel)
    return questions


def _open_saved_workspace(window, tmp_path):
    path = tmp_path / "workspace.sml"
    save_document(path, new_workspace(window.registry), window.registry)
    assert window.open_path(path)
    return path


def test_only_one_concurrent_save_can_replace_the_same_workspace_revision(tmp_path, monkeypatch):
    registry = create_registry()
    path = tmp_path / "shared.sml"
    first, second = (new_workspace(registry) for _ in range(2))
    revision = save_document(path, first, registry)
    first["circuit"]["name"] = "First editor"
    second["circuit"]["name"] = "Second editor"
    revision_read = Event()
    finish_first = Event()
    original_revision = documents.document_revision

    def pause_after_first_revision_read(source):
        digest = original_revision(source)
        if not revision_read.is_set():
            revision_read.set()
            assert finish_first.wait(timeout=5)
        return digest

    monkeypatch.setattr(documents, "document_revision", pause_after_first_revision_read)
    with ThreadPoolExecutor(max_workers=1) as writer:
        pending = writer.submit(save_document, path, first, registry, expected_revision=revision)
        try:
            assert revision_read.wait(timeout=5)
            with pytest.raises(ValueError, match="another editor"):
                save_document(path, second, registry, expected_revision=revision)
        finally:
            finish_first.set()
        assert pending.result(timeout=5) == original_revision(path)
    assert load_document(path, registry)["circuit"]["name"] == "First editor"


def test_closing_opened_workspace_saves_and_restores_the_original_path(make_window, tmp_path, cancelled_questions):
    window = make_window()
    path = _open_saved_workspace(window, tmp_path)
    window.place_component("resistor", 240, 200)
    expected = window.project["components"]

    assert window.close()
    assert not cancelled_questions
    assert load_document(path, window.registry)["circuit"]["components"] == expected

    restored = make_window(restore=True)
    assert restored.file_path == path
    assert not restored.dirty
    restored.place_component("led", 410, 260)
    assert restored.close()
    assert not cancelled_questions
    assert len(load_document(path, restored.registry)["circuit"]["components"]) == 2


def test_global_parameters_can_restore_the_saved_workspace_prompt(make_window, tmp_path, cancelled_questions, monkeypatch):
    window = make_window()
    path = _open_saved_workspace(window, tmp_path)
    window.place_component("resistor", 240, 200)
    edit = next(action.menu() for action in window.menuBar().actions() if action.text() == "&Edit")
    configure = next(action for action in edit.actions() if action.text().startswith("Global parameters"))
    controls = []

    def change_settings():
        dialog = QApplication.activeModalWidget()
        checkbox = dialog.findChild(QCheckBox, "confirmSaveOnClose")
        if checkbox is not None:
            controls.append(checkbox.isChecked())
            checkbox.setChecked(True)
        dialog.accept()

    QTimer.singleShot(0, change_settings)
    configure.trigger()
    assert controls == [False]
    settings = json.loads((window.data_dir / "settings.json").read_text(encoding="utf-8"))
    assert settings["confirmSaveOnClose"] is True
    assert not window.close()
    assert "closing" in cancelled_questions[-1][1].lower()
    assert not load_document(path, window.registry)["circuit"]["components"]

    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
    assert window.close()
    assert not load_document(path, window.registry)["circuit"]["components"]
    restored = make_window(restore=True)
    assert restored.file_path is None and restored.dirty
    assert len(restored.project["components"]) == 1
    assert restored._show_save_prompt_on_close()


def test_untitled_and_workspace_replacement_still_prompt(make_window, tmp_path, cancelled_questions):
    window = make_window()
    window.place_component("resistor", 240, 200)
    assert not window.close()
    assert len(cancelled_questions) == 1
    assert window.dirty

    window.dirty = False
    path = _open_saved_workspace(window, tmp_path)
    window.place_component("resistor", 240, 200)
    window.new_project()
    assert len(cancelled_questions) == 2
    assert "replacing" in cancelled_questions[-1][1].lower()
    assert window.file_path == path


def test_saving_before_replacing_a_workspace_preserves_external_edits(make_window, tmp_path, monkeypatch):
    window = make_window()
    path = _open_saved_workspace(window, tmp_path)
    window.place_component("resistor", 240, 200)
    expected = window.project
    external = new_workspace(window.registry)
    external["circuit"]["name"] = "External edit"
    save_document(path, external, window.registry)
    external_bytes = path.read_bytes()
    questions = []

    def choose_save(_parent, _title, message, _buttons, _default):
        questions.append(message)
        return QMessageBox.StandardButton.Save

    monkeypatch.setattr(QMessageBox, "question", choose_save)
    window.new_project()

    assert len(questions) == 1 and "replacing" in questions[0].lower()
    assert window.file_path == path and window.project == expected and window.dirty
    assert path.read_bytes() == external_bytes
    assert "changed on disk" in window.statusBar().currentMessage()


def test_imported_bare_circuit_requires_an_explicit_save(make_window, tmp_path, cancelled_questions, monkeypatch):
    window = make_window()
    path = tmp_path / "bare-circuit.simulab.json"
    original = json.dumps(new_workspace(window.registry)["circuit"])
    path.write_text(original, encoding="utf-8")
    assert window.open_path(path, as_copy=True)
    assert window.file_path is None and window.dirty
    window.place_component("resistor", 240, 200)

    assert not window.close()
    assert len(cancelled_questions) == 1
    assert path.read_text(encoding="utf-8") == original

    destination = tmp_path / "converted.sml"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(destination), ""))
    assert window.save_project() and window.file_path == destination
    window.place_component("led", 410, 260)
    assert window.close()
    assert len(cancelled_questions) == 1
    assert len(load_document(destination, window.registry)["circuit"]["components"]) == 2
    assert path.read_text(encoding="utf-8") == original


def test_close_save_error_keeps_the_file_open_and_keeps_recovery(make_window, tmp_path, cancelled_questions, monkeypatch):
    window = make_window()
    path = _open_saved_workspace(window, tmp_path)
    before = path.read_bytes()
    window.place_component("resistor", 240, 200)

    def fail_save(*_args, **_kwargs):
        raise PermissionError("Workspace is locked")

    monkeypatch.setattr(main_window, "save_document", fail_save)
    assert not window.close()
    assert not cancelled_questions
    assert window.isVisible() and window.dirty
    assert "Workspace is locked" in window.statusBar().currentMessage()
    assert path.read_bytes() == before
    recovery = load_document(window.data_dir / "recovery.simulab.json", window.registry)
    assert len(recovery["circuit"]["components"]) == 1


@pytest.mark.parametrize("deleted", [False, True])
@pytest.mark.parametrize("prompt", [False, True])
def test_close_does_not_publish_to_a_changed_or_deleted_workspace(
    make_window, tmp_path, deleted, prompt, monkeypatch,
):
    window = make_window()
    path = _open_saved_workspace(window, tmp_path)
    window.place_component("resistor", 240, 200)
    assets = []
    questions = []
    monkeypatch.setattr(window._schematic_images, "read_referenced", lambda *_: assets.append(path.parent) or {})

    def choose_save(_parent, _title, message, _buttons, _default):
        questions.append(message)
        return QMessageBox.StandardButton.Save

    monkeypatch.setattr(QMessageBox, "question", choose_save)
    window._settings["confirmSaveOnClose"] = prompt
    if deleted:
        path.unlink()
    else:
        external = new_workspace(window.registry)
        external["circuit"]["name"] = "External edit"
        save_document(path, external, window.registry)

    assert not window.close()
    assert len(questions) == int(prompt)
    assert not assets
    assert "changed on disk" in window.statusBar().currentMessage()
    if deleted:
        assert not path.exists()
    else:
        assert load_document(path, window.registry)["circuit"]["name"] == "External edit"


@pytest.mark.parametrize("stale", ["recovery", "source"])
def test_recovery_is_untitled_if_either_file_changed_since_clean_close(make_window, tmp_path, cancelled_questions, stale):
    window = make_window()
    path = _open_saved_workspace(window, tmp_path)
    assert window.close()
    target = window.data_dir / "recovery.simulab.json" if stale == "recovery" else path
    changed = load_document(target, window.registry)
    changed["circuit"]["name"] = "Changed after close"
    save_document(target, changed, window.registry)

    restored = make_window(restore=True)
    assert restored.file_path is None
    assert restored.dirty
    assert restored.project["name"] == ("Changed after close" if stale == "recovery" else "Untitled circuit")
    assert not restored.close()
    assert len(cancelled_questions) == 1


@pytest.mark.parametrize("mode", ["save", "prompt", "conflict"])
def test_closing_app_honors_the_pcb_manifest_and_close_setting(make_window, tmp_path, cancelled_questions, mode):
    window = make_window()
    manifest = tmp_path / "board.simulab-pcb.json"
    save_pcb_project(manifest, PcbProject("Original board"))
    window._open_pcb_workspace()
    editor = window._pcb_workspace
    assert editor.open_board(manifest, preview=False)
    editor.name.setText("Edited board")
    if mode == "prompt":
        window._settings["confirmSaveOnClose"] = True
    if mode == "conflict":
        save_pcb_project(manifest, PcbProject("External pcb edit"))
    try:
        assert window.close() == (mode == "save")
        assert len(cancelled_questions) == (1 if mode == "prompt" else 0)
        names = {"save": "Edited board", "prompt": "Original board", "conflict": "External pcb edit"}
        assert load_pcb_project(manifest).name == names[mode]
    finally:
        if window._pcb_workspace is not None and editor.isVisible():
            editor.name.setText("Original board")


def test_closing_a_standalone_kicad_board_still_prompts(make_window, tmp_path, cancelled_questions):
    window = make_window()
    board = tmp_path / "Standalone board.kicad_pcb"
    original = '(kicad_pcb (version 20240108) (generator "pcbnew"))\n'
    board.write_text(original, encoding="utf-8")
    window._open_pcb_workspace()
    editor = window._pcb_workspace
    assert editor.open_board(board, preview=False)
    editor.name.setText("Edited board")
    try:
        assert not window.close()
        assert len(cancelled_questions) == 1
        assert board.read_text(encoding="utf-8") == original
        assert not list(tmp_path.glob("*.simulab-pcb.json"))
    finally:
        editor.name.setText("Standalone board")
