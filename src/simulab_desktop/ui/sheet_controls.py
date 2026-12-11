"""@brief Reusable Qt sheet navigation, page setup and title block editing."""

from copy import deepcopy
from datetime import date

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QScrollArea,
    QTabBar, QVBoxLayout, QWidget,
)

from ..core.sheet_revisions import AUTOMATIC_TITLE_FIELDS
from ..core.sheets import (
    CUSTOM_PAPER_SIZE, DEFAULT_SHEET_BORDER_INSET_MM, MAX_SHEET_NAME_LENGTH, MAX_SHEET_SIZE, MAX_SHEETS,
    MIN_SHEET_SIZE, PAPER_SIZES_MM, SHEET_ORIENTATIONS, TITLE_BLOCK_FIELDS,
    sheet_border_inset_limit_mm, sheet_border_inset_mm,
)
from ..core.units import SYMBOL_UNITS_PER_MM
from .editor_grid import LengthSpinBox, format_length_mm
from .editor_preferences import editor_preferences
from .value_entry import bind_enter_commit


_AUTOMATIC_TITLE_TOOLTIPS = {
    "date": "Updated automatically when the sheet is created or edited.",
    "revision": "Updated automatically based on changes to the drawing.",
}


def _editable_sheet(sheet: dict) -> dict:
    editable = deepcopy(sheet)
    title_block = editable.pop("titleBlock", {})
    for key in AUTOMATIC_TITLE_FIELDS:
        title_block.pop(key, None)
    if title_block:
        editable["titleBlock"] = title_block
    return editable


class SheetTabs(QWidget):
    """@brief Select sheets by stable ID and request edits from the document host."""

    sheet_selected = Signal(str)
    add_requested = Signal()
    rename_requested = Signal(str)
    delete_requested = Signal(str)
    move_requested = Signal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tabs = QTabBar()
        self.tabs.setObjectName("sheet-tabs")
        self.tabs.setAccessibleName("Circuit sheets")
        self.tabs.setExpanding(False)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.currentChanged.connect(self._tab_selected)
        self.tabs.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tabs.customContextMenuRequested.connect(self._tab_menu)
        add = QPushButton("+")
        add.setObjectName("add-sheet")
        add.setAccessibleName("New sheet")
        add.setToolTip("New sheet")
        add.setFixedWidth(30)
        add.clicked.connect(self.add_requested)
        self.add_button = add
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 2, 4, 2)
        row.addWidget(self.tabs, 1)
        row.addWidget(add)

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

    def _tab_menu(self, position):
        index = self.tabs.tabAt(position)
        if index < 0:
            return
        identifier = self.tabs.tabData(index)
        menu = QMenu()
        menu.setObjectName("sheet-tab-menu")
        menu.addAction("Rename", lambda: self.rename_requested.emit(identifier))
        delete = menu.addAction("Delete", lambda: self.delete_requested.emit(identifier))
        left = menu.addAction("Move Left", lambda: self.move_requested.emit(identifier, -1))
        right = menu.addAction("Move Right", lambda: self.move_requested.emit(identifier, 1))
        delete.setEnabled(self.tabs.count() > 1)
        left.setEnabled(index > 0)
        right.setEnabled(index < self.tabs.count() - 1)
        menu.exec(self.tabs.mapToGlobal(position))


