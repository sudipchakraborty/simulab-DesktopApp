"""@brief Render a complete schematic sheet to a vector PDF or a raster image."""

from pathlib import Path

from PySide6.QtCore import QIODevice, QMarginsF, QRectF, QSaveFile, QSizeF, Qt
from PySide6.QtGui import QImage, QImageWriter, QPageLayout, QPageSize, QPaintDevice, QPainter, QPdfWriter, QPixmap
from PySide6.QtWidgets import QGraphicsItem

from ..core.units import SYMBOL_UNITS_PER_MM
from .canvas import CircuitScene


_RASTER_EDGE_LIMIT = 4096


def snapshot_schematic_sheet(scene: CircuitScene, *, show_grid: bool) -> CircuitScene:
    """@brief Copy the active sheet's drawing without selection or tool overlays.
    @param scene Live schematic with the drawing and its loaded illustrations.
    @param show_grid Include the editing grid behind the drawing.
    @return Detached scene for export or print.
    """
    images = {item.asset: item.pixmap() for item in scene.images.values()}
    snapshot = CircuitScene(scene.registry, image_loader=lambda asset: images.get(asset, QPixmap()),
                            show_grid=show_grid)
    snapshot.setFont(scene.font())
    snapshot.set_project(scene.project)
    snapshot.set_sheet(scene.sheet_id)
    snapshot.set_schematic_grid(scene.schematic_grid)
    for component in snapshot.parts.values():
        # Screen caching would turn the symbol's vector drawing into a bitmap.
        component.setCacheMode(QGraphicsItem.CacheMode.NoCache)
    return snapshot


def paint_schematic_sheet(scene: CircuitScene, device: QPaintDevice, source: QRectF, target: QRectF) -> None:
    """@brief Draw a schematic into a paint device while preserving its aspect ratio.
    @param scene Prepared schematic drawing.
    @param device Output accepting Qt drawing commands.
    @param source Scene bounds of the drawing.
    @param target Available rectangle in paint-device coordinates.
    """
    painter = QPainter()
    if not painter.begin(device):
        raise OSError("Could not initialize schematic rendering.")
    try:
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                               | QPainter.RenderHint.SmoothPixmapTransform)
        scene.render(painter, target, source, Qt.AspectRatioMode.KeepAspectRatio)
    finally:
        complete = painter.end()
    if not complete:
        raise OSError("Could not finish rendering the schematic.")


def _write_pdf(scene: CircuitScene, source: QRectF, destination: QSaveFile) -> None:
    writer = QPdfWriter(destination)
    writer.setTitle(scene.project["name"])
    # Symbol painters use point-sized fonts. Match the raster device DPI so
    # their text occupies the same amount of schematic space in the vector PDF.
    dpi = QImage(1, 1, QImage.Format.Format_RGB32).logicalDpiY()
    writer.setResolution(dpi)
    size_mm = QSizeF(source.width() / SYMBOL_UNITS_PER_MM, source.height() / SYMBOL_UNITS_PER_MM)
    paper = QPageSize(size_mm, QPageSize.Unit.Millimeter, "Schematic", QPageSize.SizeMatchPolicy.ExactMatch)
    layout = QPageLayout(paper, QPageLayout.Orientation.Portrait, QMarginsF())
    if not writer.setPageLayout(layout):
        raise ValueError("Could not apply the schematic sheet size to the PDF.")
    target = QRectF(writer.pageLayout().paintRectPixels(dpi))
    paint_schematic_sheet(scene, writer, source, target)


def _write_image(scene: CircuitScene, source: QRectF, destination: QSaveFile, file_format: str) -> None:
    scale = min(1, _RASTER_EDGE_LIMIT / max(source.width(), source.height()))
    width, height = (max(1, round(dimension * scale)) for dimension in (source.width(), source.height()))
    image = QImage(width, height, QImage.Format.Format_RGB32)
    if image.isNull():
        raise OSError("Could not allocate the schematic export image.")
    image.fill(Qt.GlobalColor.white)
    paint_schematic_sheet(scene, image, source, QRectF(image.rect()))

    writer = QImageWriter(destination, file_format.encode("ascii"))
    if file_format == "jpeg":
        writer.setQuality(95)
    if not writer.write(image):
        raise OSError(f"Could not write the {file_format.upper()} file. {writer.errorString()}")


def export_schematic(scene: CircuitScene, destination: str | Path, file_format: str) -> None:
    """@brief Export the active schematic sheet from its committed project data.
    @param scene Desktop circuit scene supplying the drawing, images, and grid.
    @param destination User-selected output path.
    @param file_format Encoder to use, one of pdf, png, or jpeg.
    """
    if file_format not in ("pdf", "png", "jpeg"):
        raise ValueError("Choose PDF, PNG, or JPEG for the schematic export.")
    snapshot = snapshot_schematic_sheet(scene, show_grid=file_format != "pdf")
    source = snapshot.sheet_fit_bounds()
    output = QSaveFile(str(destination))
    if not output.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(f"Could not open the export file. {output.errorString()}")
    try:
        if file_format == "pdf":
            _write_pdf(snapshot, source, output)
        else:
            _write_image(snapshot, source, output, file_format)
        if not output.commit():
            raise OSError(f"Could not save the export file. {output.errorString()}")
    finally:
        if output.isOpen():
            output.cancelWriting()
