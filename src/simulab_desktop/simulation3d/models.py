"""@brief Load and pose reusable, metre-scale 3D models without a UI dependency.

Each manifest declares local groups, boxes, or Z-axis cylinders. Child offsets
and rotations inherit the parent part's transform. An angle uses degrees per
input unit, a spin uses degrees per second per input unit, and a slide wraps
along its parent-space axis over the configured length in metres.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..paths import resource_path

Vector = tuple[float, float, float]
Matrix = tuple[Vector, Vector, Vector]

_MODEL_ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
_CONTROL_ID = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")
_IDENTITY = ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))
_ZERO = (0., 0., 0.)
_AXES = ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))
_MAX_BYTES = 512 * 1024
_MAX_PARTS = 256
_MAX_DEPTH = 12
BUNDLED_MODEL_DIRECTORY = resource_path("simulation3d", "models")


@dataclass(frozen=True, slots=True)
class Control:
    """@brief A named numeric input with an inclusive range and initial value."""

    id: str
    label: str
    minimum: float
    maximum: float
    default: float


@dataclass(frozen=True, slots=True)
class Face:
    """@brief A colored polygon with outward winding in world space."""

    vertices: tuple[Vector, ...]
    color: str


@dataclass(frozen=True, slots=True)
class _Motion:
    control: str
    axis: Vector
    mode: str
    factor: float
    length: float


@dataclass(frozen=True, slots=True)
class _Part:
    offset: Vector
    rotation: Matrix
    motion: _Motion | None
    faces: tuple[Face, ...]
    children: tuple[_Part, ...]


@dataclass(frozen=True, slots=True)
class ModelDefinition:
    """@brief Validated immutable model with local geometry and optional scene mobility."""

    id: str
    name: str
    category: str
    description: str
    controls: tuple[Control, ...]
    parts: tuple[_Part, ...]
    drive_track_m: float | None = None
    walk_stride_m: float | None = None


def _object(value, required, optional, field):
    if (not isinstance(value, dict) or required - value.keys() or
            value.keys() - required - optional):
        raise ValueError(f"Invalid {field} fields.")
    return value


def _text(value, field, maximum):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f"Invalid {field}.")
    return value.strip()


def _identifier(value, field, pattern):
    value = _text(value, field, 64)
    if not pattern.fullmatch(value):
        raise ValueError(f"Invalid {field}.")
    return value


def _number(value, minimum, maximum, field):
    if type(value) not in (float, int) or not minimum <= value <= maximum:
        raise ValueError(f"{field} must be between {minimum:g} and {maximum:g}.")
    return float(value)


def _vector(value, minimum, maximum, field):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{field} must contain three numbers.")
    return tuple(_number(item, minimum, maximum, field) for item in value)


def _bounded_list(value, maximum, field):
    if not isinstance(value, list) or len(value) > maximum:
        raise ValueError(f"Invalid {field} list.")
    return value


def _add(left, right):
    return tuple(a + b for a, b in zip(left, right))


def _scale(factor, vector):
    return tuple(factor * item for item in vector)


def _apply(matrix, vector):
    if matrix is _IDENTITY:
        return vector
    x, y, z = vector
    return tuple(a * x + b * y + c * z for a, b, c in matrix)


def _compose(outer, inner):
    if outer is _IDENTITY:
        return inner
    if inner is _IDENTITY:
        return outer
    columns = tuple(zip(*inner))
    return tuple(tuple(a * x + b * y + c * z for x, y, z in columns) for a, b, c in outer)


def _axis_rotation(axis, angle):
    x, y, z = axis
    radians = math.radians(angle % 360)
    cosine, sine = math.cos(radians), math.sin(radians)
    complement = 1 - cosine
    return (
        (cosine + x * x * complement, x * y * complement - z * sine, x * z * complement + y * sine),
        (y * x * complement + z * sine, cosine + y * y * complement, y * z * complement - x * sine),
        (z * x * complement - y * sine, z * y * complement + x * sine, cosine + z * z * complement),
    )


def _euler_rotation(angles):
    matrix = _IDENTITY
    for axis, angle in zip(_AXES, angles):
        if angle:
            matrix = _compose(_axis_rotation(axis, angle), matrix)
    return matrix


def _box(size, color):
    x, y, z = _scale(.5, size)
    points = ((-x, -y, -z), (x, -y, -z), (x, y, -z), (-x, y, -z),
              (-x, -y, z), (x, -y, z), (x, y, z), (-x, y, z))
    winding = ((3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4),
               (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7))
    return tuple(Face(tuple(points[index] for index in face), color) for face in winding)


def _cylinder(radius, length, segments, color):
    circle = tuple((radius * math.cos(index * math.tau / segments),
                    radius * math.sin(index * math.tau / segments))
                   for index in range(segments))
    lower = tuple((x, y, -length / 2) for x, y in circle)
    upper = tuple((x, y, length / 2) for x, y in circle)
    sides = tuple(Face((lower[index], lower[(index + 1) % segments],
                        upper[(index + 1) % segments], upper[index]), color)
                  for index in range(segments))
    return (Face(lower[::-1], color), Face(upper, color), *sides)


def _parse_control(value):
    control = _object(value, {"id", "label", "minimum", "maximum", "default"}, set(), "model control")
    minimum = _number(control["minimum"], -1_000_000, 1_000_000, "Control minimum")
    maximum = _number(control["maximum"], minimum, 1_000_000, "Control maximum")
    if minimum == maximum:
        raise ValueError("Control range must have a positive width.")
    return Control(_identifier(control["id"], "control ID", _CONTROL_ID),
                   _text(control["label"], "control label", 96),
                   minimum, maximum, _number(control["default"], minimum, maximum, "Control default"))


def _parse_motion(value, control_ids):
    if value is None:
        return None
    motion = _object(value, {"control", "axis", "mode"}, {"factor", "length"}, "part motion")
    control = _identifier(motion["control"], "motion control ID", _CONTROL_ID)
    if control not in control_ids:
        raise ValueError(f"Part motion refers to unknown control {control}.")
    axis = _vector(motion["axis"], -1, 1, "Motion axis")
    magnitude = math.hypot(*axis)
    if magnitude < 1e-6:
        raise ValueError("Motion axis must have a direction.")
    mode = motion["mode"]
    if mode not in ("angle", "spin", "slide", "linear"):
        raise ValueError("Motion mode must be angle, spin, slide, or linear.")
    if ("length" in motion) != (mode == "slide"):
        raise ValueError("A motion length is required for slide motion only.")
    return _Motion(control, tuple(item / magnitude for item in axis), mode,
                   _number(motion.get("factor", 1), -10_000, 10_000, "Motion factor"),
                   _number(motion.get("length", 1), .001, 100, "Slide length"))


def _part_faces(part, shape):
    geometry_fields = {"size", "radius", "length", "segments", "color"} & part.keys()
    if shape == "group" and not geometry_fields:
        return ()
    color = part.get("color")
    if not isinstance(color, str) or not _COLOR.fullmatch(color):
        raise ValueError("Part color must be #RRGGBB.")
    if shape == "box" and geometry_fields == {"size", "color"}:
        return _box(_vector(part["size"], .001, 100, "Box size"), color)
    if (shape == "cylinder" and {"radius", "length", "color"} <= geometry_fields <=
            {"radius", "length", "color", "segments"}):
        segments = part.get("segments", 12)
        if type(segments) is not int or not 6 <= segments <= 32:
            raise ValueError("Cylinder segments must be an integer from 6 to 32.")
        return _cylinder(_number(part["radius"], .001, 50, "Cylinder radius"),
                         _number(part["length"], .001, 100, "Cylinder length"), segments, color)
    raise ValueError("Invalid group, box or cylinder geometry.")


def _parse_part(value, control_ids, remaining, depth):
    if depth >= _MAX_DEPTH or not remaining[0]:
        raise ValueError("3D model has too many or excessively nested parts.")
    remaining[0] -= 1
    part = _object(value, {"shape", "offset"}, {"name", "rotation", "motion", "size", "radius",
                                               "length", "segments", "color", "children"}, "model part")
    if "name" in part:
        _text(part["name"], "part name", 96)
    faces = _part_faces(part, part["shape"])
    children = tuple(_parse_part(child, control_ids, remaining, depth + 1)
                     for child in _bounded_list(part.get("children", []), _MAX_PARTS, "Child parts"))
    if not faces and not children:
        raise ValueError("Empty model part group.")
    return _Part(_vector(part["offset"], -100, 100, "Part offset"),
                 _euler_rotation(_vector(part.get("rotation", _ZERO), -360, 360, "Part rotation")),
                 _parse_motion(part.get("motion"), control_ids), faces, children)


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate 3D model field {key}.")
        result[key] = value
    return result


def load_model(path: str | Path) -> ModelDefinition:
    """@brief Read one bounded, self-contained model.json manifest.

    @param path JSON model manifest. Geometry resolves entirely inside this file.
    @return Validated immutable geometry and controls.
    @throws ValueError Invalid JSON, geometry, controls, or unsupported version.
    """
    with Path(path).open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    return parse_model(raw)


def parse_model(content: bytes | str) -> ModelDefinition:
    """@brief Validate one model manifest in memory before loading a portable project.

    @param content UTF-8 JSON bytes or JSON text.
    @return Validated immutable geometry and controls.
    @throws ValueError Invalid JSON, geometry, controls, or unsupported version.
    """
    try:
        if len(content) > _MAX_BYTES:
            raise ValueError("3D model JSON exceeds the size limit.")
        raw = content.encode("utf-8") if isinstance(content, str) else content
        if len(raw) > _MAX_BYTES:
            raise ValueError("3D model JSON exceeds the size limit.")
        document = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_pairs)
    except (UnicodeError, RecursionError) as error:
        raise ValueError("Invalid 3D model JSON.") from error
    data = _object(document, {"version", "id", "name", "category", "description", "controls", "parts"},
                   {"driveTrackM", "walkStrideM"}, "3D model")
    if type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("Unsupported 3D model version.")
    controls = tuple(_parse_control(item) for item in _bounded_list(data["controls"], 32, "Controls"))
    control_ids = {item.id for item in controls}
    if len(control_ids) != len(controls):
        raise ValueError("Duplicate 3D model control.")
    remaining = [_MAX_PARTS]
    parts = tuple(_parse_part(item, control_ids, remaining, 0)
                  for item in _bounded_list(data["parts"], _MAX_PARTS, "Parts"))
    if not parts:
        raise ValueError("A 3D model needs at least one part.")
    drive_track = None
    if "driveTrackM" in data:
        if not {"leftMps", "rightMps"} <= control_ids:
            raise ValueError("Drive track metadata requires both leftMps and rightMps controls.")
        drive_track = _number(data["driveTrackM"], .01, 10, "Drive track")
    walk_stride = None
    if "walkStrideM" in data:
        if drive_track is not None:
            raise ValueError("A model must choose wheeled or walking mobility.")
        if not {"forwardSpeedMps", "turnRateDegS", "legStrideDeg"} <= control_ids:
            raise ValueError("Walking metadata requires forward speed, turn rate and leg stride controls.")
        walk_stride = _number(data["walkStrideM"], .01, 10, "Walking stride")
    return ModelDefinition(_identifier(data["id"], "model ID", _MODEL_ID),
                           _text(data["name"], "model name", 96),
                           _text(data["category"], "model category", 64),
                           _text(data["description"], "model description", 1024), controls, parts,
                           drive_track_m=drive_track, walk_stride_m=walk_stride)


@lru_cache(maxsize=1)
def _bundled_model_items() -> tuple[tuple[str, ModelDefinition], ...]:
    catalog = []
    for path in sorted(BUNDLED_MODEL_DIRECTORY.glob("*/model.json")):
        model = load_model(path)
        if model.id != path.parent.name:
            raise ValueError(f"Bundled 3D model directory does not match {model.id}.")
        catalog.append((model.id, model))
    if not catalog:
        raise ValueError("The bundled 3D model library is missing.")
    return tuple(catalog)


def bundled_models() -> dict[str, ModelDefinition]:
    """@brief Discover the standard 3D models shipped in per-object resource folders.

    @return An independent model map keyed by stable model ID.
    """
    return dict(_bundled_model_items())


def _pose_part(part, values, parent_offset, parent_rotation, seconds, result):
    offset, rotation = part.offset, part.rotation
    motion = part.motion
    if motion is not None:
        value = values[motion.control] * motion.factor
        if motion.mode == "linear":
            # A position control supplies an absolute displacement, independent of elapsed time.
            offset = _add(offset, _scale(value, motion.axis))
        elif motion.mode == "slide":
            distance = value * seconds
            coordinate = sum(a * b for a, b in zip(offset, motion.axis))
            wrapped = (coordinate + distance + motion.length / 2) % motion.length - motion.length / 2
            offset = _add(offset, _scale(wrapped - coordinate, motion.axis))
        elif value:
            angle = value * seconds if motion.mode == "spin" else value
            rotation = _compose(rotation, _axis_rotation(motion.axis, angle))
    world_offset = _add(parent_offset, _apply(parent_rotation, offset))
    world_rotation = _compose(parent_rotation, rotation)
    result.extend(Face(tuple(_add(world_offset, _apply(world_rotation, vertex)) for vertex in face.vertices), face.color)
                  for face in part.faces)
    for child in part.children:
        _pose_part(child, values, world_offset, world_rotation, seconds, result)


def model_faces(model: ModelDefinition, values: Mapping[str, float] | None = None, *,
                position: Vector = _ZERO, yaw: float = 0, seconds: float = 0) -> tuple[Face, ...]:
    """@brief Evaluate the model's independent joint and motion controls as world-space polygons.

    @param model Validated model definition.
    @param values Named control values. Missing inputs use defaults; known inputs are clamped.
    @param position Model origin in metres on right-handed X/Y horizontal axes and Z up.
    @param yaw Rotation about positive Z in degrees.
    @param seconds Simulation time for cyclic wheels and belts.
    @return Posed polygons with original face colors and no mutable shared geometry.
    """
    time = _number(seconds, 0, 1_000_000_000, "Simulation time")
    angle = _number(yaw, -1_000_000_000, 1_000_000_000, "Model yaw")
    origin = _vector(position, -1e12, 1e12, "Model position")
    supplied = values if values is not None else {}
    active = {}
    for control in model.controls:
        value = supplied.get(control.id, control.default)
        if type(value) not in (int, float) or (type(value) is float and not math.isfinite(value)):
            raise ValueError(f"{control.label} must be a finite number.")
        active[control.id] = float(max(control.minimum, min(control.maximum, value)))
    result = []
    rotation = _axis_rotation(_AXES[2], angle) if angle else _IDENTITY
    for part in model.parts:
        _pose_part(part, active, origin, rotation, time, result)
    return tuple(result)
