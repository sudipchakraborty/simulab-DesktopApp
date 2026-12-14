"""@brief Local raster images and movable illustrations for a schematic host."""

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QGraphicsItem

from ..core.schematic_images import MAX_SCHEMATIC_IMAGE_BYTES, MAX_SCHEMATIC_IMAGE_PIXELS, SchematicImageStore
from ..core.schematic_style import ENLARGED_SYMBOL_SCALE
from ..core.sml_format import MAX_SML_DECODED_BYTES
from .theme import canvas_colors, schematic_selection_color


SCHEMATIC_IMAGE_TOOL = "schematic-image"
_THUMBNAIL_EDGE = 120 * ENLARGED_SYMBOL_SCALE
_RASTER_EDGE_LIMIT = 1024


def _small_raster(image: QImage) -> QImage:
    if image.isNull():
        raise ValueError("The selected file or clipboard does not contain a readable image.")
    size = image.size()
    if max(size.width(), size.height()) > _RASTER_EDGE_LIMIT:
        image = image.scaled(QSize(_RASTER_EDGE_LIMIT, _RASTER_EDGE_LIMIT), Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    if image.isNull():
        raise ValueError("The image is too narrow to make a schematic thumbnail.")
    return image.convertToFormat(QImage.Format.Format_ARGB32)


def read_schematic_image_file(path: str | Path) -> QImage:
    """@brief Decode an ordinary raster file into a bounded thumbnail source.
    @param path User-selected local file.
    @return Raster image with its aspect ratio and transparency preserved.
    """
    path = Path(path)
    if path.stat().st_size > MAX_SCHEMATIC_IMAGE_BYTES:
        raise ValueError("Choose an image smaller than 32 MB.")
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    source_size = reader.size()
    if not source_size.isValid() or source_size.width() * source_size.height() > MAX_SCHEMATIC_IMAGE_PIXELS:
        raise ValueError("Choose a readable image with fewer than 32 million pixels.")
    return _small_raster(reader.read())


def schematic_image_size(image: QImage) -> tuple[float, float]:
    """@brief Size a new schematic illustration in canvas units.
    @param image A nonempty image used to determine the aspect ratio.
    @return Width and height fitted to the default placement edge length.
    """
    scale = _THUMBNAIL_EDGE / max(image.width(), image.height())
    return image.width() * scale, image.height() * scale


class SchematicImageLibrary:
    """@brief Resolve a workspace's images and stage new illustrations for recovery and saving.
    @param recovery_directory Local app directory for unsaved images and the recovery workspace.
    """

    def __init__(self, recovery_directory: Path):
        self._staging = SchematicImageStore(recovery_directory)
        self._source: SchematicImageStore | None = None

    def set_source(self, directory: Path | None) -> None:
        """@brief Switch the read-only origin of the current workspace's saved images."""
        self._source = SchematicImageStore(directory) if directory is not None else None

    def add(self, image: QImage) -> str:
        """@brief Stage an image under its canonical PNG reference."""
        raster = _small_raster(image)
        data = QByteArray()
        buffer = QBuffer(data)
        if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not raster.save(buffer, "PNG"):
            raise ValueError("The schematic image could not be encoded as PNG.")
        buffer.close()
        return self._staging.add_png(bytes(data))

    def _read(self, asset: str) -> bytes:
        try:
            return self._staging.read_png(asset)
        except (OSError, ValueError):
            if self._source is None:
                raise
            return self._source.read_png(asset)

    def pixmap(self, asset: str) -> QPixmap:
        """@brief Return image artwork, or an empty pixmap for an unavailable reference."""
        try:
            return QPixmap.fromImage(QImage.fromData(self._read(asset), "PNG"))
        except (OSError, ValueError):
            return QPixmap()

    def image(self, asset: str) -> QImage:
        """@brief Decode a saved illustration for copying to the clipboard."""
        return QImage.fromData(self._read(asset), "PNG")

    def stage_referenced(self, project: dict) -> None:
        """@brief Keep referenced images available for native recovery and history."""
        unavailable = []
        for asset in dict.fromkeys(item["asset"] for item in project.get("images", ())):
            try:
                self._staging.read_png(asset)
            except (OSError, ValueError) as staged_error:
                if self._source is None:
                    unavailable.append(str(staged_error))
                    continue
                try:
                    self._staging.add_png(self._source.read_png(asset))
                except (OSError, ValueError) as source_error:
                    unavailable.append(str(source_error))
        if unavailable:
            raise ValueError("\n".join(unavailable))

    def save_referenced(self, project: dict, destination: Path) -> None:
        """@brief Publish all references into the destination project directory before JSON is saved."""
        self.stage_referenced(project)
        self._staging.copy_referenced(project, destination)

    def read_referenced(self, project: dict) -> dict[str, bytes]:
        """@brief Collect the approved schematic PNGs for embedding in an SML file.
        @param project Circuit containing the image placements.
        @return One verified PNG for each distinct reference.
        """
        assets = {}
        total_bytes = 0
        for asset in dict.fromkeys(item["asset"] for item in project.get("images", ())):
            png = self._read(asset)
            total_bytes += len(png)
            if total_bytes > MAX_SML_DECODED_BYTES:
                raise ValueError("The embedded images exceed the 128 MiB workspace limit.")
            assets[asset] = png
        self.validate_embedded(assets)
        self.stage_embedded(assets)
        return assets

    def validate_embedded(self, assets: dict[str, bytes]) -> None:
        """@brief Verify that the PNG decoder can read each embedded schematic illustration.
        @param assets PNGs already checked against their content addresses by the workspace reader.
        """
        for asset, png in assets.items():
            if QImage.fromData(png, "PNG").isNull():
                raise ValueError(f"Cannot decode embedded schematic image: {asset}.")

    def stage_embedded(self, assets: dict[str, bytes]) -> None:
        """@brief Make validated SML images available to the canvas and local recovery.
        @param assets Verified content-addressed PNGs from the workspace.
        """
        for png in assets.values():
            self._staging.add_png(png)


class SchematicImageItem(QGraphicsItem):
    """@brief Display one selectable illustration behind circuit symbols.
    @param image Validated image placement and asset reference.
    @param artwork Loaded raster, or an empty pixmap for a missing asset.
    @param commit_movement Host callback for completing a move gesture.
    """

    def __init__(self, image: dict, artwork: QPixmap, commit_movement: Callable[[], None]):
        super().__init__()
        self._artwork = artwork
        self._selection_artwork: tuple[QColor, QPixmap] | None = None
        self._commit_movement = commit_movement
        self._bounds = QRectF()
        self.setFlags(self.GraphicsItemFlag.ItemIsSelectable | self.GraphicsItemFlag.ItemIsMovable)
        self.setZValue(-2)
        self.set_image(image)

    def set_image(self, image: dict) -> None:
        """@brief Apply the saved geometry of this illustration."""
        self.asset = image["asset"]
        bounds = QRectF(0, 0, image["width"], image["height"])
        if bounds != self._bounds:
            self.prepareGeometryChange()
            self._bounds = bounds
        self.setPos(image["position"]["x"], image["position"]["y"])
        self.setToolTip("Schematic image" if not self._artwork.isNull() else "Schematic image is missing")
        self.update()

    def pixmap(self) -> QPixmap:
        """@brief Return the artwork for sharing between copies of the same image."""
        return self._artwork

    def boundingRect(self):
        return self._bounds

    def _tinted_artwork(self) -> QPixmap:
        tint = schematic_selection_color()
        tint.setAlphaF(0.28)
        if self._selection_artwork is None or self._selection_artwork[0] != tint:
            artwork = QPixmap(self._artwork)
            painter = QPainter(artwork)
            try:
                # Source-atop tints the illustration while preserving every destination alpha value.
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
                painter.fillRect(artwork.rect(), tint)
            finally:
                painter.end()
            self._selection_artwork = tint, artwork
        return self._selection_artwork[1]

    def paint(self, painter, option, widget=None):
        painter.save()
        try:
            if self._artwork.isNull():
                painter.setPen(QPen(QColor(canvas_colors()["muted"]), 0, Qt.PenStyle.DashLine))
                painter.drawRect(self._bounds)
                if self.isSelected():
                    painter.setPen(schematic_selection_color())
                painter.drawText(self._bounds, Qt.AlignmentFlag.AlignCenter, "Image missing")
            else:
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                artwork = self._tinted_artwork() if self.isSelected() else self._artwork
                painter.drawPixmap(self._bounds, artwork, QRectF(artwork.rect()))
        finally:
            painter.restore()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self._commit_movement()
