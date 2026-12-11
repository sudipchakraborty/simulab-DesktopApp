"""@brief Editable filename preferences for schematic exports."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QLineEdit, QWidget

from ..core.export_names import (DEFAULT_EXPORT_NAME_PRESET, EXPORT_NAME_PRESETS, export_file_stem,
                                 validate_export_pattern)


class ExportFilenameFields(QWidget):
    """@brief Present export naming presets and preview a custom pattern.
    @param project_name Project used in the filename example.
    @param preset Current filename mode.
    @param custom_pattern Most recent valid custom pattern.
    @param parent Optional host settings dialog.
    """

    validity_changed = Signal(bool)

    def __init__(self, project_name: str, preset: str, custom_pattern: str, parent=None):
        super().__init__(parent)
        self._project_name = project_name
        self._last_valid_pattern = validate_export_pattern(custom_pattern)
        self._valid = True

        self._form = QFormLayout(self)
        self._form.setContentsMargins(0, 0, 0, 0)
        self._preset = QComboBox(self)
        self._preset.setObjectName("exportNamePreset")
        self._preset.addItem("Project name + date (DDMMYY)", "project_date")
        self._preset.addItem("Date (DDMMYY) + project name", "date_project")
        self._preset.addItem("Custom", "custom")
        index = self._preset.findData(preset)
        self._preset.setCurrentIndex(index if index >= 0 else self._preset.findData(DEFAULT_EXPORT_NAME_PRESET))
        format_label = QLabel("Export filename pattern", self)
        format_label.setBuddy(self._preset)
        self._form.addRow(format_label, self._preset)

        self._pattern = QLineEdit(self._last_valid_pattern, self)
        self._pattern.setObjectName("exportNamePattern")
        pattern_label = QLabel("Custom pattern", self)
        pattern_label.setBuddy(self._pattern)
        self._form.addRow(pattern_label, self._pattern)

        self._tokens = QLabel("Use {project}, {ddmmyy}, {yyyymmdd}, {yyyy}, {mm}, or {dd}.", self)
        self._tokens.setWordWrap(True)
        self._form.addRow(self._tokens)

        self._preview = QLabel(self)
        self._preview.setObjectName("exportNamePreview")
        self._preview.setTextFormat(Qt.TextFormat.PlainText)
        self._preview.setWordWrap(True)
        self._preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._preview.setAccessibleName("Example export filename")
        self._form.addRow("Example filename", self._preview)

        self._error = QLabel(self)
        self._error.setObjectName("exportNameError")
        self._error.setTextFormat(Qt.TextFormat.PlainText)
        self._error.setWordWrap(True)
        self._form.addRow(self._error)

        self._preset.currentIndexChanged.connect(self._refresh)
        self._pattern.textChanged.connect(self._refresh)
        self._refresh()

    def is_valid(self) -> bool:
        """@return Whether the selected filename pattern can be saved."""
        return self._valid

    def preferences(self) -> tuple[str, str]:
        """@return Selected mode and retained custom pattern for the local settings."""
        preset = self._preset.currentData()
        pattern = validate_export_pattern(self._pattern.text()) if preset == "custom" else self._last_valid_pattern
        return preset, pattern

    def _refresh(self):
        preset = self._preset.currentData()
        custom = preset == "custom"
        self._form.setRowVisible(self._pattern, custom)
        self._form.setRowVisible(self._tokens, custom)
        try:
            pattern = validate_export_pattern(self._pattern.text()) if custom else EXPORT_NAME_PRESETS[preset]
            filename = f"{export_file_stem(self._project_name, pattern)}.pdf"
        except ValueError as error:
            filename, message = "", str(error)
        else:
            message = ""
            if custom:
                self._last_valid_pattern = pattern
        self._preview.setText(filename)
        self._form.setRowVisible(self._preview, bool(filename))
        self._error.setText(message)
        self._form.setRowVisible(self._error, bool(message))
        if self._valid != bool(filename):
            self._valid = bool(filename)
            self.validity_changed.emit(self._valid)
