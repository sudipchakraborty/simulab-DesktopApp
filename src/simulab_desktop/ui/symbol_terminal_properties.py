"""@brief Terminal property controls for an editor that supplies a live pin preview."""

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLineEdit, QPushButton,
                               QScrollArea, QToolButton, QVBoxLayout, QWidget)

from ..components import SYMBOL_UNITS_PER_MM
from ..components.design import (DEFAULT_PIN_FONT_FAMILY, PIN_CAPTION_GAP_MAX, PIN_NUMBER_MAX_LENGTH, PIN_STROKE_MAX,
                                 PIN_STROKE_MIN, PIN_TEXT_MAX, PIN_TEXT_MIN)
from .editor_grid import LengthSpinBox
from .editor_icons import set_editor_icon
from .symbol_font_family import SymbolFontFamilyControl
from .value_entry import bind_enter_commit


_AUTOMATIC_GAP = -1


class SymbolTerminalProperties(QWidget):
    """@brief Inspect one terminal and emit draft edits using canonical scene units."""

    label_changed = Signal(str)
    appearance_changed = Signal(dict)
    position_changed = Signal(int, float)
    position_reset = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QFormLayout()
        header.setContentsMargins(8, 3, 8, 0)
        header.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        header.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addLayout(header)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        fields = QWidget()
        scroll.setWidget(fields)
        layout.addWidget(scroll, 1)
        form = QFormLayout(fields)
        form.setContentsMargins(8, 8, 8, 8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self._name = self._line_edit("symbolPinName", 48, self.label_changed.emit)
        self._number = self._line_edit("symbolPinDisplayNumber", PIN_NUMBER_MAX_LENGTH,
                                       lambda value: self.appearance_changed.emit({"number": value or None}))
        self._number.setToolTip("Changes the number printed on the symbol. Clear to use the mapped pad number.")
        self._caption_resets = {}
        for role, label, field in (("name", "Name", self._name), ("number", "Display number", self._number)):
            key = f"{role}_offset"
            button = self._reset_button(f"Reset {role} position",
                                        lambda key=key: self.appearance_changed.emit({key: None}))
            self._caption_resets[key] = button
            form.addRow(label, self._field_row(field, button))
        self._points = tuple(self._length(name, -1000, 2000) for name in ("symbolPinEndpointX", "symbolPinEndpointY"))
        for axis, (label, field) in enumerate(zip(("Endpoint X", "Endpoint Y"), self._points, strict=True)):
            field.setToolTip("Wiring endpoint position relative to the drawing origin. Press Enter to apply.")
            field.value_mm_changed.connect(lambda value, axis=axis: self.position_changed.emit(axis, value * SYMBOL_UNITS_PER_MM))
            form.addRow(label, field)
        self._caption_gaps = {}
        for key, label, name, tip in (
            ("lead_gap", "Lead to number gap", "symbolPinLeadGap",
             "Distance from the inner end of the pin lead to the number, or to the name if the number is hidden."),
            ("name_gap", "Number to name gap", "symbolPinNameGap", "Distance between the visible pin number and name."),
        ):
            field = self._length(name, _AUTOMATIC_GAP, PIN_CAPTION_GAP_MAX)
            field.setSpecialValueText("Automatic")
            field.setToolTip(tip)
            field.value_mm_changed.connect(lambda mm, key=key: self._change_caption_gap(key, mm))
            self._caption_gaps[key] = field
            form.addRow(label, self._with_reset(field, lambda key=key: self.appearance_changed.emit({key: None})))
        self._visibility = {}
        for key, label in (("show_name", "Name visibility"), ("show_number", "Number visibility")):
            combo = QComboBox()
            combo.setObjectName("symbolPinNameVisibility" if key == "show_name" else "symbolPinNumberVisibility")
            for text, value in (("Inherit", None), ("Show", True), ("Hide", False)):
                combo.addItem(text, value)
            combo.currentIndexChanged.connect(lambda _, key=key, combo=combo:
                                              self.appearance_changed.emit({key: combo.currentData()}))
            self._visibility[key] = combo
            form.addRow(label, combo)

        self._colors = {}
        for key, label, name in (("stroke", "Lead color", "symbolPinStroke"),
                                  ("text_color", "Text color", "symbolPinTextColor")):
            button = QPushButton("Inherit")
            button.setObjectName(name)
            button.setAccessibleName(label)
            button.clicked.connect(lambda _, key=key, label=label: self._pick_color(key, label))
            target = header if key == "stroke" else form
            target.addRow(label, self._with_reset(button, lambda key=key: self.appearance_changed.emit({key: ""})))
            self._colors[key] = button
        self._appearance = None
        self._color_defaults = {}

        self._width = self._length("symbolPinStrokeWidth", 0, PIN_STROKE_MAX)
        self._width.setSpecialValueText("Inherit")
        self._width.value_mm_changed.connect(self._change_width)
        form.addRow("Lead width", self._with_reset(self._width, lambda: self.appearance_changed.emit({"width": None})))
        self._font_families = {}
        for role, label in (("name", "Name font"), ("number", "Number font")):
            key = f"{role}_font_family"
            control = SymbolFontFamilyControl(DEFAULT_PIN_FONT_FAMILY)
            control.setObjectName(f"symbolPin{role.title()}FontFamily")
            control.family_changed.connect(lambda family, key=key: self.appearance_changed.emit({key: family}))
            self._font_families[key] = control
            header.addRow(label, control)
        self._font_sizes = {}
        for key, label, name in (("label_size", "Name size", "symbolPinNameSize"),
                                  ("number_size", "Number size", "symbolPinNumberSize")):
            field = QDoubleSpinBox()
            field.setObjectName(name)
            field.setRange(PIN_TEXT_MIN, PIN_TEXT_MAX)
            field.setSuffix(" pt")
            field.setDecimals(2)
            field.setKeyboardTracking(False)
            bind_enter_commit(field)
            field.valueChanged.connect(lambda value, key=key: self.appearance_changed.emit({key: value}))
            self._font_sizes[key] = field
            form.addRow(label, self._with_reset(field, lambda key=key: self.appearance_changed.emit({key: None})))

        self._reset_position = QPushButton("Reset position")
        self._reset_position.clicked.connect(self.position_reset.emit)
        form.addRow("", self._reset_position)

    @staticmethod
    def _line_edit(name, max_length, callback):
        field = QLineEdit()
        field.setObjectName(name)
        field.setMaxLength(max_length)

        def commit():
            if field.isModified():
                field.setModified(False)
                callback(field.text().strip())

        field.editingFinished.connect(commit)
        bind_enter_commit(field, commit)
        return field

    @staticmethod
    def _length(name, minimum, maximum):
        field = LengthSpinBox(minimum / SYMBOL_UNITS_PER_MM, maximum / SYMBOL_UNITS_PER_MM,
                              step_mm=1 / SYMBOL_UNITS_PER_MM, replace_on_click=True)
        field.setObjectName(name)
        bind_enter_commit(field)
        return field

    @classmethod
    def _with_reset(cls, field, reset):
        return cls._field_row(field, cls._reset_button("Restore inherited value", reset))

    @staticmethod
    def _field_row(field, button):
        row = QHBoxLayout()
        row.addWidget(field, 1)
        row.addWidget(button)
        return row

    @staticmethod
    def _reset_button(description, reset):
        button = QToolButton()
        button.setAccessibleName(description)
        button.setToolTip(description)
        set_editor_icon(button, "undo", label=False)
        button.clicked.connect(lambda _: reset())
        return button

    def _change_width(self, mm):
        self.appearance_changed.emit({"width": max(PIN_STROKE_MIN, mm * SYMBOL_UNITS_PER_MM) if mm else None})

    def _change_caption_gap(self, key, mm):
        self.appearance_changed.emit({key: mm * SYMBOL_UNITS_PER_MM if mm >= 0 else None})

    def _pick_color(self, key, label):
        current = getattr(self._appearance, key) or self._color_defaults[key]
        color = QColorDialog.getColor(QColor(current), self, label)
        if color.isValid():
            self.appearance_changed.emit({key: color.name()})

    def set_unit(self, unit):
        """@brief Change the presentation of lengths using the host editor's unit."""
        for field in (self._width, *self._points, *self._caption_gaps.values()):
            field.set_unit(unit)

    def show_pin(self, label, appearance, *, number, endpoint, limits, can_reset_position, colors, font_sizes):
        """@brief Bind controls to a resolved terminal, keeping inherited values available."""
        self._appearance, self._color_defaults = appearance, colors
        self._name.setText(label)
        self._name.setModified(False)
        self._number.setText(appearance.number or "")
        self._number.setPlaceholderText(number or "Automatic")
        self._number.setModified(False)
        for key, button in self._caption_resets.items():
            button.setEnabled(getattr(appearance, key) is not None)
        for key, combo in self._visibility.items():
            value = getattr(appearance, key)
            with QSignalBlocker(combo):
                combo.setCurrentIndex(0 if value is None else 1 if value else 2)
        for key, button in self._colors.items():
            explicit = getattr(appearance, key)
            button.setText(explicit.upper() if explicit else "Inherit")
            button.setStyleSheet(f"border-left: 8px solid {explicit or colors[key]};")
        self._width.set_value_mm((appearance.width or 0) / SYMBOL_UNITS_PER_MM)
        for key, field in self._caption_gaps.items():
            value = getattr(appearance, key)
            field.set_value_mm((_AUTOMATIC_GAP if value is None else value) / SYMBOL_UNITS_PER_MM)
        for key, control in self._font_families.items():
            control.set_family(getattr(appearance, key))
        for key, field in self._font_sizes.items():
            with QSignalBlocker(field):
                value = getattr(appearance, key)
                field.setValue(value if value is not None else font_sizes[key])
        for field, position, limit in zip(self._points, endpoint, limits, strict=True):
            field.set_range_mm(limit[0] / SYMBOL_UNITS_PER_MM, limit[1] / SYMBOL_UNITS_PER_MM)
            field.set_value_mm(position / SYMBOL_UNITS_PER_MM)
        self._reset_position.setEnabled(can_reset_position)
