"""@brief Test native 3D model resources, geometry and reusable manifest validation."""

import json
import math
from dataclasses import FrozenInstanceError

import pytest

from simulab_desktop.simulation3d.models import (
    BUNDLED_MODEL_DIRECTORY,
    bundled_models,
    load_model,
    model_faces,
    parse_model,
)


_MODEL_IDS = {
    "arm-6dof", "universal-arm", "dobot-magician", "uarm-metal",
    "conveyor", "humanoid", "puppy-robot", "two-wheel-car", "robotic-car",
}


def _custom_manifest():
    return {
        "version": 1,
        "id": "test-assembly",
        "name": "Test assembly",
        "category": "Teaching",
        "description": "A single articulated box.",
        "controls": [{"id": "bend", "label": "Bend", "minimum": -90, "maximum": 90, "default": 0}],
        "parts": [{
            "shape": "group",
            "offset": [0, 0, 0],
            "motion": {"mode": "angle", "axis": [0, 0, 1], "control": "bend"},
            "children": [{"shape": "box", "offset": [1, 0, 0], "size": [2, 1, 1], "color": "#16707F"}],
        }],
    }


def test_bundled_models_are_independent_roundtrippable_resources():
    catalog = bundled_models()
    assert set(catalog) == _MODEL_IDS
    for identifier, model in catalog.items():
        original = BUNDLED_MODEL_DIRECTORY / identifier / "model.json"
        assert load_model(original) == model
        assert parse_model(original.read_bytes()) == model
        faces = model_faces(model)
        assert len(faces) >= 40
        assert all(len(face.vertices) >= 3 and face.color.startswith("#") for face in faces)
        assert all(math.isfinite(axis) for face in faces for vertex in face.vertices for axis in vertex)
    with pytest.raises(FrozenInstanceError):
        catalog["arm-6dof"].id = "different"
    catalog.clear()
    assert set(bundled_models()) == _MODEL_IDS


def test_existing_arm_joints_present_runtime_keys_and_equivalent_limits():
    catalog = bundled_models()
    limits = {
        "arm-6dof": ((-180, 180), (-90, 90), (-135, 135), (-180, 180), (-120, 120), (-180, 180)),
        "universal-arm": ((-180, 180),) * 6,
        "dobot-magician": ((-135, 135), (-5, 85), (-10, 95), (-90, 90)),
        "uarm-metal": ((-90, 90), (0, 90), (-90, 90), (-90, 90)),
    }
    for identifier, ranges in limits.items():
        model = catalog[identifier]
        assert [(item.minimum, item.maximum) for item in model.controls] == list(ranges)
        assert [item.id for item in model.controls] == [f"joint{index}Deg" for index in range(1, len(ranges) + 1)]
        neutral = model_faces(model)
        for item in model.controls:
            assert model_faces(model, {item.id: 24}) != neutral


def test_belt_and_both_wheeled_vehicles_advance_with_elapsed_time():
    catalog = bundled_models()
    assert catalog["conveyor"].drive_track_m is None
    assert catalog["two-wheel-car"].drive_track_m == .192
    assert catalog["robotic-car"].drive_track_m == .180
    inputs = {
        "conveyor": {"speedMps": .24},
        "two-wheel-car": {"leftMps": .12, "rightMps": -.11},
        "robotic-car": {"leftMps": -.15, "rightMps": .13},
    }
    for identifier, controls in inputs.items():
        model = catalog[identifier]
        assert {item.id for item in model.controls} == controls.keys()
        assert model_faces(model, seconds=.327) == model_faces(model, seconds=0)
        assert model_faces(model, controls, seconds=.327) != model_faces(model, controls, seconds=0)


def test_custom_model_pose_composes_clamped_joint_rotation_and_world_transform(tmp_path):
    asset = tmp_path / "model.json"
    asset.write_text(json.dumps(_custom_manifest()), encoding="utf-8")
    model = load_model(asset)
    posed = model_faces(model, {"bend": 200}, position=(10, 2, 3), yaw=90)
    assert posed == model_faces(model, {"bend": 90}, position=(10, 2, 3), yaw=90)
    vertices = [vertex for face in posed for vertex in face.vertices]
    centroid = tuple(sum(axis) / len(vertices) for axis in zip(*vertices))
    assert centroid == pytest.approx((9, 2, 3))
    with pytest.raises(ValueError, match="Bend"):
        model_faces(model, {"bend": float("nan")})


def test_custom_model_rejects_excess_data_duplicate_fields_and_unknown_controls():
    manifest = _custom_manifest()
    manifest["parts"][0]["motion"]["control"] = "missing"
    with pytest.raises(ValueError, match="unknown control"):
        parse_model(json.dumps(manifest))
    with pytest.raises(ValueError, match="size limit"):
        parse_model(b" " * (512 * 1024 + 1))
    with pytest.raises(ValueError, match="Duplicate"):
        parse_model('{"version":1,"version":2}')
    manifest = _custom_manifest()
    manifest["id"] = "../outside"
    with pytest.raises(ValueError, match="model ID"):
        parse_model(json.dumps(manifest))


def test_puppy_head_jaw_tail_and_leg_controls_articulate_independently():
    dog = bundled_models()["puppy-robot"]
    assert dog.walk_stride_m == .36
    assert dog.drive_track_m is None
    still = model_faces(dog)
    assert min(vertex[2] for face in still for vertex in face.vertices) > 0
    for identifier in ("neckPitchDeg", "neckYawDeg", "jawOpenDeg", "tailWagDeg", "legStrideDeg"):
        assert model_faces(dog, {identifier: 22}) != still


def test_humanoid_pose_demo_can_pitch_head_and_spread_each_limb():
    model = bundled_models()["humanoid"]
    neutral = model_faces(model)
    controls = {control.id: control for control in model.controls}
    limits = {"headPitchDeg": 45, "leftShoulderRollDeg": 90, "rightShoulderRollDeg": 90,
              "leftHipRollDeg": 90, "rightHipRollDeg": 90}
    for identifier, limit in limits.items():
        control = controls[identifier]
        assert (control.minimum, control.maximum, control.default) == (-limit, limit, 0)
        assert model_faces(model, {identifier: 25}) != neutral
    assert controls["leftShoulderDeg"].maximum == 170
    assert controls["rightShoulderDeg"].maximum == 170
