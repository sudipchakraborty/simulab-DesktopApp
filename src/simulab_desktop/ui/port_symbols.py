"""@brief Symbol geometry shared by the schematic canvas and its connection tools."""

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap, QPolygonF

from ..core.ports import (GROUND_PORT_KINDS, LABELED_PORT_KINDS, NET_FLAG_KINDS, NET_FLAG_MIN_WIDTH, NET_FLAG_WIDTH,
                          NET_LABEL_KIND, PORT_DEFAULT_NETS, SIGNAL_PORT_KINDS, SUPPLY_PORT_KINDS, port_net_name)
from .theme import canvas_colors, canvas_stroke, schematic_selection_color

_SIGNAL_GLYPH_SCALE = 1.5
_SIGNAL_COLORS = {
    "input-port": "#91cfff",
    "output-port": "#f5c36a",
    "bidirectional-port": "#97e8cf",
}
_SIGNAL_GLYPHS = {
    # Icon stem limits and chevron tips. Direction 1 points right, -1 points left.
    "input-port": ((0, 8), ((8, -1), (14, -1))),
    "output-port": ((0, 20), ((20, 1), (26, 1))),
    "bidirectional-port": ((0, 24), ((5, -1), (19, 1))),
}
_FLAG_OUTLINES = {
    "net-flag-right": ((4, 2), (20, 2), (26, 8), (20, 14), (4, 14), (4, 2)),
    "net-flag-left": ((4, 8), (10, 2), (26, 2), (26, 14), (10, 14), (4, 8)),
    "net-flag-bidirectional": ((4, 8), (10, 2), (20, 2), (26, 8), (20, 14), (10, 14), (4, 8)),
}
_FLAG_MIDDLE_X = 15
_FLAG_TOP_Y = 2
_FLAG_MIDDLE_Y = 8
_FLAG_BOTTOM_Y = 14
_GROUND_ICON_SCALES = {"power-ground": 0.43, "power-earth": 0.34, "power-analog-ground": 0.40}
_GROUND_STEMS = {"power-ground": 6, "power-earth": 12, "power-analog-ground": 12}
_GROUND_MARK_HEIGHTS = {"power-ground": 10, "power-earth": 27, "power-analog-ground": 15}
_GROUND_BODY_HEIGHT = 38
_SUPPLY_STEM = 18
# The original height defines the connection point and rotation origin of saved power symbols.
POWER_PORT_HEIGHT = 62

def port_layout(kind: str) -> tuple[int, int, float, float]:
    """@brief Give a port's body dimensions and its physical connection point.
    @param kind Registered signal port or named power symbol.
    @return Width, height, pin X and pin Y in unrotated local canvas units.
    """
    if kind in PORT_DEFAULT_NETS:
        if kind in GROUND_PORT_KINDS:
            height = _GROUND_STEMS[kind] + max(_GROUND_BODY_HEIGHT, _GROUND_MARK_HEIGHTS[kind] + 15)
            return 84, height, 42, 0
        return 84, POWER_PORT_HEIGHT, 42, POWER_PORT_HEIGHT
    if kind in NET_FLAG_KINDS:
        return NET_FLAG_MIN_WIDTH, 34, 0, 17
    return 44, 34, 0, 17


def _line(painter, *coordinates) -> None:
    painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in coordinates]))


def _direction_glyph(painter, kind, *, schematic=False) -> None:
    (start, end), tips = _SIGNAL_GLYPHS[kind]
    if schematic:
        # Extend the stem to the schematic terminal while keeping the configured end.
        start = 0
    _line(painter, (start, 8), (end, 8))
    for tip, direction in tips:
        shoulder = tip - 6 * direction
        _line(painter, (shoulder, 2), (tip, 8), (shoulder, 14))


def _flag_outline(kind: str, extension: float):
    return tuple((x + extension if x > _FLAG_MIDDLE_X else x, y) for x, y in _FLAG_OUTLINES[kind])


def _flag_extension(width: float) -> float:
    return (width - NET_FLAG_MIN_WIDTH) / _SIGNAL_GLYPH_SCALE


