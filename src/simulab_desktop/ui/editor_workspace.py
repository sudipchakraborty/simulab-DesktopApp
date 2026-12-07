"""@brief Modeless native source editor window."""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import QDialog, QVBoxLayout, QWidget


class CodeEditorWindow(QDialog):
    """@brief Own the editor widget in a separate top-level window.
    @param editor Widget to display for the lifetime of the window.
    @param owner Application window that owns the editor window.
    """

    visibilityChanged = Signal(bool)

    def __init__(self, editor: QWidget, owner: QWidget):
        flags = Qt.WindowType.Window | Qt.WindowType.WindowMinMaxButtonsHint | Qt.WindowType.WindowCloseButtonHint
        super().__init__(owner, flags)
        self.setObjectName("code-editor-window")
        self.setWindowTitle("Code Editor")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(editor)
        area = owner.screen().availableGeometry()
        self.resize(min(860, area.width()), min(590, area.height()))
        self.move(area.center() - QPoint(self.width() // 2, self.height() // 2))

    def showEvent(self, event):
        super().showEvent(event)
        self.visibilityChanged.emit(True)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.visibilityChanged.emit(False)

    def show_editor(self):
        """@brief Open or restore this window and give focus to the editor."""
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()
