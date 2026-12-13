"""@brief Transfer symbol terminal presentation through an injected Qt clipboard."""

import json
from dataclasses import dataclass, replace

from PySide6.QtCore import QMimeData
from PySide6.QtGui import QClipboard

from ..components.design import PinAppearance
from ..core.schematic_geometry import LEAD_LENGTH_MAX, LEAD_LENGTH_MIN


PIN_APPEARANCE_MIME_TYPE = "application/x-simulab-symbol-pin-appearance"
_MAX_PIN_APPEARANCE_BYTES = 4096


@dataclass(frozen=True)
class CopiedPin:
    """@brief Presentation for creating a new pin from the symbol clipboard."""

    label: str
    appearance: PinAppearance
    length: float | None


def copy_pin_appearance(clipboard: QClipboard, appearance: PinAppearance, length: float, *, label: str) -> None:
    """@brief Copy the name, lead geometry, and styling of a symbol terminal.
    @param clipboard Clipboard supplied by the host application.
    @param appearance Current appearance with the resolved lead direction.
    @param length Effective lead length in scene units.
    @param label Visible terminal name.
    """
    payload = {
        "appearance": replace(appearance, number=None, placed=None).overrides(),
        "length": length if LEAD_LENGTH_MIN <= length <= LEAD_LENGTH_MAX else None,
        "label": label,
    }
    mime = QMimeData()
    mime.setData(PIN_APPEARANCE_MIME_TYPE, json.dumps(payload).encode("utf-8"))
    clipboard.setMimeData(mime)


def read_pin_appearance(clipboard: QClipboard) -> CopiedPin | None:
    """@brief Read a validated terminal presentation from the clipboard.
    @param clipboard Clipboard supplied by the host application.
    @return Reusable pin presentation, or None for other clipboard content.
    """
    mime = clipboard.mimeData()
    if mime is None or not mime.hasFormat(PIN_APPEARANCE_MIME_TYPE):
        return None
    data = mime.data(PIN_APPEARANCE_MIME_TYPE)
    if data.size() > _MAX_PIN_APPEARANCE_BYTES:
        return None
    try:
        payload = json.loads(bytes(data))
        appearance = replace(PinAppearance(**payload["appearance"]), number=None, placed=None)
        length = payload["length"]
        if length is not None and (type(length) not in (int, float) or not LEAD_LENGTH_MIN <= length <= LEAD_LENGTH_MAX):
            return None
        label = payload.get("label", "")
        if not isinstance(label, str) or len(label) > 48 or (label and not label.isprintable()):
            return None
        return CopiedPin(label, appearance, length)
    except (KeyError, RecursionError, TypeError, ValueError):
        return None
