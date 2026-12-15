"""@brief Scene-clock playback for a face-operated sliding gate."""

from dataclasses import dataclass
from math import isfinite


def _valid_seconds(seconds: float) -> bool:
    return type(seconds) in (int, float) and isfinite(seconds) and seconds >= 0.


def _ease(fraction: float) -> float:
    fraction = min(1., max(0., fraction))
    return fraction * fraction * (3. - 2. * fraction)


@dataclass(frozen=True, slots=True)
class GateControls:
    """@brief One frame of the gate's motion and status.

    @param opening Normalized slide position from fully closed at 0 to fully open at 1.
    @param status User-facing description of the playback state.
    """

    opening: float
    status: str


class GatePlayback:
    """@brief Complete an open, hold, and close cycle after a new face match.

    @param open_seconds Duration of the opening motion in simulation seconds.
    @param hold_seconds Time spent fully open in simulation seconds.
    @param close_seconds Duration of the closing motion in simulation seconds.
    @param rearm_seconds Absence of a matched face required before allowing another cycle.
    """

    def __init__(self, *, open_seconds: float = 1.2, hold_seconds: float = 3., close_seconds: float = 1.2,
                 rearm_seconds: float = .5):
        durations = (open_seconds, hold_seconds, close_seconds, rearm_seconds)
        if not all(_valid_seconds(value) for value in durations) or not open_seconds or not close_seconds:
            raise ValueError("Gate durations must be finite, and opening and closing must take positive time.")
        self._open_seconds = open_seconds
        self._hold_seconds = hold_seconds
        self._close_seconds = close_seconds
        self._rearm_seconds = rearm_seconds
        self.reset()

    def reset(self) -> None:
        """@brief Close the gate and reset playback for a new run."""
        self._started_at: float | None = None
        self._opened_at = self._closing_at = self._closed_at = 0.
        self.vision_lost()

    def vision_lost(self) -> None:
        """@brief Clear camera presence while letting an active gate cycle finish."""
        self._face_seen = False
        self._absent_since: float | None = None

    def _face_present(self, elapsed: float) -> bool:
        return self._face_seen and (self._absent_since is None or elapsed - self._absent_since < self._rearm_seconds)

    def observe_face(self, matched: bool, elapsed: float) -> None:
        """@brief Record a camera match and start an eligible gate cycle.

        @param matched Whether the current frame contains the registered face.
        @param elapsed Nonnegative simulation seconds since the current run began.
        """
        if not _valid_seconds(elapsed):
            raise ValueError("Enter a finite, nonnegative simulation time.")
        if not matched:
            if self._face_seen and self._absent_since is None:
                self._absent_since = elapsed
            return

        newly_seen = not self._face_present(elapsed)
        self._face_seen, self._absent_since = True, None
        if newly_seen and elapsed >= self._closed_at:
            self._started_at = elapsed
            self._opened_at = elapsed + self._open_seconds
            self._closing_at = self._opened_at + self._hold_seconds
            self._closed_at = self._closing_at + self._close_seconds

    def controls(self, elapsed: float) -> GateControls:
        """@brief Compute the current slide position from the simulation clock.

        @param elapsed Nonnegative simulation seconds since the current run began.
        @return Normalized opening and a status message for this instant.
        """
        if not _valid_seconds(elapsed):
            raise ValueError("Enter a finite, nonnegative simulation time.")
        if self._started_at is None or elapsed < self._started_at or elapsed >= self._closed_at:
            status = "Step out of view to rearm" if self._face_present(elapsed) else "Waiting for a registered face"
            return GateControls(0., status)
        if elapsed < self._opened_at:
            fraction = (elapsed - self._started_at) / self._open_seconds
            return GateControls(_ease(fraction), "Opening gate")
        if elapsed < self._closing_at:
            return GateControls(1., "Gate open")
        fraction = (elapsed - self._closing_at) / self._close_seconds
        return GateControls(1. - _ease(fraction), "Closing gate")
