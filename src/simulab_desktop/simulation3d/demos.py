"""@brief Translate classroom camera and speech cues into transient 3D controls."""

from dataclasses import dataclass, field
from math import acos, atan2, degrees, hypot, isfinite, sqrt

from .project import ModelAsset, SceneProject


@dataclass(frozen=True, slots=True)
class DemoSpec:
    """@brief Catalog entry for a runnable 3D classroom scene."""

    identifier: str
    title: str
    model: str
    view_extent: tuple[float, float]


DEMOS = {
    spec.identifier: spec for spec in (
        DemoSpec("dog", "Dog robot demo", "puppy-robot", (2.1, 1.45)),
        DemoSpec("humanoid", "Humanoid robot demo", "humanoid", (1.7, 2.2)),
        DemoSpec("car", "Robot car demo", "two-wheel-car", (1.9, 1.5)),
    )
}


def create_demo_scene(spec: DemoSpec, library: dict[str, ModelAsset]) -> SceneProject:
    """@brief Create an editable scene with the bundled model and saved demo identity."""
    if spec.model not in library:
        raise ValueError(f"The model for {spec.title} is unavailable.")
    project, _ = SceneProject(spec.title, demo=spec.identifier).with_item(library[spec.model])
    return project


def _subtract(a, b):
    return tuple(value - origin for value, origin in zip(a, b, strict=True))


def _midpoint(a, b):
    return tuple((first + second) / 2 for first, second in zip(a, b, strict=True))


def _dot(a, b):
    return sum(first * second for first, second in zip(a, b, strict=True))


def _cross(a, b):
    x, y, z = a
    u, v, w = b
    return y * w - z * v, z * u - x * w, x * v - y * u


def _unit(vector):
    length = sqrt(_dot(vector, vector))
    return tuple(value / length for value in vector) if length > 1e-6 else None


def _limit(value, lower, upper):
    return min(upper, max(lower, value))


def _point(landmarks, number):
    if number >= len(landmarks):
        return None
    point = landmarks[number]
    values = (point.x, point.y, point.z)
    return values if point.visibility >= .55 and all(isfinite(value) for value in values) else None


def _joint_direction(proximal, distal, axes):
    direction = _unit(_subtract(distal, proximal))
    if direction is None:
        return None
    ahead, side, down = (_dot(direction, axis) for axis in axes)
    return degrees(atan2(ahead, down)), degrees(atan2(side, hypot(ahead, down)))


def humanoid_controls(landmarks) -> dict[str, float]:
    """@brief Convert visible MediaPipe world landmarks into supported humanoid joint angles.

    @param landmarks Pose landmarks in camera axes, including landmark visibility.
    @return Joint changes for the reliable limbs. An occluded limb keeps its previous pose.
    """
    left_shoulder, right_shoulder, left_hip, right_hip = (_point(landmarks, index) for index in (11, 12, 23, 24))
    if any(point is None for point in (left_shoulder, right_shoulder, left_hip, right_hip)):
        return {}
    shoulders = _midpoint(left_shoulder, right_shoulder)
    across = _unit(_subtract(left_shoulder, right_shoulder))
    down_guess = _unit(_subtract(_midpoint(left_hip, right_hip), shoulders))
    if across is None or down_guess is None:
        return {}
    ahead = _unit(_cross(down_guess, across))
    if ahead is None:
        return {}
    down = _cross(across, ahead)
    axes = ahead, across, down
    output = {}
    for side, shoulder, elbow, wrist, hip, knee, ankle in (
        ("left", 11, 13, 15, 23, 25, 27), ("right", 12, 14, 16, 24, 26, 28),
    ):
        for joint, hinge, root_id, middle_id, end_id in (
            ("Shoulder", "Elbow", shoulder, elbow, wrist), ("Hip", "Knee", hip, knee, ankle),
        ):
            root, middle, end = (_point(landmarks, index) for index in (root_id, middle_id, end_id))
            if root is None or middle is None:
                continue
            angles = _joint_direction(root, middle, axes)
            if angles is not None:
                output[f"{side}{joint}Deg"], output[f"{side}{joint}RollDeg"] = angles
            if end is not None:
                upper, lower = _unit(_subtract(middle, root)), _unit(_subtract(end, middle))
                if upper is not None and lower is not None:
                    output[f"{side}{hinge}Deg"] = degrees(acos(_limit(_dot(upper, lower), -1, 1)))
    nose, left_ear, right_ear = (_point(landmarks, index) for index in (0, 7, 8))
    if nose is not None and left_ear is not None and right_ear is not None:
        direction = _subtract(nose, _midpoint(left_ear, right_ear))
        frontal, horizontal, vertical = (_dot(direction, axis) for axis in axes)
        output["headYawDeg"] = degrees(atan2(horizontal, frontal))
        output["headPitchDeg"] = -degrees(atan2(vertical, hypot(frontal, horizontal)))
    return output


@dataclass(slots=True)
class _StableCue:
    current: str = ""
    candidate: str = ""
    since: float = 0.

    def observe(self, value: str, now: float, hold: float) -> None:
        if value != self.candidate:
            self.candidate, self.since = value, now
        if now - self.since >= hold:
            self.current = value


@dataclass(frozen=True, slots=True)
class DemoControls:
    """@brief Transient values and presentation updates for one scene frame."""

    values: dict[str, float] = field(default_factory=dict)
    status: str = ""
    bark: bool = False


