"""Exercise the native library commands against independent desktop profiles."""

from copy import deepcopy
from dataclasses import replace
from datetime import date
from functools import partial
from pathlib import Path
from threading import Event
from zipfile import ZipFile, is_zipfile

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from simulab_desktop.components import make_component_design
from simulab_desktop.core.export_names import export_file_stem
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui import library_archive
from simulab_desktop.ui.library_archive import LibraryArchiveMenu
from simulab_desktop.ui.main_window import MainWindow


def _window(qtbot, directory):
    window = MainWindow(create_registry(), data_dir=directory, restore=False)
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    return window


@pytest.fixture
def feedback(monkeypatch):
    successes, failures = [], []
    monkeypatch.setattr(LibraryArchiveMenu, "_show_success", lambda _menu, title, text: successes.append((title, text)))
    monkeypatch.setattr(LibraryArchiveMenu, "_show_failure", lambda _menu, title, text: failures.append((title, text)))
    return successes, failures


def test_library_menu_exports_and_installs_a_dated_archive(qtbot, tmp_path, monkeypatch, feedback):
    successes, failures = feedback
    sender = _window(qtbot, tmp_path / "sender")
    sender_menu = sender.findChild(LibraryArchiveMenu, "library-menu")
    assert [action.text().replace("&", "").removesuffix("…") for action in sender_menu.actions()] == [
        "Export", "Import", "Share",
    ]
    export = sender_menu.actions()[0]
    base = sender.registry.get("led")
    local = replace(make_component_design("archive-test-led", "led", base), name="Archive test LED")
    changed_stock = replace(make_component_design("led", "led", base), width=200)
    sender.component_library.save(local)
    sender.component_library.save(changed_stock, update_stock=True)

    monkeypatch.setattr(library_archive, "export_file_stem", partial(export_file_stem, date=date(2026, 12, 14)))
    zip_file = tmp_path / "export_141226.zip"
    export_names = [tmp_path / "export", tmp_path / "export.zip", zip_file]

    def choose_export_name(_parent, _title, suggested, *_args, **_kwargs):
        assert Path(suggested).name == "simulab-library_141226.zip"
        return str(export_names.pop(0)), ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose_export_name)
    export.trigger()
    assert is_zipfile(zip_file)
    assert [title for title, _ in successes] == ["Library exported"]
    assert zip_file.name in successes[-1][1]

    archived = zip_file.read_bytes()
    confirmations = []

    def decline_replacement(_parent, _title, message, *_args):
        confirmations.append(message)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", decline_replacement)
    export.trigger()
    export.trigger()
    assert len(confirmations) == 2
    assert all(zip_file.name in message for message in confirmations)
    assert zip_file.read_bytes() == archived
    assert list(tmp_path.glob("*.zip")) == [zip_file]
    assert len(successes) == 1

    receiver = _window(qtbot, tmp_path / "receiver")
    receiver.place_component("led")
    project = deepcopy(receiver.project)
    placed_id = project["components"][0]["id"]
    before = receiver.scene.parts[placed_id]
    load = receiver.findChild(LibraryArchiveMenu, "library-menu").actions()[1]
    malformed = tmp_path / "malformed.zip"
    malformed.write_bytes(b"not an archive")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(malformed), ""))
    load.trigger()
    assert len(failures) == 1 and len(successes) == 1
    assert receiver.project == project and receiver.scene.parts[placed_id] is before

    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(zip_file), ""))
    load.trigger()
    assert [title for title, _ in successes] == ["Library exported", "Library imported"]
    assert receiver.component_library.designs[local.kind] == local
    assert receiver.library.tree.findItems(local.name, Qt.MatchFlag.MatchRecursive)
    assert receiver.project == project and receiver.dirty
    assert receiver.scene.parts[placed_id] is not before
    assert receiver.scene.parts[placed_id].definition["symbol"]["width"] == 200
    receiver.place_component(local.kind)
    assert receiver.project["components"][-1]["kind"] == local.kind


def test_library_share_submits_a_dated_zip_through_outlook(qtbot, tmp_path, monkeypatch, feedback):
    successes, failures = feedback
    sender = _window(qtbot, tmp_path / "sender")
    menu = sender.findChild(LibraryArchiveMenu, "library-menu")
    share = menu.actions()[2]
    local = make_component_design("archive-test-led", "led", sender.registry.get("led"))
    sender.component_library.save(local)

    monkeypatch.setattr(library_archive, "export_file_stem", partial(export_file_stem, date=date(2026, 12, 14)))
    open_dialog = QInputDialog.exec

    def enter_recipient(dialog):
        assert dialog.okButtonText() == "Send"
        assert "email address" in dialog.labelText()

        def submit():
            dialog.setTextValue("recipient@example.test")
            dialog.accept()

        QTimer.singleShot(0, submit)
        return open_dialog(dialog)

    monkeypatch.setattr(QInputDialog, "exec", enter_recipient)
    picker_requests = []

    def cancel_zip_picker(*_args, **_kwargs):
        picker_requests.append(True)
        return "", ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", cancel_zip_picker)
    submitted, archive_members = [], []
    allow_send = Event()

    def queue_attachment(recipient, attachment, *, subject, body):
        path = Path(attachment)
        with ZipFile(path) as archive:
            archive_members.extend(archive.namelist())
        submitted.append((recipient, path, subject, body))
        if not allow_send.wait(timeout=10):
            raise TimeoutError("Test transport did not receive permission to return.")

    monkeypatch.setattr(library_archive, "queue_outlook_attachment", queue_attachment)
    try:
        share.trigger()
        qtbot.waitUntil(lambda: len(submitted) == 1, timeout=5000)
        assert not successes and not failures
        recipient, path, subject, body = submitted[0]
        assert recipient == "recipient@example.test"
        assert path.name.endswith("_141226.zip")
        assert {"manifest.json", "components/archive-test-led.simulab-component.json"} <= set(archive_members)
        assert subject and body and not picker_requests
    finally:
        allow_send.set()
    qtbot.waitUntil(lambda: len(successes) == 1, timeout=5000)
    qtbot.waitUntil(lambda: menu._share_task is None, timeout=5000)
    assert successes[0][0] == "Library shared"
    assert "recipient@example.test" in successes[0][1] and not failures
    assert not path.exists()


def test_library_share_cancel_and_outlook_failure_report_no_success(qtbot, tmp_path, monkeypatch, feedback):
    successes, failures = feedback
    sender = _window(qtbot, tmp_path / "sender")
    menu = sender.findChild(LibraryArchiveMenu, "library-menu")
    share = menu.actions()[2]
    recipients = iter(("", "recipient@example.test"))
    monkeypatch.setattr(menu, "_recipient", lambda: next(recipients))
    attempts = []

    def fail_send(recipient, _attachment, **_message):
        attempts.append(recipient)
        raise OSError("Outlook is unavailable.")

    monkeypatch.setattr(library_archive, "queue_outlook_attachment", fail_send)
    share.trigger()
    assert menu._share_task is None and not attempts and not successes and not failures

    share.trigger()
    qtbot.waitUntil(lambda: len(failures) == 1, timeout=5000)
    qtbot.waitUntil(lambda: menu._share_task is None, timeout=5000)
    assert attempts == ["recipient@example.test"]
    assert not successes and "Outlook is unavailable" in failures[0][1]
