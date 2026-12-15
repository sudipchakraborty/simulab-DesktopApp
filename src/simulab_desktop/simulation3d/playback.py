"""@brief Qt-free playback for transient wheeled and walking motion."""

from collections.abc import Mapping
from dataclasses import dataclass
from math import cos, degrees, isfinite, radians, remainder, sin, tau

from .models import Face, ModelDefinition, model_faces
from .project import SceneItem, SceneProject


@dataclass(frozen=True, slots=True)
class _DrivePose:
    x: float = 0.
    y: float = 0.
    heading: float = 0.
    travel: float = 0.

    def step(self, speed: float, turn_rate: float, dt: float):
        half_turn = turn_rate * dt / 2
        travel = speed * dt
        distance = travel
        if abs(half_turn) > 1e-8:
            distance *= sin(half_turn) / half_turn
        midpoint = self.heading + half_turn
        return _DrivePose(self.x + distance * cos(midpoint), self.y + distance * sin(midpoint),
                          remainder(self.heading + 2 * half_turn, tau), self.travel + travel)


def _telemetry_pose(values: Mapping[str, float] | None) -> _DrivePose | None:
    if values is None:
        return None
    x, y, heading = (values.get(name) for name in ("xM", "yM", "headingRad"))
    if all(type(value) in (int, float) and isfinite(value) for value in (x, y, heading)):
        return _DrivePose(x, y, remainder(heading, tau))
    return None


def _control_value(model: ModelDefinition, identifier: str, values: Mapping[str, float]) -> float:
    control = next(c for c in model.controls if c.id == identifier)
    value = values.get(identifier, control.default)
    if type(value) not in (int, float) or not isfinite(value):
        value = control.default
    return min(control.maximum, max(control.minimum, value))


class ScenePlayback:
    """@brief Track animated poses separately from saved scene placement."""

    def __init__(self):
        self._time = 0.
        self._poses: dict[str, _DrivePose] = {}

    def reset(self) -> None:
        """@brief Restore simulation time and discard all transient motion poses."""
        self._time = 0.
        self._poses.clear()

    def advance(self, project: SceneProject, seconds: float,
                external: Mapping[str, Mapping[str, float]] | None = None,
                linked: Mapping[str, Mapping[str, float]] | None = None) -> None:
        """@brief Advance mobile objects analytically and adopt measured schematic car poses.

        @param project Active scene and its model definitions.
        @param seconds Absolute elapsed simulation seconds. Rewinding resets transient motion.
        @param external Received control values indexed by scene object ID.
        @param linked Runtime telemetry indexed by scene object ID. A complete pose takes precedence.
        """
        if type(seconds) not in (int, float) or not isfinite(seconds) or seconds < 0:
            raise ValueError("Enter a finite, nonnegative simulation time.")
        if seconds < self._time:
            self.reset()
        dt, self._time = seconds - self._time, seconds
        assets = project.model_assets()
        external, linked = external or {}, linked or {}
        poses = {}
        for item in project.items:
            model = assets[item.model].definition
            track = model.drive_track_m
            if track is None and model.walk_stride_m is None:
                continue
            measured = _telemetry_pose(linked.get(item.id)) if track is not None else None
            if measured is not None:
                poses[item.id] = measured
                continue
            values = dict(item.values) | external.get(item.id, {}) | linked.get(item.id, {})
            if track is None:
                speed = _control_value(model, "forwardSpeedMps", values)
                turn_rate = radians(_control_value(model, "turnRateDegS", values))
            else:
                left = _control_value(model, "leftMps", values)
                right = _control_value(model, "rightMps", values)
                speed, turn_rate = (left + right) / 2, (right - left) / track
            pose = self._poses.get(item.id, _DrivePose())
            poses[item.id] = pose.step(speed, turn_rate, dt)
        self._poses = poses

    def pose(self, item: SceneItem, linked: Mapping[str, float] | None = None) -> tuple[tuple[float, float, float], float]:
        """@brief Return the display pose in world metres and degrees.

        @param item Model instance with its saved placement.
        @param linked Latest measured pose for that object, if available.
        @return World position and yaw. Saved placement is never mutated.
        """
        pose = _telemetry_pose(linked) or self._poses.get(item.id)
        if pose is None:
            return item.position, item.yaw
        x, y, z = item.position
        angle = radians(item.yaw)
        return (x + pose.x * cos(angle) - pose.y * sin(angle),
                y + pose.x * sin(angle) + pose.y * cos(angle), z), item.yaw + degrees(pose.heading)

    def travel(self, item: SceneItem) -> float:
        """@brief Return an object's signed travel along its simulated path in metres."""
        pose = self._poses.get(item.id)
        return pose.travel if pose is not None else 0.

    def faces(self, item: SceneItem, model: ModelDefinition, values: Mapping[str, float],
              linked: Mapping[str, float] | None = None, *, seconds: float | None = None) -> tuple[Face, ...]:
        """@brief Render the animated model at its saved or simulated placement.

        @param item Scene instance providing transform and identity.
        @param model Validated asset referenced by the scene instance.
        @param values Current resolved joint and motion controls.
        @param linked Latest measured pose for that object, if available.
        @param seconds Time from the linked schematic runtime, or the independent scene clock if omitted.
        @return World-space faces at the current playback time.
        """
        position, yaw = self.pose(item, linked if model.drive_track_m is not None else None)
        pose = self._poses.get(item.id)
        if pose is not None and model.walk_stride_m is not None:
            speed = _control_value(model, "forwardSpeedMps", values)
            if speed:
                phase = tau * remainder(pose.travel, model.walk_stride_m) / model.walk_stride_m
                stride = 28 * min(abs(speed) / .35, 1) * sin(phase)
                values = {**values, "legStrideDeg": stride}
        return model_faces(model, values, position=position, yaw=yaw, seconds=self._time if seconds is None else seconds)
