"""@brief Draw normalized schematic artwork on any Qt paint device."""

from collections.abc import Iterable, Mapping

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QTransform

from ..components.artwork import (
    DEFAULT_SYMBOL_TEXT_FONT_FAMILY, SYMBOL_ARTWORK_COORDINATE_MAX, SYMBOL_ARTWORK_COORDINATE_MIN,
    SYMBOL_PATH_MAX_POINTS, SYMBOL_STROKE_MAX, SYMBOL_STROKE_MIN, SYMBOL_TEXT_MAX_LENGTH,
)
from .led_symbol_artwork import LED_HALO_SCALE, LED_OFF_FILL, LED_OFF_STROKE
from .theme import canvas_stroke


def _text_path(box: QRectF, text: object, family: object) -> QPainterPath:
    path = QPainterPath()
    if box.isEmpty() or not isinstance(text, str) or not 0 < len(text) <= SYMBOL_TEXT_MAX_LENGTH:
        return path
    font = QFont(family if isinstance(family, str) and family else DEFAULT_SYMBOL_TEXT_FONT_FAMILY)
    font.setPixelSize(100)
    path.addText(QPointF(), font, text)
    natural = path.boundingRect()
    if natural.isEmpty():
        return QPainterPath()
    scale = min(box.width() / natural.width(), box.height() / natural.height())
    transform = QTransform()
    transform.translate(box.left(), box.top())
    transform.scale(scale, scale)
    transform.translate(-natural.left(), -natural.top())
    return transform.map(path)


def symbol_artwork_path(bounds: QRectF, primitive: Mapping) -> QPainterPath:
    """@brief Build the path shared by the schematic renderer and drawing editor.
    @param bounds Destination drawing rectangle in local coordinates.
    @param primitive A drawing primitive with normalized point pairs.
    @return A path in destination coordinates or an empty path for invalid geometry.
    """
    path = QPainterPath()
    kind = primitive.get("kind")
    coordinates = primitive.get("points")
    if kind not in ("line", "rectangle", "ellipse", "polygon", "polyline", "text") or not isinstance(
        coordinates, (list, tuple)
    ):
        return path
    minimum = 3 if kind == "polygon" else 2
    maximum = SYMBOL_PATH_MAX_POINTS if kind in ("polygon", "polyline") else 2
    if not minimum <= len(coordinates) <= maximum:
        return path
    if any(not isinstance(point, (list, tuple)) or len(point) != 2
           or any(type(value) not in (int, float)
                  or not SYMBOL_ARTWORK_COORDINATE_MIN <= value <= SYMBOL_ARTWORK_COORDINATE_MAX for value in point)
           for point in coordinates):
        return path
    points = [QPointF(bounds.x() + x * bounds.width(), bounds.y() + y * bounds.height()) for x, y in coordinates]
    if kind in ("rectangle", "ellipse", "text"):
        rectangle = QRectF(points[0], points[1]).normalized()
        if kind == "text":
            return _text_path(rectangle, primitive.get("text"), primitive.get("font_family"))
        if kind == "rectangle":
            path.addRect(rectangle)
        else:
            path.addEllipse(rectangle)
    else:
        path.moveTo(points[0])
        for point in points[1:]:
            path.lineTo(point)
        if kind == "polygon":
            path.closeSubpath()
    return path


def symbol_artwork_extent(frame: QRectF, artwork: Iterable[Mapping], *, stroke_width: float | None = None) -> QRectF:
    """@brief Bound all rendered strokes, including artwork placed outside the symbol frame.
    @param frame Rectangle that converts fractions to local scene units.
    @param artwork Primitives in rendering order.
    @param stroke_width Optional stock schematic stroke used instead of the authored maximum.
    @return Combined paint bounds, or an empty rectangle if the artwork has no visible paths.
    """
    extent = QRectF()
    for primitive in artwork:
        if not isinstance(primitive, Mapping):
            continue
        path = symbol_artwork_path(frame, primitive)
        if path.isEmpty():
            continue
        bounds = path.controlPointRect()
        x_margin = y_margin = (stroke_width if stroke_width is not None else SYMBOL_STROKE_MAX) / 2
        if primitive.get("kind") == "ellipse" and primitive.get("channel") == "LED":
            x_margin += bounds.width() * (LED_HALO_SCALE - 1) / 2
            y_margin += bounds.height() * (LED_HALO_SCALE - 1) / 2
        extent = extent.united(bounds.adjusted(-x_margin, -y_margin, x_margin, y_margin))
    return extent


