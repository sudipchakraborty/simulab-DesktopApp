"""@brief Preview and print the active schematic sheet on paper."""

from PySide6.QtCore import QMarginsF, QPointF, QRectF, QSignalBlocker, Qt
from PySide6.QtGui import QPageLayout, QPainter, QPicture
from PySide6.QtPrintSupport import QPageSetupDialog, QPrintDialog, QPrinter, QPrintPreviewWidget
from PySide6.QtWidgets import QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .canvas import CircuitScene
from .schematic_export import paint_schematic_sheet, paper_schematic_sheet


_PAPER_MARGIN_MM = 8


def _print_drawing(scene: CircuitScene) -> tuple[QPicture, QRectF]:
    # A vector picture fixes point-sized symbol fonts to schematic proportions
    # before QPainter replays the drawing at the printer's device resolution.
    drawing = QPicture()
    with paper_schematic_sheet(scene, show_grid=False) as snapshot:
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


class SchematicPrintPreview(QDialog):
    """@brief Preview one active sheet and submit it on explicit confirmation.
    @param scene Schematic supplying the captured active sheet.
    @param parent Optional owner for the native preview window.
    """

    def __init__(self, scene: CircuitScene, parent: QWidget | None = None):
        super().__init__(parent, Qt.WindowType.Window | Qt.WindowType.WindowTitleHint | Qt.WindowType.WindowSystemMenuHint
                         | Qt.WindowType.WindowMinMaxButtonsHint | Qt.WindowType.WindowCloseButtonHint)
        self.setWindowTitle("Schematic Print Preview")
        self.setObjectName("schematic-print-preview")
        available = self.screen().availableGeometry()
        self.resize(min(1000, available.width()), min(740, available.height()))
        self._drawing, self._bounds = _print_drawing(scene)
        self._printer = _printer(scene, self._bounds)
        self._failure = None

        self._preview = QPrintPreviewWidget(self._printer, self)
        self._preview.paintRequested.connect(self._render_preview)
        self._warning = QLabel()
        self._warning.setWordWrap(True)
        self._warning.hide()
        layout = QVBoxLayout(self)
        layout.addLayout(self._commands())
        layout.addWidget(self._warning)
        layout.addWidget(self._preview, 1)

    def _commands(self):
        row = QHBoxLayout()
        for label, callback in (("Zoom Out", self._preview.zoomOut), ("Zoom In", self._preview.zoomIn),
                                ("Fit Page", self._preview.fitInView), ("Fit Width", self._preview.fitToWidth)):
            button = QPushButton(label)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _, action=callback: action())
            row.addWidget(button)
        self._orientation = QComboBox()
        self._orientation.setAccessibleName("Paper orientation")
        self._orientation.addItem("Portrait", QPageLayout.Orientation.Portrait)
        self._orientation.addItem("Landscape", QPageLayout.Orientation.Landscape)
        self._sync_orientation()
        self._orientation.currentIndexChanged.connect(lambda _: self._preview.setOrientation(self._orientation.currentData()))
        row.addWidget(self._orientation)

        page_setup = QPushButton("Page Setup…")
        page_setup.setAutoDefault(False)
        page_setup.setEnabled(self._printer.outputFormat() == QPrinter.OutputFormat.NativeFormat)
        page_setup.clicked.connect(self._setup_page)
        row.addWidget(page_setup)
        row.addStretch(1)
        self._submit = QPushButton("Print…")
        self._submit.setObjectName("schematic-print-submit")
        self._submit.setAutoDefault(False)
        self._submit.clicked.connect(self._print_page)
        row.addWidget(self._submit)
        return row

    def _sync_orientation(self):
        with QSignalBlocker(self._orientation):
            self._orientation.setCurrentIndex(self._orientation.findData(self._printer.pageLayout().orientation()))

    def _setup_page(self):
        if QPageSetupDialog(self._printer, self).exec() == QDialog.DialogCode.Accepted:
            self._sync_orientation()
            self._preview.updatePreview()

    def _render_preview(self, device):
        try:
            _paint_page(device, self._drawing, self._bounds)
        except (OSError, ValueError) as error:
            self._failure = error
            self._warning.setText(str(error))
            self._warning.show()
            self._submit.setEnabled(False)
        else:
            self._failure = None
            self._warning.hide()
            self._submit.setEnabled(True)

    def _confirm_destination(self):
        if self._printer.outputFormat() == QPrinter.OutputFormat.PdfFormat:
            destination = QFileDialog(self, "Print Schematic to PDF")
            destination.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
            destination.setFileMode(QFileDialog.FileMode.AnyFile)
            destination.setNameFilter("PDF files (*.pdf)")
            destination.setDefaultSuffix("pdf")
            if destination.exec() != QDialog.DialogCode.Accepted:
                return False
            self._printer.setOutputFileName(destination.selectedFiles()[0])
            return True
        destination = QPrintDialog(self._printer, self)
        destination.setWindowTitle("Print Schematic")
        return destination.exec() == QDialog.DialogCode.Accepted

    def _print_page(self):
        if not self._confirm_destination():
            return
        try:
            _paint_page(self._printer, self._drawing, self._bounds)
        except (OSError, ValueError) as error:
            self._failure = error
            self.reject()
        else:
            self.accept()

    def run(self) -> bool:
        """@brief Open maximized and wait for printing or cancellation.
        @return True after the confirmed sheet has been printed.
        """
        self.setWindowState(Qt.WindowState.WindowMaximized)
        result = self.exec()
        if self._failure is not None:
            raise self._failure
        return result == QDialog.DialogCode.Accepted


def preview_schematic(scene: CircuitScene, parent: QWidget | None = None) -> bool:
    """@brief Open the schematic preview and optionally print the displayed sheet.
    @param scene Schematic whose active sheet will appear on the page.
    @param parent Optional preview owner.
    @return True once the confirmed page has been submitted.
    """
    dialog = SchematicPrintPreview(scene, parent)
    try:
        return dialog.run()
    finally:
        dialog.deleteLater()
