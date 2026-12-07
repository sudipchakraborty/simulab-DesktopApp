"""@brief Reusable Qt sheet navigation and dimension editing."""

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLineEdit,
    QPushButton, QTabBar, QVBoxLayout, QWidget,
)

from ..components import SYMBOL_UNITS_PER_MM
from ..core.sheets import MAX_SHEET_NAME_LENGTH, MAX_SHEET_SIZE, MAX_SHEETS, MIN_SHEET_SIZE
from .editor_grid import LengthSpinBox
from .editor_preferences import editor_preferences


class SheetTabs(QWidget):
    """@brief Select sheets by stable ID and request edits from the document host."""

    sheet_selected = Signal(str)
    add_requested = Signal()
    settings_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tabs = QTabBar()
        self.tabs.setObjectName("sheet-tabs")
        self.tabs.setAccessibleName("Circuit sheets")
        self.tabs.setExpanding(False)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.currentChanged.connect(self._tab_selected)
        add = QPushButton("+")
        add.setObjectName("add-sheet")
        add.setAccessibleName("New sheet")
        add.setToolTip("New sheet")
        add.setFixedWidth(30)
        add.clicked.connect(self.add_requested)
        self.add_button = add
        settings = QPushButton("Sheet settings")
        settings.setObjectName("sheet-settings")
        settings.setToolTip("Rename or resize the current sheet")
        settings.clicked.connect(self.settings_requested)
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 2, 4, 2)
        row.addWidget(self.tabs, 1)
        row.addWidget(add)
        row.addWidget(settings)

    def set_sheets(self, sheets, active_id):
        """@brief Refresh document tabs without emitting a change of active sheet.
        @param sheets Sequence of sheet metadata mappings.
        @param active_id Stable ID of the sheet displayed by the host.
        """
        if [self.tabs.tabData(index) for index in range(self.tabs.count())] != [sheet["id"] for sheet in sheets]:
            with QSignalBlocker(self.tabs):
                while self.tabs.count():
                    self.tabs.removeTab(self.tabs.count() - 1)
                for sheet in sheets:
                    index = self.tabs.addTab(sheet["name"])
                    self.tabs.setTabData(index, sheet["id"])
        with QSignalBlocker(self.tabs):
            for index, sheet in enumerate(sheets):
                self.tabs.setTabText(index, sheet["name"])
                self.tabs.setTabToolTip(index, f"{sheet['name']}  ·  {sheet['width']:g} × {sheet['height']:g}")
                if sheet["id"] == active_id:
                    self.tabs.setCurrentIndex(index)
        self.add_button.setEnabled(len(sheets) < MAX_SHEETS)

    def _tab_selected(self, index):
        if index >= 0:
            self.sheet_selected.emit(self.tabs.tabData(index))


class SheetSettings(QDialog):
    """@brief Edit a copy of sheet metadata for approval by the document host.
    @param sheet Sheet to edit or template for the new sheet.
    @param parent Dialog owner.
    """

    def __init__(self, sheet, parent=None, *, creating=False):
        super().__init__(parent)
        self.setObjectName("sheet-settings-dialog")
        self.setWindowTitle("New sheet" if creating else "Sheet settings")
        self.sheet_id = sheet["id"]
        self.name = QLineEdit(sheet["name"])
        self.name.setObjectName("sheet-name")
        self.name.setMaxLength(MAX_SHEET_NAME_LENGTH)
        self.width = self._dimension("sheet-width", sheet["width"])
        self.height = self._dimension("sheet-height", sheet["height"])
        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Width", self.width)
        form.addRow("Height", self.height)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.name.textChanged.connect(lambda value: ok.setEnabled(bool(value.strip())))
        self.name.selectAll()
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    @staticmethod
    def _dimension(name, value):
        field = LengthSpinBox(MIN_SHEET_SIZE / SYMBOL_UNITS_PER_MM, MAX_SHEET_SIZE / SYMBOL_UNITS_PER_MM,
                              step_mm=1 / SYMBOL_UNITS_PER_MM)
        field.setObjectName(name)
        preferences = editor_preferences()
        field.set_unit(preferences.unit)
        preferences.unit_changed.connect(field.set_unit)
        field.set_value_mm(value / SYMBOL_UNITS_PER_MM)
        return field

    def metadata(self):
        """@brief Return edited metadata including its unchanged stable ID."""
        return {"id": self.sheet_id, "name": self.name.text().strip(),
                "width": round(self.width.value_mm() * SYMBOL_UNITS_PER_MM),
                "height": round(self.height.value_mm() * SYMBOL_UNITS_PER_MM)}
