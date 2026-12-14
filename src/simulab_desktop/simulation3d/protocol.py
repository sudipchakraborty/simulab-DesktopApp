"""@brief Versioned, newline-delimited JSON values for a 3D scene connector."""

from collections.abc import Mapping
import json
from math import isfinite
import re


PROTOCOL_VERSION = 1
MAX_FRAME_BYTES = 4096
_MAX_CHANNELS = 32
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}")


def _frame_values(object_id, values) -> dict[str, float]:
    if not isinstance(object_id, str) or not _KEY.fullmatch(object_id):
        raise ValueError("Enter a valid 3D object ID.")
    if not isinstance(values, Mapping) or not 1 <= len(values) <= _MAX_CHANNELS:
        raise ValueError("Send between 1 and 32 control values.")
    result = {}
    for key, value in values.items():
        if not isinstance(key, str) or not _KEY.fullmatch(key):
            raise ValueError("Send a valid control ID for every value.")
        if type(value) not in (int, float):
            raise ValueError("3D control values must be finite numbers.")
        try:
            number = float(value)
        except OverflowError as error:
            raise ValueError("3D control values must be finite numbers.") from error
        if not isfinite(number):
            raise ValueError("3D control values must be finite numbers.")
        result[key] = number
    return result


def encode_frame(object_id: str, values: Mapping[str, float]) -> bytes:
    """@brief Encode one version 1 frame as UTF-8 JSON followed by LF.

    @param object_id The destination object's ID in the scene.
    @param values Finite numeric control values keyed by control ID.
    @return A complete frame, including its newline.
    """
    frame = {"version": PROTOCOL_VERSION, "object": object_id, "values": _frame_values(object_id, values)}
    data = json.dumps(frame, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
    if len(data) > MAX_FRAME_BYTES:
        raise ValueError("The 3D control message is too large.")
    return data


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Repeated keys in 3D control message.")
    return result


def _decode_line(line: bytes) -> tuple[str, dict[str, float]]:
    data = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_keys)
    if (not isinstance(data, dict) or set(data) != {"version", "object", "values"}
            or type(data["version"]) is not int or data["version"] != PROTOCOL_VERSION):
        raise ValueError("Unsupported 3D control message.")
    return data["object"], _frame_values(data["object"], data["values"])


class FrameDecoder:
    """@brief Incrementally parse bounded 3D control lines from a byte stream.

    Invalid and overlong lines are skipped. An overlong partial line is discarded
    through its next LF before parsing resumes. Both LF and CRLF are supported.
    """

    def __init__(self):
        self._pending = bytearray()
        self._discard_line = False
        self.rejected = 0

    def feed(self, data: bytes) -> list[tuple[str, dict[str, float]]]:
        """@brief Parse complete messages and retain an unfinished line.

        @param data Newly received UTF-8 bytes, possibly split inside a frame.
        @return Valid (object ID, control values) pairs in stream order.
        """
        messages = []
        start = 0
        while start < len(data):
            newline = data.find(b"\n", start)
            end = len(data) if newline == -1 else newline
            if not self._discard_line:
                if len(self._pending) + end - start >= MAX_FRAME_BYTES:
                    self._discard_line = True
                    self._pending.clear()
                    self.rejected += 1
                else:
                    self._pending.extend(data[start:end])
            if newline == -1:
                break
            if not self._discard_line and self._pending.strip():
                try:
                    messages.append(_decode_line(bytes(self._pending)))
                except (ValueError, RecursionError):
                    self.rejected += 1
            self._discard_line = False
            self._pending.clear()
            start = newline + 1
        return messages