def net_flag_resize_point(kind: str, width: float) -> QPointF | None:
    """@brief Give the right outline point used for a net flag's resize handle.
    @param kind Registered component kind.
    @param width Width of the local flag bounds in canvas units.
    @return Rightmost outline point at the pin height, or None for other components.
    """
    if kind not in NET_FLAG_KINDS:
        return None
    _, _, pin_x, pin_y = port_layout(kind)
    right = max(x for x, _ in _flag_outline(kind, _flag_extension(width)))
    return QPointF(pin_x + right * _SIGNAL_GLYPH_SCALE, pin_y)


def net_flag_text_rect(kind: str, width: float) -> QRectF:
    """@brief Give the centered label area between the fixed arrow shoulders.
    @param kind Registered component kind.
    @param width Width of the local flag bounds in canvas units.
    @return Local label rectangle, or an empty rectangle for other components.
    """
    if kind not in NET_FLAG_KINDS:
        return QRectF()
    _, _, pin_x, pin_y = port_layout(kind)
    shoulders = tuple(x for x, y in _flag_outline(kind, _flag_extension(width)) if y == _FLAG_TOP_Y)
    left = pin_x + min(shoulders) * _SIGNAL_GLYPH_SCALE
    right = pin_x + max(shoulders) * _SIGNAL_GLYPH_SCALE
    top = pin_y + (_FLAG_TOP_Y - _FLAG_MIDDLE_Y) * _SIGNAL_GLYPH_SCALE
    height = (_FLAG_BOTTOM_Y - _FLAG_TOP_Y) * _SIGNAL_GLYPH_SCALE
    return QRectF(left, top, right - left, height).adjusted(2, 2, -2, -2)


def net_flag_font() -> QFont:
    """@brief Create the shared font for the inline flag name and its measurements."""
    font = QFont("Consolas", weight=QFont.Weight.DemiBold)
    font.setPixelSize(9)
    return font


def _named_marker_glyph(painter, kind, *, schematic=False, flag_extension=0) -> None:
    if kind in SIGNAL_PORT_KINDS:
        _direction_glyph(painter, kind, schematic=schematic)
    elif kind == NET_LABEL_KIND:
        _line(painter, (0, 8), (8, 8))
        _line(painter, (8, 14), (8, 2), (19, 14), (19, 2))
    else:
        _line(painter, (0, 8), (4, 8))
        _line(painter, *_flag_outline(kind, flag_extension))


def _ground(painter, kind, center, top, scale=1) -> None:
    bar_top = top + _GROUND_STEMS[kind] * scale
    _line(painter, (center, top), (center, bar_top))
    if kind == "power-analog-ground":
        _line(painter, (center - 13 * scale, bar_top), (center + 13 * scale, bar_top),
              (center, bar_top + 15 * scale), (center - 13 * scale, bar_top))
        return
    for row, half_width in enumerate((14, 9, 4)):
        y = bar_top + row * 5 * scale
        _line(painter, (center - half_width * scale, y), (center + half_width * scale, y))
    if kind == "power-earth":
        # Keep a visible gap between the terminal and the top of the ground mark.
        painter.drawEllipse(QPointF(center, bar_top + (_GROUND_MARK_HEIGHTS[kind] - 18) * scale),
                            18 * scale, 18 * scale)


def _supply_bar(center, pin, scale=1) -> QLineF:
    top = pin - _SUPPLY_STEM * scale
    half_width = 14 * scale
    return QLineF(center - half_width, top, center + half_width, top)


def supply_bar(kind: str) -> QLineF | None:
    """@brief Find the bar a supply symbol's schematic caption belongs to.
    @param kind Registered component kind.
    @return Horizontal bar in unrotated local canvas units, or None for other symbols.
    """
    if kind not in SUPPLY_PORT_KINDS:
        return None
    _, _, pin_x, pin_y = port_layout(kind)
    return _supply_bar(pin_x, pin_y)


def _paint_supply(painter, bar, pin) -> None:
    painter.drawLine(bar)
    painter.drawLine(QLineF(bar.center(), pin))


