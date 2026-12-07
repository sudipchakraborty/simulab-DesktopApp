"""@brief Native entry point for the internal editor and external project handoff."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QMenu, QMessageBox

from ..services.external_editor import EDITOR_LABELS, EditorKind, export_editor_project, find_editor, launch_editor


class EditorMenu(QMenu):
    """@brief Open the existing editor or hand off a copy of its live source.
    @param parent Owning workspace window.
    @param show_internal Callback that opens and focuses the internal editor.
    @param current_source Callback returning the active source files and compiler profile.
    @param notify Callback for status and copy destination messages.
    """

    def __init__(self, parent, *, show_internal, current_source, notify):
        super().__init__("E&ditor", parent)
        self.setObjectName("editor-menu")
        self.setToolTipsVisible(True)
        self._current_source = current_source
        self._notify = notify
        self._manual_programs: dict[EditorKind, Path] = {}
        self._destination = Path.home()
        self.addAction("Internal Code Editor", show_internal)
        for kind, label in EDITOR_LABELS.items():
            action = self.addAction(f"Open in {label}…", lambda _checked=False, editor=kind: self._open_external(editor))
            dependency = ". Use VS Code with the PlatformIO IDE extension" if kind == "platformio" else ""
            action.setToolTip("Open a local copy of the current source" + dependency + ".")

    def _open_external(self, editor: EditorKind):
        label = EDITOR_LABELS[editor]
        parent = self.parentWidget()
        executable = self._manual_programs.get(editor) or find_editor(editor)
        if executable is None:
            app = "VS Code for PlatformIO" if editor == "platformio" else label
            file_filter = "Applications (*.exe)" if os.name == "nt" else "All files (*)"
            program, _ = QFileDialog.getOpenFileName(parent, f"Locate {app}", str(Path.home()), file_filter)
            if not program:
                return
            executable = Path(program)
        destination = QFileDialog.getExistingDirectory(parent, f"Choose where to save the {label} project copy", str(self._destination))
        if not destination:
            return
        files, board = self._current_source()
        project = None
        try:
            project = export_editor_project(destination, editor, files, board)
            launch_editor(executable, project)
        except (OSError, ValueError) as error:
            location = f"\n\nProject copy saved to {project.directory}" if project else ""
            QMessageBox.warning(parent, f"Could not open {label}", f"{error}{location}")
            return
        self._manual_programs[editor] = executable
        self._destination = Path(destination)
        self._notify(f"Sent a source copy to {label}. Saved to {project.directory}")
