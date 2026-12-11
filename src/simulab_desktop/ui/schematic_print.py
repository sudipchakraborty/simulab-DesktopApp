"""@brief Preview and print the active schematic sheet on paper."""

from PySide6.QtCore import QMarginsF, QPointF, QRectF
from PySide6.QtGui import QPageLayout, QPainter, QPicture
from PySide6.QtPrintSupport import QPrintDialog, QPrinter, QPrintPreviewDialog
from PySide6.QtWidgets import QDialog, QWidget

from .canvas import CircuitScene
from .schematic_export import paint_schematic_sheet, snapshot_schematic_sheet
from .theme import DARK_WHITE_CANVAS, canvas_theme


_PAPER_MARGIN_MM = 8


def _print_drawing(scene: CircuitScene) -> tuple[QPicture, QRectF]:
    # A vector picture fixes point-sized symbol fonts to schematic proportions
    # before QPainter replays the drawing at the printer's device resolution.
    drawing = QPicture()
    with canvas_theme(DARK_WHITE_CANVAS):
        snapshot = snapshot_schematic_sheet(scene, show_grid=False)
        bounds = snapshot.sheet_fit_bounds()
        paint_schematic_sheet(snapshot, drawing, bounds, QRectF(QPointF(), bounds.size()))
    return drawing, bounds


def _printer(scene: CircuitScene, bounds: QRectF) -> QPrinter:
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setDocName(scene.project["name"])
    landscape = bounds.width() > bounds.height()
    printer.setPageOrientation(QPageLayout.Orientation.Landscape if landscape else QPageLayout.Orientation.Portrait)
    layout = printer.pageLayout()
    layout.setUnits(QPageLayout.Unit.Millimeter)
    minimum = layout.minimumMargins()
    margins = QMarginsF(*(max(_PAPER_MARGIN_MM, side) for side in (
        minimum.left(), minimum.top(), minimum.right(), minimum.bottom(),
    )))
    printer.setPageMargins(margins, QPageLayout.Unit.Millimeter)
    return printer


def _paint_page(printer: QPrinter, drawing: QPicture, bounds: QRectF) -> None:
    # In standard page mode the device origin already includes the page margins.
    page = printer.pageRect(QPrinter.Unit.DevicePixel)
    if page.isEmpty():
        raise ValueError("The selected paper has no printable area.")
    scale = min(page.width() / bounds.width(), page.height() / bounds.height())
    left = (page.width() - bounds.width() * scale) / 2
    top = (page.height() - bounds.height() * scale) / 2
    painter = QPainter()
    if not painter.begin(printer):
        raise OSError("Could not open the selected printer.")
    try:
        painter.translate(left, top)
        painter.scale(scale * drawing.logicalDpiX() / printer.logicalDpiX(),
                      scale * drawing.logicalDpiY() / printer.logicalDpiY())
        painter.drawPicture(QPointF(), drawing)
    finally:
        painted = painter.end()
    if not painted or printer.printerState() in (QPrinter.PrinterState.Error, QPrinter.PrinterState.Aborted):
        raise OSError("Could not finish the schematic print job.")


def preview_schematic(scene: CircuitScene, parent: QWidget | None = None) -> None:
    """@brief Preview the active schematic with the same fitted layout as printing.
    @param scene Schematic whose active sheet will appear on the page.
    @param parent Optional dialog owner.
    """
    drawing, bounds = _print_drawing(scene)
    printer = _printer(scene, bounds)
    dialog = QPrintPreviewDialog(printer, parent)
    dialog.setWindowTitle("Schematic Print Preview")
    last_error = None

    def paint(device: QPrinter) -> None:
        nonlocal last_error
        try:
            _paint_page(device, drawing, bounds)
            last_error = None
        except (OSError, ValueError) as error:
            last_error = error

    dialog.paintRequested.connect(paint)
    dialog.exec()
    if last_error is not None:
        raise last_error


def print_schematic(scene: CircuitScene, parent: QWidget | None = None) -> bool:
    """@brief Print the active schematic after the user selects and confirms a printer.
    @param scene Schematic whose active sheet will appear on the page.
    @param parent Optional dialog owner.
    @return True when Qt accepts the print job, or False after cancellation.
    """
    drawing, bounds = _print_drawing(scene)
    printer = _printer(scene, bounds)
    dialog = QPrintDialog(printer, parent)
    dialog.setWindowTitle("Print Schematic")
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return False
    _paint_page(printer, drawing, bounds)
    return True
