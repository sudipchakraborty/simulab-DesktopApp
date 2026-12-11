"""@brief Native editor for schematic wire color and stroke width."""

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton)

from ..components import SYMBOL_UNITS_PER_MM
from ..core.schematic_geometry import (DEFAULT_WIRE_WIDTH, WIRE_WIDTH_MAX, WIRE_WIDTH_MIN,
                                       validate_wire_color, wire_uses_profile_color)
from .editor_grid import LengthSpinBox
from .editor_preferences import editor_preferences
from .theme import canvas_colors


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
        self.use_profile_color = False
        form = QFormLayout(self)
        preferences = editor_preferences()
        self.profile_color = preferences.schematic_colors.color("wires", canvas_colors()["page"])
        colors = {None if wire_uses_profile_color(wire) else wire["color"].lower() for wire in wires}
        self.color_field = QLineEdit((next(iter(colors)) or "") if len(colors) == 1 else "")
        self.color_field.setObjectName("wireAppearanceColor")
        self.color_field.setMaxLength(7)
        placeholder = "Mixed colors — keep existing"
        if colors == {None}:
            placeholder = f"Profile color ({self.profile_color.name()})"
        self.color_field.setPlaceholderText(placeholder)
        self.color_field.setToolTip("Use a six-digit color such as #217647.")
        pick = QPushButton("Pick…")
        pick.setAutoDefault(False)
        pick.clicked.connect(self._pick_color)
        color_row = QHBoxLayout()
        color_row.addWidget(self.color_field, 1)
        color_row.addWidget(pick)
        form.addRow("Color", color_row)
        self.restore_profile = QCheckBox("Use profile color")
        self.restore_profile.toggled.connect(self.color_field.setDisabled)
        self.restore_profile.toggled.connect(pick.setDisabled)
        form.addRow(self.restore_profile)
        widths = {wire.get("strokeWidth", DEFAULT_WIRE_WIDTH) for wire in wires}
        self.width_field = LengthSpinBox(WIRE_WIDTH_MIN / SYMBOL_UNITS_PER_MM, WIRE_WIDTH_MAX / SYMBOL_UNITS_PER_MM,
                                         step_mm=0.5 / SYMBOL_UNITS_PER_MM)
        self.width_field.setObjectName("wireAppearanceWidth")
        self.width_field.set_unit(preferences.unit)
        preferences.unit_changed.connect(self.width_field.set_unit)
        width = next(iter(widths)) if len(widths) == 1 else DEFAULT_WIRE_WIDTH
        self.width_field.set_value_mm(width / SYMBOL_UNITS_PER_MM)
        self._initial_width_mm = self.width_field.value_mm()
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
        chosen = QColorDialog.getColor(current if current.isValid() else self.profile_color, self, "Wire color")
        if chosen.isValid():
            self.color_field.setText(chosen.name())

    def accept(self):
        """@brief Validate the edited entries and preserve unspecified mixed styles."""
        self.use_profile_color = self.restore_profile.isChecked()
        color = "" if self.use_profile_color else self.color_field.text().strip()
        try:
            self.color = validate_wire_color(color) if color else None
        except ValueError as error:
            self.error.setText(str(error))
            return
        width = self.width_field.value_mm()
        change_width = (width != self._initial_width_mm if self.override_width is None
                        else self.override_width.isChecked())
        self.width = round(width * SYMBOL_UNITS_PER_MM, 6) if change_width else None
        super().accept()
