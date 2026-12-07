"""@brief Native editor for schematic wire color and stroke width."""

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton)

from ..components import SYMBOL_UNITS_PER_MM
from ..core.schematic_geometry import DEFAULT_WIRE_WIDTH, WIRE_WIDTH_MAX, WIRE_WIDTH_MIN, validate_wire_color
from .editor_grid import LengthSpinBox
from .editor_preferences import editor_preferences


class WireAppearanceDialog(QDialog):
    """@brief Edit the visual style of one wire or a mixed wire selection.
    @param wires Nonempty list of selected native wire documents.
    @param parent Owning canvas window.
    """

    def __init__(self, wires: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Wire Appearance")
        self.setObjectName("wireAppearanceDialog")
        self.color = None
        self.width = None
        form = QFormLayout(self)
        colors = {wire["color"].lower() for wire in wires}
        self.color_field = QLineEdit(next(iter(colors)) if len(colors) == 1 else "")
        self.color_field.setObjectName("wireAppearanceColor")
        self.color_field.setMaxLength(7)
        self.color_field.setPlaceholderText("Mixed colors — keep existing")
        self.color_field.setToolTip("Use a six-digit color such as #5bbfa8.")
        pick = QPushButton("Pick…")
        pick.setAutoDefault(False)
        pick.clicked.connect(self._pick_color)
        color_row = QHBoxLayout()
        color_row.addWidget(self.color_field, 1)
        color_row.addWidget(pick)
        form.addRow("Color", color_row)
        widths = {wire.get("strokeWidth", DEFAULT_WIRE_WIDTH) for wire in wires}
        self.width_field = LengthSpinBox(WIRE_WIDTH_MIN / SYMBOL_UNITS_PER_MM, WIRE_WIDTH_MAX / SYMBOL_UNITS_PER_MM,
                                         step_mm=0.5 / SYMBOL_UNITS_PER_MM)
        self.width_field.setObjectName("wireAppearanceWidth")
        preferences = editor_preferences()
        self.width_field.set_unit(preferences.unit)
        preferences.unit_changed.connect(self.width_field.set_unit)
        width = next(iter(widths)) if len(widths) == 1 else DEFAULT_WIRE_WIDTH
        self.width_field.set_value_mm(width / SYMBOL_UNITS_PER_MM)
        if len(widths) == 1:
            self.override_width = None
            form.addRow("Stroke width", self.width_field)
        else:
            self.override_width = QCheckBox("Set width for all")
            self.width_field.setEnabled(False)
            self.override_width.toggled.connect(self.width_field.setEnabled)
            width_row = QHBoxLayout()
            width_row.addWidget(self.override_width)
            width_row.addWidget(self.width_field)
            form.addRow("Mixed widths", width_row)
        self.error = QLabel()
        self.error.setWordWrap(True)
        form.addRow(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _pick_color(self):
        current = QColor(self.color_field.text())
        chosen = QColorDialog.getColor(current if current.isValid() else QColor("#5bbfa8"), self, "Wire color")
        if chosen.isValid():
            self.color_field.setText(chosen.name())

    def accept(self):
        """@brief Validate the edited entries and preserve unspecified mixed styles."""
        color = self.color_field.text().strip()
        try:
            self.color = validate_wire_color(color) if color else None
        except ValueError as error:
            self.error.setText(str(error))
            return
        if self.override_width is None or self.override_width.isChecked():
            self.width = round(self.width_field.value_mm() * SYMBOL_UNITS_PER_MM, 6)
        super().accept()
