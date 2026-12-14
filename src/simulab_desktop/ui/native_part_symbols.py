"""@brief Render live native displays and an interactive matrix keypad."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPen

from ..core.native_parts import KEYPAD_KEYS
from ..core.bench import BENCH_KINDS, WATTMETER_KIND
from .led_symbol_artwork import LED_OFF_FILL
from .theme import canvas_stroke


def _key_rect(center_x, center_y, index):
    return QRectF(center_x - 37 + (index % 4) * 19, center_y - 36 + (index // 4) * 18, 17, 16)


def keypad_key_at(point, center_x, center_y):
    """@brief Return the physical key at an item-local coordinate."""
    return next((key for index, key in enumerate(KEYPAD_KEYS)
                 if _key_rect(center_x, center_y, index).contains(point)), None)


def paint_passive_led_matrix(painter, bounds, values, *, transparent_body=False):
    """@brief Paint the scanned dot field over the authored 8×8 package artwork.
    @param bounds Full symbol drawing rectangle.
    @param values Native engine frame in row-major order, with rows separated by slashes.
    """
    pixel_value = values.get("pixels")
    pixels = pixel_value.split("/") if isinstance(pixel_value, str) else ()
    active = QColor("#ff574e")
    inactive = canvas_stroke("#9f9696") if transparent_body else QColor("#9f9696")
    radius = min(bounds.width(), bounds.height()) * 0.024
    painter.save()
    try:
        painter.setPen(Qt.PenStyle.NoPen)
        for row in range(8):
            line = pixels[row] if row < len(pixels) else ""
            y = bounds.y() + bounds.height() * (0.22 + row * 0.08)
            for column in range(8):
                x = bounds.x() + bounds.width() * (0.255 + column * 0.07)
                painter.setBrush(active if column < len(line) and line[column] == "1" else inactive)
                painter.drawEllipse(QPointF(x, y), radius, radius)
    finally:
        painter.restore()


def paint_native_symbol(painter, kind, x, y, values, properties, *, transparent_body: bool = False):
    """@brief Draw supported parts from resolved values in canvas coordinates.
    @param transparent_body Draw display and keypad surfaces as outlines over the schematic page.
    """
    if kind == WATTMETER_KIND:
        power = values.get("powerW")
        painter.setPen(QColor("#65c6aa"))
        painter.setFont(QFont("Consolas", 12))
        painter.drawText(QRectF(x - 58, y - 18, 116, 36), Qt.AlignmentFlag.AlignCenter,
                         f"{power:.4g} W" if isinstance(power, (float, int)) else "— W")
    elif kind in BENCH_KINDS:
        # Generator and scope glyphs come from their authored symbol artwork.
        return True
    elif kind in {"lcd1602", "lcd1604"}:
        rows = 2 if kind == "lcd1602" else 4
        painter.setBrush(Qt.BrushStyle.NoBrush if transparent_body else QColor("#18382e"))
        painter.setPen(QPen(QColor("#697e70"), 1))
        painter.drawRoundedRect(QRectF(x - 56, y - 25, 112, 50), 4, 4)
        painter.setPen(canvas_stroke("#c1ef98") if transparent_body else QColor("#c1ef98"))
        painter.setFont(QFont("Consolas", 8))
        for index in range(rows):
            text = values.get(f"row{index + 1}", "")
            painter.drawText(QRectF(x - 51, y - rows * 5 + index * 10, 102, 12),
                             Qt.AlignmentFlag.AlignCenter, text)
    elif kind.startswith("fnd-common-"):
        segments_value = values.get("segments")
        active = segments_value.split(",") if isinstance(segments_value, str) else ()
        segments = [
            ("A", -15, -26, 15, -26), ("B", 18, -23, 18, -3),
            ("C", 18, 3, 18, 23), ("D", -15, 26, 15, 26),
            ("E", -18, 3, -18, 23), ("F", -18, -23, -18, -3),
            ("G", -15, 0, 15, 0),
        ]
        for key, x1, y1, x2, y2 in segments:
            painter.setPen(QPen(QColor("#ff655e" if key in active else LED_OFF_FILL), 4))
            painter.drawLine(QPointF(x + x1, y + y1), QPointF(x + x2, y + y2))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#ff655e" if "DP" in active else LED_OFF_FILL))
        painter.drawEllipse(QPointF(x + 27, y + 25), 2.8, 2.8)
    elif kind == "keypad-4x4":
        keys = values.get("keys", properties.get("keys", ""))
        painter.setFont(QFont("Segoe UI", 8))
        for index, key in enumerate(KEYPAD_KEYS):
            rect = _key_rect(x, y, index)
            pressed = key in keys
            if transparent_body:
                painter.setPen(QPen(canvas_stroke("#65c6aa" if pressed else "#4e7786"), 2 if pressed else 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
            else:
                painter.setPen(QPen(QColor("#4e7786"), 1))
                painter.setBrush(QColor("#217969" if pressed else "#263c47"))
            painter.drawRoundedRect(rect, 2, 2)
            painter.setPen(canvas_stroke("#f1f8fa") if transparent_body else QColor("#f1f8fa"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, key)
    elif kind in {"p15-panel", "p10-panel"}:
        rgb = kind == "p15-panel"
        width, height = (64, 64) if rgb else (32, 16)
        scale = 1.35 if rgb else 2.6
        area = QRectF(x - width * scale / 2, y - height * scale / 2, width * scale, height * scale)
        if transparent_body:
            painter.setPen(QPen(canvas_stroke("#697e70"), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(area)
        else:
            painter.fillRect(area, QColor("#303030"))
        pixel_value = values.get("pixels")
        pixels = pixel_value.split("/") if isinstance(pixel_value, str) else ()
        colors = [QColor(255 if i & 1 else 0, 255 if i & 2 else 0, 255 if i & 4 else 0) for i in range(8)]
        lit_pixels = "1234567" if rgb else "1"
        for row, line in enumerate(pixels[:height]):
            for column, pixel in enumerate(line[:width]):
                if pixel in lit_pixels:
                    color = colors[int(pixel)] if rgb else QColor("#ff574e")
                    painter.fillRect(QRectF(area.x() + column * scale, area.y() + row * scale, scale, scale), color)
    elif kind in {"pcb-hole-4mm", "pcb-hole-40mm"}:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#7caab6"), 2))
        radius = 28 if kind == "pcb-hole-40mm" else 14
        painter.drawEllipse(QPointF(x, y), radius, radius)
    else:
        return False
    return True
