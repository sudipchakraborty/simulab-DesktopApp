"""@brief Recognize deliberate changes in the separation of two visible hands."""

from __future__ import annotations

from collections.abc import Sequence
from math import hypot, isfinite
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .vision import Landmark


_PALM_LANDMARKS = (0, 5, 9, 13, 17)
_MIN_PALM_SIZE = .02
_MAX_SIZE_RATIO = 2.
_MIN_SEPARATION = .55


def _palm(hand: Sequence[Landmark], aspect: float) -> tuple[float, float, float] | None:
    if len(hand) != 21 or any(not (0. <= point.x <= 1. and 0. <= point.y <= 1.) for point in hand):
        return None
    points = tuple(hand[index] for index in _PALM_LANDMARKS)
    if not all(point.visibility >= .55 for point in points):
        return None
    wrist, index, middle, _, little = points
    width = hypot(index.x - little.x, (index.y - little.y) * aspect)
    length = hypot(wrist.x - middle.x, (wrist.y - middle.y) * aspect)
    size = (width + length) / 2.
    if size < _MIN_PALM_SIZE:
        return None
    center_x = sum(point.x for point in points) / len(points)
    center_y = sum(point.y for point in points) * aspect / len(points)
    return center_x, center_y, size


class TwoHandSeparation:
    """@brief Emit an open or close command when two hands hold a new separation.

    @param near_palms Maximum distance in palm sizes for the close gesture.
    @param far_palms Minimum distance in palm sizes for the open gesture.
    @param dwell_seconds Time the hands must hold a recognized or neutral position.
    @param max_frame_gap Longest interval between observations in the same hold.

    Construct one controller per camera session. A sustained neutral position or
    the opposite gesture re-arms a command. Losing a hand cancels a pending hold
    while retaining the last emitted command.
    """

    def __init__(self, *, near_palms: float = 2.45, far_palms: float = 4.6,
                 dwell_seconds: float = .22, max_frame_gap: float = .35):
        if not all(isfinite(value) for value in (near_palms, far_palms, dwell_seconds, max_frame_gap)):
            raise ValueError("Gesture thresholds and timings must be finite.")
        if not _MIN_SEPARATION <= near_palms < far_palms or dwell_seconds < 0. or max_frame_gap <= 0.:
            raise ValueError("Use ordered separation thresholds and nonnegative timing.")
        self._near_palms = near_palms
        self._far_palms = far_palms
        self._dwell_seconds = dwell_seconds
        self._max_frame_gap = max_frame_gap
        self.reset()

    def reset(self) -> None:
        """@brief Discard the pending gesture and the command from the previous session."""
        self._candidate = None
        self._candidate_since = 0.
        self._last_observed = None
        self._last_emitted = None

    def _position(self, hands: Sequence[Sequence[Landmark]], aspect: float) -> str | None:
        if len(hands) != 2:
            return None
        first, second = (_palm(hand, aspect) for hand in hands)
        if first is None or second is None:
            return None
        left_x, left_y, left_size = first
        right_x, right_y, right_size = second
        if max(left_size, right_size) > min(left_size, right_size) * _MAX_SIZE_RATIO:
            return None
        separation = hypot(left_x - right_x, left_y - right_y) / ((left_size + right_size) / 2.)
        # Strongly overlapping detections are ambiguous, including duplicate detections of one hand.
        if separation < _MIN_SEPARATION:
            return None
        if separation <= self._near_palms:
            return "close"
        if separation >= self._far_palms:
            return "open"
        return "neutral"

    def observe(self, hands: Sequence[Sequence[Landmark]], now: float, *,
                image_height_over_width: float = 1.) -> str | None:
        """@brief Process one frame of local hand landmarks.

        @param hands A sequence of normalized MediaPipe-format hand landmark sets.
        @param now Monotonic frame timestamp in seconds.
        @param image_height_over_width Frame aspect correction for vertical distances.
        @return An open or close command upon a stable transition, or None.
        """
        if not isfinite(now) or not isfinite(image_height_over_width) or image_height_over_width <= 0.:
            self._candidate = None
            return None

        position = self._position(hands, image_height_over_width)
        continuous = self._last_observed is not None and 0. <= now - self._last_observed <= self._max_frame_gap
        self._last_observed = now
        if not continuous or position != self._candidate:
            self._candidate = position
            self._candidate_since = now
        if position is None or now - self._candidate_since < self._dwell_seconds:
            return None
        if position == "neutral":
            self._last_emitted = None
        elif position != self._last_emitted:
            self._last_emitted = position
            return position
        return None
