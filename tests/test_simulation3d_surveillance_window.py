"""@brief Verify the native surveillance example's simulated video and stream lifecycle."""

from datetime import datetime
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QMenu, QToolBar

from simulab_desktop.simulation3d.project import bundled_assets
from simulab_desktop.ui import simulation3d_window


class _RecordingStream:
    url = "rtsp://192.0.2.1:8554/gate"

    def __init__(self, *, port, path, fps):
        self.settings = port, path, fps
        self.running = False
        self.frames = []

    def start(self):
        self.running = True

    def publish(self, frame):
        assert self.running
        self.frames.append(frame)

    def stop(self):
        self.running = False


def test_gate_surveillance_previews_and_streams_the_simulated_scene(qtbot, tmp_path, monkeypatch):
    clock = [0.]
    timestamp = datetime(2026, 12, 15, 12)
    monkeypatch.setattr(simulation3d_window, "monotonic", lambda: clock[0])
    monkeypatch.setattr(simulation3d_window, "datetime", SimpleNamespace(now=lambda: timestamp))
    scene = simulation3d_window.Simulation3DWindow(
        bundled_assets(), project_directory=tmp_path, recovery_path=tmp_path / "recovery.zip",
        schematic_source=tuple, send_serial=lambda _text: None, vision_models=tmp_path / "models",
    )
    qtbot.addWidget(scene)
    scene.show()
    scene._frame_timer.stop()

    def unexpected_device(*_args, **_kwargs):
        pytest.fail("The surveillance example should use the simulated 3D camera only.")

    for name in ("_camera_factory", "_voice_factory", "_puppy_voice_factory", "_stone_voice_factory"):
        monkeypatch.setattr(scene.demo_inputs, name, unexpected_device)
    streams = []

    def create_stream(**options):
        stream = _RecordingStream(**options)
        streams.append(stream)
        return stream

    monkeypatch.setattr(scene, "_rtsp_factory", create_stream)
    examples = scene.findChild(QMenu, "simulation3dExampleMenu")
    action = next(item for item in examples.actions() if item.objectName() == "simulation3dExample-gate-surveillance")
    assert action.text() == "Gate surveillance camera"
    action.trigger()
    scene._frame()

    gate, = scene.project.items
    panel = scene.surveillance
    assert scene.project.demo == gate.model == "gate-surveillance"
    assert scene.surveillance_dock.isVisible()
    assert not panel.preview.pixmap().isNull()
    assert not streams
    assert not panel.url.text() and not panel.copy_button.isEnabled()

    scene.run_action.trigger()
    scene._frame()
    stream, = streams
    first, = stream.frames
    assert stream.settings == (8554, "gate", 10)
    assert stream.running
    assert panel.url.text() == stream.url and panel.copy_button.isEnabled()
    first_image = QImage.fromData(first)
    assert first_image.width() == 640 and first_image.height() == 360

    opening = scene._editors["opening"]
    opening.setValue(1.)
    opening.editingFinished.emit()
    assert dict(scene.project.items[0].values)["opening"] == 1.
    clock[0] = .2
    scene._frame()
    next_image = QImage.fromData(stream.frames[-1])
    assert next_image.size() == first_image.size()
    assert next_image != first_image

    toolbar = scene.findChild(QToolBar, "simulation3dControls")
    next(item for item in toolbar.actions() if item.text() == "Stop").trigger()
    assert not stream.running
    assert not panel.url.text() and not panel.copy_button.isEnabled()
    assert scene.surveillance_dock.isVisible()
    assert not panel.preview.pixmap().isNull()
    clock[0] = .4
    scene._frame()
    assert len(stream.frames) == 2
    scene.undo_action.trigger()
