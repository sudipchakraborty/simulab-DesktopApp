"""@brief Search imported KiCad footprints for a physical part assignment."""

from collections import Counter

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout

from ..footprints.kicad_library import ImportedFootprint


class ImportedFootprintDialog(QDialog):
    """@brief Choose a saved native footprint for an existing PCB component.
    @param entries Import records containing a stable source and electrical pad numbers.
    @param parent Window that owns the assignment workflow.
    """

    def __init__(self, entries: tuple[ImportedFootprint, ...], parent=None):
        super().__init__(parent)
        self.setObjectName("pcbImportedFootprints")
        self.setWindowTitle("Assign Imported KiCad Footprint")
        self.resize(560, 440)
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setObjectName("pcbImportedFootprintFilter")
        self.search.setAccessibleName("Search imported KiCad footprints")
        self.search.setPlaceholderText("Search by library or footprint…")
        layout.addWidget(self.search)
        self.choices = QListWidget()
        self.choices.setObjectName("pcbImportedFootprintList")
        labels = [f"{entry.library} / {entry.name}" for entry in entries]
        copies = Counter(label.casefold() for label in labels)
        for entry, label in zip(entries, labels, strict=True):
            if copies[label.casefold()] > 1:
                label += f" · Copy {entry.copy_id}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, entry)
            item.setToolTip(str(entry.path))
            self.choices.addItem(item)
        layout.addWidget(self.choices, 1)
        self.pads = QLabel()
        self.pads.setTextFormat(Qt.TextFormat.PlainText)
        self.pads.setWordWrap(True)
        layout.addWidget(self.pads)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.assign = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.assign.setText("Assign")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.search.textChanged.connect(self._filter)
        self.choices.currentItemChanged.connect(self._preview_selection)
        self.choices.itemDoubleClicked.connect(lambda _item: self.accept())
        self._filter("")
        self.search.setFocus()

    @property
    def selected_footprint(self) -> ImportedFootprint | None:
        """@brief Return the visible selection, if any."""
        item = self.choices.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None and not item.isHidden() else None

    def _filter(self, text: str) -> None:
        tokens = text.casefold().split()
        first_visible = None
        for row in range(self.choices.count()):
            item = self.choices.item(row)
            label = item.text().casefold()
            matches = all(token in label for token in tokens)
            item.setHidden(not matches)
            if matches and first_visible is None:
                first_visible = row
        if self.selected_footprint is None:
            self.choices.setCurrentRow(-1 if first_visible is None else first_visible)
        self._preview_selection()

    def _preview_selection(self, *_args) -> None:
        entry = self.selected_footprint
        self.assign.setEnabled(entry is not None)
        if entry is None:
            self.pads.setText("No matching footprints.")
        elif entry.pads:
            self.pads.setText("Numbered pads · " + ", ".join(entry.pads))
        else:
            self.pads.setText("This footprint has no numbered electrical pads.")
