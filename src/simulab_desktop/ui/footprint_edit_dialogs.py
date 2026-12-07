"""@brief Editors for logical PCB mappings and the geometry of native KiCad pads."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QHeaderView, QLabel, QLineEdit,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from .kicad_pad_editor import KiCadPadEditor


class FootprintMappingDialog(QDialog):
    """@brief Edit symbol pin-to-pad associations using actual numbered footprint pads.
    @param pins Symbol pin IDs and display labels.
    @param pads Numbered electrical pads in the selected footprint.
    @param mapping Existing mapping keyed by symbol pin ID.
    @param unique_pads Whether each pad can be owned by only one logical pin.
    """

    def __init__(self, pins, pads, mapping, *, unique_pads=False, parent=None):
        super().__init__(parent)
        self.setObjectName("modelFootprintMappingDialog")
        self.setWindowTitle("Update Pin-to-Pad Mapping")
        self.resize(530, 450)
        self.mapping = {}
        self._pads = set(pads)
        self._unique_pads = unique_pads
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Enter pad numbers separated by commas. Leave unused pins blank."))
        available = QLineEdit(", ".join(pads))
        available.setReadOnly(True)
        available.setAccessibleName("Available electrical pad numbers")
        form = QFormLayout()
        form.addRow("Available pads", available)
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
            self.table.setItem(row, 1, QTableWidgetItem(", ".join(mapping.get(pin, ()))))
        layout.addWidget(self.table, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept(self) -> None:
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
        self.mapping = result
        super().accept()
