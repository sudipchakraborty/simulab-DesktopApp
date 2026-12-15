"""@brief Detect a raised hand or forward hand motion from local pose landmarks."""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from math import hypot, isfinite
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .vision import Landmark


def _visible(point: Landmark) -> bool:
    return (point.visibility >= .55 and 0. <= point.x <= 1. and 0. <= point.y <= 1.
            and isfinite(point.z))


class RaisedHandGesture:
    """@brief Recognize either hand raised above its shoulder or moving toward the camera.

    Use one detector per camera session. Distances are normalized to the current
    shoulder width so the cue works at different distances from the camera.
    """

    def __init__(self) -> None:
        self._recent_depths: tuple[deque[tuple[float, float]], ...] = (deque(), deque())
        self._advance_until = float("-inf")

    def observe(self, pose: Sequence[Landmark], now: float, *, image_height_over_width: float = 1.) -> bool:
        """@brief Detect a gesture in one MediaPipe pose.

        @param pose Normalized MediaPipe landmarks with visibility.
        @param now Monotonic frame time in seconds.
        @param image_height_over_width Frame aspect correction for normalized vertical coordinates.
        @return Whether a hand is raised or has just advanced at shoulder height.
        """
        if len(pose) < 17 or not all(_visible(pose[index]) for index in (11, 12)):
            self._clear()
            return False
        left, right = pose[11], pose[12]
        shoulder_width = hypot(left.x - right.x, (left.y - right.y) * image_height_over_width)
        if shoulder_width < .07:
            self._clear()
            return False

        raised = False
        for shoulder, wrist, history in zip((left, right), (pose[15], pose[16]), self._recent_depths, strict=True):
            if not _visible(wrist):
                history.clear()
                continue
            hand_height = (shoulder.y - wrist.y) * image_height_over_width / shoulder_width
            raised = raised or hand_height >= .26
            # MediaPipe depth decreases toward the camera. Subtract shoulder depth
            # to reject ordinary whole-body motion toward the camera.
            lead = (shoulder.z - wrist.z) / shoulder_width
            while history and now - history[0][0] > .36:
                history.popleft()
            if hand_height >= -.20 and lead >= .40 and any(lead - past >= .27 for _, past in history):
                self._advance_until = now + .30
                history.clear()
            history.append((now, lead))
        return raised or now < self._advance_until

    def _clear(self) -> None:
        for history in self._recent_depths:
            history.clear()
        self._advance_until = float("-inf")
