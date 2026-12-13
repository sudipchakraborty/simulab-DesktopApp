"""@brief Clipboard data for artwork and terminal placements in a symbol selection."""

import json
from dataclasses import dataclass
from math import isfinite

from PySide6.QtCore import QMimeData
from PySide6.QtGui import QClipboard

from ..components.artwork import SymbolPrimitive, decode_symbol_artwork, encode_symbol_artwork
from ..components.design import SYMBOL_DIMENSION_MAX, PinAppearance
from ..core.schematic_geometry import LEAD_LENGTH_MAX, LEAD_LENGTH_MIN


_MIME_TYPE = "application/x-simulab-symbol-selection"
_MAX_BYTES = 1024 * 1024


@dataclass(frozen=True)
class CopiedTerminal:
    """@brief One matched terminal's copied position and graphical presentation."""

    position: tuple[float, float]
    length: float | None
    appearance: PinAppearance


@dataclass(frozen=True)
class CopiedSymbolSelection:
    """@brief Artwork in its original frame and terminal positions in scene units."""

    size: tuple[float, float]
    artwork: tuple[SymbolPrimitive, ...]
    terminals: dict[str, CopiedTerminal]


def copy_symbol_selection(clipboard: QClipboard, selection: CopiedSymbolSelection) -> None:
    """@brief Copy artwork and terminal layout to the supplied clipboard."""
    payload = {
        "size": selection.size,
        "artwork": encode_symbol_artwork(selection.artwork),
        "terminals": {key: {"position": value.position, "length": value.length,
                            "appearance": value.appearance.overrides()}
                      for key, value in selection.terminals.items()},
    }
    mime = QMimeData()
    mime.setData(_MIME_TYPE, json.dumps(payload).encode("utf-8"))
    clipboard.setMimeData(mime)


def _coordinates(values):
    if not isinstance(values, list) or len(values) != 2 or any(
        type(value) not in (int, float) or not isfinite(value) for value in values
    ):
        raise ValueError("Invalid symbol clipboard coordinates.")
    return tuple(values)


def read_symbol_selection(clipboard: QClipboard) -> CopiedSymbolSelection | None:
    """@brief Decode a compatible selection or return None for other clipboard data."""
    mime = clipboard.mimeData()
    if mime is None or not mime.hasFormat(_MIME_TYPE):
        return None
    data = mime.data(_MIME_TYPE)
    if data.size() > _MAX_BYTES:
        return None
    try:
        payload = json.loads(bytes(data))
        size = _coordinates(payload["size"])
        if any(not 1 <= dimension <= SYMBOL_DIMENSION_MAX for dimension in size):
            return None
        artwork = decode_symbol_artwork(payload["artwork"])
        pins = {}
        for key, entry in payload["terminals"].items():
            length = entry["length"]
            if length is not None and (type(length) not in (int, float) or not LEAD_LENGTH_MIN <= length <= LEAD_LENGTH_MAX):
                return None
            pins[key] = CopiedTerminal(_coordinates(entry["position"]), length, PinAppearance(**entry["appearance"]))
        return CopiedSymbolSelection(size, artwork, pins)
    except (AttributeError, KeyError, OverflowError, RecursionError, TypeError, ValueError):
        return None
