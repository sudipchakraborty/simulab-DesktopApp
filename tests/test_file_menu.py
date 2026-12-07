"""Verify native File commands and document ownership through the menu."""

import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QFileDialog, QMessageBox

from simulab_desktop.core.documents import load_document, new_workspace, save_document
from simulab_desktop.core.registry import create_registry
from simulab_desktop.paths import resource_path
from simulab_desktop.ui.main_window import MainWindow


@pytest.fixture
def desktop(qtbot, tmp_path):
    registry = create_registry()

    def show():
        window = MainWindow(registry, data_dir=tmp_path / "app-data", restore=False)
        qtbot.addWidget(window, before_close_func=lambda app: setattr(app, "dirty", False))
        window.show()
        window.code_window.hide()
        return window

    return registry, show


def _title(action):
    return action.text().replace("&", "").removesuffix("…").removesuffix("...")


def _menu(window, title):
    return next(action.menu() for action in window.menuBar().actions() if _title(action) == title)


def _action(menu, title):
    return next(action for action in menu.actions() if _title(action) == title)


def _recent_entries(file_menu):
    recent = _action(file_menu, "Recent").menu()
    recent.aboutToShow.emit()
    return [action for action in recent.actions() if action.isEnabled() and not action.isSeparator()]


def _workspace(registry, name):
    document = new_workspace(registry)
    document["circuit"]["name"] = name
    document["circuit"]["components"].append(registry.create("led"))
    return document


def test_file_menu_order_shortcuts_new_and_exit(desktop, qtbot, monkeypatch):
    _, show = desktop
    window = show()
    file_menu = _menu(window, "File")
    commands = [action for action in file_menu.actions() if not action.isSeparator()]
    assert [_title(action) for action in commands] == [
        "New", "Open", "Import", "Recent", "Example", "Save", "Save As", "Exit",
    ]
    assert all(action.isEnabled() for action in commands)
    assert _action(file_menu, "Recent").menu() is not None
    assert _action(file_menu, "Example").menu() is not None
    for name, shortcut in (
        ("New", QKeySequence.StandardKey.New),
        ("Open", QKeySequence.StandardKey.Open),
        ("Save", QKeySequence.StandardKey.Save),
        ("Save As", QKeySequence.StandardKey.SaveAs),
        ("Exit", QKeySequence.StandardKey.Quit),
    ):
        assert _action(file_menu, name).shortcut() == QKeySequence(shortcut)
    assert all("Save" not in _title(action) for action in _menu(window, "Workspace").actions())

    window.place_component("led")
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
    menu_bar = window.menuBar()
    qtbot.mouseClick(menu_bar, Qt.MouseButton.LeftButton,
                    pos=menu_bar.actionGeometry(file_menu.menuAction()).center())
    qtbot.waitUntil(file_menu.isVisible)
    qtbot.mouseClick(file_menu, Qt.MouseButton.LeftButton,
                    pos=file_menu.actionGeometry(_action(file_menu, "New")).center())
    assert window.project["components"] == []
    assert window.file_path is None and not window.dirty

    _action(file_menu, "Exit").trigger()
    qtbot.waitUntil(lambda: not window.isVisible())


def test_file_open_save_save_as_and_recent_across_windows(desktop, tmp_path, monkeypatch):
    registry, show = desktop
    older = tmp_path / "older.simulab.json"
    newest = tmp_path / "newest.simulab.json"
    save_document(older, _workspace(registry, "Project from Open"), registry)
    window = show()
    file_menu = _menu(window, "File")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(older), ""))
    _action(file_menu, "Open").trigger()
    assert window.file_path == older and not window.dirty
    assert window.project["name"] == "Project from Open"

    window.place_component("resistor")
    _action(file_menu, "Save").trigger()
    assert len(load_document(older, registry)["circuit"]["components"]) == 2
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(newest), ""))
    _action(file_menu, "Save As").trigger()
    assert newest.is_file() and window.file_path == newest
    assert not window.dirty
    assert window.close()

    restored = show()
    file_menu = _menu(restored, "File")
    newest_action, older_action = _recent_entries(file_menu)
    assert newest.name in newest_action.text()
    assert older.name in older_action.text()
    older_action.trigger()
    assert restored.file_path == older
    first, second = _recent_entries(file_menu)
    assert older.name in first.text() and newest.name in second.text()

    restored.place_component("led")
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Cancel)
    second.trigger()
    assert restored.file_path == older and restored.dirty
    assert len(restored.project["components"]) == 3


@pytest.mark.parametrize("native", [False, True])
def test_file_import_creates_an_untitled_copy_and_preserves_the_source(desktop, tmp_path, monkeypatch, native):
    registry, show = desktop
    source = tmp_path / "original.json"
    document = _workspace(registry, "Imported LED circuit")
    if native:
        document["files"][0]["content"] = "// Source preserved by Import\n"
        save_document(source, document, registry)
    else:
        source.write_text(json.dumps(document["circuit"]), encoding="utf-8")
    original = source.read_bytes()
    window = show()
    file_menu = _menu(window, "File")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(source), ""))

    window.place_component("resistor")
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Cancel)
    _action(file_menu, "Import").trigger()
    assert window.project["components"][0]["kind"] == "resistor"
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Discard)
    _action(file_menu, "Import").trigger()
    assert window.project == document["circuit"]
    assert window.file_path is None and window.dirty
    assert not _recent_entries(file_menu)
    if native:
        assert window.document["files"] == document["files"]

    destination = tmp_path / "saved-copy.simulab.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(destination), ""))
    _action(file_menu, "Save").trigger()
    assert load_document(destination, registry)["circuit"] == document["circuit"]
    assert source.read_bytes() == original
    assert window.file_path == destination and not window.dirty
    only_entry, = _recent_entries(file_menu)
    assert destination.name in only_entry.text()


def test_file_example_opens_a_copy_without_registering_its_bundled_source(desktop):
    registry, show = desktop
    window = show()
    file_menu = _menu(window, "File")
    example = _action(_action(file_menu, "Example").menu(), "Uno Blink")
    example.trigger()
    bundled = load_document(resource_path("examples", "uno-blink.json"), registry)
    assert window.project == bundled["circuit"]
    assert window.file_path is None and window.dirty
    assert not _recent_entries(file_menu)
