"""@brief Standalone authoring window for the workspace's current footprint draft."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout


class FootprintDrawingDialog(QDialog):
    """@brief Present the existing footprint editor in its own modeless window.
    @param pane Shared model footprint editor, including the active file and undo history.
    @param parent Optional main window owning this dialog.
    """

    def __init__(self, pane, parent=None):
        super().__init__(parent)
        self.pane = pane
        self.setObjectName("footprintDrawingDialog")
        self.setWindowTitle("Edit Footprint Drawing")
        self.setWindowFlag(Qt.WindowType.WindowMinMaxButtonsHint)
        self.setWindowModality(Qt.WindowModality.NonModal)
        available = self.screen().availableGeometry()
        self.resize(min(1120, available.width() - 24), min(740, available.height() - 36))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 8)
        layout.addWidget(pane, 1)
        footer = QHBoxLayout()
        saving = QLabel("Saving footprint…")
        saving.setObjectName("footprintDrawingStatus")
        saving.hide()
        pane.saving_changed.connect(saving.setVisible)
        footer.addWidget(saving)
        footer.addStretch(1)
        close_button = QPushButton("Close")
        close_button.setObjectName("footprintDrawingClose")
        close_button.setAutoDefault(False)
        close_button.clicked.connect(self.close)
        pane.saving_changed.connect(close_button.setDisabled)
        pane.drawing_close_ready.connect(self.close)
        pane.drawing_close_requested.connect(self.close)
        footer.addWidget(close_button)
        layout.addLayout(footer)
        save = QShortcut(QKeySequence.StandardKey.Save, self)
        save.activated.connect(self._save_drawing)

    def open_editor(self) -> None:
        """@brief Restore or show the active footprint draft and focus its canvas."""
        self.pane.set_drawing_mode(True)
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()
        self.pane.focus_drawing()

    def reject(self) -> None:
        """@brief Route Escape through the window's draft checks."""
        self.close()

    def _finish_active_input(self):
        focus = self.focusWidget()
        if focus is not None:
            focus.clearFocus()
        return focus

    def _save_drawing(self) -> None:
        focus = self._finish_active_input()
        self.pane.save_drawing()
        if focus is not None:
            focus.setFocus()

    def closeEvent(self, event) -> None:
        """@brief Return the footprint pane only when its draft can close."""
        focus = self._finish_active_input()
        if not self.pane.confirm_leave(closing=True):
            if focus is not None:
                focus.setFocus()
            event.ignore()
            return
        self.pane.set_drawing_mode(False)
        event.accept()
        super().reject()
