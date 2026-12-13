"""@brief Native font-family inspector control for symbol text and terminal captions."""

from PySide6.QtCore import Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QComboBox, QFontComboBox, QHBoxLayout, QToolButton, QWidget

from .editor_icons import set_editor_icon


class SymbolFontFamilyControl(QWidget):
    """@brief Choose an installed font family and restore the editor's fallback font.
    @param default_family Family displayed while the property is inherited.
    @param parent Optional Qt owner.
    """

    family_changed = Signal(str)

    def __init__(self, default_family: str, parent=None):
        super().__init__(parent)
        self._default_family = default_family
        self._fonts = QFontComboBox()
        self._fonts.setEditable(False)
        self._fonts.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._fonts.setMinimumContentsLength(10)
        self._fonts.activated.connect(self._choose_family)
        self.setFocusProxy(self._fonts)
        self._reset = QToolButton()
        self._reset.setAccessibleName("Reset font family")
        self._reset.setToolTip("Restore default font family")
        set_editor_icon(self._reset, "undo", label=False)
        self._reset.clicked.connect(lambda: self.family_changed.emit(""))
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self._fonts, 1)
        row.addWidget(self._reset)
        self.set_family("")

    def set_family(self, family: str) -> None:
        """@brief Show the saved typeface without changing the bound symbol.
        @param family Explicit font family or an empty string for the default.
        """
        self._fonts.setCurrentFont(QFont(family or self._default_family))
        self._reset.setEnabled(bool(family))

    def _choose_family(self, _index: int) -> None:
        self.family_changed.emit(self._fonts.currentFont().family())
