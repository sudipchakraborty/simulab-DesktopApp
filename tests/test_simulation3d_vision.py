"""@brief Regression checks for camera cues independent of a physical device."""

import pytest

from simulab_desktop.simulation3d.vision import Landmark, hand_command
from simulab_desktop.simulation3d.vision_props import PropTracker


def _hand(extended):
    points = [Landmark(.50, .78)] * 21
    for finger, index in enumerate((5, 9, 13, 17)):
        x = .40 + finger * .066
        points[index] = Landmark(x, .59)
        points[index + 1] = Landmark(x, .48)
        points[index + 2] = Landmark(x, .42)
        points[index + 3] = Landmark(x, .35 if finger in extended else .61)
    return points


def test_hand_commands_distinguish_open_fist_and_pointing():
    open_hand = _hand({0, 1, 2, 3})
    assert hand_command(open_hand) == "forward"
    assert hand_command([Landmark(p.x, 1 - p.y) for p in open_hand]) == "reverse"
    assert hand_command(_hand(set())) == "stop"
    pointing = _hand({0})
    assert hand_command([Landmark(1 - p.y, p.x) for p in pointing]) == "right"
    assert hand_command([Landmark(p.y, 1 - p.x) for p in pointing]) == "left"
    assert hand_command(()) is None


def _pose(wrist_y):
    points = [Landmark(0., 0., visibility=0.)] * 33
    points[11] = Landmark(.5, .25)
    points[15] = Landmark(.5, wrist_y)
    points[23] = Landmark(.5, .72)
    return points


def test_equal_color_props_use_shape_and_pose_to_separate_the_cues():
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    tracker = PropTracker(cv2, np)
    background = np.full((240, 320, 3), (24, 40, 52), dtype=np.uint8)
    biscuit, stick = background.copy(), background.copy()
    color = (184, 135, 70)
    cv2.circle(biscuit, (160, 120), 25, color, thickness=-1)
    cv2.rectangle(stick, (154, 55), (166, 187), color, thickness=-1)
    tracker.calibrate("background", background)
    with pytest.raises(ValueError, match="contrasting background"):
        tracker.calibrate("treat", background)
    tracker.calibrate("treat", biscuit)
    tracker.calibrate("stick", stick)

    assert tracker.observe(background) is None
    assert tracker.observe(biscuit).kind == "treat"
    raised = tracker.observe(stick, _pose(.38))
    assert raised.kind == "stick" and raised.raised
    lowered = tracker.observe(stick, _pose(.75))
    assert lowered.kind == "stick" and not lowered.raised
    assert not tracker.observe(stick).raised
