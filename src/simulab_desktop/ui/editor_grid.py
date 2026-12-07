"""@brief Shared physical grid and length controls for native editors."""

from math import ceil, floor, log2

from PySide6.QtCore import QObject, QSignalBlocker, Signal
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QWidget

from .editor_preferences import editor_preferences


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


def visible_grid_step(spacing: float, scale: float, minimum_pixels: float = 12) -> float:
    """@brief Thin a physical grid at low zoom while retaining its snap alignment.
    @param spacing Actual snap spacing in scene units.
    @param scale Visible pixels per scene unit.
    @param minimum_pixels Target minimum distance between rendered lines or dots.
    @return An integer multiple of the snap spacing.
    """
    ratio = minimum_pixels / (spacing * scale)
    return spacing * 2 ** max(0, ceil(log2(ratio)))


def snap_grid_coordinate(value: float, spacing: float, limit: float) -> float:
    """@brief Keep a coordinate within the document bounds and on the selected grid.
    @param value Candidate coordinate in scene units.
    @param spacing Snap spacing in the same units, or zero for free placement.
    @param limit Maximum absolute coordinate.
    @return Bounded placement coordinate.
    """
    if not spacing:
        return min(limit, max(-limit, value))
    max_index = floor(limit / spacing)
    index = min(max_index, max(-max_index, round(value / spacing)))
    return index * spacing


class EditorGridSettings(QObject):
    """@brief Share a grid preference between an editor and its drawing tools.
    @param parent Optional Qt owner.
    @param spacing_mm Initial physical spacing, or None for the host's automatic grid.
    @param preferences Optional source of authoring defaults for the owning app.
    """

    unit_changed = Signal(str)
    spacing_changed = Signal(object)

    def __init__(self, parent=None, *, spacing_mm: float | None = None, preferences=None):
        super().__init__(parent)
        self.preferences = preferences if preferences is not None else editor_preferences()
        self._unit = self.preferences.unit
        self.preferences.unit_changed.connect(self.set_unit)
        self._spacing_mm = spacing_mm
        physical = set(GRID_PRESETS_MM)
        if spacing_mm is not None:
            physical.add(spacing_mm)
        self.presets_mm = tuple(sorted(physical, reverse=True))
        if spacing_mm is None:
            self.presets_mm = (None, *self.presets_mm)

    @property
    def unit(self) -> str:
        """@brief Return the currently displayed unit."""
        return self._unit

    @property
    def spacing_mm(self) -> float | None:
        """@brief Return the physical resolution, or None for automatic spacing."""
        return self._spacing_mm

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
        if spacing_mm in self.presets_mm and spacing_mm != self._spacing_mm:
            self._spacing_mm = spacing_mm
            self.spacing_changed.emit(spacing_mm)


class EditorGridControls(QWidget):
    """@brief Compact toolbar selector for grid resolution and displayed units.
    @param settings Grid preference shared with the host view.
    @param prefix Object name prefix for the two selectors.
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
        layout.addWidget(self.resolution)
        layout.addWidget(self.units)
        self._display_unit(settings.unit)
        self.units.currentTextChanged.connect(settings.set_unit)
        self.resolution.currentIndexChanged.connect(self._select_spacing)
        settings.unit_changed.connect(self._display_unit)
        settings.spacing_changed.connect(self._display_spacing)

    def _select_spacing(self, index: int) -> None:
        if index >= 0:
            self.settings.set_spacing_mm(self.resolution.itemData(index))

    def _display_unit(self, unit: str) -> None:
        with QSignalBlocker(self.units), QSignalBlocker(self.resolution):
            self.units.setCurrentText(unit)
            self.resolution.clear()
            for spacing in self.settings.presets_mm:
                label = "Auto" if spacing is None else format_length_mm(spacing, unit, decimals=3)
                self.resolution.addItem(label, spacing)
            self._display_spacing(self.settings.spacing_mm)

    def _display_spacing(self, spacing: float | None) -> None:
        with QSignalBlocker(self.resolution):
            self.resolution.setCurrentIndex(self.settings.presets_mm.index(spacing))


class LengthSpinBox(QDoubleSpinBox):
    """@brief Edit a millimetre-backed length while displaying mm or mil.
    @param minimum_mm Lower bound in millimetres.
    @param maximum_mm Upper bound in millimetres.
    @param parent Optional owning widget.
    @param decimals Precision of the displayed value.
    @param step_mm Arrow and wheel increment in millimetres.
    """

    value_mm_changed = Signal(float)

    def __init__(self, minimum_mm: float, maximum_mm: float, parent=None, *, decimals=6, step_mm=0.1):
        super().__init__(parent)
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
