"""Verify native File commands and document ownership through the menu."""

from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import re

import pytest
from PySide6.QtCore import QPointF, QTimer, Qt
from PySide6.QtGui import QColor, QImage, QKeySequence, QPageLayout, QPageSize
from PySide6.QtPrintSupport import QPrinter, QPrintPreviewWidget
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QLabel, QLineEdit,
                               QMessageBox, QPushButton)

from simulab_desktop.core.documents import load_document, new_workspace, save_document
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.sheet_revisions import initialize_sheet_revisions
from simulab_desktop.core.sml_format import encode_sml
from simulab_desktop.paths import resource_path
from simulab_desktop.ui.main_window import MainWindow
from simulab_desktop.ui.theme import canvas_colors, canvas_theme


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


def test_workspace_canvas_png_preserves_the_visible_crop_on_white(desktop, tmp_path, monkeypatch):
    _, show = desktop
    window = show()
    artwork = QImage(40, 30, QImage.Format.Format_RGB32)
    artwork.fill(QColor("red"))
    window._place_schematic_image(artwork, QPointF(340, 290))
    item, = window.scene.images.values()
    center = item.sceneBoundingRect().center()
    window.view.resetTransform()
    window.view.scale(1.5, 1.5)
    window.view.centerOn(center)
    viewport = window.view.viewport()
    ratio = viewport.devicePixelRatioF()
    target = window.view.mapFromScene(center) * ratio
    destination = tmp_path / "canvas.png"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destination), "PNG (*.png)"))

    with canvas_theme("dark"):
        editor_colors = canvas_colors().copy()
        _action(_menu(window, "Workspace"), "Export canvas PNG").trigger()
        assert canvas_colors() == editor_colors

    image = QImage(str(destination))
    assert (image.width(), image.height()) == pytest.approx((viewport.width() * ratio, viewport.height() * ratio), abs=0.5)
    assert image.pixelColor(target) == QColor("red")
    assert any(image.pixelColor(x, y) == QColor("white") for x in range(10, 15) for y in range(10, 15))
    assert window.scene.selectedItems() == [item]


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


def _with_schematic_preview(window, action, qtbot, inspect):
    observed = []

    def inspect_active_dialog():
        dialog = QApplication.activeModalWidget()
        try:
            assert isinstance(dialog, QDialog) and dialog.parent() is window
            assert dialog.objectName() == "schematic-print-preview"
            assert dialog.windowTitle() == "Schematic Print Preview"
            preview = dialog.findChild(QPrintPreviewWidget)
            assert preview is not None
            qtbot.waitUntil(lambda: preview.pageCount() > 0)
            observed.append(preview.pageCount())
            inspect(dialog)
        finally:
            if dialog is not None and dialog.isVisible():
                dialog.close()

    timer = QTimer(window)
    timer.setSingleShot(True)
    timer.timeout.connect(inspect_active_dialog)
    timer.start(25)
    try:
        action.trigger()
    finally:
        timer.stop()
    assert observed == [1]


@pytest.mark.parametrize("command", ("Print Preview", "Print"))
def test_file_print_commands_open_maximized_preview_for_the_active_sheet(desktop, qtbot, monkeypatch, command):
    from simulab_desktop.ui import schematic_print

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

    orientations, errors = [], []
    paint_page = schematic_print._paint_page

    def record_orientation(printer, drawing, bounds):
        orientations.append(printer.pageLayout().orientation())
        paint_page(printer, drawing, bounds)

    def premature_print(*_args):
        pytest.fail("The printer dialog opened before Print was chosen in the preview.")

    def inspect_controls(dialog):
        controls = (Qt.WindowType.WindowMinimizeButtonHint | Qt.WindowType.WindowMaximizeButtonHint
                    | Qt.WindowType.WindowCloseButtonHint)
        assert dialog.windowFlags() & controls == controls
        assert dialog.isMaximized()

    monkeypatch.setattr(schematic_print, "_paint_page", record_orientation)
    monkeypatch.setattr(schematic_print, "QPrintDialog", premature_print)
    monkeypatch.setattr(schematic_print, "QFileDialog", premature_print)
    monkeypatch.setattr(window, "_error", errors.append)
    _with_schematic_preview(window, _action(_menu(window, "File"), command), qtbot, inspect_controls)

    assert errors == []
    assert orientations and set(orientations) == {QPageLayout.Orientation.Portrait}
    assert window.scene.sheet_id == "detail" and window.scene.selectedItems() == selected


