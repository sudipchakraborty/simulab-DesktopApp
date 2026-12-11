"""@brief Reusable floating shortcuts for common schematic parts."""

from collections.abc import Iterable, Mapping

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QGridLayout, QLabel, QLayout, QToolButton, QVBoxLayout, QWidget

from ..components.artwork import encode_symbol_artwork
from ..core.ports import PORT_KINDS
from .component_symbols import compact_resistor_artwork
from .port_symbols import port_icon
from .schematic_images import SCHEMATIC_IMAGE_TOOL
from .symbol_artwork import paint_symbol_artwork
from .theme import no_connect_color


WIRING_ACTIONS = frozenset({"wire", "junction", "no-connect", "differential-pair"})
QUICK_PART_GROUPS = (
    ("Power", (
        ("power-vcc", "VCC", "VCC named power rail"),
        ("power-5v", "+5V", "5 V named power rail"),
        ("power-3v3", "3.3V", "3.3 V named power rail"),
        ("power-12v", "12V", "12 V named power rail"),
        ("power-ground", "GND", "Simulation ground"),
        ("power-earth", "PE", "Protective earth"),
        ("power-analog-ground", "AGND", "Analog ground"),
    )),
    ("Nets", (
        ("net-flag-right", "Flag right", "Right net flag"),
        ("net-flag-left", "Flag left", "Left net flag"),
        ("net-flag-bidirectional", "Flag both ways", "Bidirectional net flag"),
        ("input-port", "IN", "Input sheet connector"),
        ("output-port", "OUT", "Output sheet connector"),
        ("bidirectional-port", "BI", "Bidirectional sheet connector"),
        ("net-label", "Net name", "Net label. Click a wire to attach it."),
    )),
    ("Wiring", (
        ("wire", "Wire", "Draw a wire. Right-click to return to selection."),
        ("junction", "Junction", "Add a junction. Click a wire to insert it."),
        ("short-link", "Short", "Short link between two terminals"),
        ("no-connect", "No Connect", "Mark or unmark an unused pin"),
        ("differential-pair", "Pair", "Place a positive and negative net label"),
        ("voltage-probe", "Probe", "Live voltage probe"),
        ("test-pin", "Test point", "Physical PCB test point"),
    )),
    ("Parts", (
        ("resistor-zigzag", "Zigzag", "Zigzag resistor"),
        ("resistor-rectangle", "Rectangular", "Rectangular resistor"),
        ("capacitor-104", "104", "Ceramic capacitor 104"),
        (SCHEMATIC_IMAGE_TOOL, "Image", "Place a component image from a local file"),
    )),
)
_TEXT_RAILS = frozenset({"power-vcc", "power-5v", "power-3v3", "power-12v"})


def _part_icon(kind: str, label: str, color: QColor, artwork: Iterable[Mapping]) -> QIcon:
    if kind in PORT_KINDS and kind not in _TEXT_RAILS:
        return port_icon(kind, color)
    image = QPixmap(28, 22)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if kind in _TEXT_RAILS:
            font = QFont(painter.font())
            font.setPixelSize(10)
            painter.setFont(font)
            painter.setPen(color)
            painter.drawText(QRectF(0, 0, 28, 12), Qt.AlignmentFlag.AlignCenter, label)
            painter.drawLine(8, 13, 20, 13)
            painter.drawLine(14, 13, 14, 21)
        elif kind in WIRING_ACTIONS or kind in {"test-pin", "short-link", SCHEMATIC_IMAGE_TOOL}:
            _paint_wiring_icon(painter, kind, color)
        elif artwork:
            icon_artwork = ({**part, "width": min(part.get("width", 1.4), 1.4)} for part in artwork)
            paint_symbol_artwork(painter, QRectF(5, 1, 18, 20), icon_artwork, color)
        elif kind.startswith("resistor-"):
            resistor_artwork = encode_symbol_artwork(compact_resistor_artwork(kind))
            paint_symbol_artwork(painter, QRectF(1, 2, 26, 18), resistor_artwork, color)
    finally:
        painter.end()
    return QIcon(image)


