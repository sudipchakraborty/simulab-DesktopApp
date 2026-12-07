"""@brief Browse installed KiCad footprints or import managed native copies."""

from collections import Counter
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QThreadPool, QTimer, Qt, Slot
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout)

from ..services.tasks import BackgroundTask


class KiCadFootprintBrowser(QDialog):
    """@brief Select from installed KiCad libraries and shared application snapshots.
    @param library Shared KiCadFootprintLibrary persistence service.
    @param toolchain_loader Callable returning the installed KiCad toolchain.
    @param current_source Optional previous footprint to select on open.
    @param parent Optional Qt owner.
    """

    def __init__(self, library, toolchain_loader, *, current_source="", parent=None):
        super().__init__(parent)
        self.setObjectName("modelKiCadFootprintLibrary")
        self.setWindowTitle("KiCad Footprint Library")
        self.resize(660, 500)
        self._library = library
        self._toolchain_loader = toolchain_loader
        self._current_source = current_source
        self._task = None
        self._importing = False
        self._toolchain = None
        self._imported = ()
        self._options = ()

        layout = QVBoxLayout(self)
        filters = QFormLayout()
        self.groups = QComboBox()
        self.groups.setObjectName("kicadFootprintGroup")
        self.groups.setAccessibleName("KiCad footprint library")
        self.groups.addItem("Imported copies", None)
        filters.addRow("Library", self.groups)
        self.search = QLineEdit()
        self.search.setObjectName("kicadFootprintFilter")
        self.search.setAccessibleName("Search footprints")
        self.search.setPlaceholderText("Filter footprints in this library…")
        filters.addRow("Search", self.search)
        layout.addLayout(filters)

        self.choices = QListWidget()
        self.choices.setObjectName("kicadFootprintChoices")
        self.choices.setAccessibleName("KiCad footprints")
        self.choices.setUniformItemSizes(True)
        layout.addWidget(self.choices, 1)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        row = QHBoxLayout()
        self.import_folder = QPushButton("Import .pretty…")
        self.import_folder.setObjectName("importKiCadPretty")
        self.import_file = QPushButton("Import .kicad_mod…")
        self.import_file.setObjectName("importKiCadMod")
        row.addWidget(self.import_folder)
        row.addWidget(self.import_file)
        row.addStretch()
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Open | QDialogButtonBox.StandardButton.Cancel)
        self.open_button = self.buttons.button(QDialogButtonBox.StandardButton.Open)
        self.open_button.setText("Open Footprint")
        row.addWidget(self.buttons)
        layout.addLayout(row)

        self.groups.currentIndexChanged.connect(self._group_changed)
        self.search.textChanged.connect(self._filter)
        self.choices.currentItemChanged.connect(self._controls)
        self.choices.itemDoubleClicked.connect(lambda _item: self.accept())
        self.import_folder.clicked.connect(self._choose_folder)
        self.import_file.clicked.connect(self._choose_file)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self._controls()
        QTimer.singleShot(0, self, self._initialize)

    @property
    def selected_path(self) -> Path | None:
        """@brief Return the currently selected native footprint file."""
        item = self.choices.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def accept(self):
        """@brief Accept only a footprint selected in the available library."""
        if self._task is None and self.selected_path is not None:
            super().accept()

    def reject(self):
        """@brief Keep the import result visible until the snapshot is published."""
        if not self._importing:
            super().reject()

    def _controls(self, *_args):
        ready = self._task is None
        self.groups.setEnabled(ready)
        self.search.setEnabled(ready)
        self.choices.setEnabled(ready)
        self.open_button.setEnabled(ready and self.selected_path is not None)
        self.import_folder.setEnabled(ready and self._toolchain is not None)
        self.import_file.setEnabled(ready and self._toolchain is not None)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setEnabled(not self._importing)

    def _initialize(self):
        library, load_toolchain = self._library, self._toolchain_loader

        def read_sources(_progress):
            imported = library.entries()
            try:
                toolchain = load_toolchain()
                root = toolchain.footprint_root
                directories = tuple(sorted(
                    (path for path in root.iterdir() if path.suffix.casefold() == ".pretty" and path.is_dir()),
                    key=lambda path: path.stem.casefold(),
                )) if root is not None else ()
                return toolchain, directories, imported, ""
            except (OSError, RuntimeError, ValueError) as error:
                return None, (), imported, str(error)

        self._start(read_sources, "Finding KiCad footprint libraries…")

    def _start(self, operation, status, *, importing=False):
        self._importing = importing
        self._task = BackgroundTask(operation)
        self._task.signals.result.connect(self._received, Qt.ConnectionType.QueuedConnection)
        self._task.signals.error.connect(self._failed, Qt.ConnectionType.QueuedConnection)
        self._task.signals.finished.connect(self._finished, Qt.ConnectionType.QueuedConnection)
        self.status.setText(status)
        self._controls()
        QThreadPool.globalInstance().start(self._task)

    @Slot(object)
    def _received(self, result):
        if self._importing:
            self._imported, choices = result
            self.search.clear()
            self.groups.setCurrentIndex(0)
            self._group_changed()
            selected = choices[0].path
            for row in range(self.choices.count()):
                if self.choices.item(row).data(Qt.ItemDataRole.UserRole) == selected:
                    self.choices.setCurrentRow(row)
                    break
            count = len(choices)
            unit = "footprint" if count == 1 else "footprints"
            self.status.setText(f"Imported {count} {unit}. Choose one to open.")
            return

        self._toolchain, directories, self._imported, warning = result
        for directory in directories:
            self.groups.addItem(directory.stem, directory)
        source = Path(self._current_source)
        if any(entry.path == source for entry in self._imported):
            index = 0
        else:
            group = source.parent.stem if source.is_absolute() else self._current_source.partition(":")[0]
            index = self.groups.findText(group)
        with QSignalBlocker(self.groups):
            self.groups.setCurrentIndex(index if index >= 0 else (1 if directories else 0))
        self._group_changed()
        name = source.stem if source.is_absolute() else self._current_source.partition(":")[2]
        for row in range(self.choices.count()):
            path = self.choices.item(row).data(Qt.ItemDataRole.UserRole)
            if path == source or (not source.is_absolute() and path.stem == name):
                self.choices.setCurrentRow(row)
                break
        if warning:
            self.status.setText(warning)

    @Slot(str)
    def _failed(self, error):
        self.status.setText(error)

    @Slot()
    def _finished(self):
        self._task = None
        self._importing = False
        self._controls()

    def _group_changed(self, *_args):
        directory = self.groups.currentData()
        if directory is None:
            self._options = tuple((f"{entry.library} / {entry.name}", entry.path, entry.copy_id)
                                  for entry in self._imported)
        else:
            try:
                self._options = tuple((path.stem, path, "") for path in sorted(
                    (path for path in directory.iterdir() if path.suffix.casefold() == ".kicad_mod" and path.is_file()),
                    key=lambda path: path.stem.casefold(),
                ))
            except OSError as error:
                self._options = ()
                self._filter(self.search.text())
                self.status.setText(str(error))
                return
        self._filter(self.search.text())

    def _filter(self, text):
        selected = self.selected_path
        tokens = text.casefold().split()
        labels = Counter(label.casefold() for label, _path, _copy in self._options)
        with QSignalBlocker(self.choices):
            self.choices.clear()
            for label, path, version in self._options:
                if not all(token in label.casefold() for token in tokens):
                    continue
                item = QListWidgetItem(f"{label} · Copy {version}" if labels[label.casefold()] > 1 else label)
                item.setData(Qt.ItemDataRole.UserRole, path)
                item.setToolTip(str(path))
                self.choices.addItem(item)
                if path == selected:
                    self.choices.setCurrentItem(item)
            if self.choices.currentRow() < 0 and self.choices.count():
                self.choices.setCurrentRow(0)
        count = self.choices.count()
        self.status.setText(f"{count} footprint{'s' if count != 1 else ''}" if count else "No matching footprints.")
        self._controls()

    def _choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Choose a KiCad .pretty library", str(self._library.directory.parent))
        if path:
            self._import(path)

    def _choose_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a KiCad footprint", str(self._library.directory.parent),
                                             "KiCad footprint (*.kicad_mod)")
        if path:
            self._import(path)

    def _import(self, source):
        library, toolchain = self._library, self._toolchain

        def import_path(_progress):
            entries = library.import_path(source, toolchain.inspect_footprints)
            return library.entries(), entries

        self._start(import_path, "Validating and importing KiCad footprints…", importing=True)
