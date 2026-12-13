"""@brief Reusable Properties page for native schematic drawings."""

from collections.abc import Mapping

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QComboBox, QDoubleSpinBox, QFormLayout, QLabel, QLineEdit,
                               QScrollArea, QSpinBox, QWidget)

from ..core.schematic_drawings import (DEFAULT_DRAWING_STYLE, DRAWING_FONT_SIZE_RANGE, DRAWING_LINE_STYLES,
                                       DRAWING_LINE_WIDTH_RANGE, MAX_DRAWING_TEXT)
from .schematic_colors import ColorSwatch


DRAWING_PROPERTIES_SETTING = "schematicDrawingStyle"


class SchematicDrawingProperties(QScrollArea):
    """@brief Edit a selected drawing or the style of a drawing being placed.
    @param parent Optional Qt owner. The host provides and persists the values.
    """

    property_edited = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("schematic-drawing-properties")
        self.setWidgetResizable(True)
        self._refreshing = False
        self._placing = False
        body = QWidget()
        self.setWidget(body)
        self._form = QFormLayout(body)
        self._form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.heading = QLabel()
        self.heading.setStyleSheet("font-weight: 600;")
        self._form.addRow(self.heading)

        self.stroke = ColorSwatch(QColor(DEFAULT_DRAWING_STYLE["strokeColor"]), "Drawing color")
        self.fill = ColorSwatch(QColor(DEFAULT_DRAWING_STYLE["fillColor"]), "Fill color")
        self.width = QDoubleSpinBox()
        self.width.setRange(*DRAWING_LINE_WIDTH_RANGE)
        self.width.setSingleStep(0.5)
        self.width.setKeyboardTracking(False)
        self.line_style = QComboBox()
        for style in DRAWING_LINE_STYLES:
            self.line_style.addItem(style.title(), style)
        self.fill_mode = QComboBox()
        self.fill_mode.addItem("Transparent", False)
        self.fill_mode.addItem("Filled", True)
        self.font_size = QSpinBox()
        self.font_size.setRange(*DRAWING_FONT_SIZE_RANGE)
        self.font_size.setKeyboardTracking(False)
        self.text = QLineEdit()
        self.text.setMaxLength(MAX_DRAWING_TEXT)
        self.text.setPlaceholderText("Enter schematic text")

        for title, field in (("Text", self.text), ("Font size", self.font_size), ("Drawing color", self.stroke),
                             ("Line width", self.width), ("Line style", self.line_style),
                             ("Fill", self.fill_mode), ("Fill color", self.fill)):
            self._form.addRow(title, field)

        self.stroke.clicked.connect(lambda: self._pick(self.stroke, "strokeColor"))
        self.fill.clicked.connect(lambda: self._pick(self.fill, "fillColor"))
        self.width.valueChanged.connect(lambda value: self._edit("lineWidth", value))
        self.line_style.currentIndexChanged.connect(lambda _: self._edit("lineStyle", self.line_style.currentData()))
        self.fill_mode.currentIndexChanged.connect(lambda _: self._edit("filled", self.fill_mode.currentData()))
        self.font_size.valueChanged.connect(lambda value: self._edit("fontSize", value))
        self.text.textEdited.connect(self._preview_text)
        self.text.editingFinished.connect(lambda: self._edit("text", self.text.text()))

    def set_values(self, kind: str, style: Mapping, text: str = "", *, placing: bool = False) -> None:
        """@brief Present the fields relevant to the selected drawing or active tool.
        @param kind Drawing type from the workspace schema.
        @param style Validated drawing colors, widths and appearance.
        @param text Text content, when editing a text object.
        @param placing Enable live text preview before placement.
        """
        self._refreshing = True
        try:
            self._placing = placing
            self.heading.setText(f"New {kind}" if placing else kind.capitalize())
            is_text = kind == "text"
            can_fill = kind in {"rectangle", "circle", "polygon"}
            for field in (self.text, self.font_size):
                self._form.setRowVisible(field, is_text)
            for field in (self.width, self.line_style):
                self._form.setRowVisible(field, not is_text)
            self._form.setRowVisible(self.fill_mode, can_fill)
            self._form.setRowVisible(self.fill, can_fill)
            self.fill.setEnabled(style["filled"])
            self.stroke.set_color(QColor(style["strokeColor"]))
            self.fill.set_color(QColor(style["fillColor"]))
            self.width.setValue(style["lineWidth"])
            self.line_style.setCurrentIndex(self.line_style.findData(style["lineStyle"]))
            self.fill_mode.setCurrentIndex(int(style["filled"]))
            self.font_size.setValue(style["fontSize"])
            if self.text.text() != text:
                self.text.setText(text)
        finally:
            self._refreshing = False

    def _pick(self, swatch: ColorSwatch, key: str) -> None:
        color = QColorDialog.getColor(swatch.color, self, swatch.accessibleName())
        if color.isValid():
            self._edit(key, color.name())

    def _preview_text(self, text: str) -> None:
        if self._placing:
            self._edit("text", text)

    def _edit(self, key: str, value) -> None:
        if not self._refreshing:
            self.property_edited.emit(key, value)
