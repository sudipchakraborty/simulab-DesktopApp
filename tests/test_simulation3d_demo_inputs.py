"""@brief Native demo input lifecycle checks without opening a camera or microphone."""

import sys
from threading import Event, get_ident
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import Qt

from simulab_desktop.simulation3d import vision
from simulab_desktop.simulation3d.demo_capture import CameraUpdate, DemoCamera
from simulab_desktop.simulation3d.speech import SpeechEvent
from simulab_desktop.simulation3d.vision import VisionFrame
from simulab_desktop.ui.simulation3d_demo_panel import DemoInputs


def _frame(value=160):
    return VisionFrame(np.full((48, 64, 3), value, np.uint8))


class _InputStub:
    def __init__(self, *, deferred=False):
        self.deferred = deferred
        self.is_running = False
        self.stop_requested = False
        self.updates = []
        self.calibrations = []

    def start(self):
        self.is_running = True

    def stop(self):
        self.stop_requested = True
        if not self.deferred:
            self.is_running = False

    def poll(self):
        updates, self.updates = self.updates, []
        return updates

    def calibrate(self, kind):
        self.calibrations.append(kind)
        return True


def test_camera_panel_starts_by_request_then_clears_preview_and_old_cues(qtbot, tmp_path):
    attempts, frames, playback, ended = [], [], [], []

    def make_camera(mode, index, model_dir):
        camera = _InputStub(deferred=True)
        attempts.append((mode, index, model_dir, camera))
        return camera

    panel = DemoInputs(tmp_path, camera_factory=make_camera)
    qtbot.addWidget(panel)
    panel.resize(320, 420)
    panel.set_mode("dog")
    panel.show()
    panel.cameraFrame.connect(lambda frame, time: frames.append((frame, time)))
    panel.playRequested.connect(lambda: playback.append(True))
    panel.cameraEnded.connect(lambda: ended.append(True))
    assert not attempts and not panel.preview.isVisible()
    assert panel.rehearsal.isVisible() and panel.voice_button.isVisible()
    panel.camera_number.setValue(2)
    qtbot.mouseClick(panel.camera_button, Qt.MouseButton.LeftButton)
    assert attempts and attempts[0][:3] == ("dog", 2, tmp_path)
    camera = attempts[0][3]
    assert camera.is_running and panel.preview.isVisible()
    assert not panel.learn.isEnabled() and not panel.rehearsal.isVisible()
    assert panel.camera_button.text() == "Stop camera"

    first = _frame()
    camera.updates.append(CameraUpdate("frame", frame=first, time=12.5))
    panel._poll()
    assert frames[0][0] is first and frames[0][1] == 12.5
    assert len(frames) == len(playback) == 1
    assert panel.preview.pixmap() and not panel.preview.pixmap().isNull()
    panel.prop.setCurrentIndex(panel.prop.findData("stick"))
    qtbot.mouseClick(panel.learn, Qt.MouseButton.LeftButton)
    assert camera.calibrations == ["stick"]
    camera.updates.append(CameraUpdate("calibrated", "Stick learned"))
    panel._poll()
    assert panel.camera_status.text() == "Stick learned"

    panel.set_mode("humanoid")
    assert camera.stop_requested and not panel.preview.isVisible()
    assert not panel.preview.pixmap() or panel.preview.pixmap().isNull()
    assert not panel.camera_button.isEnabled()
    assert len(ended) == 2
    camera.updates.append(CameraUpdate("frame", frame=_frame(), time=13))
    panel._poll()
    assert len(frames) == len(playback) == len(attempts) == 1
    camera.is_running = False
    panel._poll()
    assert panel.camera_button.isEnabled()


def test_microphone_panel_starts_by_request_and_ignores_stopped_reader(qtbot, tmp_path):
    attempts, play_events, commands, ended = [], [], [], []

    def make_voice():
        voice = _InputStub()
        attempts.append(voice)
        return voice

    panel = DemoInputs(tmp_path, voice_factory=make_voice)
    qtbot.addWidget(panel)
    panel.set_mode("car")
    panel.show()
    panel.playRequested.connect(lambda: play_events.append(True))
    panel.voiceCommand.connect(commands.append)
    panel.voiceEnded.connect(lambda: ended.append(True))
    assert not attempts and panel.voice_button.isVisible()
    qtbot.mouseClick(panel.voice_button, Qt.MouseButton.LeftButton)
    voice = attempts[0]
    assert voice.is_running and panel.voice_button.text() == "Stop microphone"
    voice.updates.extend((SpeechEvent("ready", "en-US"), SpeechEvent("command", "left")))
    panel._poll()
    assert play_events == [True] and commands == ["left"]
    voice.updates.extend((SpeechEvent("error", "Microphone disconnected"), SpeechEvent("command", "forward")))
    panel._poll()
    assert voice.stop_requested and ended == [True]
    assert panel.voice_status.text() == "Microphone disconnected"
    assert panel.voice_button.text() == "Start microphone"
    assert commands == ["left"]
    panel.set_mode("dog")
    voice.updates.append(SpeechEvent("command", "reverse"))
    panel._poll()
    assert commands == ["left"] and panel.voice_button.isVisible()


