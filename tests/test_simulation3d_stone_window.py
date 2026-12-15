"""@brief Exercise the native full-screen stone door example and voice routing."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QMenu, QToolBar

from simulab_desktop.simulation3d.project import bundled_assets
from simulab_desktop.simulation3d.speech import SpeechEvent
from simulab_desktop.ui import simulation3d_window


class _BengaliVoice:
    def __init__(self):
        self.running = False
        self.events = []

    def start(self):
        self.running = True
        self.events.append(SpeechEvent("ready", "bn"))

    def stop(self):
        self.running = False

    def poll(self):
        events, self.events = self.events, []
        return events


def test_stone_door_example_presents_and_routes_spoken_commands(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(simulation3d_window, "monotonic", lambda: 0.)
    scene = simulation3d_window.Simulation3DWindow(
        bundled_assets(), project_directory=tmp_path, recovery_path=tmp_path / "recovery.zip",
        schematic_source=tuple, send_serial=lambda _text: None, vision_models=tmp_path / "models",
    )
    qtbot.addWidget(scene)
    scene.show()
    scene._frame_timer.stop()

    camera_activity = []
    camera = SimpleNamespace(
        is_running=True, poll=tuple,
        start=lambda: camera_activity.append("start"), stop=lambda: camera_activity.append("stop"),
    )

    voice = _BengaliVoice()
    sounds = []
    monkeypatch.setattr(scene.demo_inputs, "_stone_voice_factory", lambda: voice)
    monkeypatch.setattr(scene.demo_inputs, "_camera_factory", lambda *_args: camera)
    monkeypatch.setattr(scene, "_stone_sounds", {
        direction: SimpleNamespace(
            play=lambda motion=direction: sounds.append((motion, "play")),
            stop=lambda motion=direction: sounds.append((motion, "stop")),
        )
        for direction in ("open", "close")
    })

    examples = scene.findChild(QMenu, "simulation3dExampleMenu")
    action = next(action for action in examples.actions() if action.objectName() == "simulation3dExample-stone-gate")
    assert action.text() == "chiching Fak"
    action.trigger()

    door, = scene.project.items
    assert scene.project.demo == door.model == "stone-gate"
    presentation = scene._stone_presentation
    assert presentation.isVisible() and presentation.isFullScreen()
    assert presentation.motion_status.text() == "Door closed"
    assert scene.demo_inputs.camera_button.isVisible()
    assert not voice.running and sounds == [] and camera_activity == []
    closed_faces = presentation.canvas._scene[0].faces
    assert closed_faces

    qtbot.mouseClick(presentation.run_button, Qt.MouseButton.LeftButton)
    scene.demo_inputs._timer.stop()
    assert voice.running and camera_activity == ["start"]
    scene.demo_inputs._poll()

    def render_at(elapsed):
        scene._elapsed = elapsed
        scene._frame()
        return scene._behavior_values[door.id]["opening"]

    assert render_at(1.1) == pytest.approx(.5)
    assert sounds == [("open", "play")]
    assert presentation.motion_status.text() == "Opening stone door"
    assert presentation.voice_status.text() == "Listening for Bengali commands"
    assert presentation.canvas._scene[0].faces != closed_faces
    assert render_at(2.3) == 1.
    assert render_at(3.8) == pytest.approx(.5)
    assert presentation.motion_status.text() == "Closing stone door"
    assert render_at(5.) == 0.
    assert presentation.canvas._scene[0].faces == closed_faces
    startup_sounds = [("open", "play"), ("open", "stop"), ("close", "play"), ("close", "stop")]
    assert sounds == startup_sounds

    voice.events.append(SpeechEvent("command", "open"))
    scene.demo_inputs._poll()
    assert render_at(6.1) == pytest.approx(.5)
    assert render_at(8.) == 1.
    assert render_at(300.) == 1.
    assert presentation.motion_status.text() == "Door open"

    voice.events.append(SpeechEvent("command", "close"))
    scene.demo_inputs._poll()
    assert render_at(301.1) == pytest.approx(.5)
    assert render_at(303.) == 0.
    assert presentation.canvas._scene[0].faces == closed_faces
    assert sounds == startup_sounds * 2

    presentation.activateWindow()
    qtbot.waitUntil(lambda: QGuiApplication.focusWindow() is presentation.windowHandle())
    qtbot.keyClick(presentation.windowHandle(), Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not presentation.isVisible())
    assert scene.isVisible()
    assert voice.running

    toolbar = scene.findChild(QToolBar, "simulation3dControls")
    next(action for action in toolbar.actions() if action.text() == "Stop").trigger()
    assert not voice.running and camera_activity == ["start", "stop"]
    assert scene.demo_inputs._voice is None
