"""@brief Shared physical grid and length controls for native editors."""

from dataclasses import replace

from PySide6.QtCore import QObject, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (QAbstractButton, QApplication, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QLineEdit,
                               QWidget)

from ..core.units import SYMBOL_UNITS_PER_MM
from .editor_preferences import DEFAULT_GRID_RESOLUTION, editor_preferences
from .schematic_grid import GRID_SPACINGS, GRID_STYLES, SchematicGridSettings


MIL_IN_MM = 0.0254
GRID_PRESETS_MM = (2.54, 1.27, 0.508, 0.254)
_UNIT_IN_MM = {"mm": 1.0, "mil": MIL_IN_MM}


def format_length_mm(value: float, unit: str, *, decimals: int = 6) -> str:
    """@brief Convert a millimetre length into a concise number for a view.
    @param value Length in millimetres.
    @param unit Display unit, mm or mil.
    @param decimals Maximum number of fractional digits.
    @return Formatted number without a unit suffix.
    """
    number = f"{value / _UNIT_IN_MM[unit]:.{decimals}f}"
    if "." in number:
        number = number.rstrip("0").rstrip(".")
    return "0" if number == "-0" else number


class EditorGridSettings(QObject):
    """@brief Select either the application schematic grid or an independent physical grid.
    @param parent Optional Qt owner.
    @param spacing_mm Initial physical spacing, or None for the host's automatic grid.
    @param preferences Optional source of authoring defaults for the owning app.
    @param schematic Use the shared schematic grid for resolution, style and updates.
    """

    unit_changed = Signal(str)
    spacing_changed = Signal(object)

    def __init__(self, parent=None, *, spacing_mm: float | None = None, preferences=None, schematic=False):
        super().__init__(parent)
        self.preferences = preferences if preferences is not None else editor_preferences()
        self._schematic = schematic
        self._unit = self.preferences.unit
        self.preferences.unit_changed.connect(self.set_unit)
        self._spacing_mm = spacing_mm
        if schematic:
            self.presets_mm = tuple(spacing / SYMBOL_UNITS_PER_MM for spacing in reversed(GRID_SPACINGS))
            self.preferences.schematic_grid_changed.connect(self._refresh_schematic_grid)
        elif spacing_mm is None:
            self.presets_mm = (None, *GRID_PRESETS_MM)
        else:
            self.presets_mm = tuple(sorted({spacing_mm, *GRID_PRESETS_MM}, reverse=True))

    @property
    def unit(self) -> str:
        """@brief Return the currently displayed unit."""
        return self._unit

    @property
    def spacing_mm(self) -> float | None:
        """@brief Return the selected base spacing, or None for automatic spacing."""
        grid = self.schematic_grid
        if grid is not None:
            return grid.spacing / SYMBOL_UNITS_PER_MM
        return self._spacing_mm

    @property
    def snap_spacing_mm(self) -> float | None:
        """@brief Return the effective snap spacing, or None for the canvas's automatic grid."""
        spacing = self.spacing_mm
        return self.refine_spacing_mm(spacing) if spacing is not None else None

    def refine_spacing_mm(self, spacing_mm: float) -> float:
        """@brief Apply the global grid subdivisions to a physical base spacing.
        @param spacing_mm Unsubdivided grid pitch in millimetres.
        @return Effective snap interval in millimetres.
        """
        return spacing_mm / self.preferences.grid_resolution

    @property
    def schematic_grid(self) -> SchematicGridSettings | None:
        """@brief Return the active schematic profile for editors using the shared grid."""
        return self.preferences.schematic_grid if self._schematic else None

    def set_unit(self, unit: str) -> None:
        """@brief Change display units without changing physical spacing.
        @param unit Display unit, mm or mil.
        """
        if unit in _UNIT_IN_MM and unit != self._unit:
            self._unit = unit
            self.unit_changed.emit(unit)

    def set_spacing_mm(self, spacing_mm: float | None) -> None:
        """@brief Select an available physical resolution in millimetres.
        @param spacing_mm Spacing in millimetres, or None for an automatic grid.
        """
        if spacing_mm not in self.presets_mm or spacing_mm == self.spacing_mm:
            return
        grid = self.schematic_grid
        if grid is not None:
            spacing = round(spacing_mm * SYMBOL_UNITS_PER_MM)
            self.preferences.set_schematic_grid(replace(grid, spacing=spacing))
        else:
            self._spacing_mm = spacing_mm
            self.spacing_changed.emit(spacing_mm)

    def set_grid_style(self, style: str) -> None:
        """@brief Set the appearance of the shared schematic grid.
        @param style Dots or lines, by stable ID.
        """
        grid = self.schematic_grid
        if grid is not None and style in GRID_STYLES:
            self.preferences.set_schematic_grid(replace(grid, style=style))

    def bind_default_snap(self, toggle: QAbstractButton) -> None:
        """@brief Default to snapping on a refined grid until the user chooses locally.
        @param toggle Checkable Snap control owned by the same editor as these settings.
        """
        self._snap_toggle = toggle
        self._snap_manually_set = False
        toggle.clicked.connect(self._remember_snap_choice)
        self.preferences.grid_resolution_changed.connect(self._apply_snap_default)
        self._apply_snap_default(self.preferences.grid_resolution)

    def _remember_snap_choice(self) -> None:
        self._snap_manually_set = True

    def _apply_snap_default(self, resolution: int) -> None:
        if not self._snap_manually_set:
            self._snap_toggle.setChecked(resolution > DEFAULT_GRID_RESOLUTION)

    def _refresh_schematic_grid(self, grid):
        self.spacing_changed.emit(grid.spacing / SYMBOL_UNITS_PER_MM)