class SheetForm(QWidget):
    """@brief Edit detached sheet metadata inside a dialog or inspector.
    @param parent Optional Qt owner.
    @param show_custom_dimensions Show width and height rows for custom paper in the dialog.
    """

    custom_size_requested = Signal()

    def __init__(self, parent=None, *, show_custom_dimensions=True):
        super().__init__(parent)
        self._original = {}
        self._automatic_values = {}
        self._custom_dimensions = None
        self._show_custom_dimensions = show_custom_dimensions
        self.name = QLineEdit()
        self.name.setObjectName("sheet-name")
        self.name.setMaxLength(MAX_SHEET_NAME_LENGTH)
        self.paper_size = QComboBox()
        self.paper_size.setObjectName("sheet-paper-size")
        for name, (width, height) in PAPER_SIZES_MM.items():
            self.paper_size.addItem(self._paper_label(name, width, height), name)
        self._custom_index = self.paper_size.count()
        self.paper_size.addItem(CUSTOM_PAPER_SIZE, CUSTOM_PAPER_SIZE)
        self.orientation = QComboBox()
        self.orientation.setObjectName("sheet-orientation")
        for value in SHEET_ORIENTATIONS:
            self.orientation.addItem(value.title(), value)
        self.width_field = self._dimension("sheet-width")
        self.height_field = self._dimension("sheet-height")
        self.show_border = QCheckBox("Show border")
        self.show_border.setObjectName("sheet-show-border")
        self.border_inset = LengthSpinBox(0, 0, step_mm=0.5)
        self.border_inset.setObjectName("sheet-border-inset")
        self.border_inset.setToolTip("Distance from the page boundary to the outer border.")
        preferences = editor_preferences()
        self.border_inset.set_unit(preferences.unit)
        preferences.unit_changed.connect(self.border_inset.set_unit)
        self._setup = QFormLayout()
        self._setup.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._setup.addRow("Name", self.name)
        self._setup.addRow("Paper size", self.paper_size)
        self._setup.addRow("Orientation", self.orientation)
        self._setup.addRow("Width", self.width_field)
        self._setup.addRow("Height", self.height_field)
        self._edit_custom_size = None
        if not show_custom_dimensions:
            self._edit_custom_size = QPushButton("Edit custom size…")
            self._edit_custom_size.setObjectName("sheet-edit-custom-size")
            self._edit_custom_size.clicked.connect(self.custom_size_requested)
            self._setup.addRow(self._edit_custom_size)
        self._setup.addRow(self.show_border)
        self._setup.addRow("Border inset", self.border_inset)

        title_block = QGroupBox("Title block")
        details = QFormLayout(title_block)
        details.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.show_title_block = QCheckBox("Show on sheet")
        self.show_title_block.setObjectName("sheet-show-title-block")
        details.addRow(self.show_title_block)
        self.title_fields = {}
        for key, (label, limit) in TITLE_BLOCK_FIELDS.items():
            field = QLineEdit()
            field.setObjectName(f"sheet-title-{key}")
            field.setMaxLength(limit)
            if key in AUTOMATIC_TITLE_FIELDS:
                field.setReadOnly(True)
                field.setToolTip(_AUTOMATIC_TITLE_TOOLTIPS[key])
            details.addRow(label, field)
            self.title_fields[key] = field
        self.title_fields["date"].setPlaceholderText("YYYY-MM-DD")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(self._setup)
        layout.addWidget(title_block)
        self.paper_size.currentIndexChanged.connect(self._paper_changed)
        self.orientation.currentIndexChanged.connect(self._orientation_changed)
        self.width_field.value_mm_changed.connect(self._custom_dimension_changed)
        self.height_field.value_mm_changed.connect(self._custom_dimension_changed)
        self.show_border.toggled.connect(self.border_inset.setEnabled)
        self._update_dimension_rows()

    @staticmethod
    def _paper_label(name, width, height):
        return f"{name} ({format_length_mm(width, 'mm')} × {format_length_mm(height, 'mm')} mm)"

    @staticmethod
    def _dimension(name):
        field = LengthSpinBox(MIN_SHEET_SIZE / SYMBOL_UNITS_PER_MM, MAX_SHEET_SIZE / SYMBOL_UNITS_PER_MM,
                              step_mm=1 / SYMBOL_UNITS_PER_MM)
        field.setObjectName(name)
        preferences = editor_preferences()
        field.set_unit(preferences.unit)
        preferences.unit_changed.connect(field.set_unit)
        return field

    @staticmethod
    def _sheet_orientation(sheet):
        return sheet.get("orientation", "landscape" if sheet["width"] >= sheet["height"] else "portrait")

    def set_sheet(self, sheet: dict, project_name: str) -> None:
        """@brief Bind the form to a detached sheet and its project-name fallback.
        @param sheet An existing descriptor or template with identity and dimensions.
        @param project_name Name used by the title block when its Project name field is empty.
        """
        self._original = deepcopy(sheet)
        self.name.setText(sheet["name"])
        paper = sheet.get("paperSize", CUSTOM_PAPER_SIZE)
        orientation = self._sheet_orientation(sheet)
        with QSignalBlocker(self.paper_size), QSignalBlocker(self.orientation):
            self.paper_size.setCurrentIndex(self.paper_size.findData(paper))
            self.orientation.setCurrentIndex(self.orientation.findData(orientation))
        custom = paper == CUSTOM_PAPER_SIZE
        dimensions = (sheet["width"] / SYMBOL_UNITS_PER_MM, sheet["height"] / SYMBOL_UNITS_PER_MM)
        self._custom_dimensions = dimensions if custom else None
        self.width_field.set_value_mm(dimensions[0])
        self.height_field.set_value_mm(dimensions[1])
        self._update_dimension_rows()
        self._update_custom_size_label()
        self._update_border_inset_range()
        self.border_inset.set_value_mm(sheet_border_inset_mm(sheet))
        self.show_border.setChecked(sheet.get("showBorder", True))
        self.border_inset.setEnabled(self.show_border.isChecked())
        self.show_title_block.setChecked(sheet.get("showTitleBlock", True))
        for key, field in self.title_fields.items():
            if key not in AUTOMATIC_TITLE_FIELDS:
                field.setText(sheet.get("titleBlock", {}).get(key, ""))
                field.setCursorPosition(0)
        self.set_revision_fields(sheet)
        self.title_fields["project"].setPlaceholderText(project_name)
        self.title_fields["title"].setPlaceholderText(sheet["name"])

    def set_revision_fields(self, sheet: dict) -> None:
        """@brief Refresh the read-only title-block fields while retaining in-progress edits.
        @param sheet Descriptor with the document's current date and revision.
        """
        block = sheet.get("titleBlock", {})
        self._automatic_values = {key: block[key] for key in AUTOMATIC_TITLE_FIELDS if key in block}
        for key in AUTOMATIC_TITLE_FIELDS:
            value = self._automatic_values.get(key, "")
            field = self.title_fields[key]
            if field.text() != value:
                field.setText(value)
                field.setCursorPosition(0)

    def _paper_changed(self):
        self._update_dimension_rows()
        self._orientation_changed()

    def _update_dimension_rows(self):
        custom = self.paper_size.currentData() == CUSTOM_PAPER_SIZE
        show_dimensions = custom and self._show_custom_dimensions
        self._setup.setRowVisible(self.width_field, show_dimensions)
        self._setup.setRowVisible(self.height_field, show_dimensions)
        if self._edit_custom_size is not None:
            self._setup.setRowVisible(self._edit_custom_size, custom)

    def _update_custom_size_label(self):
        width, height = self._custom_dimensions or (self.width_field.value_mm(), self.height_field.value_mm())
        self.paper_size.setItemText(self._custom_index, self._paper_label(CUSTOM_PAPER_SIZE, width, height))

    def _orientation_changed(self):
        paper = self.paper_size.currentData()
        dimensions = PAPER_SIZES_MM.get(paper) or self._custom_dimensions
        if dimensions is None:
            dimensions = self.width_field.value_mm(), self.height_field.value_mm()
        short, long = sorted(dimensions)
        width, height = (short, long) if self.orientation.currentData() == "portrait" else (long, short)
        self.width_field.set_value_mm(width)
        self.height_field.set_value_mm(height)
        self._update_border_inset_range()
        if paper == CUSTOM_PAPER_SIZE:
            self._custom_dimensions = width, height
        self._update_custom_size_label()

    def _custom_dimension_changed(self):
        width, height = self.width_field.value_mm(), self.height_field.value_mm()
        self._custom_dimensions = width, height
        self._update_custom_size_label()
        self._update_border_inset_range()
        if width != height:
            with QSignalBlocker(self.orientation):
                self.orientation.setCurrentIndex(self.orientation.findData("landscape" if width > height else "portrait"))

    def _update_border_inset_range(self):
        maximum = sheet_border_inset_limit_mm(self.width_field.value_mm() * SYMBOL_UNITS_PER_MM,
                                              self.height_field.value_mm() * SYMBOL_UNITS_PER_MM)
        self.border_inset.set_range_mm(0, maximum)

    def metadata(self) -> dict:
        """@return Edited metadata, retaining the original identity and unchanged legacy defaults."""
        original = self._original
        width = self.width_field.value_mm() * SYMBOL_UNITS_PER_MM
        height = self.height_field.value_mm() * SYMBOL_UNITS_PER_MM
        paper, orientation = self.paper_size.currentData(), self.orientation.currentData()
        if paper == CUSTOM_PAPER_SIZE and width != height:
            orientation = "landscape" if width > height else "portrait"
        updated = {**original, "name": self.name.text().strip(), "width": width, "height": height}
        for key, value, default in (
            ("paperSize", paper, CUSTOM_PAPER_SIZE),
            ("orientation", orientation, self._sheet_orientation(original)),
            ("showBorder", self.show_border.isChecked(), True),
            ("borderInsetMm", self.border_inset.value_mm(),
             min(DEFAULT_SHEET_BORDER_INSET_MM, sheet_border_inset_limit_mm(width, height))),
            ("showTitleBlock", self.show_title_block.isChecked(), True),
        ):
            if key in original or value != default:
                updated[key] = value
        block = dict(self._automatic_values)
        for key, field in self.title_fields.items():
            if key not in AUTOMATIC_TITLE_FIELDS and (value := field.text().strip()):
                block[key] = value
        if block or "titleBlock" in original:
            updated["titleBlock"] = block
        return updated


