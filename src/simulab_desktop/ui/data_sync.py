"""@brief Native sync preferences and serialized background work for a desktop profile."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEventLoop, QObject, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QFormLayout, QLabel, QLineEdit, QProgressDialog,
                               QPushButton, QWidget)

from ..services.data_sync import DataSync, SyncConfig, repository_allowed
from .interval_picker import IntervalPicker


class SyncFields(QWidget):
    """@brief Edit the data repository and frequency without starting a connection until OK.
    @param controller Live status and last accepted preferences.
    """

    validity_changed = Signal()

    def __init__(self, controller):
        super().__init__()
        config = controller.config
        form = QFormLayout(self)
        self.enabled = QCheckBox("Sync designs across devices")
        self.enabled.setObjectName("syncEnabled")
        self.enabled.setChecked(config.enabled)
        form.addRow(self.enabled)
        self.repository = QLineEdit(config.remote)
        self.repository.setObjectName("syncRepository")
        self.repository.setPlaceholderText("https://github.com/owner/private-repo.git")
        self.repository.setClearButtonEnabled(True)
        form.addRow("Private repository", self.repository)
        self.interval = IntervalPicker(config.seconds)
        self.interval.setObjectName("syncIntervalSeconds")
        form.addRow("Check for uploads", self.interval)
        self.warning = QLabel("Enter an HTTPS GitHub URL without credentials or choose a local bare repository.")
        self.warning.setWordWrap(True)
        form.addRow(self.warning)
        info = QLabel(
            "Use the same private repository on each device. Git uses your saved sign-in. "
            "SimuLab downloads changes at startup and uploads saved work at the selected interval and on exit.\n\n"
            "Includes workspace files and sketch source, recovery drafts, components, footprints, "
            "boards and 3D projects. Device settings, camera inputs and compiler files stay local.\n\n"
            "If both devices edit a file, both versions are kept in Sync conflicts. "
            "The repository version opens on restart."
        )
        info.setWordWrap(True)
        form.addRow(info)
        last = QLabel(controller.status)
        last.setWordWrap(True)
        last.setTextFormat(Qt.TextFormat.PlainText)
        controller.reported.connect(last.setText)
        form.addRow("Last check", last)
        for label, folder in (("Open design folder", controller.root),
                              ("Open conflict copies", controller.root / "Sync conflicts")):
            button = QPushButton(label)
            button.setAutoDefault(False)
            button.setEnabled(folder.is_dir())
            button.clicked.connect(lambda _checked=False, path=folder: QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))))
            form.addRow(button)
        self.enabled.toggled.connect(self._refresh)
        self.repository.textChanged.connect(self._refresh)
        self._refresh()

    def _refresh(self):
        self.repository.setEnabled(self.enabled.isChecked())
        self.interval.setEnabled(self.enabled.isChecked())
        self.warning.setVisible(not self.is_valid())
        self.validity_changed.emit()

    def is_valid(self) -> bool:
        """@return Whether the enabled configuration has a supported repository."""
        return not self.enabled.isChecked() or repository_allowed(self.repository.text().strip())

    def preferences(self) -> SyncConfig:
        """@return Device settings, excluding credentials even for a disabled draft."""
        remote = self.repository.text().strip()
        return SyncConfig(remote if repository_allowed(remote) else "", self.interval.currentData(), self.enabled.isChecked())


class SyncController(QObject):
    """@brief Keep one sync pass in flight and flush the final saved state before closing.
    @param root Profile directory.
    @param config Local connection and timer settings.
    @param parent Owning main window.
    @param factory Service factory receiving a profile and a repository.
    """

    reported = Signal(str)

    def __init__(self, root: Path, config: SyncConfig, parent, *, factory=DataSync):
        super().__init__(parent)
        self.root = root
        self.config = config
        self.factory = factory
        self.service = None
        self.status = "Sync is off."
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._schedule)
        self.poll = QTimer(self)
        self.poll.timeout.connect(self._collect)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Design sync")
        self.job = None
        self.last = None
        self.force = False
        self.closed = False

    def _report(self, text):
        self.status = text
        self.reported.emit(text)
        try:
            folder = self.root / ".sync"
            folder.mkdir(parents=True, exist_ok=True)
            with (folder / "history.log").open("a", encoding="utf-8") as stream:
                stream.write(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {text}\n")
        except OSError:
            pass

    def start(self, saved_path=None, *, startup=True) -> None:
        """@brief Apply startup downloads before editors load and start the upload timer.
        @param saved_path Optional last saved workspace to register on this device.
        """
        if not self.config.enabled:
            return
        try:
            self.service = self.factory(self.root, self.config.remote)
            if saved_path is not None and saved_path.is_absolute() and saved_path.is_file():
                self.track(saved_path)
            self.request(startup=startup, force=True)
            if startup:
                self._wait("Checking for changes on your other devices…")
            self.timer.start(self.config.seconds * 1000)
        except (OSError, ValueError, RuntimeError) as error:
            self._report(f"Git sync could not start. {error}")

    def configure(self, config: SyncConfig, saved_path=None) -> None:
        """@brief Switch the active repository or interval after preferences are persisted."""
        if self.config == config:
            return
        self.timer.stop()
        self._wait("Finishing the current sync…")
        self.config, self.service = config, None
        if config.enabled:
            self.start(saved_path, startup=False)
        else:
            self._report("Sync is off.")

    def track(self, path: Path) -> None:
        """@brief Add a saved SML to this device's sync set without interrupting a save."""
        if self.service is not None:
            try:
                self.service.files.track(path)
            except (OSError, ValueError, RuntimeError) as error:
                self._report(f"Git sync could not register this workspace. {error}")

    def request(self, *, startup=False, force=False) -> None:
        """@brief Start one background check, coalescing timer ticks during slow transfers."""
        if self.job is None and self.service is not None and not self.closed:
            self.force = force
            self.job = self.pool.submit(self.service.run, startup=startup, force=force)
            self.poll.start(60)

    def _schedule(self):
        # Let GUI saves due on the same timer tick publish their files first.
        QTimer.singleShot(0, self, self.request)

    def _collect(self):
        if self.job is None or not self.job.done():
            return
        self.poll.stop()
        job, self.job = self.job, None
        try:
            self.last = job.result()
        except Exception as error:
            self.last = None
            message = f"Git sync incomplete. Local work is safe and will retry. {error}"
            if self.force or message != self.status:
                self._report(message)
        else:
            if self.last.checked:
                message = self.last.summary()
                if self.last.conflicts:
                    message += " " + ", ".join(self.last.conflicts[:4])
                if self.force or message != self.status or self.last.uploaded or self.last.downloaded:
                    self._report(message)

    def _wait(self, message):
        if self.job is None:
            return
        progress = QProgressDialog(message, "", 0, 0, self.parent())
        progress.setWindowTitle("SimuLab Desktop · Git sync")
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setCancelButton(None)
        progress.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        progress.setMinimumDuration(450)
        progress.setValue(0)
        loop = QEventLoop()
        tick = QTimer()
        tick.timeout.connect(lambda: loop.quit() if self.job is None else None)
        tick.start(30)
        if self.job is not None:
            loop.exec()
        tick.stop()
        progress.close()
        progress.deleteLater()

    def finish(self) -> None:
        """@brief Drain in-flight work then check changes saved after its snapshot."""
        if self.closed:
            return
        self.timer.stop()
        self._wait("Finishing the current sync…")
        self.request()
        self._wait("Uploading the last design changes…")
        self.closed = True
        self.pool.shutdown(wait=True)
