"""@brief Palette-aware line icons for native editor commands."""

from PySide6.QtCore import QEvent, QObject, QPointF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QToolButton


_UNDO = (((7, 4), (3, 8), (7, 12)), ((3, 8), (11, 8), (14, 9), (15, 11), (15, 14)))
_ARROW_DOWN = (((9, 2), (9, 11)), ((6, 8), (9, 11), (12, 8)))
_TRAY = (((3, 10), (3, 15), (15, 15), (15, 10)),)
_STROKES = {
    "import": _ARROW_DOWN + _TRAY,
    "export": (((9, 11), (9, 2)), ((6, 5), (9, 2), (12, 5))) + _TRAY,
    "edit": (((4, 11), (12, 3), (15, 6), (7, 14), (3, 15), (4, 11)), ((10, 5), (13, 8))),
    "external-edit": (((7, 4), (3, 4), (3, 15), (14, 15), (14, 11)),
                      ((9, 3), (15, 3), (15, 9)), ((15, 3), (8, 10))),
    "pins": (((5, 4), (13, 4), (13, 14), (5, 14), (5, 4)),
             ((2, 6), (5, 6)), ((2, 12), (5, 12)), ((13, 6), (16, 6)), ((13, 12), (16, 12))),
    "fit": (((3, 7), (3, 3), (7, 3)), ((11, 3), (15, 3), (15, 7)),
            ((15, 11), (15, 15), (11, 15)), ((7, 15), (3, 15), (3, 11))),
    "appearance": (((3, 5), (15, 5)), ((6, 3), (6, 7)),
                   ((3, 9), (15, 9)), ((12, 7), (12, 11)), ((3, 13), (15, 13)), ((8, 11), (8, 15))),
    "undo": _UNDO,
    "redo": tuple(tuple((18 - x, y) for x, y in stroke) for stroke in _UNDO),
    "duplicate": (((6, 6), (15, 6), (15, 15), (6, 15), (6, 6)), ((3, 12), (3, 3), (12, 3))),
    "delete": (((4, 6), (5, 15), (13, 15), (14, 6)), ((3, 6), (15, 6)), ((7, 6), (7, 3), (11, 3), (11, 6)),
               ((7, 9), (7, 12)), ((11, 9), (11, 12))),
    "grid": (((4, 4), (14, 4), (14, 14), (4, 14), (4, 4)), ((9, 4), (9, 14)), ((4, 9), (14, 9))),
    "snap": (((4, 3), (4, 10), (5, 13), (7, 15), (11, 15), (13, 13), (14, 10), (14, 3)),
             ((4, 3), (7, 3), (7, 10), (8, 12), (10, 12), (11, 10), (11, 3), (14, 3))),
    "zoom-in": (((3, 9), (15, 9)), ((9, 3), (9, 15))),
    "zoom-out": (((3, 9), (15, 9)),),
    "new": (((3, 9), (15, 9)), ((9, 3), (9, 15))),
    "open": (((3, 14), (3, 5), (8, 5), (10, 7), (15, 7), (15, 14), (3, 14)),
             ((3, 14), (6, 9), (15, 9))),
    "save": (((3, 3), (12, 3), (15, 6), (15, 15), (3, 15), (3, 3)),
             ((6, 3), (6, 7), (11, 7), (11, 3)), ((6, 15), (6, 11), (12, 11), (12, 15))),
    "library": (((3, 4), (6, 4), (6, 14), (3, 14), (3, 4)), ((6, 4), (10, 4), (10, 14), (6, 14)),
                ((10, 5), (13, 4), (16, 13), (13, 14), (10, 5))),
    "link": (((7, 7), (10, 4), (13, 4), (15, 6), (15, 8), (12, 11)),
             ((6, 7), (3, 10), (3, 12), (5, 14), (8, 14), (11, 11)), ((7, 11), (11, 7))),
    "close": (((4, 4), (14, 14)), ((4, 14), (14, 4))),
}


def _pixmap(strokes, color):
    image = QPixmap(36, 36)
    image.setDevicePixelRatio(2)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(color, 1.4, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    path = QPainterPath()
    for start, *points in strokes:
        path.moveTo(QPointF(*start))
        for point in points:
            path.lineTo(QPointF(*point))
    painter.drawPath(path)
    painter.end()
    return image


class _EditorIcon(QObject):
    def __init__(self, button, strokes):
        super().__init__(button)
        self._strokes = strokes
        button.installEventFilter(self)
        self._update(button)

    def _update(self, button):
        palette = button.palette()
        text = QPalette.ColorRole.ButtonText
        icon = QIcon(_pixmap(self._strokes, palette.color(text)))
        for mode, state, color in (
            (QIcon.Mode.Normal, QIcon.State.On, palette.color(QPalette.ColorRole.HighlightedText)),
            (QIcon.Mode.Disabled, QIcon.State.Off, palette.color(QPalette.ColorGroup.Disabled, text)),
        ):
            icon.addPixmap(_pixmap(self._strokes, color), mode, state)
        button.setIcon(icon)

    def eventFilter(self, button, event):
        if event.type() == QEvent.Type.PaletteChange:
            self._update(button)
        return False


def set_editor_icon(button, key: str, *, label: bool = True) -> None:
    """@brief Attach a command icon using the button's current palette.
    @param button Native push button or tool button that owns the command.
    @param key Command glyph to display.
    @param label Show existing text beside a tool button's icon.
    """
    _EditorIcon(button, _STROKES[key])
    button.setIconSize(QSize(16, 16))
    if isinstance(button, QToolButton):
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if label else
                                  Qt.ToolButtonStyle.ToolButtonIconOnly)
