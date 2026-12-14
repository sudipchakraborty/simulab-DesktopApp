"""@brief Connect portable library archives to native desktop commands."""

from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QStandardPaths, QThreadPool, Qt, Signal
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMenu, QMessageBox

from ..core.export_names import export_file_stem
from ..services.outlook_mail import normalize_recipient, queue_outlook_attachment
from ..services.tasks import BackgroundTask

_ZIP_FILTER = "SimuLab library ZIP (*.zip)"


def _contents(result):
    counts = ((result.components, "component"), (result.footprints, "footprint"),
              (result.assignments, "assignment"))
    return ", ".join(f"{count} {label if count == 1 else label + 's'}" for count, label in counts)


class LibraryArchiveMenu(QMenu):
    """@brief Export, install, or email a library archive from the desktop menu.
    @param parent Window owning the menus and file dialogs.
    @param library Host-owned component library whose registry backs the current canvas.
    @param data_directory Application directory containing the related footprint stores.
    @param notify Callback for a completed library operation.
    @param show_error Callback for a failed file operation.
    """

    imported = Signal(object)

    def __init__(self, parent, library, data_directory, *, notify, show_error):
        super().__init__("&Library", parent)
        self.setObjectName("library-menu")
        self._library = library
        self._data_directory = Path(data_directory)
        self._notify = notify
        self._show_error = show_error
        self._share_task = None
        self.addAction("&Export…", self._save_archive).setObjectName("exportLibraryArchive")
        self.addAction("&Import…", self._load_archive).setObjectName("importLibraryArchive")
        self._share_action = self.addAction("&Share…", self._share_archive)
        self._share_action.setObjectName("shareLibraryArchive")

    def _documents(self):
        documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        return Path(documents) if documents else self._data_directory

    def _transfer(self, operation, path):
        # The imported designs register on the same thread as the active canvas.
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return operation(path, self._library, self._data_directory)
        finally:
            QApplication.restoreOverrideCursor()

    def _show_message(self, icon, title, message):
        box = QMessageBox(icon, title, message, QMessageBox.StandardButton.Ok, self.parentWidget())
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.exec()
        box.deleteLater()

    def _show_success(self, title, message):
        self._notify(title)
        self._show_message(QMessageBox.Icon.Information, title, message)

    def _show_failure(self, title, message):
        self._show_error(f"{title}. {' '.join(message.splitlines())}")
        self._show_message(QMessageBox.Icon.Warning, title, message)

    def _save_archive(self):
        from ..library_archive import export_library_archive

        suffix = "_" + export_file_stem("", "{ddmmyy}")
        suggestion = self._documents() / f"simulab-library{suffix}.zip"
        chosen, _ = QFileDialog.getSaveFileName(self.parentWidget(), "Export SimuLab library", str(suggestion),
                                               _ZIP_FILTER, options=QFileDialog.Option.DontConfirmOverwrite)
        if not chosen:
            return
        selected = Path(chosen)
        has_zip_extension = selected.suffix.casefold() == ".zip"
        stem = selected.stem if has_zip_extension else selected.name
        extension = selected.suffix if has_zip_extension else ".zip"
        if not stem.endswith(suffix):
            stem += suffix
        destination = selected.with_name(stem + extension)
        if destination.exists() and QMessageBox.question(
            self.parentWidget(), "Replace library ZIP?", f"Replace {destination.name}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            result = self._transfer(export_library_archive, destination)
        except (OSError, ValueError) as error:
            self._show_failure("Library export failed", str(error))
            return
        self._show_success("Library exported", f"Exported {_contents(result)}.\n\nSaved to {destination}")

    def _load_archive(self):
        from ..library_archive import import_library_archive

        chosen, _ = QFileDialog.getOpenFileName(self.parentWidget(), "Import SimuLab library",
                                                str(self._documents()), _ZIP_FILTER)
        if not chosen:
            return
        try:
            result = self._transfer(import_library_archive, Path(chosen))
        except (OSError, ValueError) as error:
            self._show_failure("Library import failed", str(error))
            return
        self.imported.emit(result.component_kinds)
        skipped = f" {result.skipped} already present." if result.skipped else ""
        self._show_success("Library imported", f"Imported {_contents(result)}.{skipped}\n\n"
                           "The library is available in this SimuLab profile.")

    def _recipient(self) -> str:
        dialog = QInputDialog(self.parentWidget())
        dialog.setWindowTitle("Share SimuLab library by email")
        dialog.setLabelText("Recipient email address\nUses your default account in classic Outlook.")
        dialog.setOkButtonText("Send")
        try:
            while dialog.exec() == QDialog.DialogCode.Accepted:
                try:
                    return normalize_recipient(dialog.textValue())
                except ValueError as error:
                    self._show_failure("Check the recipient address", str(error))
            return ""
        finally:
            dialog.deleteLater()

    def _share_archive(self):
        from ..library_archive import export_library_archive

        if self._share_task is not None or not (recipient := self._recipient()):
            return
        temporary = None
        try:
            temporary = TemporaryDirectory(prefix="simulab-library-email-", ignore_cleanup_errors=True)
            date = export_file_stem("", "{ddmmyy}")
            archive = Path(temporary.name) / f"simulab-library_{date}.zip"
            self._transfer(export_library_archive, archive)
        except (OSError, ValueError) as error:
            if temporary is not None:
                temporary.cleanup()
            self._show_failure("Library share failed", f"Could not prepare the library ZIP. {error}")
            return

        def send(_progress):
            try:
                queue_outlook_attachment(recipient, archive, subject="SimuLab library",
                                         body="Import the attached ZIP from Library → Import in SimuLab Desktop.")
                return recipient
            finally:
                temporary.cleanup()

        task = BackgroundTask(send)
        task.signals.result.connect(self._share_sent, Qt.ConnectionType.QueuedConnection)
        task.signals.error.connect(self._share_failed, Qt.ConnectionType.QueuedConnection)
        task.signals.finished.connect(self._share_finished, Qt.ConnectionType.QueuedConnection)
        self._share_task = task
        self._share_action.setEnabled(False)
        self._notify(f"Sending the library ZIP to {recipient}…")
        QThreadPool.globalInstance().start(task)

    def _share_sent(self, recipient):
        self._show_success("Library shared", f"Outlook accepted the library ZIP for sending to {recipient}.\n\n"
                           "Check Outlook's Outbox or Sent Items for its status.")

    def _share_failed(self, message):
        self._show_failure("Library share failed", message)

    def _share_finished(self):
        self._share_task = None
        self._share_action.setEnabled(True)
