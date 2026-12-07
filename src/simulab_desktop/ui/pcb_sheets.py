"""@brief PCB sheet navigation and native drawing-template editor widgets."""

from dataclasses import asdict
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QVBoxLayout,
)

from ..pcb.sheets import PcbSheetCollection
from ..pcb.title_block import PcbTitleBlock, sheet_title_limits


class PcbSheetPanel(QGroupBox):
    """@brief Browse independently saved PCB sheets and request title or sheet actions."""

    add_requested = Signal()
    template_requested = Signal()
    sheet_activated = Signal(str)

    def __init__(self, parent=None):
        super().__init__("Sheets", parent)
        self._list = QListWidget(self)
        self._list.setAccessibleName("PCB sheets")
        self._list.setToolTip("Double-click a sheet or select it and press Enter")
        self._list.setMinimumHeight(55)
        self._list.setMaximumHeight(140)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.itemActivated.connect(self._activate)
        self._add = QPushButton("New sheet", self)
        self._edit_title = QPushButton("Title block", self)
        self._add.clicked.connect(self.add_requested.emit)
        self._edit_title.clicked.connect(self.template_requested.emit)
        actions = QHBoxLayout()
        actions.addWidget(self._add)
        actions.addWidget(self._edit_title)
        layout = QVBoxLayout(self)
        layout.addWidget(self._list)
        layout.addLayout(actions)
        self.set_sheets(None, None)

    def set_sheets(self, collection: PcbSheetCollection | None, active_path: str | Path | None) -> None:
        """@brief Replace the rows and highlight the sheet currently open in the editor."""
        self._list.clear()
        active = Path(active_path).resolve() if active_path else None
        for sheet in collection.sheets if collection else ():
            row = QListWidgetItem(sheet.name, self._list)
            row.setData(Qt.ItemDataRole.UserRole, str(sheet.path))
            row.setToolTip(f"{sheet.name}\n{sheet.path.name}")
            if active == sheet.path:
                self._list.setCurrentItem(row)
        self._list.setFixedHeight(min(140, max(55, self._list.count() * 22 + 5)))
        self._add.setEnabled(collection is not None)
        self._edit_title.setEnabled(active is not None)

    def _activate(self, row):
        self.sheet_activated.emit(row.data(Qt.ItemDataRole.UserRole))


def request_sheet_title(parent, initial: PcbTitleBlock | None = None, *, creating: bool = False) -> PcbTitleBlock | None:
    """@brief Edit standard drawing identification fields, returning None on cancellation."""
    dialog = QDialog(parent)
    dialog.setWindowTitle("New PCB Sheet" if creating else "Sheet Title Block")
    fields = QFormLayout()
    values = asdict(initial or PcbTitleBlock())
    limits = sheet_title_limits()
    edits = {}
    labels = {"title": "Drawing title", "date": "Date", "revision": "Revision", "company": "Organization",
              "drawn_by": "Drawn by", "notes": "Notes"}
    for name, label in labels.items():
        edit = QLineEdit(dialog)
        edit.setMaxLength(limits[name])
        edit.setText(values[name])
        fields.addRow(label, edit)
        edits[name] = edit
    edits["date"].setPlaceholderText("YYYY-MM-DD")
    standard = QDialogButtonBox.StandardButton
    buttons = QDialogButtonBox(standard.Ok | standard.Cancel, dialog)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    if creating:
        accept = buttons.button(standard.Ok)
        accept.setEnabled(bool(edits["title"].text().strip()))
        edits["title"].textChanged.connect(lambda title: accept.setEnabled(bool(title.strip())))
    layout = QVBoxLayout(dialog)
    layout.addLayout(fields)
    layout.addWidget(buttons)
    dialog.resize(460, dialog.sizeHint().height())
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return PcbTitleBlock(**{field: edit.text().strip() for field, edit in edits.items()})
