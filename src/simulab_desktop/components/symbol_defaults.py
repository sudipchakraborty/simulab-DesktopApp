"""@brief Appearance defaults for newly authored schematic symbol objects."""

from dataclasses import replace

from ..core.units import SYMBOL_UNITS_PER_MM
from .design import PinAppearance


NEW_ARTWORK_STROKE = "#a00000"
NEW_ARTWORK_STROKE_WIDTH = 1.0
NEW_PIN_LEAD_LENGTH = 0.1969 * 25.4 * SYMBOL_UNITS_PER_MM
_NEW_PIN_APPEARANCE = PinAppearance(
    label_size=0.08 * 72, number_size=14.0, text_color="#000000",
    name_font_family="Arial", number_font_family="Arial",
)


def new_pin_appearance(appearance: PinAppearance) -> PinAppearance:
    """@brief Fill unspecified terminal caption styling from the symbol editor defaults.
    @param appearance Current appearance and any explicit edits for the terminal.
    @return The terminal's appearance with defaults applied only to inherited fields.
    """
    return replace(_NEW_PIN_APPEARANCE, **appearance.overrides())