def port_icon(kind: str, color, *, flip_horizontal: bool = False) -> QIcon:
    """@brief Render a native tool-button icon in the requested orientation.
    @param kind Registered port kind.
    @param color Host toolbar foreground color.
    @param flip_horizontal Mirror the glyph and its terminal across the icon.
    @return Tool button icon for the port.
    """
    image = QPixmap(28, 18)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(color, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if flip_horizontal:
            painter.translate(image.width(), 0)
            painter.scale(-1, 1)
        if kind in LABELED_PORT_KINDS:
            painter.translate(1, 1)
            _named_marker_glyph(painter, kind)
        elif kind in GROUND_PORT_KINDS:
            scale = _GROUND_ICON_SCALES[kind]
            top = (image.height() - (_GROUND_STEMS[kind] + _GROUND_MARK_HEIGHTS[kind]) * scale) / 2
            _ground(painter, kind, 14, top, scale=scale)
        else:
            scale = 0.39
            pin = QPointF(14, (image.height() + _SUPPLY_STEM * scale) / 2)
            _paint_supply(painter, _supply_bar(pin.x(), pin.y(), scale=scale), pin)
    finally:
        painter.end()
    return QIcon(image)


def paint_port(painter: QPainter, component: dict, *, selected: bool = False, show_caption: bool = True,
               flag_width: float | None = None, symbol_ink: QColor | None = None,
               label_ink: QColor | None = None) -> None:
    """@brief Draw a signal, ground, or supply symbol using its case-sensitive net name.
    @param selected Highlight the glyph and visible caption in the canvas selection color.
    @param show_caption Include the net-name caption inside flags or below other named markers.
    @param flag_width Optional width of the local flag bounds, including its right margin.
    @param symbol_ink Optional stroke color resolved against the schematic surface.
    @param label_ink Optional ink for the port's net name.
    """
    kind = component["kind"]
    width, height, pin_x, pin_y = port_layout(kind)
    is_flag = kind in NET_FLAG_KINDS
    if is_flag:
        width = component.get("properties", {}).get(NET_FLAG_WIDTH, width) if flag_width is None else flag_width
    colors = canvas_colors()
    selection_ink = schematic_selection_color() if selected else None
    painter.save()
    try:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        color = selection_ink or symbol_ink or canvas_stroke(_SIGNAL_COLORS.get(kind, colors["ink"]))
        painter.setPen(QPen(color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.setFont(QFont("Consolas", 10, QFont.Weight.DemiBold))
        name = port_net_name(component)
        if kind in LABELED_PORT_KINDS:
            painter.save()
            painter.translate(pin_x, pin_y - 8 * _SIGNAL_GLYPH_SCALE)
            painter.scale(_SIGNAL_GLYPH_SCALE, _SIGNAL_GLYPH_SCALE)
            _named_marker_glyph(painter, kind, schematic=True, flag_extension=_flag_extension(width) if is_flag else 0)
            painter.restore()
            if not show_caption or not name:
                return
            if is_flag:
                painter.setFont(net_flag_font())
                text_rect = net_flag_text_rect(kind, width)
            else:
                font = painter.font()
                font.setPixelSize(8)
                painter.setFont(font)
                text_rect = QRectF(0, 25, width, height - 25)
        elif kind in GROUND_PORT_KINDS:
            _ground(painter, kind, width / 2, pin_y)
            label_y = _GROUND_STEMS[kind] + max(16, _GROUND_MARK_HEIGHTS[kind] + 2)
            text_rect = QRectF(2, label_y, width - 4, height - label_y)
        else:
            bar = _supply_bar(pin_x, pin_y)
            _paint_supply(painter, bar, QPointF(pin_x, pin_y))
            text_rect = QRectF(2, 1, width - 4, bar.y1() - 5)
        if show_caption:
            caption_ink = selection_ink or label_ink
            if caption_ink is not None:
                painter.setPen(caption_ink)
            label = painter.fontMetrics().elidedText(name or "Unassigned", Qt.TextElideMode.ElideRight, int(text_rect.width()))
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, label)
    finally:
        painter.restore()