_DRIVE = {
    "forward": (.50, .50), "reverse": (-.38, -.38),
    "left": (-.12, .12), "right": (.12, -.12), "stop": (0., 0.),
}


class DemoPlayback:
    """@brief Own one demo's bounded motion, pose filtering, and stale-input handling."""

    def __init__(self, spec: DemoSpec):
        self.spec = spec
        self.reset()

    def reset(self) -> None:
        """@brief Stop live motion and reset the example to its opening behavior."""
        self.vision_lost()
        self.voice_lost()
        self._pose = {}
        self._dog_state = "waiting"
        self._head_yaw = 0.
        self._manual_dog = False
        self._next_bark = 0.
        self._jaw_until = 0.

    def vision_lost(self) -> None:
        """@brief Drop all camera motion cues when its session ends."""
        self._cue = _StableCue()
        self._last_frame = float("-inf")
        self._last_pose = self._last_frame
        self._manual_dog = False

    def voice_lost(self) -> None:
        """@brief Clear a voice command when the recognition session ends."""
        self._voice, self._voice_until = "", 0.

    def observe_camera(self, frame, now: float) -> None:
        """@brief Consume only the observations needed by this demo from a camera frame."""
        self._last_frame = now
        if self.spec.identifier == "humanoid":
            updates = humanoid_controls(frame.pose_world)
            if updates:
                self._last_pose = now
            for key, value in updates.items():
                previous = self._pose.get(key, value)
                self._pose[key] = previous + (value - previous) * .38
        elif self.spec.identifier == "car":
            gesture = frame.gesture if frame.gesture in _DRIVE else ""
            self._cue.observe(gesture, now, .10 if gesture == "stop" else .18)
        else:
            self._manual_dog = False
            if frame.prop == "stick":
                cue = "threat" if frame.stick_raised else "lowered"
            else:
                cue = "treat" if frame.prop == "treat" else ""
            self._cue.observe(cue, now, .08 if cue == "threat" else .18)
            nose = _point(frame.pose, 0)
            if nose is not None:
                target = _limit((nose[0] - .5) * 85, -35, 35)
                self._head_yaw += (target - self._head_yaw) * .25

    def rehearse_dog_cue(self, cue: str) -> None:
        """@brief Apply an explicit rehearsal cue without opening any capture device."""
        if self.spec.identifier == "dog" and cue in {"treat", "threat", "lowered"}:
            self._manual_dog = True
            self._cue = _StableCue(cue, cue)

    def observe_voice(self, command: str, now: float) -> None:
        """@brief Give an offline car command a bounded driving interval."""
        if self.spec.identifier == "car" and command in _DRIVE:
            self._voice, self._voice_until = command, now + (1. if command == "stop" else 2.5)

    def controls(self, now: float, elapsed: float, progress: float = 0.) -> DemoControls:
        """@brief Resolve current demo controls for the scene clock and world displacement."""
        valid_camera = now - self._last_frame <= .55
        if self.spec.identifier == "humanoid":
            tracking = now - self._last_pose <= .55
            return DemoControls(self._pose.copy(), "Following your pose" if tracking else "Waiting for a pose")
        if self.spec.identifier == "car":
            from_voice = now < self._voice_until
            command = self._voice if from_voice else (self._cue.current if valid_camera else "")
            left, right = _DRIVE.get(command, _DRIVE["stop"])
            label = f"{'Voice' if from_voice else 'Hand'} · {command.title()}" if command else "Stopped"
            return DemoControls({"leftMps": left, "rightMps": right}, label)
        cue = self._cue.current if valid_camera or self._manual_dog else ""
        return self._dog_controls(cue, elapsed, progress, valid_camera or self._manual_dog)

    def _dog_controls(self, cue, elapsed, progress, tracking):
        previous = self._dog_state
        if cue == "threat":
            self._dog_state = "retreating"
        elif self._dog_state == "retreating":
            self._dog_state = "returning" if tracking else "waiting"
        elif cue == "treat":
            self._dog_state = "approaching"
        elif self._dog_state != "returning":
            self._dog_state = "waiting"

        speed, neck, tail = 0., -4., 8.
        label = "Waiting for a biscuit"
        if self._dog_state == "retreating":
            speed, neck, tail = -min(1.65, max(0., (progress + .92) * 4)), -20., -8.
            label = "Backing away from the raised stick"
            if previous != "retreating":
                self._next_bark = elapsed
        elif self._dog_state in {"returning", "approaching"}:
            returning = self._dog_state == "returning"
            goal, maximum = (.14, .48) if returning else (.82, .62)
            speed = min(maximum, max(0., (goal - progress) * 4))
            neck, tail = (0., 14.) if returning else (8., 28.)
            label = "Returning to wait" if returning else "Approaching the biscuit"
            if speed < .035:
                self._dog_state = "waiting"
                speed, label = 0., "Waiting for a biscuit" if returning else "Waiting beside the biscuit"
        if not tracking:
            speed = 0.
        if previous == "retreating" and self._dog_state != "retreating":
            self._next_bark = float("inf")
        bark = elapsed >= self._next_bark
        if bark:
            self._jaw_until = elapsed + .24
            self._next_bark = elapsed + .92 if self._dog_state == "retreating" else float("inf")
        return DemoControls({"forwardSpeedMps": speed, "neckPitchDeg": neck, "neckYawDeg": self._head_yaw,
                             "tailWagDeg": tail, "jawOpenDeg": 24. if elapsed < self._jaw_until else 0.},
                            label, bark)
