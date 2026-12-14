"""Exercise the Service entry point, schematic binding and project controls."""

from PySide6.QtWidgets import QFileDialog, QMenu, QMessageBox

from simulab_desktop.core.registry import create_registry
from simulab_desktop.simulation3d.project import import_project, load_project
from simulab_desktop.ui.main_window import MainWindow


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
