"""@brief Native startup update check with a normal, cancelable application close."""

from __future__ import annotations

import os
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from ..services.software_updates import Release, SoftwareUpdates, UpdateError, launch_update


def _check(service, results):
    # A slow credential/network check must not delay shutdown or access deleted Qt objects.
    try:
        results.put(service.check())
    except (UpdateError, OSError) as error:
        results.put(error)


class SoftwareUpdateController:
    """@brief Own one startup check and an optional, explicitly accepted installer handoff.
    @param window Native main window, whose close method saves and synchronizes work.
    @param profile Writable device-local profile for update history.
    @param data_dir Original profile override, retained on restart.
    @param plugins Original trusted plugin paths, retained on restart.
    @param service Optional injected version checker.
    """

    def __init__(self, window, profile: Path, data_dir=None, plugins=(), *, service=None):
        self.window = window
        self.service = service or SoftwareUpdates.desktop(profile)
        self.restart_args = ["--data-dir", str(profile)] if data_dir else []
        for plugin in plugins:
            self.restart_args.extend(("--plugin", str(Path(plugin).absolute())))
        self.pending: Release | None = None
        self.results = SimpleQueue()
        self.timer = QTimer(window)
        self.timer.timeout.connect(self._poll)

    def start(self) -> None:
        """@brief Check in the background once the main window is shown."""
        previous = os.environ.pop("SIMULAB_UPDATE_RESULT", "")
        if previous:
            if previous == "installed":
                self.window.output.append(f"Updated SimuLab Desktop to {self.service.current}.")
            else:
                QMessageBox.warning(self.window, "Software update failed", previous)
            return
        Thread(target=_check, args=(self.service, self.results), daemon=True, name="Desktop version").start()
        self.timer.start(200)

    def _poll(self):
        if self.window._closing or not self.window.isVisible():
            self.timer.stop()
            return
        if QApplication.activeModalWidget() is not None:
            return
        try:
            result = self.results.get_nowait()
        except Empty:
            return
        self.timer.stop()
        if isinstance(result, Exception):
            self.window.output.append(f"Software update check: {result}")
        elif result:
            self._offer(result)

    def _offer(self, release: Release):
        prompt = QMessageBox(self.window)
        prompt.setWindowTitle("SimuLab Desktop update")
        if self.service.frozen and self.service.checkout is None:
            prompt.setText(f"SimuLab Desktop {release.version} is available.")
            prompt.setInformativeText("This standalone copy needs a new application folder. "
                                      "Build the release with Build-Desktop.ps1 in the Desktop source checkout, "
                                      "then replace the complete SimuLabDesktop folder.")
            now = None
        else:
            prompt.setText(f"Update SimuLab Desktop from {self.service.current} to {release.version}?")
            action = ("rebuilds the application folder and keeps the previous folder in dist"
                      if self.service.frozen else "installs the new version")
            prompt.setInformativeText(f"Update now closes the app, {action}, then restarts. "
                                      "This can take several minutes. Choose Later to be reminded at the next launch.")
            now = prompt.addButton("Update now", QMessageBox.ButtonRole.AcceptRole)
        later = prompt.addButton("Later", QMessageBox.ButtonRole.RejectRole)
        prompt.setDefaultButton(later)
        prompt.exec()
        if now is None or prompt.clickedButton() is not now:
            decision = "later"
        elif self.window.close():
            self.pending = release
            decision = "accepted"
        else:
            decision = "canceled"
        try:
            self.service.record(release, decision)
        except OSError as error:
            self.window.output.append(f"Could not log the update decision: {error}")

    def finish(self) -> None:
        """@brief Start the approved update once, after QApplication.exec returns."""
        if self.pending:
            release, self.pending = self.pending, None
            try:
                launch_update(self.service.profile, release, self.restart_args)
            except (OSError, UpdateError) as error:
                QMessageBox.warning(None, "Software update failed", f"Could not start the installer. {error}")
