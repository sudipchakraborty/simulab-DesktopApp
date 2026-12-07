"""@brief Native picker for installed and user-supplied KiCad symbol libraries."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QModelIndex, QSignalBlocker, QStringListModel, QThreadPool, Qt, Slot
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListView, QPushButton, QSizePolicy, QSplitter, QVBoxLayout, QWidget,
)

from ..components.design import component_definition
from ..components.kicad_symbols import KiCadSymbol, KiCadSymbolLibrary, installed_symbol_directory
from ..services.tasks import BackgroundTask
from .component_symbol_view import ComponentSymbolView


def _plain_label(text=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return label


class KiCadSymbolLibraryDialog(QDialog):
    """@brief Select an editable symbol from an installed or local KiCad library.
    @param parent Optional window consuming the selected symbol.
    @param library_directory Directory of installed libraries, or None to auto-detect.
    @param initial_library Optional library file to open immediately.
    @param library_loader Injectable reader for a KiCad .kicad_sym file.
    """

    def __init__(self, parent=None, *, library_directory=None, initial_library=None,
                 library_loader=KiCadSymbolLibrary.load):
        super().__init__(parent)
        self.setObjectName("kicadSymbolLibraryDialog")
        self.setWindowTitle("KiCad Symbol Library")
        available = self.screen().availableGeometry()
        self.resize(min(920, available.width() - 28), min(640, available.height() - 48))
        self._loader = library_loader
        self._directory = Path(library_directory) if library_directory is not None else installed_symbol_directory()
        self._library = None
        self._candidate = None
        self._selected = None
        self._unit_styles = ()
        self._sequence = 0
        self._jobs = {}

        layout = QVBoxLayout(self)
        library_row = QHBoxLayout()
        source_label = QLabel("Library")
        self.source = QComboBox()
        self.source.setObjectName("kicadSymbolLibrarySource")
        self.source.setAccessibleName("KiCad symbol library")
        self.source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.source.setMinimumContentsLength(12)
        source_label.setBuddy(self.source)
        self.source.addItem("Choose an installed library", None)
        if self._directory is not None and self._directory.is_dir():
            try:
                paths = sorted(
                    (path for path in self._directory.glob("*.kicad_sym") if path.is_file()),
                    key=lambda path: path.stem.casefold(),
                )
                for path in paths:
                    self._add_source(path)
            except OSError:
                self.source.setItemText(0, "Choose a library file")
        if self.source.count() == 1:
            self.source.setItemText(0, "Choose a library file")
        self.browse = QPushButton("Open Library…")
        self.browse.setObjectName("kicadSymbolBrowseFile")
        self.browse.setAutoDefault(False)
        library_row.addWidget(source_label)
        library_row.addWidget(self.source, 1)
        library_row.addWidget(self.browse)
        layout.addLayout(library_row)

        panels = QSplitter(Qt.Orientation.Horizontal)
        panels.setChildrenCollapsible(False)
        panels.addWidget(self._symbol_list())
        panels.addWidget(self._symbol_preview())
        panels.setStretchFactor(0, 1)
        panels.setStretchFactor(1, 2)
        panels.setSizes([300, 580])
        layout.addWidget(panels, 1)

        self.status = _plain_label("Choose an installed library or open a .kicad_sym file.")
        self.status.setObjectName("muted")
        layout.addWidget(self.status)
        footer = QHBoxLayout()
        self.scope = _plain_label("Simulation requires a SimuLab model.")
        footer.addWidget(self.scope, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.use_symbol = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.use_symbol.setObjectName("useKiCadSymbol")
        self.use_symbol.setText("Use Symbol")
        self.use_symbol.setEnabled(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        footer.addWidget(buttons)
        layout.addLayout(footer)

        self.source.currentIndexChanged.connect(self._load_current_source)
        self.browse.clicked.connect(self._browse)
        self.search.textChanged.connect(self._filter_symbols)
        self.choices.selectionModel().currentChanged.connect(self._select_symbol)
        self.choices.doubleClicked.connect(self._choose_item)
        self.unit.currentIndexChanged.connect(lambda _index: self._select_variant(reset_style=True))
        self.style.currentIndexChanged.connect(self._select_variant)
        if initial_library is not None:
            self.source.setCurrentIndex(self._add_source(initial_library))
        self.search.setFocus()

    @property
    def selected_symbol(self) -> KiCadSymbol | None:
        """@brief Return the accepted symbol asset, or None before a choice is confirmed."""
        return self._selected

    def accept(self):
        """@brief Accept a valid, currently visible symbol. Persistence is the host's responsibility."""
        if self._candidate is not None:
            self._selected = self._candidate
            super().accept()

    def reject(self):
        """@brief Close the chooser without returning an asset."""
        self._selected = None
        super().reject()

    def _symbol_list(self):
        pane = QWidget()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        self.search = QLineEdit()
        self.search.setObjectName("kicadSymbolSearch")
        self.search.setAccessibleName("Search symbols in this library")
        self.search.setPlaceholderText("Search symbols in this library…")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.choices = QListView()
        self.choices.setObjectName("kicadSymbolChoices")
        self.choices.setAccessibleName("Matching KiCad symbols")
        self.choices.setUniformItemSizes(True)
        self.choices.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._choices_model = QStringListModel(self)
        self.choices.setModel(self._choices_model)
        layout.addWidget(self.choices, 1)
        return pane

    def _symbol_preview(self):
        pane = QWidget()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        variant_row = QHBoxLayout()
        variant_row.addWidget(QLabel("Symbol preview"), 1)
        self._unit_label = QLabel("Unit")
        self._style_label = QLabel("Body style")
        self.unit = QComboBox()
        self.unit.setObjectName("kicadSymbolUnit")
        self.unit.setAccessibleName("Symbol unit")
        self.style = QComboBox()
        self.style.setObjectName("kicadSymbolStyle")
        self.style.setAccessibleName("Symbol body style")
        self._unit_label.setBuddy(self.unit)
        self._style_label.setBuddy(self.style)
        for control in (self._unit_label, self.unit, self._style_label, self.style):
            variant_row.addWidget(control)
            control.hide()
        fit = QPushButton("Fit")
        fit.setAutoDefault(False)
        variant_row.addWidget(fit)
        layout.addLayout(variant_row)

        self.preview = ComponentSymbolView()
        self.preview.setObjectName("kicadSymbolPreview")
        self.preview.setMinimumSize(220, 180)
        self.preview.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        fit.clicked.connect(self.preview.fit_symbol)
        layout.addWidget(self.preview, 1)
        self.metadata = _plain_label()
        self.metadata.setObjectName("kicadSymbolMetadata")
        layout.addWidget(self.metadata)
        self._notices = _plain_label()
        self._notices.setObjectName("muted")
        self._notices.hide()
        layout.addWidget(self._notices)
        return pane

    def _add_source(self, path):
        path = Path(path).resolve()
        filename = str(path)
        index = self.source.findData(filename)
        if index < 0:
            self.source.addItem(path.stem, filename)
            index = self.source.count() - 1
            self.source.setItemData(index, filename, Qt.ItemDataRole.ToolTipRole)
        return index

    def _browse(self):
        current = self.source.currentData()
        start = Path(current).parent if current else self._directory
        filename, _ = QFileDialog.getOpenFileName(
            self, "Open KiCad Symbol Library", str(start or ""), "KiCad symbol libraries (*.kicad_sym)"
        )
        if filename:
            index = self._add_source(filename)
            if index == self.source.currentIndex():
                self._load_current_source()
            else:
                self.source.setCurrentIndex(index)

    def _load_current_source(self):
        self._sequence += 1
        sequence = self._sequence
        filename, loader = self.source.currentData(), self._loader
        self._library = None
        self._filter_symbols()
        self.status.setText("Choose an installed library or open a .kicad_sym file.")
        if not filename:
            return
        path = Path(filename)
        self.status.setText(f"Loading {path.name}…")

        def load(_progress):
            try:
                return sequence, loader(path), ""
            except (OSError, ValueError) as error:
                return sequence, None, f"Could not load {path.name}. {error}"

        task = BackgroundTask(load)
        self._jobs[sequence] = task
        task.signals.result.connect(self._source_loaded, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(task)

    @Slot(object)
    def _source_loaded(self, result):
        sequence, library, message = result
        self._jobs.pop(sequence, None)
        if sequence != self._sequence:
            return
        self._library = library
        self._filter_symbols()
        if message:
            self.status.setText(message)

    def _filter_symbols(self):
        query = self.search.text().strip().casefold()
        terms = query.split()
        names = self._library.names if self._library is not None else ()
        filtered = [name for name in names if all(term in name.casefold() for term in terms)]
        if query:
            filtered.sort(key=lambda name: (name.casefold() != query, not name.casefold().startswith(query)))
        current = self.choices.currentIndex().data()
        retain_preview = self._candidate is not None and current in filtered
        with QSignalBlocker(self.choices.selectionModel()):
            self._choices_model.setStringList(filtered)
            selected_row = filtered.index(current) if current in filtered else 0
            self.choices.setCurrentIndex(self._choices_model.index(selected_row, 0) if filtered else QModelIndex())
        if self._library is not None:
            self.status.setText(f"{len(filtered):,} of {len(names):,} symbols" if filtered else "No matching symbols.")
        if not retain_preview:
            self._select_symbol()

    def _select_symbol(self):
        name = self.choices.currentIndex().data()
        try:
            self._unit_styles = self._library.unit_styles(name) if name and self._library is not None else ()
        except ValueError as error:
            self._unit_styles = ()
            self._set_units()
            self._set_styles(())
            self._clear_preview()
            self.metadata.setText(str(error))
            return
        self._set_units()
        self._select_variant(reset_style=True)

    def _set_units(self):
        with QSignalBlocker(self.unit):
            self.unit.clear()
            for number, styles in enumerate(self._unit_styles, 1):
                if styles:
                    self.unit.addItem(str(number), number)
            multiple = self.unit.count() > 1
            self.unit.setVisible(multiple)
            self._unit_label.setVisible(multiple)

    def _set_styles(self, styles):
        with QSignalBlocker(self.style):
            self.style.clear()
            for style in styles:
                self.style.addItem("Standard" if style == 1 else "Alternate", style)
            multiple = self.style.count() > 1
            self.style.setVisible(multiple)
            self._style_label.setVisible(multiple)

    def _select_variant(self, *, reset_style=False):
        name = self.choices.currentIndex().data()
        unit = self.unit.currentData()
        self._clear_preview()
        if reset_style:
            self._set_styles(self._unit_styles[unit - 1] if unit else ())
        style = self.style.currentData()
        if self._library is not None and name and unit and style:
            try:
                symbol = self._library.symbol(name, unit=unit, style=style)
            except ValueError as error:
                self.metadata.setText(str(error))
                return
            self._show_symbol(symbol)

    def _clear_preview(self):
        self._candidate = None
        self.use_symbol.setEnabled(False)
        self.preview.clear_component()
        self.metadata.clear()
        self.metadata.setToolTip("")
        self._notices.hide()
        self.scope.setText("Simulation requires a SimuLab model.")

    def _show_symbol(self, symbol):
        from ..components.kicad_import import kicad_symbol_design

        try:
            design = kicad_symbol_design(symbol, kind="kicad-preview")
            definition = component_definition(design, None)
        except ValueError as error:
            self.metadata.setText(str(error))
            return
        instance = {"id": "preview", "kind": design.kind, "label": design.name, "properties": {}}
        self.preview.set_component(instance, definition)
        facts = [f"{len(symbol.pins)} pins", f"Footprint  {symbol.footprint or 'Unassigned'}"]
        description = symbol.description[:250]
        self.metadata.setText("  ·  ".join(facts) + (f"\n{description}" if description else ""))
        self.metadata.setToolTip(symbol.description)
        self._notices.setText(" ".join(symbol.notices))
        self._notices.setVisible(bool(symbol.notices))
        usage = "Schematic and PCB." if symbol.on_board else "Schematic only."
        self.scope.setText(f"{usage} Simulation requires a SimuLab model.")
        self._candidate = symbol
        self.use_symbol.setEnabled(True)

    def _choose_item(self, index):
        self.choices.setCurrentIndex(index)
        self.accept()
