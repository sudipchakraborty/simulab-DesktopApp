"""Verify native File commands and document ownership through the menu."""

from datetime import date
import json
from pathlib import Path
import re

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QKeySequence, QPageLayout, QPageSize
from PySide6.QtPrintSupport import QPrinter, QPrintPreviewDialog, QPrintPreviewWidget
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFileDialog, QLabel, QLineEdit, QMessageBox

from simulab_desktop.core.documents import load_document, new_workspace, save_document
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.sheet_revisions import initialize_sheet_revisions
from simulab_desktop.paths import resource_path
from simulab_desktop.ui.main_window import MainWindow


@pytest.fixture
def desktop(qtbot, tmp_path):
    registry = create_registry()

    def show(*, restore=False):
        window = MainWindow(registry, data_dir=tmp_path / "app-data", restore=restore)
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
        "New", "Open", "Import", "Recent", "Example", "Save", "Save As", "Export", "Print Preview", "Print", "Exit",
    ]
    assert all(action.isEnabled() for action in commands)
    assert _action(file_menu, "Recent").menu() is not None
    assert _action(file_menu, "Example").menu() is not None
    for name, shortcut in (
        ("New", QKeySequence.StandardKey.New),
        ("Open", QKeySequence.StandardKey.Open),
        ("Save", QKeySequence.StandardKey.Save),
        ("Save As", QKeySequence.StandardKey.SaveAs),
        ("Print", QKeySequence.StandardKey.Print),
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


@pytest.mark.parametrize(("format_name", "suffix", "signature"), [
    ("PDF", ".pdf", b"%PDF-"), ("PNG", ".png", b"\x89PNG\r\n\x1a\n"), ("JPEG", ".jpg", b"\xff\xd8"),
])
def test_file_export_uses_the_selected_format_and_renamed_destination(desktop, tmp_path, monkeypatch,
                                                                  format_name, suffix, signature):
    _, show = desktop
    window = show()
    window.project["name"] = "Bench Supply"
    window.place_component("led")
    destination = tmp_path / f"Final schematic{suffix}"

    def choose(_owner, _title, proposed, file_filter):
        assert Path(proposed).name == f"Bench Supply_{date.today():%d%m%y}{suffix}"
        assert f"*{suffix}" in file_filter
        edited = destination.with_suffix("") if format_name == "PNG" else destination
        return str(edited), file_filter

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    export_menu = _action(_menu(window, "File"), "Export").menu()
    _action(export_menu, format_name).trigger()
    assert destination.read_bytes().startswith(signature)
    assert window.dirty and window.file_path is None


def test_export_filename_setting_survives_reopening_and_prefills_the_save_dialog(desktop, monkeypatch):
    _, show = desktop
    window = show()

    def configure(dialog):
        preset = dialog.findChild(QComboBox, "exportNamePreset")
        preset.setCurrentIndex(preset.findData("custom"))
        pattern = dialog.findChild(QLineEdit, "exportNamePattern")
        ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        pattern.setText("{unknown}")
        assert not ok.isEnabled()
        pattern.setText("{yyyymmdd}-{project}-review")
        assert ok.isEnabled()
        assert dialog.findChild(QLabel, "exportNamePreview").text() == (
            f"{date.today():%Y%m%d}-{window.project['name']}-review.pdf"
        )
        return QDialog.DialogCode.Accepted

    with monkeypatch.context() as settings:
        settings.setattr(QDialog, "exec", configure)
        _action(_menu(window, "Edit"), "Global parameters").trigger()
    assert window.close()

    reopened = show(restore=True)
    reopened.project["name"] = "Relay Check"

    def cancel(_owner, _title, proposed, _filter):
        assert Path(proposed).name == f"{date.today():%Y%m%d}-Relay Check-review.png"
        return "", ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", cancel)
    assert reopened.export_schematic("png") is False


def test_file_print_preview_paints_one_page_for_the_active_sheet(desktop, qtbot, monkeypatch):
    _, show = desktop
    window = show()
    window.commit_project({**window.project, "sheets": [
        {"id": "overview", "name": "Overview", "width": 1600, "height": 1000},
        {"id": "detail", "name": "Detail", "width": 1000, "height": 1600},
    ]})
    window._show_sheet("detail")
    window.place_component("led", 100, 100)
    selected = window.scene.selectedItems()
    assert selected

    pages, orientations, errors = [], [], []
    run_preview = QPrintPreviewDialog.exec

    def inspect_preview(dialog):
        assert dialog.parent() is window
        dialog.paintRequested.connect(lambda printer: orientations.append(printer.pageLayout().orientation()))

        def count_pages():
            try:
                widget = dialog.findChild(QPrintPreviewWidget)
                qtbot.waitUntil(lambda: widget.pageCount() > 0)
                pages.append(widget.pageCount())
            finally:
                dialog.reject()

        QTimer.singleShot(25, count_pages)
        return run_preview(dialog)

    monkeypatch.setattr(QPrintPreviewDialog, "exec", inspect_preview)
    monkeypatch.setattr(window, "_error", errors.append)
    _action(_menu(window, "File"), "Print Preview").trigger()

    assert errors == []
    assert pages == [1]
    assert orientations and set(orientations) == {QPageLayout.Orientation.Portrait}
    assert window.scene.sheet_id == "detail" and window.scene.selectedItems() == selected


@pytest.mark.parametrize("accept_print", [True, False], ids=["print", "cancel"])
def test_file_print_uses_the_chosen_device_and_only_runs_when_accepted(desktop, tmp_path, monkeypatch, accept_print):
    from simulab_desktop.ui import schematic_print

    _, show = desktop
    window = show()
    file_menu = _menu(window, "File")
    _action(_action(file_menu, "Example").menu(), "Uno Blink").trigger()
    destination = tmp_path / "print-job.pdf"
    errors, prompts = [], []

    class ChooseLocalPdfPrinter:
        def __init__(self, printer, parent):
            assert parent is window
            self.printer = printer

        def setWindowTitle(self, title):
            prompts.append(title)

        def exec(self):
            self.printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            self.printer.setOutputFileName(str(destination))
            self.printer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
            self.printer.setPageOrientation(QPageLayout.Orientation.Portrait)
            return QDialog.DialogCode.Accepted if accept_print else QDialog.DialogCode.Rejected

    monkeypatch.setattr(schematic_print, "QPrintDialog", ChooseLocalPdfPrinter)
    monkeypatch.setattr(window, "_error", errors.append)
    _action(file_menu, "Print").trigger()

    assert errors == [] and len(prompts) == 1
    if accept_print:
        pdf = destination.read_bytes()
        assert pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF")
        assert len(re.findall(rb"/Type\s*/Page\b", pdf)) == 1
        box = re.search(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]", pdf)
        assert box is not None
        assert tuple(map(float, box.groups())) == pytest.approx((595.28, 841.89), abs=0.8)
    else:
        assert not destination.exists()
    assert window.file_path is None and window.dirty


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
    expected_circuit = initialize_sheet_revisions(document["circuit"])
    assert window.project == expected_circuit
    assert window.file_path is None and window.dirty
    assert not _recent_entries(file_menu)
    if native:
        assert window.document["files"] == document["files"]

    destination = tmp_path / "saved-copy.simulab.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(destination), ""))
    _action(file_menu, "Save").trigger()
    assert load_document(destination, registry)["circuit"] == expected_circuit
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
    assert window.project == initialize_sheet_revisions(bundled["circuit"])
    assert window.file_path is None and window.dirty
    assert not _recent_entries(file_menu)
