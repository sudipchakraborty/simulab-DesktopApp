"""@brief Verify the classroom scene entry points and their live control mappings."""

from dataclasses import replace
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMenu, QPushButton

from simulab_desktop.core.registry import create_registry
from simulab_desktop.simulation3d.demos import DEMOS, DemoPlayback, PuppyPlayback, create_demo_scene, humanoid_controls
from simulab_desktop.simulation3d.models import model_faces
from simulab_desktop.simulation3d.project import bundled_assets, export_project, import_project
from simulab_desktop.simulation3d.vision import Landmark
from simulab_desktop.ui.main_window import MainWindow


def test_puppy_distinguishes_approach_quick_retreat_and_return_to_wait():
    player = DemoPlayback(DEMOS["dog"])
    assert player.controls(0., 0.).bark
    assert player.controls(.1, .1).values["forwardSpeedMps"] == 0
    treat = SimpleNamespace(prop="treat", stick_raised=False, pose=())
    threat = SimpleNamespace(prop="stick", stick_raised=True, pose=())
    lowered = SimpleNamespace(prop="stick", stick_raised=False, pose=())

    player.observe_camera(treat, .2)
    player.observe_camera(treat, .4)
    approach = player.controls(.4, .4)
    assert approach.values["forwardSpeedMps"] > 0
    player.observe_camera(threat, .5)
    player.observe_camera(threat, .6)
    retreat = player.controls(.6, .6, .25)
    assert retreat.bark and retreat.values["jawOpenDeg"] > 0
    assert retreat.values["forwardSpeedMps"] < -approach.values["forwardSpeedMps"]
    player.observe_camera(lowered, .7)
    player.observe_camera(lowered, .9)
    returning = player.controls(.9, .9, -.8)
    assert returning.values["forwardSpeedMps"] > 0
    settled = player.controls(1., 1., .14)
    assert settled.values["forwardSpeedMps"] == 0 and settled.status == "Waiting for a biscuit"
    assert player.controls(2., 2.).values["forwardSpeedMps"] == 0


def test_placed_puppy_barks_until_quiet_and_finishes_retreat_after_camera_loss():
    puppy = PuppyPlayback()
    assert puppy.controls(0., 0., baseline={}).bark
    assert puppy.controls(2., 2., baseline={}).bark
    puppy.silence()
    quiet = puppy.controls(2.1, 2.1, baseline={})
    assert not quiet.bark and quiet.values["jawOpenDeg"] == 0
    raised_hand = SimpleNamespace(prop="", stick_raised=False, hand_threat=True, pose=())
    puppy.observe_camera(raised_hand, 2.3)
    retreat = puppy.controls(2.3, 2.3, 2., baseline={"turnRateDegS": 60.})
    assert not retreat.bark and retreat.values["forwardSpeedMps"] < -1.
    assert retreat.values["turnRateDegS"] == 0.
    puppy.vision_lost()
    assert puppy.controls(3., 3., 1.5, baseline={}).values["forwardSpeedMps"] < 0.
    away = puppy.controls(4., 4., 1.08, baseline={"forwardSpeedMps": .5})
    assert not away.bark and away.values["forwardSpeedMps"] == 0.
    assert away.status == "Keeping away from the raised hand"
    puppy.reset()
    assert puppy.controls(5., 0., baseline={}).bark


def test_car_stops_when_camera_stales_and_accepts_offline_voice():
    player = DemoPlayback(DEMOS["car"])
    forward = SimpleNamespace(gesture="forward")
    for timestamp in (.1, .32):
        player.observe_camera(forward, timestamp)
    assert player.controls(.32, .32).values == {"leftMps": .5, "rightMps": .5}
    player.observe_voice("reverse", .4)
    assert player.controls(.41, .41).values == {"leftMps": -.38, "rightMps": -.38}
    player.observe_voice("stop", .5)
    assert player.controls(.51, .51).values == {"leftMps": 0., "rightMps": 0.}
    assert player.controls(3., 3.).status == "Stopped"
    player.observe_voice("left", 3.)
    assert player.controls(3.1, 3.1).values == {"leftMps": -.12, "rightMps": .12}
    player.voice_lost()
    assert player.controls(3.2, 3.2).status == "Stopped"


def test_pose_mapping_tracks_the_visible_head_arm_and_leg():
    pose = [Landmark(0, 0, 0, 0.)] * 33
    points = {0: (.08, -.24, -.2), 7: (.13, -.28, 0), 8: (-.13, -.28, 0),
              11: (.2, 0, 0), 12: (-.2, 0, 0), 13: (.52, .08, -.08), 15: (.58, -.15, -.15),
              23: (.1, .55, 0), 24: (-.1, .55, 0), 25: (.12, .83, -.16), 27: (.12, 1.08, .05)}
    for index, point in points.items():
        pose[index] = Landmark(*point)
    changes = humanoid_controls(pose)
    assert changes["leftShoulderRollDeg"] > 55
    assert changes["leftElbowDeg"] > 45
    assert changes["leftHipDeg"] > 15 and changes["leftKneeDeg"] > 40
    assert changes["headYawDeg"] > 15 and changes["headPitchDeg"] < 0
    assert "rightElbowDeg" not in changes
    player = DemoPlayback(DEMOS["humanoid"])
    player.observe_camera(SimpleNamespace(pose_world=pose), 5.)
    assert player.controls(5., 0.).values == pytest.approx(changes)
    assert player.controls(6., 1.).status == "Waiting for a pose"


