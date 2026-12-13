"""@brief Transfer symbol terminal presentation through an injected Qt clipboard."""

import json
from dataclasses import replace

from PySide6.QtCore import QMimeData
from PySide6.QtGui import QClipboard

from ..components.design import PinAppearance
from ..core.schematic_geometry import LEAD_LENGTH_MAX, LEAD_LENGTH_MIN


PIN_APPEARANCE_MIME_TYPE = "application/x-simulab-symbol-pin-appearance"
_MAX_PIN_APPEARANCE_BYTES = 4096


def copy_pin_appearance(clipboard: QClipboard, appearance: PinAppearance, length: float) -> None:
    """@brief Copy reusable lead and caption styling from a symbol terminal.
    @param clipboard Clipboard supplied by the host application.
    @param appearance Current appearance with the resolved lead direction.
    @param length Effective lead length in scene units.
    """
    payload = {
        "appearance": replace(appearance, number=None).overrides(),
        "length": length if LEAD_LENGTH_MIN <= length <= LEAD_LENGTH_MAX else None,
    }
    mime = QMimeData()
    mime.setData(PIN_APPEARANCE_MIME_TYPE, json.dumps(payload).encode("utf-8"))
    clipboard.setMimeData(mime)


def read_pin_appearance(clipboard: QClipboard) -> tuple[PinAppearance, float | None] | None:
    """@brief Read a validated terminal presentation from the clipboard.
    @param clipboard Clipboard supplied by the host application.
    @return Reusable appearance and optional lead length, or None for other clipboard content.
    """
    mime = clipboard.mimeData()
    if mime is None or not mime.hasFormat(PIN_APPEARANCE_MIME_TYPE):
        return None
    data = mime.data(PIN_APPEARANCE_MIME_TYPE)
    if data.size() > _MAX_PIN_APPEARANCE_BYTES:
        return None
    try:
        payload = json.loads(bytes(data))
        appearance = PinAppearance(**payload["appearance"])
        length = payload["length"]
        if length is not None and (type(length) not in (int, float) or not LEAD_LENGTH_MIN <= length <= LEAD_LENGTH_MAX):
            return None
        return appearance, length
    except (KeyError, RecursionError, TypeError, ValueError):
        return None
