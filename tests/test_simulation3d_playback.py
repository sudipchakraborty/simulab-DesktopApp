"""@brief Verify scene-only vehicle travel and schematic pose handoff."""

from dataclasses import replace
from math import pi

import pytest

from simulab_desktop.simulation3d.models import model_faces
from simulab_desktop.simulation3d.playback import ScenePlayback
from simulab_desktop.simulation3d.project import SceneProject, bundled_assets


@pytest.fixture(scope="module")
def vehicle_asset():
    return bundled_assets()["two-wheel-car"]


def _placed(asset, *, yaw=0, position=(0., 0., 0.)):
    project, item = SceneProject().with_item(asset, position=position)
    item = replace(item, yaw=yaw)
    return replace(project, items=(item,)), item


def test_free_drive_changes_only_display_pose(vehicle_asset):
    project, item = _placed(vehicle_asset, yaw=90, position=(1., 2., .2))
    playback = ScenePlayback()
    values = {"leftMps": .2, "rightMps": .2}
    playback.advance(project, 2, {item.id: values})
    position, yaw = playback.pose(item)
    assert position == pytest.approx((1., 2.4, .2))
    assert yaw == pytest.approx(90)
    assert project.items[0].position == (1., 2., .2)
    assert playback.faces(item, vehicle_asset.definition, values) == model_faces(
        vehicle_asset.definition, values, position=position, yaw=yaw, seconds=2)
    playback.reset()
    assert playback.pose(item) == (item.position, item.yaw)


def test_differential_drive_follows_a_quarter_circle(vehicle_asset):
    project, item = _placed(vehicle_asset)
    playback = ScenePlayback()
    track = vehicle_asset.definition.drive_track_m
    playback.advance(project, 1, {item.id: {"leftMps": 0., "rightMps": track * pi / 2}})
    position, yaw = playback.pose(item)
    assert position == pytest.approx((track / 2, track / 2, 0))
    assert yaw == pytest.approx(90)
    playback.advance(project, 2, {item.id: {"leftMps": 0., "rightMps": 0.}})
    assert playback.pose(item) == (position, yaw)


def test_schematic_vehicle_pose_overrides_free_running_motion(vehicle_asset):
    project, item = _placed(vehicle_asset, yaw=90, position=(1., 2., .2))
    playback = ScenePlayback()
    requested = {item.id: {"leftMps": 2., "rightMps": 2.}}
    measured = {"xM": 3., "yM": -2., "headingRad": pi / 2}
    playback.advance(project, 1, requested, {item.id: measured})
    position, yaw = playback.pose(item)
    assert position == pytest.approx((3., 5., .2))
    assert yaw == pytest.approx(180)
    playback.advance(project, .5, requested)
    position, yaw = playback.pose(item)
    assert position == pytest.approx((1., 3., .2))
    assert yaw == pytest.approx(90)


def test_puppy_trots_forward_retreats_and_stops_without_changing_saved_pose():
    dog = bundled_assets()["puppy-robot"]
    project, item = _placed(dog, yaw=90, position=(1., 2., 0.))
    playback = ScenePlayback()
    forward = {"forwardSpeedMps": .45}
    playback.advance(project, .2, {item.id: forward})
    position, yaw = playback.pose(item)
    assert position == pytest.approx((1., 2.09, 0.))
    assert yaw == pytest.approx(90)
    assert playback.faces(item, dog.definition, forward) != model_faces(
        dog.definition, forward, position=position, yaw=yaw)

    retreat = {"forwardSpeedMps": -1.35, "jawOpenDeg": 24.}
    playback.advance(project, .4, {item.id: retreat})
    assert playback.pose(item)[0] == pytest.approx((1., 1.82, 0.))
    playback.advance(project, .9, {item.id: {"turnRateDegS": -90.}})
    position, yaw = playback.pose(item)
    assert position == pytest.approx((1., 1.82, 0.))
    assert yaw == pytest.approx(45)
    assert item.position == (1., 2., 0.)
    assert playback.faces(item, dog.definition, {}) == model_faces(dog.definition, position=position, yaw=yaw)
    playback.reset()
    assert playback.pose(item) == (item.position, item.yaw)
