"""@brief Regression checks for camera cues independent of a physical device."""

import sys
from types import SimpleNamespace

import pytest

from simulab_desktop.simulation3d import vision
from simulab_desktop.simulation3d.vision import Landmark, hand_command
from simulab_desktop.simulation3d.vision_gestures import RaisedHandGesture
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


def _person(*, left_y=.50, right_y=.50, left_depth=0., torso_depth=0., left_visibility=1.):
    points = [Landmark(0., 0., visibility=0.)] * 33
    points[11] = Landmark(.62, .49, torso_depth)
    points[12] = Landmark(.38, .49, torso_depth)
    points[15] = Landmark(.72, left_y, left_depth, left_visibility)
    points[16] = Landmark(.28, right_y, torso_depth)
    return points


def test_puppy_raised_hand_cue_uses_either_visible_wrist():
    detector = RaisedHandGesture()
    assert not detector.observe(_person(), 0.)
    assert detector.observe(_person(left_y=.30), .10, image_height_over_width=.75)
    assert detector.observe(_person(right_y=.31), .20, image_height_over_width=.75)
    assert not detector.observe(_person(left_y=.30, left_visibility=.2), .30)
    assert not detector.observe(_person(), .40)


def test_puppy_forward_hand_cue_uses_local_motion_at_shoulder_height():
    detector = RaisedHandGesture()
    assert not detector.observe(_person(), 0.)
    assert not detector.observe(_person(torso_depth=-.14, left_depth=-.14), .10)
    assert detector.observe(_person(left_depth=-.13), .20)
    assert detector.observe(_person(left_depth=-.13), .32)
    assert not detector.observe(_person(left_depth=-.13), .53)

    # A lowered hand and a stationary hand already near the lens are distinct cues.
    assert not detector.observe(_person(left_y=.65), 1.)
    assert not detector.observe(_person(left_y=.65, left_depth=-.19), 1.12)
    assert not detector.observe((), 1.18)
    assert not detector.observe(_person(left_depth=-.19), 1.22)


def test_dog_camera_frame_reports_a_raised_hand_without_prop_calibration(tmp_path, monkeypatch):
    pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    poses = iter(([_person()], [_person(left_y=.30)], []))
    detector = SimpleNamespace(
        close=lambda: None,
        detect_for_video=lambda *_: SimpleNamespace(pose_landmarks=next(poses), pose_world_landmarks=[]),
    )
    detector_api = SimpleNamespace(
        RunningMode=SimpleNamespace(VIDEO=1), PoseLandmarkerOptions=SimpleNamespace,
        PoseLandmarker=SimpleNamespace(create_from_options=lambda _: detector),
    )
    monkeypatch.setitem(sys.modules, "mediapipe", SimpleNamespace(
        tasks=SimpleNamespace(vision=detector_api, BaseOptions=SimpleNamespace),
        Image=SimpleNamespace, ImageFormat=SimpleNamespace(SRGB=1),
    ))
    monkeypatch.setattr(vision, "prepared_vision_model", lambda *_: tmp_path / "pose.task")
    image = np.zeros((48, 64, 3), dtype=np.uint8)
    capture = SimpleNamespace(release=lambda: None, isOpened=lambda: True, set=lambda *_: None,
                              read=lambda: (True, image))
    with vision.CameraTracker("dog", model_dir=tmp_path, capture_factory=lambda _: capture) as tracker:
        assert not tracker.read().hand_threat
        raised = tracker.read()
        assert raised.hand_threat and raised.prop is None
        assert not tracker.read().hand_threat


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
