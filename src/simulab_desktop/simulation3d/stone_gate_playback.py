"""@brief Play a startup demonstration and commanded stone door motion."""

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True, slots=True)
class StoneGateFrame:
    """@brief The slide position and direction required for one rendered frame."""

    opening: float
    motion: str = ""

    @property
    def status(self) -> str:
        """@brief Return the visible door state for an example control panel."""
        if self.motion:
            return "Opening stone door" if self.motion == "open" else "Closing stone door"
        return "Door open" if self.opening else "Door closed"


@dataclass(frozen=True, slots=True)
class _Slide:
    start: float
    duration: float
    source: float
    target: float

    def frame(self, elapsed: float) -> StoneGateFrame:
        if self.duration == 0. or elapsed >= self.start + self.duration:
            return StoneGateFrame(self.target)
        amount = max(0., (elapsed - self.start) / self.duration)
        eased = amount * amount * (3. - 2. * amount)
        return StoneGateFrame(self.source + (self.target - self.source) * eased,
                              "open" if self.target > self.source else "close")


class StoneGatePlayback:
    """@brief Move two stone leaves using simulation time and normalized opening.

    @param travel_seconds Full travel time for either direction.
    @param preview_hold_seconds Fully open pause during the one startup demonstration.
    """

    def __init__(self, *, travel_seconds: float = 2.2, preview_hold_seconds: float = .5):
        if not isfinite(travel_seconds) or travel_seconds <= 0 or not isfinite(preview_hold_seconds) or preview_hold_seconds < 0:
            raise ValueError("Door travel time must be positive and the preview hold cannot be negative.")
        self._travel_seconds = travel_seconds
        self._preview_hold_seconds = preview_hold_seconds
        self.reset()

    def reset(self) -> None:
        """@brief Return to the closed pose and make the startup demonstration available."""
        self._intro_open: _Slide | None = None
        self._intro_close: _Slide | None = None
        self._manual: _Slide | None = None

    def start(self, elapsed: float) -> None:
        """@brief Schedule the opening and closing demonstration once per run."""
        if self._intro_open is None:
            self._intro_open = _Slide(elapsed, self._travel_seconds, 0., 1.)
            closing = elapsed + self._travel_seconds + self._preview_hold_seconds
            self._intro_close = _Slide(closing, self._travel_seconds, 1., 0.)

    def command(self, command: str, elapsed: float) -> None:
        """@brief Apply a recognized open or close command after the demonstration."""
        if not self.accepts_commands(elapsed):
            return
        if command not in {"open", "close"}:
            return
        if self._manual is not None and self._manual.frame(elapsed).motion == command:
            return
        target = 1. if command == "open" else 0.
        source = self.controls(elapsed).opening
        self._manual = _Slide(elapsed, self._travel_seconds * abs(target - source), source, target)

    def accepts_commands(self, elapsed: float) -> bool:
        """@brief Report whether the startup demonstration has finished."""
        return self._intro_close is not None and elapsed >= self._intro_close.start + self._travel_seconds

    def controls(self, elapsed: float) -> StoneGateFrame:
        """@brief Resolve slide position from the current scene time."""
        if self._manual is not None:
            return self._manual.frame(elapsed)
        if self._intro_close is not None and elapsed >= self._intro_close.start:
            return self._intro_close.frame(elapsed)
        if self._intro_open is not None:
            return self._intro_open.frame(elapsed)
        return StoneGateFrame(0.)
