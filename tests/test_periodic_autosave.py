"""Check that the desktop autosave timer saves open work without prompting."""

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMessageBox, QWidget

from simulab_desktop.components import ComponentLibrary, make_component_design
from simulab_desktop.components.artwork import SymbolPrimitive
from simulab_desktop.core.documents import document_revision, load_document, new_workspace, save_document
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.component_editor import ComponentEditorPanel
from simulab_desktop.ui.main_window import MainWindow
from simulab_desktop.ui.symbol_drawing import SymbolDrawingDialog


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    app = MainWindow(create_registry(), data_dir=tmp_path / "profile", restore=False)
    qtbot.addWidget(app, before_close_func=lambda widget: setattr(widget, "dirty", False))
    app.show()
    app.code_window.hide()

    def unexpected_prompt(*args, **kwargs):
        pytest.fail("Periodic autosave opened a dialog")

    monkeypatch.setattr(QMessageBox, "question", unexpected_prompt)
    monkeypatch.setattr(QMessageBox, "warning", unexpected_prompt)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", unexpected_prompt)
    monkeypatch.setattr(QInputDialog, "getText", unexpected_prompt)
    return app


def test_interval_tick_saves_the_named_workspace_and_calls_all_editors(window, tmp_path, monkeypatch):
    class Editor(QWidget):
        def __init__(self, *, error=None):
            super().__init__(window)
            self.calls = 0
            self.error = error

        def autosave(self):
            self.calls += 1
            return self.error

    # A failed component or footprint save must not block PCB or schematic autosave.
    component_editor = Editor(error="Test footprint write failure")
    pcb_editor = Editor()
    scene_editor = Editor()
    monkeypatch.setattr(window, "_component_workspace", component_editor)
    monkeypatch.setattr(window, "_pcb_workspace", pcb_editor)

    window.editor_preferences.set_autosave_minutes(1)
    assert window.periodic_save_timer.isActive() and window.periodic_save_timer.interval() == 60_000
    window.editor_preferences.set_autosave_minutes(60)
    assert window.periodic_save_timer.interval() == 3_600_000
    window.editor_preferences.set_autosave_seconds(10)
    assert window.periodic_save_timer.interval() == 10_000

    path = tmp_path / "workspace.sml"
    assert window.save_to(path)
    initial_revision = document_revision(path)
    window.place_component("resistor", 240, 200)
    window.autosave_timer.stop()
    assert window.dirty and document_revision(path) == initial_revision

    monkeypatch.setattr(window, "_simulation_3d", scene_editor)
    window.periodic_save_timer.timeout.emit()

    assert component_editor.calls == pcb_editor.calls == scene_editor.calls == 1
    assert window.file_path == path and not window.dirty
    assert document_revision(path) != initial_revision
    assert load_document(path, window.registry)["circuit"]["components"] == window.project["components"]


@pytest.mark.parametrize("save", (False, True), ids=("discard", "save"))
def test_interval_tick_respects_pending_close_save_choice(window, tmp_path, monkeypatch, save):
    path = tmp_path / "workspace.sml"
    assert window.save_to(path)
    initial_revision = document_revision(path)
    window.place_component("resistor", 240, 200)
    window.autosave_timer.stop()
    window._settings["confirmSaveOnClose"] = True

    choice = QMessageBox.StandardButton.Save if save else QMessageBox.StandardButton.Discard
    revisions_during_prompt = []

    def ask(parent, title, message, buttons, default):
        prompt = QMessageBox(QMessageBox.Icon.Question, title, message, buttons, parent)
        prompt.setDefaultButton(default)

        def tick_and_answer():
            try:
                assert QApplication.activeModalWidget() is prompt
                window.periodic_save_timer.timeout.emit()
                revisions_during_prompt.append(document_revision(path))
            finally:
                prompt.button(choice).click()

        QTimer.singleShot(0, tick_and_answer)
        return QMessageBox.StandardButton(prompt.exec())

    monkeypatch.setattr(QMessageBox, "question", ask)
    assert window.close()

    assert revisions_during_prompt == [initial_revision]
    assert (document_revision(path) != initial_revision) is save
    assert len(load_document(path, window.registry)["circuit"]["components"]) == int(save)


@pytest.mark.parametrize("conflict", (False, True), ids=("untitled", "externally-edited"))
def test_interval_tick_recovers_unsaved_work_without_overwriting_external_edits(window, tmp_path, conflict):
    path = tmp_path / "workspace.sml"
    if conflict:
        assert window.save_to(path)
    window.place_component("resistor", 240, 200)
    window.autosave_timer.stop()
    if conflict:
        external = new_workspace(window.registry)
        external["circuit"]["name"] = "External edit"
        save_document(path, external, window.registry)
        external_bytes = path.read_bytes()

    window.periodic_save_timer.timeout.emit()

    recovered = load_document(window.data_dir / "recovery.simulab.json", window.registry)
    assert recovered["circuit"]["components"] == window.project["components"]
    assert window.dirty
    if conflict:
        assert window.file_path == path and path.read_bytes() == external_bytes
    else:
        assert window.file_path is None and not list(tmp_path.rglob("*.sml"))


@pytest.mark.parametrize("existing", (False, True), ids=("unnamed-draft", "library-symbol"))
def test_periodic_symbol_save_captures_an_open_drawing(window, qtbot, tmp_path, existing):
    library = ComponentLibrary(tmp_path / "test-components", window.registry)
    source = "timer-led"
    if existing:
        library.save(make_component_design(source, "led", window.registry.get("led")))
    panel = ComponentEditorPanel(library, initial_kind=source if existing else "led")
    qtbot.addWidget(panel)
    panel.show()
    line = SymbolPrimitive("line", ((.2, .25), (.5, .25)))

    def autosave_active_drawing():
        dialog = panel.findChild(SymbolDrawingDialog)
        try:
            assert dialog.isVisible()
            dialog.view.placed.emit(line)
            assert panel.autosave() is None
            assert dialog.isVisible() and line in dialog.artwork
            if existing:
                reader = ComponentLibrary(library.directory, create_registry())
                assert reader.load() == []
                assert line in reader.designs[source].artwork
            else:
                assert not library.designs and library.recovery_path.is_file()
                assert line in library.load_recovery().artwork
        finally:
            dialog.done(QDialog.DialogCode.Rejected)

    QTimer.singleShot(0, autosave_active_drawing)
    panel.edit_drawing_button.click()
    if not existing:
        reopened = ComponentEditorPanel(ComponentLibrary(library.directory, create_registry()))
        qtbot.addWidget(reopened)
        reopened.show()
        assert reopened.recover_button.isVisible()
        reopened.recover_button.click()
        assert line in reopened.design().artwork
        assert not reopened.library.designs
