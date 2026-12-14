"""@brief Editors for logical PCB mappings and the geometry of native KiCad pads."""

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QPushButton, QStackedWidget, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from .component_symbol_view import ComponentSymbolView
from .footprint_preview import FootprintPreview
from .kicad_pad_editor import KiCadPadEditor


class FootprintMappingDialog(QDialog):
    """@brief Edit symbol pin-to-pad associations using actual numbered footprint pads.
    @param pins Symbol pin IDs and display labels.
    @param pads Numbered electrical pads in the selected footprint.
    @param mapping Existing mapping keyed by symbol pin ID.
    @param unique_pads Whether each pad can be owned by only one logical pin.
    @param symbol Optional pair of a placed symbol and its catalog definition to preview.
    @param choose_file Handler to browse local footprints while assigning a package.
    @param choose_library Handler to browse KiCad libraries while assigning a package.
    @param save Optional commit handler that returns whether the mapping was saved.
    """

    def __init__(self, pins, pads, mapping, *, unique_pads=False, symbol=None, choose_file=None,
                 choose_library=None, save=None, parent=None):
        super().__init__(parent)
        self.setObjectName("modelFootprintMappingDialog")
        self.setWindowTitle("Update Pin-to-Pad Mapping")
        self.resize(530, 450)
        self.mapping = {}
        self._pads = set()
        self._unique_pads = False
        self._has_footprint = False
        self._previews = None
        self._choosers = []
        self._save = save
        layout = QVBoxLayout(self)
        if symbol is not None:
            self.setWindowTitle("Edit Mapping")
            self.resize(760, 610)
            layout.addLayout(self._preview_layout(*symbol), 3)
        if choose_file is not None and choose_library is not None:
            choices = QHBoxLayout()
            for title, name, choice in (("Open Footprint…", "mappingOpenFootprint", choose_file),
                                        ("KiCad Library…", "mappingFootprintLibrary", choose_library)):
                button = QPushButton(title)
                button.setObjectName(name)
                button.setAutoDefault(False)
                button.clicked.connect(choice)
                self._choosers.append(button)
                choices.addWidget(button)
            choices.addStretch(1)
            layout.addLayout(choices)
        layout.addWidget(QLabel("Enter pad numbers separated by commas. Leave unused pins blank."))
        self.available = QLineEdit()
        self.available.setReadOnly(True)
        self.available.setAccessibleName("Available electrical pad numbers")
        form = QFormLayout()
        form.addRow("Available pads", self.available)
        layout.addLayout(form)
        self.table = QTableWidget(len(pins), 2)
        self.table.setObjectName("modelFootprintMappingTable")
        self.table.setHorizontalHeaderLabels(["Symbol pin", "PCB pads"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for row, (pin, label) in enumerate(pins.items()):
            item = QTableWidgetItem(f"{label} ({pin})" if label != pin else pin)
            item.setData(Qt.ItemDataRole.UserRole, pin)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 0, item)
            self.table.setItem(row, 1, QTableWidgetItem())
        layout.addWidget(self.table, 2)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        self.set_mapping(pads, mapping, unique_pads=unique_pads)

    def _preview_layout(self, component, definition):
        previews = QHBoxLayout()
        schematic = QGroupBox("Schematic symbol")
        symbol_view = ComponentSymbolView(schematic, schematic_presentation=True)
        symbol_view.setObjectName("mappingSymbolPreview")
        symbol_view.setMinimumHeight(165)
        symbol_view.set_component(component, definition)
        QVBoxLayout(schematic).addWidget(symbol_view)
        previews.addWidget(schematic, 1)

        footprint = QGroupBox("PCB footprint")
        column = QVBoxLayout(footprint)
        self._footprint_name = QLabel()
        self._footprint_name.setTextFormat(Qt.TextFormat.PlainText)
        self._footprint_name.setWordWrap(True)
        column.addWidget(self._footprint_name)
        self._previews = QStackedWidget()
        self._no_preview = QLabel("Choose a footprint to assign.")
        self._no_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._native_preview = FootprintPreview()
        self._native_preview.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._native_preview.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._svg_preview = QSvgWidget()
        self._svg_preview.setObjectName("mappingKiCadFootprintPreview")
        self._svg_preview.setAccessibleName("PCB footprint preview")
        for widget in (self._no_preview, self._native_preview, self._svg_preview):
            self._previews.addWidget(widget)
        column.addWidget(self._previews, 1)
        previews.addWidget(footprint, 1)
        return previews

    def set_mapping(self, pads, mapping, *, unique_pads=False, ready=True, name="", footprint=None,
                    svg=b"", colors=None, status=""):
        """@brief Replace the package preview, pad choices, and suggested mapping after a successful load.
        @param pads Available numbered electrical pads.
        @param mapping Existing or suggested associations keyed by symbol pin.
        @param unique_pads Whether every physical pad may be associated with at most one logical pin.
        @param ready Whether a verified footprint is available to save, including packages with no electrical pads.
        @param name Display name of the selected footprint.
        @param footprint Native geometry, when available.
        @param svg Rendered KiCad footprint, when the native geometry is unavailable.
        @param colors Optional physical footprint preview preferences.
        @param status Feedback for the current selection.
        """
        self._has_footprint = ready
        self._pads = set(pads)
        self._unique_pads = unique_pads
        self.available.setText(", ".join(pads))
        for row in range(self.table.rowCount()):
            pin = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            self.table.item(row, 1).setText(", ".join(mapping.get(pin, ())))
        if self._previews is not None:
            self._footprint_name.setText(name)
            preview = self._no_preview
            if footprint is not None:
                self._native_preview.set_footprint(footprint, -1)
                if colors is not None:
                    self._native_preview.set_colors(colors)
                self._native_preview.fit_view()
                preview = self._native_preview
            elif svg:
                self._svg_preview.load(QByteArray(svg))
                self._svg_preview.renderer().setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
                if self._svg_preview.renderer().isValid():
                    preview = self._svg_preview
            self._no_preview.setText("Preview unavailable." if ready else "Choose a footprint to assign.")
            self._previews.setCurrentWidget(preview)
        self.set_loading(False, status)

    def set_loading(self, loading, status=""):
        """@brief Block edits during package loading and display its status.
        @param loading Whether a package is being verified.
        @param status Optional load status or error.
        """
        self._save_button.setEnabled(self._has_footprint and not loading)
        self.table.setEnabled(self._has_footprint and not loading)
        for button in self._choosers:
            button.setEnabled(not loading)
        self.status.setText(status)

    def accept(self) -> None:
        if not self._save_button.isEnabled():
            return
        result, used = {}, set()
        for row in range(self.table.rowCount()):
            pin = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            pads = tuple(number.strip() for number in self.table.item(row, 1).text().split(",") if number.strip())
            unknown = set(pads) - self._pads
            if unknown:
                self.status.setText(f"{pin} refers to an unavailable pad: {', '.join(sorted(unknown))}.")
                return
            if len(set(pads)) != len(pads) or (self._unique_pads and set(pads) & used):
                self.status.setText(f"Review duplicate pad numbers for {pin}.")
                return
            if pads:
                result[pin] = pads
                used.update(pads)
        if self._save is None or self._save(result):
            self.mapping = result
            super().accept()
