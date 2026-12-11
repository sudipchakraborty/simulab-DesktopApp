"""@brief Configurable schematic ink, independent of document and widget appearance."""

from collections.abc import Mapping
from functools import lru_cache
import re

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QColorDialog, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton

from ..core.ports import PORT_DEFAULT_NETS, PORT_KINDS


_FIELDS = (
    ("symbols", "General symbols", "#ad232d"),
    ("semiconductors", "Discrete semiconductors", "#9e4a10"),
    ("integrated", "ICs and controllers", "#7c2d58"),
    ("power", "Power symbols", "#a31644"),
    ("ports", "Connectors and flags", "#2457a6"),
    ("labels", "Labels and values", "#264892"),
    ("wires", "Default wire color", "#217647"),
)


def _hex_color(value):
    return value.lower() if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value) else None


def _luminance(color):
    values = color.getRgbF()[:3]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in values]
    return sum(weight * value for weight, value in zip((0.2126, 0.7152, 0.0722), linear))


def _contrast(color, page_luminance):
    first, second = sorted((_luminance(color), page_luminance))
    return (second + 0.05) / (first + 0.05)


@lru_cache(maxsize=256)
def _readable_color(requested, background):
    color = QColor(requested)
    page_luminance = _luminance(QColor(background))
    if _contrast(color, page_luminance) >= 4.5:
        return requested
    # Blend toward the stronger contrast extreme only as far as the ink needs.
    target = 0 if (page_luminance + 0.05) ** 2 >= 1.05 * 0.05 else 255
    for percent in range(5, 101, 5):
        channels = (round(value + (target - value) * percent / 100) for value in color.getRgb()[:3])
        result = QColor(*channels)
        if _contrast(result, page_luminance) >= 4.5:
            return result.name()
    return result.name()


def readable_schematic_color(color: QColor | str, background: QColor | str) -> QColor:
    """@brief Adapt a schematic ink to the surface it is drawn on.
    @param color Preferred drawing color.
    @param background Surface behind the drawing.
    """
    return QColor(_readable_color(QColor(color).name(), QColor(background).name()))


class SchematicColorProfile:
    """@brief Resolve customizable drawing colors against a supplied surface.
    @param overrides Optional mapping from color roles to six-digit RGB hex strings.
    """

    def __init__(self, overrides=None):
        if not isinstance(overrides, Mapping):
            overrides = {}
        self._settings = {role: _hex_color(overrides.get(role)) or default for role, _, default in _FIELDS}

    def settings(self) -> dict[str, str]:
        """@return Detached RGB settings for local application persistence."""
        return self._settings.copy()

    def color(self, role: str, background: QColor | str) -> QColor:
        """@brief Resolve a role to readable ink without changing the saved RGB preference.
        @param role Stable setting key from the profile.
        @param background Surface against which the stroke or label is drawn.
        @return Readable QColor for the requested drawing role.
        """
        return readable_schematic_color(self._settings[role], background)


def schematic_symbol_role(kind: str, definition: Mapping) -> str:
    """@brief Select the preferred drawing role from a component's catalogue type.
    @param kind Placed component kind.
    @param definition Registered definition with category and optional designator prefix.
    @return Profile role for the symbol and its leads.
    """
    category = definition.get("category")
    category = category.casefold() if isinstance(category, str) else ""
    prefix = definition.get("designatorPrefix")
    if kind in PORT_DEFAULT_NETS or category == "power":
        return "power"
    if kind in PORT_KINDS or category == "connectors":
        return "ports"
    if prefix in ("Q", "D") or category in ("transistors", "diodes", "leds", "optoelectronics"):
        return "semiconductors"
    # Some non-IC stock families use the registry's generic U reference prefix.
    if category in ("switches", "relays", "robotics"):
        return "symbols"
    if prefix == "U" or category in ("microcontroller", "microcontrollers"):
        return "integrated"
    return "symbols"


class SchematicColorsDialog(QDialog):
    """@brief Edit the local drawing profile without changing any project data.
    @param profile Current application color profile.
    @param parent Owning application window.
    """

    def __init__(self, profile: SchematicColorProfile, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Schematic colors")
        self.profile = profile
        self._fields = {}
        settings = profile.settings()
        form = QFormLayout(self)
        for role, title, _ in _FIELDS:
            field = QLineEdit(settings[role], self)
            field.setObjectName(f"schematicColor-{role}")
            field.setMaxLength(7)
            picker = QPushButton("Pick…", self)
            picker.setAutoDefault(False)
            picker.clicked.connect(lambda _checked=False, entry=field: self._pick(entry))
            row = QHBoxLayout()
            row.addWidget(field)
            row.addWidget(picker)
            self._fields[role] = field
            form.addRow(title, row)
        self._error = QLabel(self)
        self._error.setWordWrap(True)
        self._error.hide()
        form.addRow(self._error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
                                   | QDialogButtonBox.StandardButton.RestoreDefaults)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(self._reset)
        form.addRow(buttons)

    def _pick(self, field):
        color = QColorDialog.getColor(QColor(_hex_color(field.text().strip()) or "#000000"), self, "Schematic color")
        if color.isValid():
            field.setText(color.name())

    def _reset(self):
        for role, _, color in _FIELDS:
            self._fields[role].setText(color)
        self._error.hide()

    def accept(self):
        """@brief Apply edits only when every configured color is valid."""
        values = {}
        for role, title, _ in _FIELDS:
            field = self._fields[role]
            color = _hex_color(field.text().strip())
            if color is None:
                self._error.setText(f"Enter a six-digit hex color for {title.lower()}.")
                self._error.show()
                field.setFocus()
                return
            values[role] = color
        self.profile = SchematicColorProfile(values)
        super().accept()
