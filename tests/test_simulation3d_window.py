"""Exercise the Service entry point, schematic binding and project controls."""

from dataclasses import replace
from time import monotonic
from types import SimpleNamespace

from PySide6.QtCore import QMimeData, Qt
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QFileDialog, QMenu, QMessageBox

from simulab_desktop.core.registry import create_registry
from simulab_desktop.simulation3d.demo_capture import CameraUpdate
from simulab_desktop.simulation3d.project import import_project, load_project
from simulab_desktop.simulation3d.speech import SpeechEvent
from simulab_desktop.simulation3d.vision import Landmark, VisionFrame
from simulab_desktop.ui.main_window import MainWindow
from simulab_desktop.ui.simulation3d_canvas import MODEL_MIME_TYPE


class _InputStub:
    def __init__(self):
        self.is_running = False
        self.events = []

    def start(self):
        self.is_running = True

    def stop(self):
        self.is_running = False

    def poll(self):
        events, self.events = self.events, []
        return events


def _drop_model(scene, identifier):
    mime = QMimeData()
    mime.setData(MODEL_MIME_TYPE, identifier.encode("ascii"))
    drop = QDropEvent(scene.canvas._projection().point(1., .5, 0.), Qt.DropAction.CopyAction,
                      mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    scene.canvas.dropEvent(drop)
    assert drop.isAccepted()


def test_service_3d_window_reuses_session_and_saves_a_scene(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Discard)
    main = MainWindow(create_registry(), data_dir=tmp_path / "profile", restore=False)
    qtbot.addWidget(main)
    main.show()
    main.place_component("arm-6dof")
    source_parts = main.project["components"]
    service = main.findChild(QMenu, "service-menu")
    action = next(action for action in service.actions() if action.objectName() == "simulation3dAction")
    action.trigger()
    scene = main._simulation_3d
    assert scene.isWindow() and scene.isVisible()
    action.trigger()
    assert main._simulation_3d is scene
    assert set(scene.library) >= {"arm-6dof", "universal-arm", "uarm-metal", "conveyor", "humanoid", "two-wheel-car"}
    assert scene.canvas.isVisible()
    scene.sidebar.set_expanded(0, False)
    assert not scene.model_list.isVisible()
    scene.sidebar.set_expanded(0, True)

    scene.add_schematic_models()
    assert len(scene.project.items) == 1
    robot = scene.project.items[0]
    assert robot.component_id == source_parts[0]["id"]
    scene._frame()
    old_faces = scene.canvas._scene[0].faces
    scene.update_schematic_projection({"components": {robot.component_id: {"values": {"joint1Deg": 45.}}}}, seconds=.2)
    scene._frame()
    assert scene.canvas._scene[0].faces != old_faces
    assert main.project["components"] == source_parts

    scene.canvas.modelDropped.emit("two-wheel-car", 2., 1.)
    assert scene.project.items[-1].position == (2., 1., 0.)
    scene.undo_action.trigger()
    assert len(scene.project.items) == 1
    scene.redo_action.trigger()
    assert len(scene.project.items) == 2
    scene.autosave()
    assert import_project(scene.recovery_path) == scene.project
    folder = tmp_path / "Robot application"
    monkeypatch.setattr(scene, "_pick_folder", lambda *_: folder)
    assert scene.save_scene()
    assert load_project(folder)[0] == scene.project
    saved = scene.project
    bundle = tmp_path / "Robot application.zip"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(bundle), ""))
    scene.export_zip()
    restored = tmp_path / "Restored scene"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(bundle), ""))
    monkeypatch.setattr(scene, "_pick_folder", lambda *_: restored)
    scene.import_zip()
    assert scene.folder == restored
    assert load_project(restored)[0] == scene.project == saved
    assert scene.close()
    qtbot.waitUntil(lambda: main._simulation_3d is None)
    main.dirty = False
    main.close()