def test_running_puppy_again_waits_for_previous_camera_to_release(qtbot, tmp_path):
    cameras = []

    def make_camera(*_args):
        camera = _InputStub(deferred=True)
        cameras.append(camera)
        return camera

    panel = DemoInputs(tmp_path, camera_factory=make_camera, puppy_voice_factory=_InputStub)
    qtbot.addWidget(panel)
    panel.set_mode("dog")
    panel.start_scene_inputs()
    panel.stop()
    panel.start_scene_inputs()
    assert len(cameras) == 1 and cameras[0].stop_requested
    cameras[0].is_running = False
    panel._poll()
    assert len(cameras) == 2 and cameras[-1].is_running
    panel.stop()


def test_camera_worker_coalesces_preview_and_drops_a_frame_finishing_after_stop(qtbot, tmp_path):
    read_batch, calibrated, begin_last, entered_last, finish_last = (Event() for _ in range(5))
    frames = [_frame(value) for value in range(4)]
    owner_threads = []
    calibrations = []

    class Tracker:
        calls = 0

        def __enter__(self):
            owner_threads.append(get_ident())
            return self

        def __exit__(self, *_):
            owner_threads.append(get_ident())

        def read(self):
            assert get_ident() == owner_threads[0]
            self.calls += 1
            if self.calls <= 3:
                return frames[self.calls - 1]
            read_batch.set()
            if begin_last.is_set():
                entered_last.set()
                if finish_last.wait(2):
                    return frames[-1]
            return None

        def calibrate(self, kind):
            owner_threads.append(get_ident())
            calibrations.append(kind)
            calibrated.set()

    def make_tracker(mode, index, *, model_dir):
        assert (mode, index, model_dir) == ("dog", 5, tmp_path)
        return Tracker()

    camera = DemoCamera("dog", 5, tmp_path, tracker_factory=make_tracker)
    assert not camera.is_running and camera.poll() == ()
    camera.start()
    try:
        qtbot.waitUntil(read_batch.is_set)
        updates = camera.poll()
        assert len(updates) == 1 and updates[0].frame is frames[2]
        assert updates[0].time > 0 and camera.poll() == ()

        assert camera.calibrate("treat")
        qtbot.waitUntil(calibrated.is_set)
        begin_last.set()
        qtbot.waitUntil(entered_last.is_set)
        statuses = camera.poll()
        assert calibrations == ["treat"]
        assert [status.text for status in statuses] == ["Biscuit learned"]

        camera.stop()
        assert camera.poll() == ()
        finish_last.set()
        qtbot.waitUntil(lambda: not camera.is_running)
        assert camera.poll() == ()
        assert len(owner_threads) == 3 and len(set(owner_threads)) == 1
        assert owner_threads[0] != get_ident()
    finally:
        camera.stop()
        finish_last.set()
        qtbot.waitUntil(lambda: not camera.is_running)


@pytest.mark.parametrize(("during", "expected"), [
    ("detector", ["detector", "close detector"]),
    ("camera", ["detector", "camera", "release camera", "close detector"]),
])
def test_stop_during_default_camera_startup_prevents_or_releases_opening(qtbot, tmp_path, monkeypatch,
                                                                       during, expected):
    entered, resume = Event(), Event()
    actions = []

    def startup_step(name):
        actions.append(name)
        if name == during:
            entered.set()
            assert resume.wait(3)

    def open_detector(_options):
        startup_step("detector")
        return SimpleNamespace(close=lambda: actions.append("close detector"))

    def open_camera(_index):
        startup_step("camera")
        return SimpleNamespace(release=lambda: actions.append("release camera"), isOpened=lambda: True,
                               set=lambda *_: None)

    detector_api = SimpleNamespace(RunningMode=SimpleNamespace(VIDEO=1), PoseLandmarkerOptions=SimpleNamespace,
                                   PoseLandmarker=SimpleNamespace(create_from_options=open_detector))
    monkeypatch.setitem(sys.modules, "mediapipe", SimpleNamespace(
        tasks=SimpleNamespace(vision=detector_api, BaseOptions=SimpleNamespace)))
    monkeypatch.setitem(sys.modules, "cv2", SimpleNamespace(
        VideoCapture=open_camera, error=OSError, CAP_PROP_FRAME_WIDTH=3, CAP_PROP_FRAME_HEIGHT=4))
    monkeypatch.setattr(vision, "prepared_vision_model", lambda *_: tmp_path / "pose.task")
    monkeypatch.setattr(DemoCamera, "_prepare_models", lambda *_: None)

    camera = DemoCamera("humanoid", 0, tmp_path)
    camera.start()
    try:
        qtbot.waitUntil(entered.is_set)
        camera.stop()
        resume.set()
        qtbot.waitUntil(lambda: not camera.is_running)
        assert actions == expected
        assert camera.poll() == ()
    finally:
        camera.stop()
        resume.set()
        qtbot.waitUntil(lambda: not camera.is_running)


def test_cancel_during_model_preparation_never_opens_camera(tmp_path, qtbot, monkeypatch):
    from threading import Event

    camera = DemoCamera("humanoid", 0, tmp_path)
    preparing, finish, opened = Event(), Event(), Event()

    def prepare(_mode, _directory):
        preparing.set()
        assert finish.wait(3)

    monkeypatch.setattr(camera, "_prepare_models", prepare)
    monkeypatch.setattr(camera, "_create_tracker", opened.set)
    camera.start()
    try:
        qtbot.waitUntil(preparing.is_set)
        camera.stop()
        finish.set()
        qtbot.waitUntil(lambda: not camera.is_running)
        assert not opened.is_set()
        assert camera.poll() == ()
    finally:
        camera.stop()
        finish.set()
