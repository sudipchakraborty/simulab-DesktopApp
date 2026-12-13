"""@brief Render scalable terminal captions with the native text item's layout."""

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QFont, QFontMetricsF, QPaintEngine, QPainter, QPainterPath
from PySide6.QtWidgets import QGraphicsSimpleTextItem


class PinCaptionItem(QGraphicsSimpleTextItem):
    """@brief Draw font outlines at the current canvas zoom.

    @param text Visible pin name or number.
    @param font Caption font before selecting an outline-capable face.
    @param parent Optional owning graphics item.
    """

    def __init__(self, text, font, parent=None):
        super().__init__(text, parent)
        outline_font = QFont(font)
        outline_font.setStyleStrategy(outline_font.styleStrategy() | QFont.StyleStrategy.ForceOutline)
        self.setFont(outline_font)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self._outline_key = None
        self._outline = QPainterPath()

    def paint(self, painter, option, widget=None):
        """@brief Paint native text for print output and antialiased outlines on the canvas."""
        if painter.paintEngine().type() in (QPaintEngine.Type.Pdf, QPaintEngine.Type.Picture):
            super().paint(painter, option, widget)
            return

        text, font = self.text(), self.font()
        key = (text, font)
        if key != self._outline_key:
            self._outline_key = key
            self._outline = QPainterPath()
            self._outline.setFillRule(Qt.FillRule.WindingFill)
            self._outline.addText(QPointF(0, QFontMetricsF(font).ascent()), font, text)
        if self._outline.isEmpty():
            super().paint(painter, option, widget)
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillPath(self._outline, self.brush())
        painter.restore()
