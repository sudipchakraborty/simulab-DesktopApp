"""@brief Translate classroom camera and speech cues into transient 3D controls."""

from dataclasses import dataclass, field
from math import acos, atan2, cos, degrees, hypot, isfinite, radians, sin, sqrt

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
        DemoSpec("face-gate", "Face-operated gate", "face-gate", (6.2, 2.8)),
        DemoSpec("stone-gate", "chiching Fak", "stone-gate", (10.8, 5.8)),
        DemoSpec("gate-surveillance", "Gate surveillance camera", "gate-surveillance", (12., 8.5)),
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


def _elbow_swivel(lower, axes, shoulder_pitch, shoulder_roll):
    ahead, side, down = (_dot(lower, axis) for axis in axes)
    pitch, roll = radians(shoulder_pitch), radians(shoulder_roll)
    # Undo the rig's shoulder rotations to recover the bend plane around the upper arm.
    local_x = cos(pitch) * ahead - sin(pitch) * down
    level_z = -sin(pitch) * ahead - cos(pitch) * down
    local_y = cos(roll) * side + sin(roll) * level_z
    if hypot(local_x, local_y) > .08:
        return degrees(atan2(local_y, local_x))
    return None


def _wrap_angle(angle):
    return (angle + 180.) % 360. - 180.


def humanoid_controls(landmarks) -> dict[str, float]:
    """@brief Convert visible MediaPipe world landmarks into supported humanoid joint angles.

    @param landmarks Pose landmarks in camera axes, including landmark visibility.
    @return Joint changes for the reliable limbs. An occluded limb keeps its previous pose.
    """
    left_shoulder, right_shoulder, left_hip, right_hip = (_point(landmarks, index) for index in (11, 12, 23, 24))
    if left_shoulder is None or right_shoulder is None:
        return {}
    across = _unit(_subtract(left_shoulder, right_shoulder))
    if across is None:
        return {}
    camera_down = (0., 1., 0.)
    if left_hip is not None and right_hip is not None:
        down_guess = _subtract(_midpoint(left_hip, right_hip), _midpoint(left_shoulder, right_shoulder))
    else:
        # A chest-up camera view can still drive the head and arms.
        down_guess = camera_down
    ahead = _unit(_cross(down_guess, across)) or _unit(_cross(camera_down, across))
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
                    if joint == "Shoulder" and angles is not None:
                        swivel = _elbow_swivel(lower, axes, *angles)
                        if swivel is not None:
                            output[f"{side}ElbowSwivelDeg"] = swivel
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


