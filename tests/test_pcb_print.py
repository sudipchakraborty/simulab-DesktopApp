"""Check PCB paper scaling and the Qt preview/production PDF output."""

import re

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtPrintSupport import QPrinter, QPrintPreviewDialog, QPrintPreviewWidget
from PySide6.QtWidgets import QApplication, QDialog


SVG = b'''<svg xmlns="http://www.w3.org/2000/svg" width="50mm" height="25mm" viewBox="0 0 100 50">
<rect x="1" y="1" width="98" height="48" fill="#000000"/></svg>'''


def test_pdf_uses_selected_paper_and_preserves_existing_file_when_actual_size_cannot_fit(qapp, tmp_path):
    from simulab_desktop.ui.pcb_print import BoardPrintOptions, board_svg_size, export_board_pdf

    assert board_svg_size(SVG) == (50, 25)
    path = tmp_path / "board.pdf"
    assert export_board_pdf(SVG, path) == path
    pdf = path.read_bytes()
    assert pdf.startswith(b"%PDF-")
    box = re.search(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]", pdf)
    assert tuple(map(float, box.groups())) == pytest.approx((841.89, 595.28), abs=0.8)

    oversized = SVG.replace(b'width="50mm"', b'width="350mm"')
    with pytest.raises(ValueError, match="Fit to page"):
        export_board_pdf(oversized, path)
    assert path.read_bytes() == pdf
    export_board_pdf(oversized, path, BoardPrintOptions(actual_size=False, landscape=False, paper="Letter"))
    box = re.search(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]", path.read_bytes())
    assert tuple(map(float, box.groups())) == pytest.approx((612, 792), abs=0.8)


def test_qt_print_preview_paints_one_board_page(qapp):
    from simulab_desktop.ui.pcb_print import show_board_print_preview

    pages = []

    def inspect_preview():
        dialog = next((widget for widget in QApplication.topLevelWidgets() if isinstance(widget, QPrintPreviewDialog)), None)
        if dialog is not None:
            preview = dialog.findChild(QPrintPreviewWidget)
            pages.append(preview.pageCount())
            dialog.reject()

    QTimer.singleShot(200, inspect_preview)
    show_board_print_preview(SVG)
    assert pages == [1]


def test_print_acceptance_sends_one_layout_to_the_selected_device(qapp, tmp_path, monkeypatch):
    from simulab_desktop.ui import pcb_print

    output = tmp_path / "print-job.pdf"

    class SelectPdfPrinter:
        def __init__(self, printer, _parent):
            self.printer = printer

        def setWindowTitle(self, _title):
            pass

        def exec(self):
            self.printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            self.printer.setOutputFileName(str(output))
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(pcb_print, "QPrintDialog", SelectPdfPrinter)
    assert pcb_print.print_board(SVG)
    assert output.read_bytes().startswith(b"%PDF-")
