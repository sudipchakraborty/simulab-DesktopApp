"""@brief Editable center-guide controls for the global settings dialog."""

from PySide6.QtWidgets import QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QPushButton

from .center_guides import CENTER_GUIDE_STYLES, CENTER_GUIDE_WIDTH_MAX, CENTER_GUIDE_WIDTH_MIN, CenterGuideSettings
from .schematic_colors import ColorSwatch
from .theme import canvas_colors


class CenterGuideFields(QGroupBox):
    """@brief Edit the symbol drawing guide style in a separate settings draft.
    @param settings Application-wide defaults for the symbol drawing center guides.
    @param parent Optional owning settings dialog.
    """

    def __init__(self, settings: CenterGuideSettings, parent=None):
        super().__init__("Symbol center guides", parent)
        self._color = settings.color
        form = QFormLayout(self)
        self._visible = QCheckBox("Show on the symbol canvas", self)
        self._visible.setObjectName("symbolCenterGuideVisible")
        self._visible.setChecked(settings.visible)
        form.addRow(self._visible)

        self._style = QComboBox(self)
        self._style.setObjectName("symbolCenterGuideStyle")
        for style, label in CENTER_GUIDE_STYLES.items():
            self._style.addItem(label, style)
        self._style.setCurrentIndex(self._style.findData(settings.style))
        form.addRow("Line style", self._style)

        self._width = QDoubleSpinBox(self)
        self._width.setObjectName("symbolCenterGuideWidth")
        self._width.setRange(CENTER_GUIDE_WIDTH_MIN, CENTER_GUIDE_WIDTH_MAX)
        self._width.setDecimals(1)
        self._width.setSingleStep(0.5)
        self._width.setSuffix(" px")
        self._width.setValue(settings.width)
        self._width.setToolTip("Guide thickness on screen, independent of zoom")
        form.addRow("Line width", self._width)

        color_row = QHBoxLayout()
        self._swatch = ColorSwatch(settings.resolved_color(canvas_colors()["ink"]), "Center guide color", self)
        self._swatch.setObjectName("symbolCenterGuideColor")
        self._swatch.clicked.connect(self._pick_color)
        self._reset = QPushButton("Use theme color", self)
        self._reset.setObjectName("symbolCenterGuideThemeColor")
        self._reset.setAutoDefault(False)
        self._reset.clicked.connect(lambda: self._set_color(""))
        color_row.addWidget(self._swatch)
        color_row.addWidget(self._reset)
        color_row.addStretch()
        form.addRow("Color", color_row)
        self._visible.toggled.connect(self._update_controls)
        self._update_controls()

    def preferences(self) -> CenterGuideSettings:
        """@return The validated draft choices for application-wide persistence."""
        return CenterGuideSettings(self._style.currentData(), self._width.value(), self._color,
                                   visible=self._visible.isChecked())

    def _update_controls(self):
        visible = self._visible.isChecked()
        for field in (self._style, self._width, self._swatch):
            field.setEnabled(visible)
        self._reset.setEnabled(visible and bool(self._color))

    def _set_color(self, value):
        self._color = value
        self._swatch.set_color(self.preferences().resolved_color(canvas_colors()["ink"]))
        self._update_controls()

    def _pick_color(self):
        selected = QColorDialog.getColor(self._swatch.color, self, "Center guide color")
        if selected.isValid():
            self._set_color(selected.name())
