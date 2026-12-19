"""Native Git sync preferences, restoration, interval uploads and close ordering."""

import json
from threading import Event

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialogButtonBox, QLineEdit, QTabWidget

from simulab_desktop.core.documents import load_document, new_workspace, save_document
from simulab_desktop.core.registry import create_registry
from simulab_desktop.services.data_sync import SyncConfig
from simulab_desktop.services.git_transport import GitTransport
from simulab_desktop.ui.main_window import MainWindow


REMOTE = "https://github.com/owner/designs.git"


@pytest.fixture
def repository(monkeypatch):
    shared = {}
    def fetch(_self):
        return dict(shared)

    def publish(_self, changes):
        shared.update(changes)
        return True

    monkeypatch.setattr(GitTransport, "fetch", fetch)
    monkeypatch.setattr(GitTransport, "publish", publish)
    return shared


def show(qtbot, root, *, enabled=True):
    root.mkdir(exist_ok=True)
    if enabled and not (root / "settings.json").exists():
        config = SyncConfig(REMOTE, 10, True)
        (root / "settings.json").write_text(json.dumps({"dataSync": config.profile()}))
    window = MainWindow(create_registry(), data_dir=root)
    qtbot.addWidget(window, before_close_func=lambda app: setattr(app, "dirty", False))
    window.show()
    window.code_window.hide()
    return window


def test_two_devices_reopen_edit_upload_and_cancel_close(qtbot, tmp_path, repository, monkeypatch):
    first = show(qtbot, tmp_path / "a")
    source = tmp_path / "outside" / "lesson.sml"
    first.save_to(source)
    first.place_component("resistor")
    first.periodic_save_timer.timeout.emit()
    first.data_sync.timer.timeout.emit()
    qtbot.waitUntil(lambda: first.data_sync.job is None and "Workspaces/lesson.sml" in repository)
    assert repository["Workspaces/lesson.sml"] == source.read_bytes()
    assert first.close()

    second = show(qtbot, tmp_path / "b")
    assert second.file_path == tmp_path / "b" / "Workspaces" / "lesson.sml"
    assert not second.dirty
    assert len(second.project["components"]) == 1
    second.place_component("led")
    before = dict(repository)
    with monkeypatch.context() as patch:
        patch.setattr(second, "_confirm_close", lambda: False)
        assert not second.close()
        assert second.data_sync.timer.isActive() and not second.data_sync.closed
        assert repository == before
    assert second.close()
    assert repository["Workspaces/lesson.sml"] == second.file_path.read_bytes()
    assert source.read_bytes() != second.file_path.read_bytes()
    reopened = show(qtbot, tmp_path / "a")
    assert reopened.file_path == source
    assert len(load_document(source, reopened.registry)["circuit"]["components"]) == 2
    assert len(reopened.project["components"]) == 2 and not reopened.dirty
    assert reopened.close()


def test_global_sync_controls_validate_and_persist(qtbot, tmp_path, repository):
    app = show(qtbot, tmp_path, enabled=False)
    assert not app.data_sync.timer.isActive()
    def edit():
        dialog = QApplication.activeModalWidget()
        try:
            tabs = dialog.findChild(QTabWidget)
            assert tabs.tabText(tabs.currentIndex()) == "Git sync"
            box = dialog.findChild(QCheckBox, "syncEnabled")
            box.setChecked(True)
            url = dialog.findChild(QLineEdit, "syncRepository")
            ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
            assert not ok.isEnabled()
            url.setText("https://name:password@github.com/owner/designs.git")
            assert not ok.isEnabled()
            url.setText(REMOTE)
            assert ok.isEnabled()
            interval = dialog.findChild(QComboBox, "syncIntervalSeconds")
            interval.setCurrentIndex(interval.findData(30))
            ok.click()
        finally:
            if dialog.isVisible():
                dialog.reject()
    QTimer.singleShot(0, edit)
    app._sync_now()
    assert app.data_sync.timer.isActive() and app.data_sync.timer.interval() == 30_000
    assert app.close()
    assert SyncConfig.from_settings(json.loads((tmp_path / "settings.json").read_bytes())) == SyncConfig(REMOTE, 30, True)
    assert "settings.json" not in repository


def test_legacy_sheet_defaults_preserve_the_synced_project_path(qtbot, tmp_path, repository):
    first = show(qtbot, tmp_path / "first")
    path = tmp_path / "old.sml"
    document = new_workspace(first.registry)
    save_document(path, document, first.registry)
    assert first.open_path(path) and first.close()
    second = show(qtbot, tmp_path / "second")
    assert not second.dirty and second.file_path == tmp_path / "second" / "Workspaces" / "old.sml"
    assert second.project["sheets"][0]["titleBlock"]["revision"] == "0"
    second.document["files"][0]["content"] += "// unsaved edit"
    assert not second._matches_recovery(document, second.document)
    second.dirty = False
    assert second.close()


def test_close_waits_for_running_upload_then_sends_last_edit(qtbot, tmp_path, repository, monkeypatch):
    window = show(qtbot, tmp_path)
    source = tmp_path / "demo.sml"
    window.save_to(source)
    entered, release = Event(), Event()
    original = GitTransport.publish
    def slow_publish(self, changes):
        entered.set()
        assert release.wait(timeout=5)
        return original(self, changes)
    monkeypatch.setattr(GitTransport, "publish", slow_publish)
    window.data_sync.request()
    qtbot.waitUntil(entered.is_set)
    window.place_component("resistor")
    QTimer.singleShot(100, release.set)
    assert window.close()
    assert len(load_document(source, window.registry)["circuit"]["components"]) == 1
    assert repository["demo.sml"] == source.read_bytes()
    assert window.data_sync.closed and window.data_sync.job is None