class EditorGridControls(QWidget):
    """@brief Compact toolbar selector for grid style, resolution and displayed units.
    @param settings Grid preference shared with the host view.
    @param prefix Object name prefix for the toolbar selectors.
    @param parent Optional owning widget.
    """

    def __init__(self, settings: EditorGridSettings, prefix: str, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.resolution = QComboBox()
        self.resolution.setObjectName(f"{prefix}GridResolution")
        self.resolution.setAccessibleName("Grid resolution")
        self.resolution.setToolTip("Spacing between snap points")
        self.units = QComboBox()
        self.units.setObjectName(f"{prefix}GridUnit")
        self.units.setAccessibleName("Measurement unit")
        self.units.setToolTip("Display dimensions in millimetres or mils (thousandths of an inch)")
        self.units.addItems(list(_UNIT_IN_MM))
        caption = QLabel("Grid")
        caption.setBuddy(self.resolution)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(caption)
        if settings.schematic_grid is not None:
            style = QComboBox()
            self._style = style
            style.setObjectName(f"{prefix}GridStyle")
            style.setAccessibleName("Grid style")
            style.setToolTip("Grid style shared by schematic editors")
            for key, label in GRID_STYLES.items():
                style.addItem(label, key)
            self._display_style(settings.schematic_grid)
            style.currentIndexChanged.connect(self._select_style)
            settings.preferences.schematic_grid_changed.connect(self._display_style)
            layout.addWidget(style)
        layout.addWidget(self.resolution)
        layout.addWidget(self.units)
        self._display_unit(settings.unit)
        self.units.currentTextChanged.connect(settings.set_unit)
        self.resolution.currentIndexChanged.connect(self._select_spacing)
        settings.unit_changed.connect(self._display_unit)
        settings.spacing_changed.connect(self._display_spacing)
        settings.preferences.grid_resolution_changed.connect(self._refresh_resolutions)

    def _select_spacing(self, index: int) -> None:
        if index >= 0:
            self.settings.set_spacing_mm(self.resolution.itemData(index))

    def _select_style(self, index: int) -> None:
        if index >= 0:
            self.settings.set_grid_style(self._style.itemData(index))

    def _display_style(self, settings: SchematicGridSettings) -> None:
        with QSignalBlocker(self._style):
            self._style.setCurrentIndex(self._style.findData(settings.style))

    def _refresh_resolutions(self) -> None:
        self._display_unit(self.settings.unit)

    def _display_unit(self, unit: str) -> None:
        with QSignalBlocker(self.units), QSignalBlocker(self.resolution):
            self.units.setCurrentText(unit)
            self.resolution.clear()
            decimals = 4 if self.settings.schematic_grid is not None and unit == "mm" else 3
            if self.settings.preferences.grid_resolution > 1:
                decimals = 6 if unit == "mm" else 4
            for spacing in self.settings.presets_mm:
                label = ("Auto" if spacing is None else
                         format_length_mm(self.settings.refine_spacing_mm(spacing), unit, decimals=decimals))
                self.resolution.addItem(label, spacing)
            self._display_spacing(self.settings.spacing_mm)

    def _display_spacing(self, spacing: float | None) -> None:
        with QSignalBlocker(self.resolution):
            self.resolution.setCurrentIndex(self.settings.presets_mm.index(spacing))


class _ClickReplaceLineEdit(QLineEdit):
    def __init__(self, spin_box):
        super().__init__(spin_box)
        self._spin_box = spin_box
        self._press = None

    def mousePressEvent(self, event):
        self._press = event.position() if event.button() == Qt.MouseButton.LeftButton else None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        press, self._press = self._press, None
        super().mouseReleaseEvent(event)
        if (press is not None and event.button() == Qt.MouseButton.LeftButton
                and (event.position() - press).manhattanLength() < QApplication.startDragDistance()):
            self._spin_box.selectAll()


class LengthSpinBox(QDoubleSpinBox):
    """@brief Edit a millimetre-backed length while displaying mm or mil.
    @param minimum_mm Lower bound in millimetres.
    @param maximum_mm Upper bound in millimetres.
    @param parent Optional owning widget.
    @param decimals Precision of the displayed value.
    @param step_mm Arrow and wheel increment in millimetres.
    @param replace_on_click Select the numeric value on a single click, retaining the unit suffix.
    """

    value_mm_changed = Signal(float)

    def __init__(self, minimum_mm: float, maximum_mm: float, parent=None, *, decimals=6, step_mm=0.1,
                 replace_on_click=False):
        super().__init__(parent)
        if replace_on_click:
            self.setLineEdit(_ClickReplaceLineEdit(self))
        self._unit = "mm"
        self._mm = 0.0
        self._step_mm = step_mm
        self.setDecimals(decimals)
        self.setKeyboardTracking(False)
        self.set_range_mm(minimum_mm, maximum_mm)
        self.valueChanged.connect(self._store_edit)

    def set_unit(self, unit: str) -> None:
        """@brief Change the display unit without emitting a geometry edit.
        @param unit Display unit, mm or mil.
        """
        if unit in _UNIT_IN_MM and unit != self._unit:
            self._unit = unit
            self._refresh()

    def set_range_mm(self, minimum_mm: float, maximum_mm: float) -> None:
        """@brief Set bounds in millimetres and refresh the displayed range.
        @param minimum_mm Lower bound in millimetres.
        @param maximum_mm Upper bound in millimetres.
        """
        self._minimum_mm, self._maximum_mm = minimum_mm, maximum_mm
        self._mm = self._bounded(self._mm)
        self._refresh()

    def value_mm(self) -> float:
        """@brief Return the canonical value in millimetres."""
        return self._mm

    def set_value_mm(self, value: float) -> None:
        """@brief Display an existing canonical measurement without rounding it.
        @param value Canonical measurement in millimetres.
        """
        self._mm = self._bounded(value)
        with QSignalBlocker(self):
            self.setValue(self._mm / _UNIT_IN_MM[self._unit])

    def textFromValue(self, value: float) -> str:
        """@brief Format displayed measurements without trailing zeroes."""
        text = super().textFromValue(value)
        integer, separator, digits = text.partition(self.locale().decimalPoint())
        digits = digits.rstrip(self.locale().zeroDigit())
        return integer + separator + digits if digits else integer

    def _bounded(self, value: float) -> float:
        return min(self._maximum_mm, max(self._minimum_mm, value))

    def _refresh(self) -> None:
        factor = _UNIT_IN_MM[self._unit]
        with QSignalBlocker(self):
            self.setRange(self._minimum_mm / factor, self._maximum_mm / factor)
            self.setSingleStep(self._step_mm / factor)
            self.setSuffix(f" {self._unit}")
            self.setValue(self._mm / factor)

    def _store_edit(self, shown: float) -> None:
        self._mm = self._bounded(round(shown * _UNIT_IN_MM[self._unit], self.decimals() + 2))
        self.value_mm_changed.emit(self._mm)