class SheetProperties(QWidget):
    """@brief Expose the page setup form in a workspace properties dock."""

    sheet_edited = Signal(dict)
    custom_size_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source = None
        self.form = SheetForm(show_custom_dimensions=False)
        self.form.custom_size_requested.connect(self.custom_size_requested)
        contents = QWidget()
        content_layout = QVBoxLayout(contents)
        content_layout.addWidget(self.form)
        content_layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(contents)
        editable_title_fields = (field for key, field in self.form.title_fields.items()
                                 if key not in AUTOMATIC_TITLE_FIELDS)
        for field in (self.form.name, self.form.border_inset, *editable_title_fields):
            bind_enter_commit(field, self._commit)
        for choice in (self.form.paper_size, self.form.orientation):
            choice.activated.connect(self._commit)
        self.form.show_title_block.clicked.connect(self._commit)
        self.form.show_border.clicked.connect(self._commit)
        layout = QVBoxLayout(self)
        heading = QLabel("Sheet properties")
        heading.setObjectName("muted")
        layout.addWidget(heading)
        hint = QLabel("Press Enter to accept typed values.")
        hint.setWordWrap(True)
        hint.setObjectName("muted")
        layout.addWidget(hint)
        layout.addWidget(scroll, 1)

    def set_sheet(self, sheet: dict, project_name: str, *, reset: bool = False) -> None:
        """@brief Refresh the active sheet while preserving unsubmitted edits on unrelated scene updates."""
        source = _editable_sheet(sheet), project_name
        if reset or self._source != source:
            self._source = source
            self.form.set_sheet(sheet, project_name)
        else:
            self.form.set_revision_fields(sheet)

    def _commit(self):
        if self.form.name.text().strip():
            self.sheet_edited.emit(self.form.metadata())


class SheetSettings(QDialog):
    """@brief Edit a copy of sheet metadata for approval by the document host.
    @param sheet Sheet to edit or template for the new sheet.
    @param parent Dialog owner.
    @param project_name Name displayed when the title block override is blank.
    @param creating True when configuring a new sheet.
    """

    def __init__(self, sheet, parent=None, *, project_name="", creating=False):
        super().__init__(parent)
        self.setObjectName("sheet-settings-dialog")
        self.setWindowTitle("New sheet" if creating else "Sheet settings")
        self.form = SheetForm()
        self.form.set_sheet(sheet, project_name)
        if creating:
            self.form.title_fields["date"].setPlaceholderText(date.today().isoformat())
            self.form.title_fields["revision"].setPlaceholderText("0")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.form.name.textChanged.connect(lambda value: ok.setEnabled(bool(value.strip())))
        self.form.name.selectAll()
        layout = QVBoxLayout(self)
        layout.addWidget(self.form)
        layout.addWidget(buttons)

    def metadata(self) -> dict:
        """@return Edited sheet metadata."""
        return self.form.metadata()
