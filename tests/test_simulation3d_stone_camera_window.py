"""@brief Exercise two-hand camera commands in the native stone door scene."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMenu, QToolBar

from simulab_desktop.simulation3d.demo_capture import CameraUpdate
from simulab_desktop.simulation3d.project import bundled_assets
from simulab_desktop.simulation3d.speech import SpeechEvent
from simulab_desktop.simulation3d.vision import Landmark, VisionFrame
from simulab_desktop.ui import simulation3d_window


class _Input:
    def __init__(self):
        self.is_running = False
        self.updates = []

    def start(self):
        self.is_running = True

    def stop(self):
        self.is_running = False

    def poll(self):
        updates, self.updates = self.updates, []
        return updates


def _visible_hand(center_x):
    points = [Landmark(center_x, .5)] * 21
    for index, dx, dy in ((0, 0., .035), (5, -.04, -.035), (9, -.01, -.035),
                          (13, .015, -.035), (17, .04, -.03)):
        points[index] = Landmark(center_x + dx, .5 + dy)
    return tuple(points)


def test_stone_door_accepts_camera_and_voice_commands_in_the_same_scene(qtbot, tmp_path, monkeypatch):
    clock = [0.]
    monkeypatch.setattr(simulation3d_window, "monotonic", lambda: clock[0])
    scene = simulation3d_window.Simulation3DWindow(
        bundled_assets(), project_directory=tmp_path, recovery_path=tmp_path / "recovery.zip",
        schematic_source=tuple, send_serial=lambda _text: None, vision_models=tmp_path / "models",
    )
    qtbot.addWidget(scene)
    scene.show()
    scene._frame_timer.stop()
    panel = scene.demo_inputs
    camera, voice = _Input(), _Input()
    camera_modes = []

    def open_camera(mode, _index, _model_dir):
        camera_modes.append(mode)
        return camera

    monkeypatch.setattr(panel, "_camera_factory", open_camera)
    monkeypatch.setattr(panel, "_stone_voice_factory", lambda: voice)
    monkeypatch.setattr(scene, "_stone_sounds", {
        direction: SimpleNamespace(play=lambda: None, stop=lambda: None) for direction in ("open", "close")
    })
    menu = scene.findChild(QMenu, "simulation3dExampleMenu")
    next(action for action in menu.actions() if action.objectName() == "simulation3dExample-stone-gate").trigger()
    door, = scene.project.items
    presentation = scene._stone_presentation
    assert not camera.is_running and not voice.is_running

    qtbot.mouseClick(presentation.run_button, Qt.MouseButton.LeftButton)
    panel._timer.stop()
    assert camera_modes == ["stone"] and camera.is_running and voice.is_running

    image = SimpleNamespace(data=bytes(48 * 64 * 3), shape=(48, 64, 3), strides=(64 * 3, 3, 1))

    def send_frame(*hand_centers):
        clock[0] += .25
        hands = tuple(_visible_hand(center) for center in hand_centers)
        camera.updates.append(CameraUpdate("frame", frame=VisionFrame(image, hands=hands), time=clock[0]))
        panel._poll()

    def render_at(elapsed):
        scene._elapsed = elapsed
        scene._last_frame = clock[0]
        scene._frame()
        return scene._behavior_values[door.id]["opening"]

    send_frame()
    assert panel.preview.pixmap() and not panel.preview.pixmap().isNull()
    assert panel.camera_status.text() == "Camera active"
    assert render_at(5.) == 0.
    preview = presentation.camera_preview.pixmap()
    assert presentation.camera_preview.isVisible() and preview is not None and not preview.isNull()
    closed_faces = presentation.canvas._scene[0].faces

    send_frame(.25, .75)
    assert render_at(5.) == 0.
    send_frame(.25, .75)
    send_frame(.25)
    assert render_at(6.1) == pytest.approx(.5)
    assert presentation.motion_status.text() == "Opening stone door"
    assert presentation.canvas._scene[0].faces != closed_faces
    assert render_at(12.) == 1.
    assert presentation.motion_status.text() == "Door open"

    send_frame(.44, .56)
    send_frame(.44, .56)
    assert render_at(13.1) == pytest.approx(.5)
    assert presentation.motion_status.text() == "Closing stone door"
    assert render_at(15.) == 0.
    assert presentation.canvas._scene[0].faces == closed_faces

    voice.updates.append(SpeechEvent("command", "open"))
    panel._poll()
    assert render_at(18.) == 1.

    toolbar = scene.findChild(QToolBar, "simulation3dControls")
    next(action for action in toolbar.actions() if action.text() == "Stop").trigger()
    assert not camera.is_running and not voice.is_running
    assert not panel.preview.isVisible()
    scene._frame()
    assert presentation.canvas._scene[0].faces == closed_faces
