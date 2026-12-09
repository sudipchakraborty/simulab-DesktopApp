"""@brief Draw an editable schematic sheet title block with Qt."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPen


def paint_sheet_title_block(painter, sheet_rect: QRectF, exposed: QRectF, sheet: dict, *,
                            project_name: str, sheet_order: tuple[int, int], colors: dict) -> None:
    """@brief Paint drawing identification inside the lower-right sheet border.
    @param painter Active scene painter with a transform into document units.
    @param sheet_rect Bounds of the complete sheet.
    @param exposed Area being repainted.
    @param sheet Sheet metadata, including optional title block fields and visibility.
    @param project_name Circuit project name when the title block has no override.
    @param sheet_order One-based sheet number and total sheet count.
    @param colors Page, border and ink colors supplied by the host theme.
    """
    if not sheet.get("showTitleBlock", True):
        return
    width = min(2048, sheet_rect.width() * 0.43, sheet_rect.height() * 1.12)
    row_height = width * 0.0875
    height = row_height * 4
    margin = min(width * 0.04, 48)
    bounds = QRectF(sheet_rect.right() - margin - width, sheet_rect.bottom() - margin - height, width, height)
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
    border = QPen(QColor(colors["border"]), 0)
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
