"""@brief Edit the colors displayed on native and KiCad footprint previews."""

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QVBoxLayout)

from ..footprints.preview_style import FootprintPreviewColors


class FootprintColorsDialog(QDialog):
    """@brief Choose preview colors for the current footprint.
    @param colors Current preview colors supplied by the host.
    """

    def __init__(self, colors: FootprintPreviewColors, parent=None):
        super().__init__(parent)
        self.setObjectName("footprintPreviewColorsDialog")
        self.setWindowTitle("Footprint Preview Colors")
        self.colors = colors
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.fields = {}
        for field, title in (("copper", "Copper fill"), ("outline", "Outline strokes")):
            row = QHBoxLayout()
            color = QLineEdit(getattr(colors, field))
            color.setPlaceholderText("Default")
            color.setAccessibleName(title)
            color.setObjectName(f"footprintPreviewColor_{field}")
            color.setMaxLength(7)
            select = QPushButton("Pick…")
            select.setAutoDefault(False)
            select.clicked.connect(lambda _checked=False, control=color: self._pick(control))
            row.addWidget(color, 1)
            row.addWidget(select)
            self.fields[field] = color
            form.addRow(title, row)
        layout.addLayout(form)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel |
                                   QDialogButtonBox.StandardButton.RestoreDefaults)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(self._restore)
        layout.addWidget(buttons)

    def _pick(self, control):
        selected = QColorDialog.getColor(QColor(control.text()), self, "Choose Preview Color")
        if selected.isValid():
            control.setText(selected.name())

    def _restore(self):
        for control in self.fields.values():
            control.clear()

    def accept(self):
        try:
            self.colors = FootprintPreviewColors(**{key: field.text().strip() for key, field in self.fields.items()})
        except ValueError as error:
            self.status.setText(str(error))
            return
        super().accept()
