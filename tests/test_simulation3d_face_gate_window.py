"""@brief Exercise the native face gate example from registration through auto-close."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMenu, QToolBar

from simulab_desktop.simulation3d.demo_capture import CameraUpdate
from simulab_desktop.simulation3d.face_access import FaceObservation
from simulab_desktop.simulation3d.project import bundled_assets, load_project
from simulab_desktop.simulation3d.vision import VisionFrame
from simulab_desktop.ui import simulation3d_window


class _PreviewCamera:
    def __init__(self):
        self.is_running = False
        self.registrations = []
        self.update = None

    def start(self):
        self.is_running = True

    def stop(self):
        self.is_running = False

    def calibrate(self, kind):
        self.registrations.append(kind)
        self.update = CameraUpdate("calibrated", "Face registered. Sample saved in the faces folder.")
        return True

    def poll(self):
        update, self.update = self.update, None
        return (update,) if update is not None else ()


def test_face_gate_example_registers_opens_holds_and_auto_closes(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(simulation3d_window, "monotonic", lambda: 0.)
    scene = simulation3d_window.Simulation3DWindow(
        bundled_assets(), project_directory=tmp_path, recovery_path=tmp_path / "recovery.zip",
        schematic_source=tuple, send_serial=lambda _text: None, vision_models=tmp_path / "models",
    )
    qtbot.addWidget(scene)
    scene.show()
    scene._frame_timer.stop()

    panel = scene.demo_inputs
    camera = _PreviewCamera()
    camera_modes = []

    def open_camera(mode, _index, _model_dir):
        camera_modes.append(mode)
        return camera

    def unexpected_voice():
        pytest.fail("The face gate should start only the camera.")

    monkeypatch.setattr(panel, "_camera_factory", open_camera)
    monkeypatch.setattr(panel, "_puppy_voice_factory", unexpected_voice)
    monkeypatch.setattr(panel, "_voice_factory", unexpected_voice)
    examples = scene.findChild(QMenu, "simulation3dExampleMenu")
    action = next(action for action in examples.actions() if action.objectName() == "simulation3dExample-face-gate")
    assert action.text() == "Face-operated gate"
    action.trigger()
    initial_scene = scene.project
    gate, = initial_scene.items
    assert initial_scene.demo == gate.model == "face-gate"
    assert panel.register_face_button.isVisible() and not panel.register_face_button.isEnabled()
    assert not camera_modes

    scene.run_action.trigger()
    panel._timer.stop()
    assert camera_modes == ["face"] and camera.is_running
    assert not panel.voice_button.isVisible()

    image = SimpleNamespace(data=bytes(48 * 64 * 3), shape=(48, 64, 3), strides=(64 * 3, 3, 1))

    def show_face(*, matched=False, registered_count=0):
        face = FaceObservation(bounds=(12, 8, 30, 32), matched=matched, face_count=1,
                               registered_count=registered_count, registerable=True)
        camera.update = CameraUpdate("frame", frame=VisionFrame(image, face=face))
        panel._poll()

    def render_at(elapsed):
        scene._elapsed = elapsed
        scene._frame()
        return scene._behavior_values[gate.id]["opening"]

    show_face()
    assert panel.preview.pixmap() and not panel.preview.pixmap().isNull()
    assert panel.register_face_button.isEnabled()
    assert render_at(0.) == 0.
    closed_faces = scene.canvas._scene[0].faces
    qtbot.mouseClick(panel.register_face_button, Qt.MouseButton.LeftButton)
    assert camera.registrations == ["face"]
    panel._poll()
    assert "Face registered" in panel.camera_status.text()

    show_face(registered_count=1)
    assert panel.face_status.text() == "Unregistered face detected"
    assert render_at(2.) == 0.
    show_face(matched=True, registered_count=1)
    assert panel.face_status.text() == "Registered face recognized"
    assert render_at(2.6) == pytest.approx(.5)
    assert scene.canvas._scene[0].faces != closed_faces
    assert render_at(3.2) == 1.
    assert panel.motion_status.text() == "Gate open"

    folder = tmp_path / initial_scene.name
    monkeypatch.setattr(scene, "_pick_folder", lambda *_args: folder)
    assert scene.save_scene()
    saved, _ = load_project(folder)
    assert saved == initial_scene and dict(saved.items[0].values).get("opening", 0.) == 0.

    assert render_at(6.199) == 1.
    assert panel.motion_status.text() == "Gate open"
    assert render_at(6.2) == 1.
    assert panel.motion_status.text() == "Closing gate"
    assert render_at(6.8) == pytest.approx(.5)
    assert render_at(7.4) == 0.
    show_face(matched=True, registered_count=1)
    assert render_at(8.) == 0.
    assert scene.canvas._scene[0].faces == closed_faces

    toolbar = scene.findChild(QToolBar, "simulation3dControls")
    next(action for action in toolbar.actions() if action.text() == "Stop").trigger()
    assert not camera.is_running and not panel.preview.isVisible()
    scene._frame()
    assert scene.canvas._scene[0].faces == closed_faces
