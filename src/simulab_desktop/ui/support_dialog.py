"""@brief Native support report form with a local, asynchronous submit action."""

from pathlib import Path

from PySide6.QtCore import QThreadPool, Qt
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from ..core.support_reports import save_support_report
from ..services.tasks import BackgroundTask
from .value_entry import bind_enter_commit


class SupportDialog(QDialog):
    """@brief Collect a report and write its bundle to an injected local destination."""

    def __init__(self, directory, version, parent=None):
        super().__init__(parent)
        self.setObjectName("support-report-dialog")
        self.setWindowTitle("Support report")
        self.resize(570, 480)
        self.directory = Path(directory)
        self.version = version
        self._task = None

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Submit saves a support bundle on this computer."))
        fields = QFormLayout()
        self.subject = QLineEdit()
        self.subject.setObjectName("support-subject")
        self.subject.setMaxLength(160)
        self.description = QPlainTextEdit()
        self.description.setObjectName("support-description")
        self.description.setPlaceholderText("Describe the issue and how to reproduce it.")
        bind_enter_commit(self.subject, self.description.setFocus)
        fields.addRow("Subject", self.subject)
        fields.addRow("Details", self.description)
        layout.addLayout(fields, 2)
        layout.addWidget(QLabel("Attachments"))
        self.attachments = QListWidget()
        self.attachments.setObjectName("support-attachments")
        self.attachments.currentRowChanged.connect(self._update_controls)
        layout.addWidget(self.attachments, 1)

        controls = QHBoxLayout()
        self.add_file = QPushButton("Add file…")
        self.add_file.setObjectName("support-add-file")
        self.add_file.clicked.connect(self._choose_files)
        controls.addWidget(self.add_file)
        self.remove_file = QPushButton("Remove")
        self.remove_file.clicked.connect(self._remove_file)
        controls.addWidget(self.remove_file)
        controls.addStretch()
        self.submit = QPushButton("Submit")
        self.submit.setObjectName("support-submit")
        self.submit.clicked.connect(self._save)
        controls.addWidget(self.submit)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.reject)
        controls.addWidget(self.close_button)
        layout.addLayout(controls)
        self.status = QLabel()
        self.status.setObjectName("support-status")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.subject.textChanged.connect(self._update_controls)
        self._update_controls()

    def _paths(self):
        return [self.attachments.item(index).data(Qt.ItemDataRole.UserRole)
                for index in range(self.attachments.count())]

    def _choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add files to support report")
        existing = set(self._paths())
        for value in paths:
            if value in existing:
                continue
            path = Path(value)
            item = QListWidgetItem(path.name)
            item.setData(Qt.ItemDataRole.UserRole, value)
            item.setToolTip(value)
            self.attachments.addItem(item)
            existing.add(value)
        if paths:
            self.attachments.setCurrentRow(self.attachments.count() - 1)

    def _remove_file(self):
        self.attachments.takeItem(self.attachments.currentRow())

    def _update_controls(self, *_args):
        idle = self._task is None
        for control in (self.subject, self.description, self.attachments, self.add_file, self.close_button):
            control.setEnabled(idle)
        self.remove_file.setEnabled(idle and self.attachments.currentRow() >= 0)
        self.submit.setEnabled(idle and bool(self.subject.text().strip()))

    def _save(self):
        destination, version = self.directory, self.version
        subject, details, files = self.subject.text(), self.description.toPlainText(), self._paths()
        task = BackgroundTask(lambda _progress: save_support_report(
            destination, subject=subject, description=details, attachments=files, app_version=version))
        self._task = task
        task.signals.result.connect(self._saved)
        task.signals.error.connect(self._failed)
        task.signals.finished.connect(self._finished)
        self.status.setText("Saving report…")
        self._update_controls()
        QThreadPool.globalInstance().start(task)

    def _saved(self, path):
        self.status.setText(f"Report saved at {path}")

    def _failed(self, message):
        self.status.setText(f"Could not save the report. {message}")

    def _finished(self):
        self._task = None
        self._update_controls()

    def reject(self):
        if self._task is None:
            super().reject()