def _artwork_color(value):
    return QColor(value) if isinstance(value, str) else QColor()


def _illuminate(color):
    hue, saturation, bright, alpha = color.getHsvF()
    return QColor.fromHsvF(hue, saturation, max(bright, .94), alpha)


def paint_symbol_artwork(painter: QPainter, bounds: QRectF, artwork: Iterable[Mapping], outline: QColor,
                         *, values: Mapping | None = None, led_lit: bool = False,
                         selection_ink: QColor | None = None, transparent_body: bool = False,
                         stroke_width: float | None = None) -> None:
    """@brief Paint standalone decorative artwork without changing the caller's pen or brush.
    @param painter Active Qt painter in the symbol's coordinate space.
    @param bounds Destination drawing rectangle.
    @param artwork Primitives in drawing order, with optional stroke, fill and channel.
    @param outline Fallback stroke color for shapes without an explicit color.
    @param values Optional runtime channel projection for illuminating tagged primitives.
    @param led_lit State of a modeled single LED for artwork tagged with its light output.
    @param selection_ink Optional canvas selection color for strokes and text.
    @param transparent_body Draw shape outlines and keep simulation indicator fills on the schematic.
    @param stroke_width Optional renderer-supplied stroke for stock schematic artwork.
    """
    channels = (values or {}).get("channels", {})
    if not isinstance(channels, Mapping):
        channels = {}
    painter.save()
    try:
        for primitive in artwork:
            if not isinstance(primitive, Mapping):
                continue
            path = symbol_artwork_path(bounds, primitive)
            if path.isEmpty():
                continue
            stroke = _artwork_color(primitive.get("stroke"))
            fill = _artwork_color(primitive.get("fill"))
            width = primitive.get("width", 1.8)
            if type(width) not in (int, float) or not SYMBOL_STROKE_MIN <= width <= SYMBOL_STROKE_MAX:
                width = 1.8
            if stroke_width is not None:
                width = stroke_width
            if not stroke.isValid():
                stroke = outline
            channel_id = primitive.get("channel")
            kind = primitive["kind"]
            led_light = channel_id == "LED" and led_lit is True
            indicator = channel_id in ("LED", "R", "G", "B")
            if indicator:
                channel = channels.get(channel_id)
                channel_light = channel_id != "LED" and isinstance(channel, Mapping) and channel.get("lit") is True
                filled = fill.isValid() or (channel_id == "LED" and kind == "polygon")
                if led_light:
                    if filled:
                        fill = stroke
                    stroke = canvas_stroke(stroke)
                elif channel_light:
                    stroke = canvas_stroke(_illuminate(stroke))
                    if filled:
                        fill = _illuminate(fill)
                else:
                    stroke = QColor(LED_OFF_STROKE)
                    if filled:
                        fill = QColor(LED_OFF_FILL)
            display_stroke = selection_ink if selection_ink is not None else stroke
            if kind == "text":
                painter.fillPath(path, display_stroke)
                continue
            painter.setPen(QPen(display_stroke, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                               Qt.PenJoinStyle.RoundJoin))
            has_fill = fill.isValid() and kind not in ("line", "polyline")
            painter.setBrush(fill if has_fill and (indicator or not transparent_body) else Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
            if led_light and kind == "ellipse":
                lens = path.boundingRect()
                extra_x = lens.width() * (LED_HALO_SCALE - 1) / 2
                extra_y = lens.height() * (LED_HALO_SCALE - 1) / 2
                painter.setPen(QPen(stroke.lighter(), width / 2, Qt.PenStyle.DotLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(lens.adjusted(-extra_x, -extra_y, extra_x, extra_y))
    finally:
        painter.restore()
