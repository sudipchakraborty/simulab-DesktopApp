"""@brief Encode and validate the versioned binary SimuLab workspace container.

Version 1 uses big-endian fields. The header stores an eight-byte signature,
one-byte version, decoded and compressed lengths, and the 32-byte SHA-256
digest of the zlib stream. The decoded stream starts with the UTF-8 workspace
length and asset count, then holds that workspace and the PNG records. Each
record stores the PNG's 32-byte content digest, length, and bytes.
"""

from collections.abc import Mapping
from hashlib import sha256
from hmac import compare_digest
from struct import Struct
import zlib

from .schematic_images import MAX_SCHEMATIC_IMAGE_BYTES, MAX_SCHEMATIC_IMAGES, _validate_png, validate_image_asset


SML_EXTENSION = ".sml"
MAX_SML_WORKSPACE_BYTES = 12_400_004
MAX_SML_DECODED_BYTES = 128 * 1024 * 1024
_MAGIC = b"SIMULAB\0"
_VERSION = 1
_HEADER = Struct(">8sBII32s")
_DIRECTORY = Struct(">IH")
_ASSET_HEADER = Struct(">32sI")
# Leave room for zlib framing even when the payload cannot be compressed.
MAX_SML_FILE_BYTES = _HEADER.size + MAX_SML_DECODED_BYTES + 1024 * 1024


def encode_sml(workspace: bytes, assets: Mapping[str, bytes] | None = None) -> bytes:
    """@brief Package a workspace and its validated PNG assets into binary form.
    @param workspace Serialized workspace in UTF-8, with schema validated by the caller.
    @param assets Mapping from content-addressed image references to exact PNG bytes.
    @return Zlib-compressed file with its header and SHA-256 integrity digest.
    """
    if not isinstance(workspace, bytes) or not 0 < len(workspace) <= MAX_SML_WORKSPACE_BYTES:
        raise ValueError("The workspace exceeds the supported size or has no document data.")
    if assets is None:
        assets = {}
    if not isinstance(assets, Mapping) or len(assets) > MAX_SCHEMATIC_IMAGES:
        raise ValueError("The workspace has an invalid set of embedded images.")

    decoded_size = _DIRECTORY.size + len(workspace)
    records = []
    for asset, png in assets.items():
        validate_image_asset(asset)
        _validate_png(png)
        digest = sha256(png).digest()
        if asset != f"images/{digest.hex()}.png":
            raise ValueError("An embedded image does not match its asset checksum.")
        decoded_size += _ASSET_HEADER.size + len(png)
        if decoded_size > MAX_SML_DECODED_BYTES:
            raise ValueError("The workspace and its embedded images exceed the 128 MiB limit.")
        records.append((digest, png))

    decoded = bytearray(_DIRECTORY.pack(len(workspace), len(records)))
    decoded.extend(workspace)
    for digest, png in sorted(records):
        decoded.extend(_ASSET_HEADER.pack(digest, len(png)))
        decoded.extend(png)
    compressed = zlib.compress(decoded)
    return _HEADER.pack(_MAGIC, _VERSION, len(decoded), len(compressed), sha256(compressed).digest()) + compressed


def decode_sml(raw: bytes) -> tuple[bytes, dict[str, bytes]]:
    """@brief Check and unpack an entire bounded binary workspace file.
    @param raw Untrusted bytes read from the .sml file.
    @return Serialized workspace and checked image bytes keyed by portable reference.
    """
    if not isinstance(raw, bytes) or len(raw) < _HEADER.size:
        raise ValueError("The .sml file is incomplete or has no valid SimuLab header.")
    if len(raw) > MAX_SML_FILE_BYTES:
        raise ValueError("The .sml file exceeds the supported size.")
    magic, version, decoded_size, compressed_size, digest = _HEADER.unpack_from(raw)
    if magic != _MAGIC:
        raise ValueError("The file does not have a valid SimuLab .sml signature.")
    if version != _VERSION:
        raise ValueError(f"SimuLab .sml file format version {version} is unsupported.")
    if (not _DIRECTORY.size < decoded_size <= MAX_SML_DECODED_BYTES
            or not compressed_size or compressed_size != len(raw) - _HEADER.size):
        raise ValueError("The .sml file has invalid lengths or is incomplete.")

    compressed = memoryview(raw)[_HEADER.size:]
    if not compare_digest(sha256(compressed).digest(), digest):
        raise ValueError("The .sml file failed its SHA-256 checksum and may be damaged.")
    decoder = zlib.decompressobj()
    try:
        decoded = decoder.decompress(compressed, decoded_size + 1)
    except zlib.error as error:
        raise ValueError("The .sml file contains invalid compressed data.") from error
    if len(decoded) != decoded_size or not decoder.eof or decoder.unconsumed_tail or decoder.unused_data:
        raise ValueError("The .sml compressed data is incomplete or has an invalid length.")
    return _read_directory(decoded)


def _read_directory(decoded: bytes) -> tuple[bytes, dict[str, bytes]]:
    workspace_size, asset_count = _DIRECTORY.unpack_from(decoded)
    offset = _DIRECTORY.size + workspace_size
    if not 0 < workspace_size <= MAX_SML_WORKSPACE_BYTES or offset > len(decoded):
        raise ValueError("The .sml file contains an invalid workspace length.")
    if asset_count > MAX_SCHEMATIC_IMAGES:
        raise ValueError("The .sml file contains too many embedded images.")

    workspace = decoded[_DIRECTORY.size:offset]
    assets = {}
    for _ in range(asset_count):
        if len(decoded) - offset < _ASSET_HEADER.size:
            raise ValueError("The .sml file has an incomplete image record.")
        digest, size = _ASSET_HEADER.unpack_from(decoded, offset)
        offset += _ASSET_HEADER.size
        if size > MAX_SCHEMATIC_IMAGE_BYTES:
            raise ValueError("An embedded image exceeds the maximum file size of 32 MiB.")
        if size > len(decoded) - offset:
            raise ValueError("The .sml file has incomplete image data.")
        asset = f"images/{digest.hex()}.png"
        if asset in assets:
            raise ValueError("The .sml file contains a duplicate image record.")
        png = decoded[offset:offset + size]
        _validate_png(png)
        if not compare_digest(sha256(png).digest(), digest):
            raise ValueError("An embedded image failed its SHA-256 checksum.")
        assets[asset] = png
        offset += size
    if offset != len(decoded):
        raise ValueError("The .sml file contains unexpected data after the workspace and images.")
    return workspace, assets
