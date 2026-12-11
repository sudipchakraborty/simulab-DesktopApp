"""@brief Draw a schematic sheet border and its title block."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPen

from ..core.sheets import sheet_border_inset_mm
from ..core.units import SYMBOL_UNITS_PER_MM


def paint_sheet_frame(painter, sheet_rect: QRectF, exposed: QRectF, sheet: dict, *,
                      project_name: str, sheet_order: tuple[int, int], colors: dict) -> None:
    """@brief Paint the inset drafting border and drawing identification.
    @param painter Active scene painter with a transform into document units.
    @param sheet_rect Bounds of the complete sheet.
    @param exposed Area being repainted.
    @param sheet Page properties including border inset and independent visibility controls.
    @param project_name Circuit project name when the title block has no override.
    @param sheet_order One-based sheet number and total sheet count.
    @param colors Page, frame and ink colors supplied by the host theme.
    """
    inset = sheet_border_inset_mm(sheet) * SYMBOL_UNITS_PER_MM
    outer = sheet_rect.adjusted(inset, inset, -inset, -inset)
    spacing = min(1.75 * SYMBOL_UNITS_PER_MM, min(outer.width(), outer.height()) / 120)
    inner = outer.adjusted(spacing, spacing, -spacing, -spacing)
    if sheet.get("showBorder", True):
        _paint_border(painter, outer, inner, colors["frame"])
    if sheet.get("showTitleBlock", True):
        _paint_title_block(painter, inner, exposed, sheet, project_name, sheet_order, colors)


def _paint_border(painter, outer, inner, color):
    painter.save()
    painter.setPen(QPen(QColor(color), 0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRect(outer)
    painter.drawRect(inner)
    horizontal_divisions = max(2, min(8, round(outer.width() / (40 * SYMBOL_UNITS_PER_MM))))
    vertical_divisions = max(2, min(8, round(outer.height() / (40 * SYMBOL_UNITS_PER_MM))))
    for division in range(1, horizontal_divisions):
        x = outer.left() + outer.width() * division / horizontal_divisions
        painter.drawLine(QPointF(x, outer.top()), QPointF(x, inner.top()))
        painter.drawLine(QPointF(x, outer.bottom()), QPointF(x, inner.bottom()))
    for division in range(1, vertical_divisions):
        y = outer.top() + outer.height() * division / vertical_divisions
        painter.drawLine(QPointF(outer.left(), y), QPointF(inner.left(), y))
        painter.drawLine(QPointF(outer.right(), y), QPointF(inner.right(), y))
    painter.restore()


def _paint_title_block(painter, inner, exposed, sheet, project_name, sheet_order, colors):
    width = min(2048, inner.width() * 0.43, inner.height() * 1.12)
    row_height = width * 0.0875
    height = row_height * 4
    bounds = QRectF(inner.right() - width, inner.bottom() - height, width, height)
    if not bounds.intersects(exposed):
        return

    block = sheet.get("titleBlock", {})
    sheet_number, total = sheet_order
    rows = [
        (("Project", block.get("project") or project_name, 1.0),),
        (("Drawing", block.get("title") or sheet["name"], 0.69), ("Drawing no.", block.get("number", ""), 0.31)),
        (("Author", block.get("author", ""), 0.46), ("Organization", block.get("organization", ""), 0.54)),
        (("Date", block.get("date", ""), 0.40), ("Revision", block.get("revision", ""), 0.30),
         ("Sheet", f"{sheet_number} / {total}", 0.30)),
    ]
    border = QPen(QColor(colors["frame"]), 0)
    ink = QColor(colors["ink"])
    painter.save()
    painter.fillRect(bounds, QColor(colors["page"]))
    painter.setPen(border)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRect(bounds)
    caption_font, value_font = painter.font(), painter.font()
    caption_font.setPixelSize(max(1, round(row_height * 0.28)))
    value_font.setPixelSize(max(1, round(row_height * 0.43)))
    value_font.setBold(True)
    metrics = QFontMetrics(value_font, painter.device())
    padding = row_height * 0.15
    for row_index, row in enumerate(rows):
        left, top = bounds.left(), bounds.top() + row_index * row_height
        if row_index:
            painter.setPen(border)
            painter.drawLine(QPointF(bounds.left(), top), QPointF(bounds.right(), top))
        for column, (label, value, fraction) in enumerate(row):
            cell = QRectF(left, top, width * fraction, row_height)
            if column:
                painter.setPen(border)
                painter.drawLine(cell.topLeft(), cell.bottomLeft())
            inner_width = cell.width() - 2 * padding
            painter.setPen(ink)
            painter.setFont(caption_font)
            painter.drawText(QRectF(left + padding, top, inner_width, row_height * 0.42),
                             Qt.AlignmentFlag.AlignVCenter, label)
            painter.setFont(value_font)
            display = metrics.elidedText(value, Qt.TextElideMode.ElideRight, round(inner_width))
            painter.drawText(QRectF(left + padding, top + row_height * 0.40, inner_width, row_height * 0.58),
                             Qt.AlignmentFlag.AlignVCenter, display)
            left = cell.right()
    painter.restore()
