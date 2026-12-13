"""@brief Modeless authoring workspace with symbol and footprint editors side by side."""

from PySide6.QtCore import QThreadPool, Qt
from PySide6.QtWidgets import (QDialog, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QSplitter, QVBoxLayout)

from ..components.kicad_folder import prepare_kicad_folder, publish_kicad_folder
from ..services.tasks import BackgroundTask
from .component_editor import ComponentEditorPanel
from .editor_icons import set_editor_icon
from .model_footprints import ModelFootprintEditor


class ComponentDesignWorkspace(QDialog):
    """@brief Host both authoring panels while each keeps its own document and save flow.
    @param library Host-owned schematic component library.
    @param components Full component catalog with physical footprint eligibility and pins.
    @param directory Default directory for footprint files.
    @param assignments Store for the physical footprint assigned to each component.
    @param initial_kind Optional component kind selected on the host canvas.
    @param parent Optional owner of the modeless native window.
    @param recovery_directory Optional local folder for unfinished footprint snapshots.
    """

    def __init__(self, library, components, *, directory, assignments, initial_kind=None, parent=None,
                 recovery_directory=None):
        super().__init__(parent)
        self.setObjectName("componentEditor")
        self.setWindowTitle("Component & Footprint Editors")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowMinimizeButtonHint | Qt.WindowType.WindowMaximizeButtonHint)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self._library = library
        self._folder_task = None

        self.footprint_pane = ModelFootprintEditor(components, directory=directory, assignments=assignments,
                                                  request_selection=self.select_kind,
                                                  recovery_directory=recovery_directory)
        self.footprint = self.footprint_pane.native
        self._confirmed_selection = None
        self.component = ComponentEditorPanel(library, initial_kind=initial_kind, compact=True,
                                              confirm_selection=self._confirm_component_selection)
        if initial_kind is not None:
            self.component.select_kind(initial_kind)
        self._confirmed_selection = None
        self.component.selection_changed.connect(self._show_selected_footprint)
        self.footprint_pane.follow_requested.connect(self._load_selected_assignment)
        self.footprint_pane.saving_changed.connect(self.component.setDisabled)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 2, 10, 2)
        layout.setSpacing(4)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("componentFootprintSplitter")
        splitter.setChildrenCollapsible(False)
        for title, panel in (("Component Editor", self.component), ("Footprint Editor", self.footprint_pane)):
            pane = QGroupBox(title)
            column = QVBoxLayout(pane)
            column.setContentsMargins(0, 2, 0, 0)
            column.addWidget(panel)
            splitter.addWidget(pane)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)

        commands = QHBoxLayout()
        self._import_folder_button = QPushButton("Import KiCad Folder…")
        self._import_folder_button.setObjectName("importKiCadLibraryFolder")
        self._import_folder_button.setAutoDefault(False)
        set_editor_icon(self._import_folder_button, "import")
        self._import_folder_button.clicked.connect(self._import_library_folder)
        commands.addWidget(self._import_folder_button)
        self._import_status = QLabel()
        self._import_status.setTextFormat(Qt.TextFormat.PlainText)
        commands.addWidget(self._import_status)
        commands.addStretch(1)
        close_button = QPushButton("Close")
        close_button.setObjectName("closeComponentDesignWorkspace")
        close_button.setAutoDefault(False)
        close_button.clicked.connect(self.close)
        self.footprint_pane.saving_changed.connect(close_button.setDisabled)
        commands.addWidget(close_button)
        layout.addLayout(commands)

        available = self.screen().availableGeometry()
        width = min(1350, available.width() - 32)
        self.resize(width, min(850, available.height() - 48))
        splitter.setSizes([width // 2, width // 2])
        self.footprint_pane.select_kind(self.component.selected_kind)

    def _import_library_folder(self):
        directory = QFileDialog.getExistingDirectory(self, "Import KiCad Library Folder")
        if not directory:
            return
        models = self._library.models
        store, toolchain_loader = self.footprint_pane.imported_library, self.footprint_pane.toolchain_loader
        self._import_folder_button.setEnabled(False)
        self._import_status.setText("Reading KiCad libraries…")

        def prepare(_progress):
            def inspect(path, names):
                return toolchain_loader().inspect_footprints(path, names)
            return prepare_kicad_folder(directory, store, inspect, models)

        self._folder_task = BackgroundTask(prepare)
        self._folder_task.signals.result.connect(self._install_imported_folder, Qt.ConnectionType.QueuedConnection)
        self._folder_task.signals.error.connect(self._folder_import_failed, Qt.ConnectionType.QueuedConnection)
        self._folder_task.signals.finished.connect(self._folder_import_finished, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(self._folder_task)

    def _install_imported_folder(self, batch):
        kinds, retained, issues = publish_kicad_folder(batch, self._library)
        self.component.refresh_library_entries()
        if kinds:
            self.component.saved.emit(kinds[-1])
        message = f"{len(kinds)} symbols added · {retained} retained · {batch.footprints} footprints available"
        self._import_status.setText(message)
        if issues:
            dialog = QMessageBox(QMessageBox.Icon.Warning, "KiCad import results", message, parent=self)
            dialog.setDetailedText("\n".join(issues))
            dialog.exec()

    def _folder_import_failed(self, message):
        self._import_status.setText("KiCad folder import failed")
        QMessageBox.warning(self, "KiCad folder import failed", message)

    def _folder_import_finished(self):
        self._folder_task = None
        self._import_folder_button.setEnabled(True)

    def _confirm_component_selection(self, kind):
        if self.footprint_pane.component_kind != kind and not self.footprint_pane.confirm_leave():
            return False
        self._confirmed_selection = kind
        return True

    def _show_selected_footprint(self, kind):
        confirmed = self._confirmed_selection == kind
        self._confirmed_selection = None
        if kind != self.footprint_pane.component_kind and (confirmed or not self.footprint_pane.has_unsaved_changes()):
            self.footprint_pane.select_kind(kind)

    def _load_selected_assignment(self):
        if self.footprint_pane.confirm_leave():
            self.footprint_pane.select_kind(self.component.selected_kind)

    def select_kind(self, kind: str) -> bool:
        """@brief Select a catalog item in both editors through their existing draft checks.
        @param kind Registry ID chosen from the canvas, component list or footprint list.
        @return True when the selection is accepted.
        """
        return self.component.select_kind(kind)

    def refresh_catalog(self, components: dict) -> None:
        """@brief Refresh both catalog selectors without replacing their active drafts.
        @param components Latest footprint eligibility and pins for the registry catalog.
        """
        self.footprint_pane.set_components(components)
        self.component.refresh_library_entries()

    def autosave(self) -> str | None:
        """@brief Checkpoint the symbol and footprint independently."""
        errors = []
        for editor in (self.component, self.footprint_pane):
            try:
                error = editor.autosave()
            except (ValueError, OSError) as failure:
                error = str(failure)
            if error:
                errors.append(error)
        return " ".join(errors) or None

    def show_editor(self, *, focus_footprint: bool = False) -> None:
        """@brief Restore the shared window and focus the pane requested by the host.
        @param focus_footprint Open at the footprint selector when requested.
        """
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()
        pane = self.footprint if focus_footprint else self.component
        pane.focus_editor()

    def reject(self) -> None:
        """@brief Route Escape through both unsaved-document checks."""
        self.close()

    def closeEvent(self, event) -> None:
        """@brief Keep the window and the current drafts open when a close is canceled."""
        if self._folder_task is not None:
            event.ignore()
            return
        if self.isVisible() and not (self.component.confirm_close() and self.footprint_pane.confirm_leave()):
            event.ignore()
            return
        event.accept()
        super().reject()
