"""@brief Coordinate a native KiCad editor with an explicit, retryable import."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout

from ..services.kicad_roundtrip import launch_kicad_project


class KiCadEditDialog(QDialog):
    """@brief Keep the host draft intact until the staged KiCad file can be read.
    @param session Staged project and project-local asset being edited.
    @param toolchain Installed KiCad toolchain, used to locate the KiCad Manager.
    @param read_changes Host function that reads or validates the saved external edit.
    @param parent The model development editor initiating this handoff.
    """

    def __init__(self, session, toolchain, read_changes, parent=None):
        super().__init__(parent)
        self.setObjectName("kiCadExternalEditDialog")
        self.setWindowTitle("Edit in KiCad")
        self.session = session
        self._read_changes = read_changes
        self._manager = toolchain.editor.with_name(f"kicad{toolchain.editor.suffix}")
        self.value = None

        layout = QVBoxLayout(self)
        editor = "Symbol Editor" if session.item_file.suffix == ".kicad_sym" else "Footprint Editor"
        hints = QLabel(f"In KiCad, open {editor} and select SimuLab_Edit → {session.item_name}. "
                       "Save the library item in KiCad, then choose Import Changes here.")
        hints.setTextFormat(Qt.TextFormat.PlainText)
        hints.setWordWrap(True)
        layout.addWidget(hints)

        path = QLabel(str(session.directory))
        path.setTextFormat(Qt.TextFormat.PlainText)
        path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        path.setWordWrap(True)
        layout.addWidget(path)

        self.status = QLabel("The project contains a separate copy for this edit.")
        self.status.setObjectName("kiCadExternalEditStatus")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        commands = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.open_button = commands.addButton("Open KiCad", QDialogButtonBox.ButtonRole.ActionRole)
        self.open_button.clicked.connect(self.open_editor)
        self.import_button = commands.addButton("Import Changes", QDialogButtonBox.ButtonRole.AcceptRole)
        self.import_button.setObjectName("importSavedKiCadChanges")
        self.import_button.clicked.connect(self._import)
        commands.rejected.connect(self.reject)
        layout.addWidget(commands)
        self.resize(530, self.sizeHint().height())

    def open_editor(self) -> bool:
        """@brief Start the installed KiCad Manager on this copy's project file."""
        try:
            launch_kicad_project(self.session, self._manager)
        except (OSError, ValueError) as error:
            self.status.setText(str(error))
            return False
        self.status.setText("When the KiCad item has been saved, import its changes into the current draft.")
        return True

    def _import(self):
        try:
            value = self._read_changes()
        except (OSError, RuntimeError, ValueError) as error:
            self.status.setText(str(error))
            return
        self.value = value
        self.accept()
