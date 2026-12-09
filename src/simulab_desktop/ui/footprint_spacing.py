"""@brief Numeric spacing controls reusable in native and KiCad footprint editing."""

from collections.abc import Mapping
from math import hypot

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QComboBox, QGridLayout, QGroupBox, QLabel, QSizePolicy

from ..footprints.spacing import pad_half_span
from .editor_grid import LengthSpinBox
from .value_entry import bind_enter_commit


class PadSpacingControls(QGroupBox):
    """@brief Edit the selected pad's centre pitch or projected edge gap on one axis.
    @param name_prefix Object name prefix for integration with a host editor.
    @param parent Optional host widget.
    """

    move_requested = Signal(str, float)

    def __init__(self, name_prefix, parent=None):
        super().__init__("Pad spacing", parent)
        self._pads = {}
        self._selection = None
        self._span = 0.0
        self.reference = QComboBox()
        self.reference.setObjectName(f"{name_prefix}Reference")
        self.reference.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.reference.setMinimumContentsLength(6)
        self.axis = QComboBox()
        self.axis.setObjectName(f"{name_prefix}SpacingAxis")
        self.axis.addItem("X", "x")
        self.axis.addItem("Y", "y")
        self.pitch = self._measure(f"{name_prefix}Pitch", "Centre-to-centre distance on the selected axis.")
        self.gap = self._measure(f"{name_prefix}EdgeGap", "Distance between the projected pad edges on the selected axis. A negative value means overlap on that axis.")
        grid = QGridLayout(self)
        for row, col, label, widget in (
            (0, 0, "Reference", self.reference), (0, 2, "Axis", self.axis),
            (1, 0, "Pitch", self.pitch), (1, 2, "Edge gap", self.gap),
        ):
            caption = QLabel(label)
            caption.setBuddy(widget)
            grid.addWidget(caption, row, col)
            grid.addWidget(widget, row, col + 1)
            grid.setColumnStretch(col + 1, 1)
        self.reference.currentIndexChanged.connect(self._refresh)
        self.axis.currentIndexChanged.connect(self._refresh)
        self.pitch.value_mm_changed.connect(self._move)
        self.gap.value_mm_changed.connect(lambda distance: self._move(distance + self._span))
        self._refresh()

    @staticmethod
    def _measure(name, tip):
        control = LengthSpinBox(0, 99.99)
        control.setObjectName(name)
        control.setKeyboardTracking(False)
        control.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        control.setMinimumWidth(75)
        control.setToolTip(tip)
        bind_enter_commit(control)
        return control

    def set_unit(self, unit: str) -> None:
        """@brief Update the pitch and gap display without moving the selected pad.
        @param unit The display unit, mm or mil.
        """
        self.pitch.set_unit(unit)
        self.gap.set_unit(unit)

    def set_pads(self, pads: Mapping, selection: int | None) -> None:
        """@brief Refresh measurements using the current shape and dimensions.
        @param pads Pad geometry keyed by a stable editor index.
        @param selection Selected pad index or None.
        """
        previous = self.reference.currentData()
        self._pads, self._selection = pads, selection
        active = pads.get(selection)
        others = [index for index in pads if index != selection]
        with QSignalBlocker(self.reference):
            self.reference.clear()
            if active is not None and others:
                for index in others:
                    pad = pads[index]
                    label = pad.number or "Hole"
                    self.reference.addItem(f"{label} · {index + 1}", index)
                target = previous if previous in others else min(
                    others, key=lambda index: hypot(pads[index].x - active.x, pads[index].y - active.y),
                )
                self.reference.setCurrentIndex(self.reference.findData(target))
        self._refresh()

    def _refresh(self):
        active = self._pads.get(self._selection)
        other = self._pads.get(self.reference.currentData())
        self.setEnabled(active is not None and other is not None)
        if active is None or other is None:
            return
        axis = self.axis.currentData()
        signed_pitch = getattr(active, axis) - getattr(other, axis)
        self._span = pad_half_span(active, axis) + pad_half_span(other, axis)
        self._origin = getattr(other, axis)
        self._side = -1 if signed_pitch < 0 else 1
        capacity = 1000 - self._side * self._origin
        for control, low, high, value in (
            (self.pitch, 0, capacity, abs(signed_pitch)),
            (self.gap, -self._span, capacity - self._span, abs(signed_pitch) - self._span),
        ):
            with QSignalBlocker(control):
                control.set_range_mm(low, high)
                control.set_value_mm(value)

    def _move(self, pitch):
        # Keep the selected pad on its original side of the reference coordinate.
        if self.isEnabled():
            self.move_requested.emit(self.axis.currentData(), round(self._origin + self._side * max(0, pitch), 6))