def _paint_wiring_icon(painter: QPainter, kind: str, color: QColor) -> None:
    painter.setPen(QPen(color, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    if kind == "wire":
        painter.drawPolyline(QPolygonF([QPointF(3, 16), QPointF(13, 16), QPointF(13, 6), QPointF(25, 6)]))
    elif kind == "junction":
        painter.drawLine(3, 11, 25, 11)
        painter.drawLine(14, 3, 14, 19)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(14, 11), 2.4, 2.4)
    elif kind == "short-link":
        painter.drawLine(3, 11, 25, 11)
        painter.setBrush(color)
        painter.drawPolygon(QPolygonF([QPointF(8, 11), QPointF(14, 8), QPointF(20, 11), QPointF(14, 14)]))
    elif kind == "no-connect":
        painter.drawLine(7, 4, 21, 18)
        painter.drawLine(7, 18, 21, 4)
    elif kind == "differential-pair":
        for y, bend in ((7, -3), (15, 3)):
            points = ((3, y), (8, y), (11, y + bend), (17, y + bend), (20, y), (25, y))
            painter.drawPolyline(QPolygonF([QPointF(x, v) for x, v in points]))
    elif kind == "test-pin":
        painter.drawEllipse(QPointF(7, 17), 2, 2)
        painter.drawLine(10, 14, 21, 3)
        painter.drawLine(13, 10, 17, 14)
    elif kind == SCHEMATIC_IMAGE_TOOL:
        painter.drawRoundedRect(QRectF(3, 3, 22, 16), 2, 2)
        painter.drawEllipse(QPointF(9, 8), 1.4, 1.4)
        painter.drawPolyline(QPolygonF([QPointF(4, 16), QPointF(11, 11), QPointF(15, 15),
                                       QPointF(19, 10), QPointF(24, 15)]))
        painter.drawLine(17, 6, 21, 10)


class QuickPartsPalette(QWidget):
    """@brief Present a movable tool window that leaves part placement to its host.

    @param groups Headings and ordered tool entries containing an ID, label and description.
    @param parent Optional host that owns this tool window and supplies its theme.
    @param artwork Optional normalized glyph geometry for catalogue-defined tools.
    """

    place_requested = Signal(str)
    cancel_requested = Signal()
    visibility_changed = Signal(bool)

    def __init__(self, groups=QUICK_PART_GROUPS, parent=None, *,
                 artwork: Mapping[str, Iterable[Mapping]] | None = None):
        super().__init__(parent, Qt.WindowType.Tool)
        self.setObjectName("quick-parts")
        self.setWindowTitle("Schematic Tools")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setStyleSheet("QToolButton { padding: 2px; }")
        self._artwork = {kind: tuple(glyph) for kind, glyph in (artwork or {}).items()}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 5, 6, 6)
        layout.setSpacing(3)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)

        self._buttons = {}
        for heading, entries in groups:
            if not entries:
                continue
            caption = QLabel(heading, self)
            caption.setObjectName("muted")
            layout.addWidget(caption)
            grid = QGridLayout()
            grid.setSpacing(2)
            for index, (kind, label, description) in enumerate(entries):
                button = QToolButton(self)
                button.setObjectName(f"quick-part-{kind}")
                button.setText(label)
                button.setAccessibleName(description)
                button.setToolTip(description)
                button.setIconSize(QSize(26, 20))
                button.setFixedSize(33, 28)
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
                button.setAutoRaise(True)
                button.clicked.connect(lambda _checked=False, selected=kind: self.place_requested.emit(selected))
                row, column = divmod(index, 7)
                grid.addWidget(button, row, column)
                self._buttons[kind] = button
            grid.setAlignment(Qt.AlignmentFlag.AlignLeft)
            layout.addLayout(grid)
        self._refresh_icons()

    def _refresh_icons(self):
        palette = self.palette()
        color = palette.color(QPalette.ColorRole.ButtonText)
        no_connect = no_connect_color(palette.color(QPalette.ColorRole.Button))
        for kind, button in self._buttons.items():
            ink = no_connect if kind == "no-connect" else color
            button.setIcon(_part_icon(kind, button.text(), ink, self._artwork.get(kind, ())))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and hasattr(self, "_buttons"):
            self._refresh_icons()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.visibility_changed.emit(True)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.visibility_changed.emit(False)