class PuppyPlayback:
    """@brief Drive one puppy's transient bark, pose, and reactions to live cues."""

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        """@brief Reset motion and allow barking on the next scene run."""
        self.vision_lost()
        self._state = "waiting"
        self._head_yaw = self._retreat_goal = self._next_bark = self._jaw_until = 0.
        self._quiet = False

    def silence(self) -> None:
        """@brief Close the jaw and suppress all further barks until reset."""
        self._quiet = True
        self._jaw_until = 0.

    def vision_lost(self) -> None:
        """@brief Clear live cues without interrupting a retreat already underway."""
        self._cue = _StableCue()
        self._last_frame = float("-inf")
        self._manual = False

    def observe_camera(self, frame, now: float) -> None:
        """@brief Consume a camera observation and timestamp in monotonic seconds."""
        self._last_frame = now
        self._manual = False
        if frame.prop == "stick" and frame.stick_raised:
            cue = "threat"
        elif getattr(frame, "hand_threat", False):
            cue = "hand"
        else:
            cue = {"stick": "lowered", "treat": "treat"}.get(frame.prop, "")
        hold = {"hand": 0., "threat": .08}.get(cue, .18)
        self._cue.observe(cue, now, hold)
        nose = _point(frame.pose, 0)
        if nose is not None:
            target = _limit((nose[0] - .5) * 85, -35, 35)
            self._head_yaw += (target - self._head_yaw) * .25

    def rehearse(self, cue: str) -> None:
        """@brief Apply a rehearsal cue without opening a capture device."""
        if cue in {"treat", "threat", "lowered", "hand"}:
            self._manual = True
            self._cue = _StableCue(cue, cue)

    def controls(self, now: float, elapsed: float, progress: float = 0., *, baseline=None) -> DemoControls:
        """@brief Resolve motion and pulse the jaw with each audible bark.

        @param now Monotonic timestamp for camera cue expiry.
        @param elapsed Current scene time in seconds.
        @param progress Signed distance travelled from the saved placement, in metres.
        @param baseline Optional existing controls to use when a placed puppy is idle.
        @return Joint and motion controls, current status, and whether to play a bark.
        """
        tracking = now - self._last_frame <= .55 or self._manual
        cue = self._cue.current if tracking else ""
        previous = self._state
        if cue == "hand":
            if previous != "hand-retreat":
                self._retreat_goal = progress - .92
            self._state = "hand-retreat"
        elif cue == "threat":
            self._state = "retreating"
        elif cue == "treat":
            self._state = "approaching"
        elif previous == "retreating":
            self._state = "returning" if tracking else "waiting"
        elif previous not in {"returning", "hand-retreat"}:
            self._state = "waiting"

        saved = baseline if baseline is not None else {}
        speed, neck, tail = saved.get("forwardSpeedMps", 0.), saved.get("neckPitchDeg", -4.), saved.get("tailWagDeg", 8.)
        label = "Waiting for a biscuit" if baseline is None else "Barking"
        if self._quiet:
            label = "Barking stopped"
        if self._state in {"retreating", "hand-retreat"}:
            hand = self._state == "hand-retreat"
            goal = self._retreat_goal if hand else -.92
            speed, neck, tail = -min(1.65, max(0., (progress - goal) * 4)), -20., -8.
            label = "Backing away from the raised hand" if hand else "Backing away from the raised stick"
            if hand and speed > -.035:
                speed, label = 0., "Keeping away from the raised hand"
            if previous != self._state:
                self._next_bark = elapsed
        elif self._state in {"returning", "approaching"}:
            returning = self._state == "returning"
            goal, maximum = (.14, .48) if returning else (.82, .62)
            speed = min(maximum, max(0., (goal - progress) * 4)) if tracking else 0.
            neck, tail = (0., 14.) if returning else (8., 28.)
            label = "Returning to wait" if returning else "Approaching the biscuit"
            if speed < .035:
                self._state = "waiting"
                speed, label = 0., "Waiting for a biscuit" if returning else "Waiting beside the biscuit"

        bark = not self._quiet and elapsed >= self._next_bark
        if bark:
            self._jaw_until = elapsed + .26
            self._next_bark = elapsed + (.92 if self._state == "retreating" else 1.65)
        jaw = 0. if self._quiet else 24. if elapsed < self._jaw_until else saved.get("jawOpenDeg", 0.)
        values = {"forwardSpeedMps": speed, "neckPitchDeg": neck, "tailWagDeg": tail, "jawOpenDeg": jaw,
                  "neckYawDeg": self._head_yaw if tracking else saved.get("neckYawDeg", self._head_yaw)}
        if self._state != "waiting" and baseline is not None:
            values["turnRateDegS"] = 0.
        return DemoControls(values, label, bark)


class DemoPlayback:
    """@brief Own one demo's bounded motion, pose filtering, and stale-input handling."""

    def __init__(self, spec: DemoSpec):
        self.spec = spec
        self._puppy = PuppyPlayback() if spec.identifier == "dog" else None
        self.reset()

    def reset(self) -> None:
        """@brief Stop live motion and reset the example to its opening behavior."""
        self.vision_lost()
        self.voice_lost()
        self._pose = {}
        if self._puppy is not None:
            self._puppy.reset()

    def vision_lost(self) -> None:
        """@brief Drop all camera motion cues when its session ends."""
        self._cue = _StableCue()
        self._last_frame = float("-inf")
        self._last_pose = self._last_frame
        if self._puppy is not None:
            self._puppy.vision_lost()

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
                if key.endswith(("ShoulderDeg", "ElbowSwivelDeg")):
                    self._pose[key] = _wrap_angle(previous + _wrap_angle(value - previous) * .38)
                else:
                    self._pose[key] = previous + (value - previous) * .38
        elif self.spec.identifier == "car":
            gesture = frame.gesture if frame.gesture in _DRIVE else ""
            self._cue.observe(gesture, now, .10 if gesture == "stop" else .18)
        elif self._puppy is not None:
            self._puppy.observe_camera(frame, now)

    def rehearse_dog_cue(self, cue: str) -> None:
        """@brief Apply an explicit rehearsal cue without opening any capture device."""
        if self._puppy is not None:
            self._puppy.rehearse(cue)

    def observe_voice(self, command: str, now: float) -> None:
        """@brief Apply a voice command to the active example."""
        if self.spec.identifier == "car" and command in _DRIVE:
            self._voice, self._voice_until = command, now + (1. if command == "stop" else 2.5)
        elif self._puppy is not None and command == "stop":
            self._puppy.silence()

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
        return self._puppy.controls(now, elapsed, progress)
