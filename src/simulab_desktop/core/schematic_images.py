"""@brief Store local schematic image assets independently of the drawing toolkit."""

import hashlib
from pathlib import Path
import re
import stat

from .local_files import write_atomic_bytes


MAX_SCHEMATIC_IMAGES = 128
MIN_SCHEMATIC_IMAGE_SIZE = 0.01
MAX_SCHEMATIC_IMAGE_SIZE = 100_000
MAX_SCHEMATIC_IMAGE_BYTES = 32 * 1024 * 1024
MAX_SCHEMATIC_IMAGE_PIXELS = 32_000_000
_IMAGE_ASSET = re.compile(r"images/([0-9a-f]{64})\.png")
_PNG_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"


def validate_image_asset(value: str) -> str:
    """@brief Accept a content-addressed image reference in the project's images folder.
    @param value Portable relative image reference from a workspace.
    @return The reference when it uses the supported path and lowercase digest.
    """
    if not isinstance(value, str) or not _IMAGE_ASSET.fullmatch(value):
        raise ValueError("Invalid schematic image asset. Expected images/<sha256>.png.")
    return value


def _validate_png(data: bytes) -> None:
    if not isinstance(data, bytes) or len(data) < 33 or not data.startswith(_PNG_HEADER):
        raise ValueError("Schematic image must contain PNG data.")
    if len(data) > MAX_SCHEMATIC_IMAGE_BYTES:
        raise ValueError("Schematic image exceeds the maximum file size of 32 MiB.")
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    if not width or not height or width * height > MAX_SCHEMATIC_IMAGE_PIXELS:
        raise ValueError("Schematic image dimensions must fit within 32 million pixels.")


class SchematicImageStore:
    """@brief Store immutable PNGs beside a project without embedding bytes in its workspace.
    @param project_directory Host-selected directory containing the workspace or an unsaved staging area.
    """

    def __init__(self, project_directory: str | Path):
        self.project_directory = Path(project_directory).expanduser().resolve()

    def _asset_path(self, asset: str) -> Path:
        path = self.project_directory / validate_image_asset(asset)
        for entry, expected in ((path.parent, stat.S_ISDIR), (path, stat.S_ISREG)):
            try:
                metadata = entry.lstat()
            except FileNotFoundError:
                continue
            reparse_point = getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            if stat.S_ISLNK(metadata.st_mode) or reparse_point:
                raise ValueError("Schematic image assets cannot use linked files or folders.")
            if not expected(metadata.st_mode):
                raise ValueError(f"Invalid schematic image asset path: {asset}")
        return path

    def add_png(self, data: bytes) -> str:
        """@brief Save an encoded PNG atomically, reusing an existing identical asset.
        @param data Host-encoded PNG bytes.
        @return Portable reference relative to the project directory.
        """
        _validate_png(data)
        asset = f"images/{hashlib.sha256(data).hexdigest()}.png"
        try:
            self.read_png(asset)
        except (FileNotFoundError, ValueError):
            write_atomic_bytes(self._asset_path(asset), data)
        return asset

    def read_png(self, asset: str) -> bytes:
        """@brief Read a bounded local PNG and verify its file name matches its contents.
        @param asset Portable reference returned by add_png.
        @return The validated asset bytes.
        """
        path = self._asset_path(asset)
        try:
            if path.stat().st_size > MAX_SCHEMATIC_IMAGE_BYTES:
                raise ValueError("Schematic image exceeds the maximum file size of 32 MiB.")
            with path.open("rb") as stream:
                data = stream.read(MAX_SCHEMATIC_IMAGE_BYTES + 1)
        except FileNotFoundError as error:
            raise FileNotFoundError(f"Schematic image is missing: {asset}") from error
        _validate_png(data)
        if hashlib.sha256(data).hexdigest() != path.stem:
            raise ValueError(f"Schematic image hash does not match its asset name: {asset}")
        return data

    def copy_referenced(self, project: dict, destination_directory: str | Path) -> None:
        """@brief Copy referenced assets to another project directory with identical relative paths.
        @param project Validated circuit that owns the image placements.
        @param destination_directory Host-selected directory for the copied circuit.
        """
        references = dict.fromkeys(validate_image_asset(image["asset"]) for image in project.get("images", ()))
        destination = SchematicImageStore(destination_directory)
        if destination.project_directory != self.project_directory:
            for asset in references:
                destination.add_png(self.read_png(asset))
