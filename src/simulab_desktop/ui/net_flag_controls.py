"""@brief Reusable resize and inline-name controls for schematic net flags."""

from collections.abc import Callable

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QGraphicsProxyWidget, QGraphicsRectItem, QLineEdit, QSizePolicy

from ..core.ports import MAX_PORT_NAME_LENGTH
from .port_symbols import net_flag_font
from .theme import canvas_colors, canvas_stroke


class NetFlagResizeHandle(QGraphicsRectItem):
    """@brief Move a flag's right edge in local coordinates while its terminal stays fixed.
    @param parent Graphics item whose local X axis is the resize direction.
    @param read_width Function returning the starting width.
    @param preview Function applying a pending width to the drawing.
    @param finish Function committing the requested width.
    @param edit_name Function opening the inline editor on a double-click.
    @param scale Function returning scene units per unit of the saved flag width.
    @param spacing Function returning the requested resize grid interval in scene units.
    """

    def __init__(self, parent, read_width: Callable[[], int], preview: Callable[[int], None],
                 finish: Callable[[int], None], edit_name: Callable[[], None], *, scale: Callable[[], float],
                 spacing: Callable[[], float]):
        super().__init__(-4, -4, 8, 8, parent)
        self._read_width = read_width
        self._preview = preview
        self._finish = finish
        self._edit_name = edit_name
        self._scale = scale
        self._spacing = spacing
        self._drag = None
        self.setFlag(self.GraphicsItemFlag.ItemIgnoresTransformations)
        self.setZValue(8)
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.setToolTip("Drag to resize. Double-click to edit the net name.")
        self.hide()

    def paint(self, painter, _option, _widget=None):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(canvas_stroke(canvas_colors()["accent"]))
        painter.drawRect(self.rect())

    def _local_x(self, event):
        return self.parentItem().mapFromScene(event.scenePos()).x()

    def _proposed_width(self, event):
        start, width = self._drag
        distance = self._local_x(event) - start
        spacing = self._spacing()
        if spacing:
            distance = round(distance / spacing) * spacing
        return width + round(distance / self._scale())

    def mousePressEvent(self, event):
        self._drag = self._local_x(event), self._read_width()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            self._preview(self._proposed_width(event))
        event.accept()

    def mouseDoubleClickEvent(self, event):
        self._drag = None
        event.accept()
        self._edit_name()

    def mouseReleaseEvent(self, event):
        if self._drag is not None:
            initial = self._drag[1]
            width = self._proposed_width(event)
            self._drag = None
            self._preview(width)
            if self._read_width() != initial:
                self._finish(self._read_width())
        event.accept()

    def sceneEvent(self, event):
        if event.type() == QEvent.Type.UngrabMouse and self._drag is not None:
            _, width = self._drag
            self._drag = None
            self._preview(width)
        return super().sceneEvent(event)


class _FlagNameLineEdit(QLineEdit):
    canceled = Signal()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            self.canceled.emit()
        else:
            super().keyPressEvent(event)


class NetFlagNameEditor(QGraphicsProxyWidget):
    """@brief Edit a single net name in the local rectangle supplied by the flag renderer.
    @param parent Graphics item whose outline hosts the editor.
    @param name Current case-sensitive net name.
    @param ink Readable label color for the active schematic page.
    """

    accepted = Signal(str)
    canceled = Signal()
    name_changed = Signal(str)

    def __init__(self, parent, name: str, ink: QColor):
        super().__init__(parent)
        field = _FlagNameLineEdit(name)
        field.setObjectName("netFlagNameEdit")
        field.setAccessibleName("Net name")
        field.setPlaceholderText("Net name")
        field.setToolTip("Enter saves the net name. Esc cancels.")
        field.setMaxLength(MAX_PORT_NAME_LENGTH)
        field.setAlignment(Qt.AlignmentFlag.AlignCenter)
        field.setFont(net_flag_font())
        field.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        field.setFrame(False)
        field.returnPressed.connect(lambda: self.accepted.emit(field.text()))
        field.canceled.connect(self.canceled)
        field.textChanged.connect(self.name_changed)
        self.setWidget(field)
        self.setZValue(7)
        self.refresh_theme(ink)

    def refresh_theme(self, ink: QColor) -> None:
        """@brief Style the in-sheet editor against the canvas, including selected text.
        @param ink Readable label color resolved against the active page.
        """
        colors = canvas_colors()
        self.widget().setStyleSheet(f"""
            QLineEdit#netFlagNameEdit {{
                color: {ink.name()}; background-color: {colors['page']};
                placeholder-text-color: {colors['muted']};
                selection-color: {colors['page']}; selection-background-color: {colors['accent']};
                padding: 0; border: 0; border-radius: 0;
            }}
        """)

    def start(self):
        """@brief Focus the inline edit field and select its current name."""
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.widget().setFocus(Qt.FocusReason.OtherFocusReason)
        self.widget().selectAll()
