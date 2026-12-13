"""@brief Raster conversion for stretching an embedded PCB reference image."""

from base64 import b64decode
from binascii import Error as Base64Error
from math import isfinite

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage

from ..pcb.native_artwork import MAX_REFERENCE_IMAGE_BYTES, MAX_REFERENCE_IMAGE_MM


def stretched_reference_png(payload: str, size: tuple[float, float], axis: str) -> tuple[bytes, tuple[float, float]]:
    """@brief Resample embedded pixels for a nonuniform stretch in a single-scale image record.
    @param payload Base64 PNG from the displayed PCB revision.
    @param size Desired board width and height in millimetres.
    @param axis Local image axis being stretched, either x or y.
    @return Embedded PNG and the board dimensions that its integer pixels represent.
    """
    if not all(isfinite(dimension) and dimension > 0 for dimension in size):
        raise ValueError("Choose a positive width and height for the reference image.")
    try:
        source = QImage.fromData(b64decode(payload, validate=True), "PNG")
    except Base64Error as error:
        raise ValueError("The embedded reference image could not be read.") from error
    if source.isNull():
        raise ValueError("The embedded reference image could not be read.")

    changed = 0 if axis == "x" else 1
    fixed_length = size[1 - changed]
    ratio = size[changed] / fixed_length
    short_edge, long_edge = min(size), max(size)
    pixel_limit = min(4096, max(2048, source.width(), source.height()))
    density = min(max(source.width() / size[0], source.height() / size[1], 256 / short_edge), pixel_limit / long_edge)
    fixed_pixels = min(int(pixel_limit / max(1., ratio)), round(fixed_length * density))
    while fixed_pixels > 0:
        mm_per_pixel = fixed_length / fixed_pixels
        changed_pixels = min(round(fixed_pixels * ratio), int(MAX_REFERENCE_IMAGE_MM / mm_per_pixel))
        if changed_pixels < 1:
            break
        width, height = (changed_pixels, fixed_pixels) if changed == 0 else (fixed_pixels, changed_pixels)
        raster = source.scaled(width, height,
                               Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        raster.setDotsPerMeterX(11811)
        raster.setDotsPerMeterY(11811)
        output = QBuffer()
        if not output.open(QIODevice.OpenModeFlag.WriteOnly):
            raise ValueError("The stretched reference image could not be prepared for embedding.")
        try:
            if not raster.save(output, "PNG"):
                raise ValueError("The stretched reference image could not be encoded as PNG.")
        finally:
            output.close()
        if output.size() <= MAX_REFERENCE_IMAGE_BYTES:
            changed_length = changed_pixels * mm_per_pixel
            actual_size = (changed_length, fixed_length) if changed == 0 else (fixed_length, changed_length)
            return bytes(output.data()), actual_size
        fixed_pixels = int(fixed_pixels * .75)
    raise ValueError("Choose a less extreme stretch that fits within the PCB image limits.")