@pytest.mark.parametrize("force_pdf", (False, True), ids=("default-printer", "pdf-fallback"))
@pytest.mark.parametrize("accept_print", (True, False), ids=("print", "cancel"))
def test_file_print_uses_the_chosen_device_and_only_runs_when_accepted(
    desktop, qtbot, tmp_path, monkeypatch, accept_print, force_pdf,
):
    from simulab_desktop.ui import schematic_print

    _, show = desktop
    window = show()
    file_menu = _menu(window, "File")
    _action(_action(file_menu, "Example").menu(), "Uno Blink").trigger()
    destination = tmp_path / "print-job.pdf"
    errors, prompts, printer_formats = [], [], []
    make_printer = schematic_print._printer

    def prepare_printer(scene, bounds):
        printer = make_printer(scene, bounds)
        if force_pdf:
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            assert printer.outputFormat() == QPrinter.OutputFormat.PdfFormat
        printer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
        printer.setPageOrientation(QPageLayout.Orientation.Portrait)
        printer_formats.append(printer.outputFormat())
        return printer

    decision = QDialog.DialogCode.Accepted if accept_print else QDialog.DialogCode.Rejected

    class ChooseLocalPdfPrinter:
        def __init__(self, printer, parent):
            assert parent.objectName() == "schematic-print-preview"
            assert parent.parent() is window
            self.printer = printer

        def setWindowTitle(self, title):
            prompts.append(title)

        def exec(self):
            self.printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            self.printer.setOutputFileName(str(destination))
            self.printer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
            self.printer.setPageOrientation(QPageLayout.Orientation.Portrait)
            return decision

    class ChoosePdfDestination(QFileDialog):
        def __init__(self, parent, title):
            assert parent.objectName() == "schematic-print-preview"
            assert parent.parent() is window
            super().__init__(parent, title)

        def exec(self):
            assert self.acceptMode() == QFileDialog.AcceptMode.AcceptSave
            assert self.defaultSuffix() == "pdf"
            prompts.append(self.windowTitle())
            return decision

        def selectedFiles(self):
            return [str(destination)]

    monkeypatch.setattr(schematic_print, "_printer", prepare_printer)
    monkeypatch.setattr(schematic_print, "QPrintDialog", ChooseLocalPdfPrinter)
    monkeypatch.setattr(schematic_print, "QFileDialog", ChoosePdfDestination)
    monkeypatch.setattr(window, "_error", errors.append)

    def submit_preview(dialog):
        assert prompts == [] and not destination.exists()
        submit = dialog.findChild(QPushButton, "schematic-print-submit")
        assert submit is not None
        assert submit.isVisible() and submit.isEnabled()
        qtbot.mouseClick(submit, Qt.MouseButton.LeftButton)
        assert dialog.isVisible() == (not accept_print)

    _with_schematic_preview(window, _action(file_menu, "Print"), qtbot, submit_preview)

    assert errors == [] and len(printer_formats) == 1
    expected_prompt = "Print Schematic to PDF" if printer_formats[0] == QPrinter.OutputFormat.PdfFormat else "Print Schematic"
    assert prompts == [expected_prompt]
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
    older = tmp_path / "older.SML"
    newest = tmp_path / "newest.sml"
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
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(newest.with_suffix("")), ""))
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


@pytest.mark.parametrize("problem", ["extension", "checksum", "workspace-schema", "missing-image"])
def test_file_open_refuses_invalid_workspace_before_replacing_unsaved_edits(desktop, tmp_path, monkeypatch, problem):
    registry, show = desktop
    current = tmp_path / "current.sml"
    candidate = tmp_path / "candidate.sml"
    save_document(current, _workspace(registry, "Current project"), registry)
    save_document(candidate, _workspace(registry, "Replacement project"), registry)
    if problem == "extension":
        candidate = candidate.rename(candidate.with_suffix(".json"))
    elif problem == "checksum":
        data = candidate.read_bytes()
        candidate.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    else:
        incompatible = _workspace(registry, "Future circuit")
        circuit = incompatible["circuit"]
        if problem == "workspace-schema":
            circuit["schemaVersion"] = "999.0.0"
        else:
            circuit["schemaVersion"] = "1.4.0"
            circuit["images"] = [{"id": "missing", "asset": f"images/{'0' * 64}.png", "width": 100, "height": 50,
                                  "position": {"x": 100, "y": 200}}]
        candidate.write_bytes(encode_sml(json.dumps(incompatible).encode("utf-8")))

    window = show()
    assert window.open_path(current, confirm=False)
    window.place_component("resistor")
    window._autosave()
    document = deepcopy(window.document)
    recovery = window.data_dir / "recovery.simulab.json"
    recovery_data = recovery.read_bytes()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(candidate), ""))
    monkeypatch.setattr(window, "_confirm_replace", lambda: pytest.fail("Invalid input asked to replace the workspace"))

    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(str(args[2])))
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(str(args[2])))
    _action(_menu(window, "File"), "Open").trigger()

    assert window.document == document and window.file_path == current and window.dirty
    assert recovery.read_bytes() == recovery_data
    notice = " ".join([window.statusBar().currentMessage(), *errors]).casefold()
    expected = {"extension": ".sml", "checksum": "checksum", "workspace-schema": "schema", "missing-image": "image"}
    assert expected[problem] in notice


def test_opening_current_workspace_after_save_reads_the_new_revision(desktop, tmp_path, monkeypatch):
    registry, show = desktop
    path = tmp_path / "current.sml"
    save_document(path, _workspace(registry, "Current project"), registry)
    window = show()
    assert window.open_path(path, confirm=False)
    window.place_component("resistor")
    expected = deepcopy(window.document)
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Save)

    assert window.open_path(path)
    assert window.project == expected["circuit"] and not window.dirty
    assert load_document(path, registry)["circuit"] == expected["circuit"]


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

    typed_name = tmp_path / "saved-copy.json"
    destination = typed_name.with_suffix(".sml")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(typed_name), ""))
    _action(file_menu, "Save").trigger()
    assert load_document(destination, registry)["circuit"] == expected_circuit
    assert source.read_bytes() == original
    assert not typed_name.exists()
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
