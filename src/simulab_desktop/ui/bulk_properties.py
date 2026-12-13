"""@brief A property inspector for simultaneous editing of compatible objects."""

from collections.abc import Iterable
from dataclasses import dataclass

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (QColorDialog, QComboBox, QDoubleSpinBox, QFontComboBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from .editor_grid import LengthSpinBox
from .value_entry import bind_enter_commit


MIXED = object()


@dataclass(frozen=True)
class BulkField:
    """@brief Describe an editable property shared by every selected object.
    @param key Stable property identifier sent with edits.
    @param label Display name for the property.
    @param kind Editor type: length, points, text, font, color, choice, or action.
    @param value Common property value or MIXED when the selection contains different values.
    @param minimum Smallest valid numeric value in mm or pt.
    @param maximum Largest valid numeric value in mm or pt.
    @param choices Display text and output value pairs for a choice editor.
    @param reset_label Label of the optional reset button, or an empty string to omit it.
    @param reset_value Value submitted from the reset button or an action editor.
    @param default_label Placeholder when the value is inherited or cleared.
    @param max_length Maximum text length for a text editor.
    @param tip Additional help shown when pointing at the field.
    """

    key: str
    label: str
    kind: str
    value: object
    minimum: float = 0
    maximum: float = 0
    choices: tuple[tuple[str, object], ...] = ()
    reset_label: str = ""
    reset_value: object = None
    default_label: str = "Inherit"
    max_length: int = 48
    tip: str = ""


@dataclass
class _FieldRow:
    label: QLabel | None
    editor: QWidget
    container: QWidget
    reset: QPushButton | None = None


class BulkPropertiesPanel(QWidget):
    """@brief Display shared properties and emit changes for the caller to apply as a batch.
    @param parent Optional owner of this inspector.
    """

    property_changed = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("symbolBulkProperties")
        self._unit = "mm"
        self._fields: dict[str, BulkField] = {}
        self._rows: dict[str, _FieldRow] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._empty = QLabel("No shared editable properties.")
        self._empty.setObjectName("muted")
        self._empty.setWordWrap(True)
        self._empty.setMargin(8)
        self._empty.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self._empty, 1)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        contents = QWidget()
        self._scroll.setWidget(contents)
        self._form = QFormLayout(contents)
        self._form.setContentsMargins(8, 8, 8, 8)
        self._form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.insertWidget(0, self._scroll, 1)
        self._scroll.hide()

    def show_fields(self, fields: Iterable[BulkField]) -> None:
        """@brief Refresh the shared fields with the current selection values.
        @param fields Unique property descriptors in the order they should appear.
        """
        current = {field.key: field for field in fields}
        if tuple((key, field.kind) for key, field in current.items()) != tuple(
            (key, field.kind) for key, field in self._fields.items()
        ):
            self._replace_rows(current)
        self._fields = current
        for field in self._fields.values():
            self._load_row(field, self._rows[field.key])
        self._scroll.setVisible(bool(self._fields))
        self._empty.setVisible(not self._fields)

    def set_unit(self, unit: str) -> None:
        """@brief Change the display unit for length fields without submitting an edit.
        @param unit Length unit accepted by LengthSpinBox, such as mm or mil.
        """
        self._unit = unit
        for row in self._rows.values():
            if isinstance(row.editor, LengthSpinBox):
                row.editor.set_unit(unit)

    def _replace_rows(self, fields: dict[str, BulkField]) -> None:
        while self._form.rowCount():
            self._form.takeRow(0)
        for key, row in self._rows.items():
            if key not in fields or fields[key].kind != self._fields[key].kind:
                # A change can remove the action button whose signal is still being handled.
                with QSignalBlocker(row.editor):
                    row.editor.setObjectName("")
                    row.container.hide()
                row.container.deleteLater()
                if row.label is not None:
                    row.label.hide()
                    row.label.deleteLater()
        rows = {}
        for key, field in fields.items():
            row = self._rows[key] if key in self._rows and field.kind == self._fields[key].kind else self._new_row(field)
            if row.label is None:
                self._form.addRow(row.container)
            else:
                self._form.addRow(row.label, row.container)
            rows[key] = row
        self._rows = rows

    def _new_row(self, field: BulkField) -> _FieldRow:
        editor = self._new_editor(field.key, field.kind)
        editor.setObjectName("symbolBulk" + "".join(part[0].upper() + part[1:] for part in field.key.split("_") if part))
        if field.kind == "action":
            return _FieldRow(None, editor, editor)
        label = QLabel()
        label.setBuddy(editor)
        reset = QPushButton()
        reset.setObjectName(editor.objectName() + "Reset")
        reset.clicked.connect(lambda _, key=field.key: self._reset(key))
        container = QWidget()
        controls = QHBoxLayout(container)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.addWidget(editor, 1)
        controls.addWidget(reset)
        return _FieldRow(label, editor, container, reset)

    def _new_editor(self, key: str, kind: str) -> QWidget:
        if kind == "length":
            editor = LengthSpinBox(0, 0, replace_on_click=True)
            editor.set_unit(self._unit)
            editor.value_mm_changed.connect(lambda value: self._numeric_changed(key, value))
            bind_enter_commit(editor)
        elif kind == "points":
            editor = QDoubleSpinBox()
            editor.setDecimals(2)
            editor.setSuffix(" pt")
            editor.setKeyboardTracking(False)
            editor.valueChanged.connect(lambda value: self._numeric_changed(key, value))
            bind_enter_commit(editor)
        elif kind == "text":
            editor = QLineEdit()
            editor.editingFinished.connect(lambda: self._text_changed(key, editor))
            bind_enter_commit(editor, lambda: self._text_changed(key, editor))
        elif kind == "font":
            editor = QFontComboBox()
            editor.setEditable(False)
            editor.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            editor.setMinimumContentsLength(10)
            editor.activated.connect(lambda index: self.property_changed.emit(key, editor.itemText(index)))
        elif kind == "color":
            editor = QPushButton()
            editor.clicked.connect(lambda: self._pick_color(key))
        elif kind == "choice":
            editor = QComboBox()
            editor.activated.connect(lambda index: self.property_changed.emit(key, editor.itemData(index)))
        elif kind == "action":
            editor = QPushButton()
            editor.clicked.connect(lambda: self._reset(key))
        else:
            raise ValueError(f"Unknown bulk property type {kind!r}.")
        return editor

    def _load_row(self, field: BulkField, row: _FieldRow) -> None:
        editor = row.editor
        if row.label is not None:
            row.label.setText(field.label)
        editor.setAccessibleName(field.label)
        editor.setToolTip(field.tip)
        if row.reset is not None:
            row.reset.setText(field.reset_label)
            row.reset.setAccessibleName(f"{field.reset_label} {field.label.lower()}")
            row.reset.setEnabled(field.value is MIXED or field.value != field.reset_value)
            row.reset.setVisible(bool(field.reset_label))

        value = field.value
        placeholder = "Mixed" if value is MIXED else field.default_label
        with QSignalBlocker(editor):
            if field.kind == "length":
                self._load_number(field, editor, placeholder, editor.set_range_mm, editor.set_value_mm)
            elif field.kind == "points":
                self._load_number(field, editor, placeholder, editor.setRange, editor.setValue)
            elif field.kind == "text":
                editor.setMaxLength(field.max_length)
                editor.setPlaceholderText(placeholder)
                editor.setText("" if value is MIXED or value is None else str(value))
                editor.setModified(False)
            elif field.kind == "font":
                editor.setPlaceholderText(placeholder)
                if value is MIXED or not value:
                    editor.setCurrentIndex(-1)
                else:
                    editor.setCurrentFont(QFont(value))
            elif field.kind == "choice":
                self._load_choices(field, editor)
            elif field.kind == "color":
                color = QColor(value) if isinstance(value, str) and value else QColor()
                icon = QIcon()
                if color.isValid():
                    swatch = QPixmap(14, 14)
                    swatch.fill(color)
                    icon = QIcon(swatch)
                editor.setIcon(icon)
                editor.setText(value.upper() if color.isValid() else placeholder)
            elif field.kind == "action":
                text = f"{field.reset_label} {field.label.lower()}" if field.reset_label else field.label
                editor.setText(text)
                editor.setAccessibleName(text)

    @staticmethod
    def _load_number(field: BulkField, editor: QDoubleSpinBox, placeholder: str, set_range, set_value) -> None:
        marker = field.value is MIXED or field.value is None
        minimum = field.minimum - 10 ** -editor.decimals() if marker else field.minimum
        editor.setSpecialValueText(placeholder if marker else "")
        set_range(minimum, field.maximum)
        set_value(minimum if marker else field.value)

    @staticmethod
    def _load_choices(field: BulkField, editor: QComboBox) -> None:
        editor.clear()
        mixed = field.value is MIXED
        if mixed:
            editor.addItem("Mixed")
            editor.model().item(0).setEnabled(False)
        for title, value in field.choices:
            editor.addItem(title, value)
        if mixed:
            editor.setCurrentIndex(0)
        else:
            editor.setPlaceholderText(field.default_label)
            index = next((index for index, (_, value) in enumerate(field.choices) if value == field.value), -1)
            editor.setCurrentIndex(index)

    def _numeric_changed(self, key: str, value: float) -> None:
        field = self._fields.get(key)
        if field is not None and value >= field.minimum:
            self.property_changed.emit(key, min(field.maximum, value))

    def _text_changed(self, key: str, editor: QLineEdit) -> None:
        if key in self._fields and editor.isModified():
            editor.setModified(False)
            self.property_changed.emit(key, editor.text().strip())

    def _pick_color(self, key: str) -> None:
        field = self._fields[key]
        current = QColor(field.value) if isinstance(field.value, str) and field.value else QColor()
        if not current.isValid():
            current = self.palette().color(self.foregroundRole())
        color = QColorDialog.getColor(current, self, field.label)
        if color.isValid():
            self.property_changed.emit(key, color.name())

    def _reset(self, key: str) -> None:
        self.property_changed.emit(key, self._fields[key].reset_value)
