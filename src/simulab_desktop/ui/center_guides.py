"""@brief Profile settings and a zoom-independent pen for drawing center guides."""

from collections.abc import Mapping
from dataclasses import dataclass
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPen


CENTER_GUIDE_SETTING = "symbolCenterGuide"
CENTER_GUIDE_STYLES = {"solid": "Solid", "dashed": "Dashed", "dotted": "Dotted"}
CENTER_GUIDE_WIDTH_MIN = 1.0
CENTER_GUIDE_WIDTH_MAX = 8.0
_DEFAULT_STYLE = "solid"
_DEFAULT_WIDTH = 2.0
_AUTO_ALPHA = 120
_PEN_STYLES = {"solid": Qt.PenStyle.SolidLine, "dashed": Qt.PenStyle.DashLine, "dotted": Qt.PenStyle.DotLine}


@dataclass(frozen=True)
class CenterGuideSettings:
    """@brief Describe the shared horizontal and vertical center guide appearance.
    @param style Stable line style ID from CENTER_GUIDE_STYLES.
    @param width Line width in logical pixels, independent of zoom.
    @param color Six-digit RGB color, or an empty string for theme-derived ink.
    @param visible Draw the fixed center guides in the symbol editor when enabled.
    """

    style: str = _DEFAULT_STYLE
    width: float = _DEFAULT_WIDTH
    color: str = ""
    visible: bool = False

    def __post_init__(self):
        style = self.style if isinstance(self.style, str) and self.style in CENTER_GUIDE_STYLES else _DEFAULT_STYLE
        width = (float(self.width) if type(self.width) in (int, float)
                 and CENTER_GUIDE_WIDTH_MIN <= self.width <= CENTER_GUIDE_WIDTH_MAX else _DEFAULT_WIDTH)
        color = self.color.lower() if isinstance(self.color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", self.color) else ""
        object.__setattr__(self, "style", style)
        object.__setattr__(self, "width", width)
        object.__setattr__(self, "color", color)
        object.__setattr__(self, "visible", self.visible is True)

    @classmethod
    def from_profile(cls, profile: Mapping) -> "CenterGuideSettings":
        """@brief Read the preferences and restore the default for each invalid or missing field.
        @param profile Local application profile mapping.
        @return Shared center guide settings.
        """
        values = profile.get(CENTER_GUIDE_SETTING) if isinstance(profile, Mapping) else None
        if not isinstance(values, Mapping):
            return cls()
        return cls(style=values.get("style"), width=values.get("width"), color=values.get("color"),
                   visible=values.get("visible", False))

    def to_profile(self) -> dict[str, str | float | bool]:
        """@brief Encode a detached entry for CENTER_GUIDE_SETTING in the local profile.
        @return JSON-ready visibility, style, width and color mapping.
        """
        return {"style": self.style, "width": self.width, "color": self.color, "visible": self.visible}

    def resolved_color(self, theme_ink: QColor | str) -> QColor:
        """@brief Resolve automatic color using the current canvas palette.
        @param theme_ink Canvas ink supplied by the host.
        @return Explicit RGB or translucent theme-derived color.
        """
        if self.color:
            return QColor(self.color)
        automatic = QColor(theme_ink)
        automatic.setAlpha(_AUTO_ALPHA)
        return automatic

    def pen(self, theme_ink: QColor | str) -> QPen:
        """@brief Build a cosmetic pen so the guides retain their width at every zoom.
        @param theme_ink Canvas ink used for the automatic color.
        @return Qt pen for both center axes.
        """
        pen = QPen(self.resolved_color(theme_ink), self.width, _PEN_STYLES[self.style], Qt.PenCapStyle.FlatCap)
        pen.setCosmetic(True)
        return pen
