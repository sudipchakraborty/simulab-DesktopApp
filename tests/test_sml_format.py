"""Exercise the binary container without Qt or the workspace UI."""

from hashlib import sha256
from struct import pack
import zlib

import pytest

from simulab_desktop.core import sml_format


_WORKSPACE = b'{"description":"Workspace payload stays binary in the on-disk file"}'


def _png():
    def chunk(kind, data):
        body = kind + data
        return pack(">I", len(data)) + body + pack(">I", zlib.crc32(body))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0\xff\0\0")) + chunk(b"IEND", b""))


def _envelope(stream, decoded_size):
    return (pack(">8sBII32s", b"SIMULAB\0", 1, decoded_size, len(stream), sha256(stream).digest()) + stream)


def test_workspace_and_png_round_trip_in_a_binary_file():
    png = _png()
    assets = {f"images/{sha256(png).hexdigest()}.png": png}
    raw = sml_format.encode_sml(_WORKSPACE, assets)
    assert raw.startswith(b"SIMULAB\0\x01")
    assert _WORKSPACE not in raw and png not in raw
    assert sml_format.decode_sml(raw) == (_WORKSPACE, assets)
    assert sml_format.decode_sml(sml_format.encode_sml(_WORKSPACE)) == (_WORKSPACE, {})


def test_changed_payload_fails_its_checksum_before_decompression(monkeypatch):
    raw = sml_format.encode_sml(_WORKSPACE)
    changed = raw[:-1] + bytes((raw[-1] ^ 1,))

    def unexpected_decode():
        pytest.fail("A failed checksum must prevent decompression")

    monkeypatch.setattr(sml_format.zlib, "decompressobj", unexpected_decode)
    with pytest.raises(ValueError, match="SHA-256 checksum"):
        sml_format.decode_sml(changed)


def test_header_and_framing_reject_wrong_signature_version_and_lengths():
    raw = sml_format.encode_sml(_WORKSPACE)
    with pytest.raises(ValueError, match="signature"):
        sml_format.decode_sml(b"X" + raw[1:])
    with pytest.raises(ValueError, match="version 2"):
        sml_format.decode_sml(raw[:8] + b"\x02" + raw[9:])
    for changed in (raw[:20], raw[:-1], raw + b"trailing bytes"):
        with pytest.raises(ValueError, match="incomplete"):
            sml_format.decode_sml(changed)


def test_stream_must_end_at_declared_length_even_with_a_correct_checksum():
    decoded = pack(">IH", len(_WORKSPACE), 0) + _WORKSPACE
    stream = zlib.compress(decoded)
    with pytest.raises(ValueError, match="invalid compressed data"):
        sml_format.decode_sml(_envelope(b"not a zlib stream", len(decoded)))
    for wrong_stream, wrong_length in (
        (stream[:-1], len(decoded)),
        (stream + zlib.compress(b"extra stream"), len(decoded)),
        (zlib.compress(decoded + b"x" * 100_000), len(decoded)),
    ):
        with pytest.raises(ValueError, match="incomplete or has an invalid length"):
            sml_format.decode_sml(_envelope(wrong_stream, wrong_length))


def test_stored_image_records_are_bounded_unique_and_content_addressed():
    png = _png()
    digest = sha256(png).digest()
    record = pack(">32sI", digest, len(png)) + png
    prefix = pack(">IH", len(_WORKSPACE), 1) + _WORKSPACE
    for decoded, message in (
        (prefix + record[:-1], "incomplete image data"),
        (prefix + bytes(32) + record[32:], "embedded image failed"),
        (pack(">IH", len(_WORKSPACE), 2) + _WORKSPACE + record * 2, "duplicate image"),
        (prefix + record + b"tail", "unexpected data"),
    ):
        with pytest.raises(ValueError, match=message):
            sml_format.decode_sml(_envelope(zlib.compress(decoded), len(decoded)))

    with pytest.raises(ValueError, match="asset checksum"):
        sml_format.encode_sml(_WORKSPACE, {f"images/{'0' * 64}.png": png})