def _arm_heights(asset, values, side):
    model = asset.definition
    rendered = iter(model_faces(model, values))
    heights = {}

    def visit(part, source, in_arm=False):
        name = source["name"]
        in_arm = in_arm or name == f"{side.title()} arm"
        vertices = [point for _ in part.faces for point in next(rendered).vertices]
        if in_arm and name in {"Shoulder joint", "Hand"}:
            heights[name] = sum(point[2] for point in vertices) / len(vertices)
        for child, child_source in zip(part.children, source.get("children", ()), strict=True):
            visit(child, child_source, in_arm)

    for part, source in zip(model.parts, json.loads(asset.content)["parts"], strict=True):
        visit(part, source)
    return heights["Shoulder joint"], heights["Hand"]


@pytest.mark.parametrize(("side", "elbow", "wrist", "sign"), [("left", 13, 15, 1), ("right", 14, 16, -1)])
def test_chest_up_wave_lifts_the_correct_rendered_hand(side, elbow, wrist, sign):
    pose = [Landmark(0., 0., 0., 0.)] * 33
    pose[11], pose[12] = Landmark(.2, 0., 0.), Landmark(-.2, 0., 0.)
    pose[elbow], pose[wrist] = Landmark(sign * .43, 0., 0.), Landmark(sign * .43, -.24, 0.)

    player = DemoPlayback(DEMOS["humanoid"])
    player.observe_camera(SimpleNamespace(pose_world=pose), 1.)
    result = player.controls(1., 0.)
    assert result.status == "Following your pose"
    assert result.values[f"{side}ElbowDeg"] == pytest.approx(90.)
    assert result.values[f"{side}ElbowSwivelDeg"] == pytest.approx(sign * 90.)
    assert not any("Knee" in key for key in result.values)

    asset = bundled_assets()["humanoid"]
    shoulder, hand = _arm_heights(asset, result.values, side)
    assert hand > shoulder + .18
    other = "right" if side == "left" else "left"
    other_shoulder, other_hand = _arm_heights(asset, result.values, other)
    assert other_hand < other_shoulder - .35


def test_raised_shoulder_does_not_drop_across_angle_wrap():
    pose = [Landmark(0., 0., 0., 0.)] * 33
    pose[11], pose[12] = Landmark(.2, 0., 0.), Landmark(-.2, 0., 0.)
    player = DemoPlayback(DEMOS["humanoid"])
    for now, depth in ((1., -.01), (1.1, .01)):
        pose[13], pose[15] = Landmark(.2, -.25, depth), Landmark(.2, -.5, 2 * depth)
        player.observe_camera(SimpleNamespace(pose_world=pose), now)
        controls = player.controls(now, 0.).values
        assert abs(controls["leftShoulderDeg"]) > 170.
        shoulder, hand = _arm_heights(bundled_assets()["humanoid"], controls, "left")
        assert hand > shoulder + .4


def test_example_identity_survives_zip_round_trip(tmp_path):
    for spec in DEMOS.values():
        project = create_demo_scene(spec, bundled_assets())
        archive = tmp_path / f"{spec.identifier}.zip"
        export_project(archive, project)
        assert import_project(archive) == project
        assert import_project(archive).demo == spec.identifier
    with pytest.raises(ValueError, match="invalid demo identifier"):
        export_project(tmp_path / "invalid.zip", replace(project, demo="../dog"))


def test_native_example_menu_and_puppy_rehearsal(qtbot, tmp_path, monkeypatch):
    main = MainWindow(create_registry(), data_dir=tmp_path / "profile", restore=False)
    qtbot.addWidget(main)
    main.show()
    service = main.findChild(QMenu, "service-menu")
    next(action for action in service.actions() if action.objectName() == "simulation3dAction").trigger()
    scene = main._simulation_3d
    menu = scene.findChild(QMenu, "simulation3dExampleMenu")
    by_id = {action.objectName(): action for action in menu.actions()}

    def unexpected_media(*_args):
        pytest.fail("Opening a demo must leave capture devices off.")

    monkeypatch.setattr(scene.demo_inputs, "_camera_factory", unexpected_media)
    monkeypatch.setattr(scene.demo_inputs, "_voice_factory", unexpected_media)
    barks = []
    monkeypatch.setattr(scene, "_play_bark", lambda: barks.append(True))
    for identifier in ("humanoid", "car", "dog"):
        by_id[f"simulation3dExample-{identifier}"].trigger()
        assert scene.project.demo == identifier and scene.demo_dock.isVisible()
        assert scene.project.items[0].model == DEMOS[identifier].model
    item = scene.project.items[0]
    buttons = {button.text(): button for button in scene.demo_inputs.rehearsal.findChildren(QPushButton)}
    qtbot.mouseClick(buttons["Biscuit"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: scene.playback.pose(item)[0][0] > .025)
    before_threat = scene.playback.pose(item)[0][0]
    qtbot.mouseClick(buttons["Raise stick"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: scene.playback.pose(item)[0][0] < before_threat - .05)
    assert len(barks) >= 2
    qtbot.mouseClick(buttons["Lower stick"], Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: scene.demo_inputs.motion_status.text() == "Returning to wait")
    scene._stop()
    assert scene.playback.pose(item)[0] == item.position
    scene.close()
    main.close()
