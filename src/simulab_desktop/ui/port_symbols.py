"""@brief Symbol geometry shared by the schematic canvas and its connection tools."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QIcon, QPainter, QPen, QPixmap, QPolygonF

from ..core.ports import (GROUND_PORT_KINDS, LABELED_PORT_KINDS, NET_LABEL_KIND, PORT_DEFAULT_NETS,
                          SIGNAL_PORT_KINDS, port_net_name)
from .theme import canvas_colors, canvas_stroke

_SIGNAL_GLYPH_SCALE = 1.5
_SIGNAL_COLORS = {
    "input-port": "#91cfff",
    "output-port": "#f5c36a",
    "bidirectional-port": "#97e8cf",
}
_SIGNAL_GLYPHS = {
    # Icon stem limits and chevron tips. Direction 1 points right, -1 points left.
    "input-port": ((14, 24), ((8, 1), (14, 1))),
    "output-port": ((0, 20), ((20, 1), (26, 1))),
    "bidirectional-port": ((0, 24), ((5, -1), (19, 1))),
}
_FLAG_OUTLINES = {
    "net-flag-right": ((4, 2), (20, 2), (26, 8), (20, 14), (4, 14), (4, 2)),
    "net-flag-left": ((4, 8), (10, 2), (26, 2), (26, 14), (10, 14), (4, 8)),
    "net-flag-bidirectional": ((4, 8), (10, 2), (20, 2), (26, 8), (20, 14), (10, 14), (4, 8)),
}
_GROUND_ICON_SCALES = {"power-ground": 0.43, "power-earth": 0.34, "power-analog-ground": 0.40}


def port_layout(kind: str) -> tuple[int, int, float, float]:
    """@brief Give a port's body dimensions and its physical connection point.
    @param kind Registered signal port or named power symbol.
    @return Width, height, pin X and pin Y in unrotated local canvas units.
    """
    if kind in PORT_DEFAULT_NETS:
        return 84, 62, 42, 0 if kind in GROUND_PORT_KINDS else 62
    return 44, 34, 0, 17


def _line(painter, *coordinates) -> None:
    painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in coordinates]))


def _direction_glyph(painter, kind, *, schematic=False) -> None:
    (start, end), tips = _SIGNAL_GLYPHS[kind]
    if schematic:
        # The schematic stem starts at the existing terminal and joins every tip.
        start, end = 0, max(end, *(tip for tip, _ in tips))
    _line(painter, (start, 8), (end, 8))
    for tip, direction in tips:
        shoulder = tip - 6 * direction
        _line(painter, (shoulder, 2), (tip, 8), (shoulder, 14))


def _named_marker_glyph(painter, kind, *, schematic=False) -> None:
    if kind in SIGNAL_PORT_KINDS:
        _direction_glyph(painter, kind, schematic=schematic)
    elif kind == NET_LABEL_KIND:
        _line(painter, (0, 8), (8, 8))
        _line(painter, (8, 14), (8, 2), (19, 14), (19, 2))
    else:
        _line(painter, (0, 8), (4, 8))
        _line(painter, *_FLAG_OUTLINES[kind])


def _ground(painter, kind, center, top, scale=1) -> None:
    _line(painter, (center, top), (center, top + 24 * scale))
    if kind == "power-analog-ground":
        y = top + 24 * scale
        _line(painter, (center - 13 * scale, y), (center + 13 * scale, y),
              (center, y + 15 * scale), (center - 13 * scale, y))
        return
    for row, half_width in enumerate((14, 9, 4)):
        y = top + (24 + row * 5) * scale
        _line(painter, (center - half_width * scale, y), (center + half_width * scale, y))
    if kind == "power-earth":
        painter.drawEllipse(QPointF(center, top + 29 * scale), 18 * scale, 18 * scale)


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
        if kind in LABELED_PORT_KINDS:
            painter.translate(1, 1)
            _named_marker_glyph(painter, kind)
        elif kind in GROUND_PORT_KINDS:
            _ground(painter, kind, 14, 1, scale=_GROUND_ICON_SCALES[kind])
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
    width, height, pin_x, pin_y = port_layout(kind)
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
        if kind in LABELED_PORT_KINDS:
            painter.save()
            painter.translate(pin_x, pin_y - 8 * _SIGNAL_GLYPH_SCALE)
            painter.scale(_SIGNAL_GLYPH_SCALE, _SIGNAL_GLYPH_SCALE)
            _named_marker_glyph(painter, kind, schematic=True)
            painter.restore()
            if not name:
                return
            font = painter.font()
            font.setPixelSize(8)
            painter.setFont(font)
            text_rect = QRectF(0, 25, width, height - 25)
        elif kind in GROUND_PORT_KINDS:
            _ground(painter, kind, width / 2, pin_y)
            label_y = 49 if kind == "power-earth" else 40
            text_rect = QRectF(2, label_y, width - 4, height - label_y)
        else:
            _supply(painter, width / 2, pin_y)
            text_rect = QRectF(2, 1, width - 4, 21)
        if show_caption:
            label = painter.fontMetrics().elidedText(name or "Unassigned", Qt.TextElideMode.ElideRight, int(text_rect.width()))
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, label)
    finally:
        painter.restore()
