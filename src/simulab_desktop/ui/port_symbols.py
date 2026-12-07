"""@brief Symbol geometry shared by the schematic canvas and its connection tools."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QIcon, QPainter, QPen, QPixmap, QPolygonF

from ..core.ports import PORT_DEFAULT_NETS, port_net_name
from .theme import canvas_colors, canvas_stroke

_SIGNAL_LABELS = {
    "input-port": "IN(I)",
    "output-port": "OUT(O)",
    "bidirectional-port": "BI(B)",
}
_SIGNAL_COLORS = {
    "input-port": "#91cfff",
    "output-port": "#f5c36a",
    "bidirectional-port": "#97e8cf",
}


def port_layout(kind: str) -> tuple[int, int, float, float]:
    """@brief Give a port's body dimensions and its physical connection point.
    @param kind Registered signal port or named power symbol.
    @return Width, height, pin X and pin Y in unrotated local canvas units.
    """
    if kind in PORT_DEFAULT_NETS:
        return 84, 62, 42, 0 if kind == "power-ground" else 62
    return 164, 34, 164 if kind == "input-port" else 0, 17


def _line(painter, *coordinates) -> None:
    painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in coordinates]))


def _direction_glyph(painter, kind) -> None:
    if kind == "input-port":
        _line(painter, (2, 2), (8, 8), (2, 14))
        _line(painter, (8, 2), (14, 8), (8, 14))
        _line(painter, (14, 8), (24, 8))
    elif kind == "output-port":
        _line(painter, (2, 8), (20, 8))
        _line(painter, (14, 2), (20, 8), (14, 14))
        _line(painter, (20, 2), (26, 8), (20, 14))
    else:
        _line(painter, (2, 8), (24, 8))
        _line(painter, (8, 2), (2, 8), (8, 14))
        _line(painter, (18, 2), (24, 8), (18, 14))


def _ground(painter, center, top, scale=1) -> None:
    _line(painter, (center, top), (center, top + 24 * scale))
    for row, half_width in enumerate((14, 9, 4)):
        y = top + (24 + row * 5) * scale
        _line(painter, (center - half_width * scale, y), (center + half_width * scale, y))


def _supply(painter, center, pin, scale=1) -> None:
    top = pin - 36 * scale
    _line(painter, (center, pin), (center, top))
    _line(painter, (center - 8 * scale, top + 9 * scale), (center, top),
          (center + 8 * scale, top + 9 * scale))


def port_icon(kind: str, color) -> QIcon:
    """@brief Render a small native tool-button icon using the host's current foreground."""
    image = QPixmap(28, 18)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(color, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if kind in _SIGNAL_LABELS:
            painter.translate(0, 1)
            _direction_glyph(painter, kind)
        elif kind == "power-ground":
            _ground(painter, 14, 1, scale=0.43)
        else:
            _supply(painter, 14, 16, scale=0.39)
    finally:
        painter.end()
    return QIcon(image)


def paint_port(painter: QPainter, component: dict, *, selected: bool = False, show_caption: bool = True) -> None:
    """@brief Draw a signal, ground, or supply symbol using its case-sensitive net name.
    @param show_caption Include the net-name caption when no movable value item is present.
    """
    kind = component["kind"]
    width, height, _, pin_y = port_layout(kind)
    colors = canvas_colors()
    painter.save()
    try:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if selected:
            painter.setPen(QPen(canvas_stroke(colors["accent"]), 1, Qt.PenStyle.DotLine))
            painter.drawRoundedRect(QRectF(2, 1, width - 4, height - 2), 3, 3)
        color = _SIGNAL_COLORS.get(kind, colors["ink"])
        painter.setPen(QPen(canvas_stroke(color), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.setFont(QFont("Consolas", 10, QFont.Weight.DemiBold))
        name = port_net_name(component)
        if kind in _SIGNAL_LABELS:
            painter.save()
            painter.translate(11, pin_y - 8)
            _direction_glyph(painter, kind)
            painter.restore()
            if kind == "input-port":
                _line(painter, (width - 18, pin_y), (width, pin_y))
            else:
                _line(painter, (0, pin_y), (13, pin_y))
            text_rect = QRectF(41, 0, width - 63, height)
            name = name or _SIGNAL_LABELS[kind]
        elif kind == "power-ground":
            _ground(painter, width / 2, pin_y)
            text_rect = QRectF(2, 40, width - 4, height - 40)
        else:
            _supply(painter, width / 2, pin_y)
            text_rect = QRectF(2, 1, width - 4, 21)
        if show_caption:
            label = painter.fontMetrics().elidedText(name or "Unassigned", Qt.TextElideMode.ElideRight, int(text_rect.width()))
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, label)
    finally:
        painter.restore()