def test_dragged_puppy_runs_with_voice_and_camera_in_an_ordinary_scene(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Discard)
    main = MainWindow(create_registry(), data_dir=tmp_path / "profile", restore=False)
    qtbot.addWidget(main)
    main.show()
    main._open_simulation_3d()
    scene = main._simulation_3d
    camera, mic = _InputStub(), _InputStub()
    camera_modes = []

    def open_camera(mode, _index, _directory):
        camera_modes.append(mode)
        return camera

    monkeypatch.setattr(scene.demo_inputs, "_camera_factory", open_camera)
    monkeypatch.setattr(scene.demo_inputs, "_puppy_voice_factory", lambda: mic)
    sounds = []
    monkeypatch.setattr(scene._bark_sound, "play", lambda: sounds.append("bark"))
    monkeypatch.setattr(scene._bark_sound, "stop", lambda: sounds.append("stop"))

    _drop_model(scene, "puppy-robot")
    assert scene.project.demo == ""
    item = scene.project.items[0]
    assert item.model == "puppy-robot" and scene.demo_dock.isVisible()
    _drop_model(scene, "humanoid")
    humanoid = scene.project.items[1]
    scene._select(item.id)
    assert not mic.is_running and not camera.is_running

    saved_scene = scene.project
    scene.run_action.trigger()
    assert mic.is_running and camera.is_running and camera_modes == ["dog"]
    qtbot.waitUntil(lambda: "bark" in sounds)
    assert scene._behavior_values[item.id]["jawOpenDeg"] > 0.
    mic.events.extend((SpeechEvent("ready", "en-US"), SpeechEvent("command", "stop")))
    qtbot.waitUntil(lambda: sounds[-1] == "stop")
    assert scene._behavior_values[item.id]["jawOpenDeg"] == 0.
    assert scene.demo_inputs.motion_status.text() == "Barking stopped"

    image = SimpleNamespace(data=bytes(48 * 64 * 3), shape=(48, 64, 3), strides=(64 * 3, 3, 1))
    pose = [Landmark(0., 0., 0., 0.)] * 33
    pose[11], pose[12] = Landmark(.2, 0., 0.), Landmark(-.2, 0., 0.)
    pose[13], pose[15] = Landmark(.43, 0., 0.), Landmark(.43, -.24, 0.)
    camera.events.append(CameraUpdate("frame", frame=VisionFrame(image, pose_world=tuple(pose), hand_threat=True),
                                      time=monotonic()))
    qtbot.waitUntil(lambda: scene.playback.travel(item) < -.55)
    assert scene._behavior_values[humanoid.id]["leftElbowSwivelDeg"] > 80.
    assert scene.playback.pose(item)[0][0] < item.position[0] - .55
    assert sounds.count("bark") == 1 and camera_modes == ["dog"] and scene.project == saved_scene

    scene._stop()
    assert not mic.is_running and not camera.is_running
    assert scene.playback.pose(item)[0] == item.position
    assert scene.close()
    main.close()


def test_dragged_humanoid_follows_raised_arm_without_saving_live_pose(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Discard)
    main = MainWindow(create_registry(), data_dir=tmp_path / "profile", restore=False)
    qtbot.addWidget(main)
    main.show()
    main._open_simulation_3d()
    scene = main._simulation_3d
    camera, mic = _InputStub(), _InputStub()
    camera_modes = []

    def open_camera(mode, _index, _directory):
        camera_modes.append(mode)
        return camera

    monkeypatch.setattr(scene.demo_inputs, "_camera_factory", open_camera)
    monkeypatch.setattr(scene.demo_inputs, "_puppy_voice_factory", lambda: mic)
    monkeypatch.setattr(scene.demo_inputs, "_voice_factory", lambda: mic)
    _drop_model(scene, "humanoid")
    initial_scene = scene.project
    item = initial_scene.items[0]
    assert item.model == "humanoid" and initial_scene.demo == ""
    assert scene.demo_dock.isVisible() and not camera_modes
    scene._frame()
    saved_faces = scene.canvas._scene[0].faces
    scene.run_action.trigger()
    assert camera_modes == ["humanoid"] and camera.is_running and not mic.is_running

    image = SimpleNamespace(data=bytes(48 * 64 * 3), shape=(48, 64, 3), strides=(64 * 3, 3, 1))
    neutral = {11: (.22, 0., 0.), 12: (-.22, 0., 0.), 23: (.14, .5, 0.), 24: (-.14, .5, 0.),
               13: (.22, .26, 0.), 15: (.22, .50, 0.), 14: (-.22, .26, 0.), 16: (-.22, .50, 0.)}

    def deliver_pose(points):
        missing = Landmark(0., 0., 0., 0.)
        pose = [missing] * 33
        for index, coordinates in points.items():
            pose[index] = Landmark(*coordinates)
        camera.events.append(CameraUpdate("frame", frame=VisionFrame(image, pose_world=tuple(pose)), time=monotonic()))
        qtbot.waitUntil(lambda: not camera.events)

    deliver_pose(neutral)
    qtbot.waitUntil(lambda: scene.demo_inputs.motion_status.text() == "Following your pose")
    assert scene.demo_inputs.preview.pixmap() and not scene.demo_inputs.preview.pixmap().isNull()
    assert scene._behavior_values[item.id]["leftShoulderDeg"] == 0.
    neutral_faces = scene.canvas._scene[0].faces

    raised = neutral | {13: (.24, -.23, -.12), 15: (.25, -.47, -.24)}
    for _ in range(5):
        deliver_pose(raised)
    qtbot.waitUntil(lambda: scene._behavior_values[item.id]["leftShoulderDeg"] > 130.)
    assert scene._behavior_values[item.id]["rightShoulderDeg"] == 0.
    raised_faces = scene.canvas._scene[0].faces
    assert max(vertex[2] for face in raised_faces for vertex in face.vertices) > max(
        vertex[2] for face in neutral_faces for vertex in face.vertices)

    folder = tmp_path / "Humanoid scene"
    monkeypatch.setattr(scene, "_pick_folder", lambda *_args: folder)
    assert scene.save_scene() and load_project(folder)[0] == replace(initial_scene, name=folder.name)
    scene._stop()
    scene._frame()
    assert not camera.is_running and not mic.is_running
    assert scene.canvas._scene[0].faces == saved_faces
    assert scene.close()
    main.close()
