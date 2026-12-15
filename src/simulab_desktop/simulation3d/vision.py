"""@brief On-device camera input for the 3D demo controller."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from math import hypot
from pathlib import Path
from time import monotonic_ns
from typing import TYPE_CHECKING

from .face_access import FaceAccess, FaceObservation
from .vision_assets import prepared_vision_model
from .vision_gestures import RaisedHandGesture
from .vision_props import PROP_GUIDES as PROP_GUIDES, PropTracker

if TYPE_CHECKING:
    from numpy.typing import NDArray


@dataclass(frozen=True, slots=True)
class Landmark:
    """@brief One anatomical point, in normalized image coordinates or model world coordinates."""

    x: float
    y: float
    z: float = 0.
    visibility: float = 1.


@dataclass(frozen=True, slots=True)
class VisionFrame:
    """@brief A local RGB preview and the interpreted camera cues for a demo frame."""

    rgb: NDArray
    pose: tuple[Landmark, ...] = ()
    pose_world: tuple[Landmark, ...] = ()
    hand: tuple[Landmark, ...] = ()
    gesture: str | None = None
    prop: str | None = None
    stick_raised: bool = False
    prop_bounds: tuple[float, float, float, float] | None = None
    hand_threat: bool = False
    face: FaceObservation | None = None
    hands: tuple[tuple[Landmark, ...], ...] = ()


def _landmarks(points) -> tuple[Landmark, ...]:
    return tuple(Landmark(p.x, p.y, p.z, p.visibility if p.visibility is not None else 1.) for p in points)


def _distance(first: Landmark, second: Landmark) -> float:
    return hypot(first.x - second.x, first.y - second.y)


def _finger_extended(points, indices, wrist, palm_width) -> bool:
    base, joint, tip = (points[index] for index in indices)
    inward = (base.x - joint.x, base.y - joint.y)
    outward = (tip.x - joint.x, tip.y - joint.y)
    dot = inward[0] * outward[0] + inward[1] * outward[1]
    straight = dot < -.5 * hypot(*inward) * hypot(*outward)
    return straight and _distance(tip, wrist) > _distance(joint, wrist) + .13 * palm_width


def hand_command(points: Sequence[Landmark]) -> str | None:
    """@brief Map an open hand, fist, thumbs down, or pointing hand to a driving cue."""
    if len(points) != 21:
        return None
    wrist = points[0]
    palm_width = _distance(points[5], points[17])
    if palm_width < .025:
        return None
    fingers = tuple(_finger_extended(points, indices, wrist, palm_width)
                    for indices in ((5, 6, 8), (9, 10, 12), (13, 14, 16), (17, 18, 20)))
    if all(fingers):
        dx, dy = points[12].x - wrist.x, points[12].y - wrist.y
        if abs(dy) > max(abs(dx), palm_width * .55):
            return "forward" if dy < 0 else "reverse"
    elif not any(fingers):
        thumb, thumb_joint = points[4], points[3]
        if (thumb.y - thumb_joint.y > max(.3 * palm_width, abs(thumb.x - thumb_joint.x))
                and thumb.y - points[2].y > .65 * palm_width):
            return "reverse"
        return "stop"
    elif fingers == (True, False, False, False):
        base, tip = points[5], points[8]
        dx, dy = tip.x - base.x, tip.y - base.y
        if abs(dx) > max(palm_width * .65, abs(dy) * 1.2):
            return "right" if dx > 0 else "left"
    return None


class CameraTracker:
    """@brief Open one camera and infer the cues needed by a demo.

    @param cancelled Optional caller-owned stop check during device startup.
    Construct, open, read, calibrate, and close on the owning worker thread. Only
    an explicit face registration writes a cropped sample to local storage.
    """

    def __init__(self, mode: str, camera_index: int = 0, *, model_dir: Path,
                 capture_factory: Callable | None = None, cancelled: Callable[[], bool] | None = None):
        if mode not in ("dog", "humanoid", "car", "face", "stone"):
            raise ValueError(f"Unknown camera demo mode: {mode}.")
        if isinstance(camera_index, bool) or not isinstance(camera_index, int) or camera_index < 0:
            raise ValueError("Camera number must be a nonnegative integer.")
        self.mode = mode
        self.camera_index = camera_index
        self.model_dir = Path(model_dir)
        self._capture_factory = capture_factory
        self._cancelled = cancelled
        self._resources: ExitStack | None = None
        self._frame: VisionFrame | None = None
        self._unavailable_frames = 0
        self._timestamp = -1

    def _check_startup(self) -> None:
        if self._cancelled is not None and self._cancelled():
            raise RuntimeError("Camera startup was cancelled.")

    def __enter__(self) -> CameraTracker:
        if self._resources is not None:
            raise RuntimeError("This camera session is already open.")
        self._check_startup()
        try:
            import cv2
        except (ImportError, OSError) as error:
            raise RuntimeError("Camera demos need a working OpenCV installation.") from error
        try:
            with ExitStack() as resources:
                self._face_access = FaceAccess(self.model_dir.parent / "faces") if self.mode == "face" else None
                self._detector = self._open_landmarker(resources) if self._face_access is None else None
                self._check_startup()
                factory = self._capture_factory or cv2.VideoCapture
                capture = factory(self.camera_index)
                resources.callback(capture.release)
                self._check_startup()
                if not capture.isOpened():
                    raise OSError(f"Camera {self.camera_index} cannot be opened. Check camera access and the selected camera number.")
                capture.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                capture.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                self._props = None
                if self.mode == "dog":
                    import numpy as np

                    self._props = PropTracker(cv2, np)
                self._hand_gesture = RaisedHandGesture() if self.mode == "dog" else None
                self._cv2, self._capture = cv2, capture
                self._resources = resources.pop_all()
        except (ImportError, OSError, RuntimeError, ValueError, cv2.error) as error:
            raise RuntimeError(f"The {self.mode} camera session could not start. {error}") from error
        self._unavailable_frames = 0
        self._timestamp = -1
        return self

    def _open_landmarker(self, resources):
        import mediapipe as mp

        model = prepared_vision_model(self.model_dir, self.mode)
        vision = mp.tasks.vision
        options = dict(base_options=mp.tasks.BaseOptions(model_asset_path=str(model.resolve())),
                       running_mode=vision.RunningMode.VIDEO)
        if self.mode in {"car", "stone"}:
            hand_options = vision.HandLandmarkerOptions(**options, num_hands=2 if self.mode == "stone" else 1)
            detector = vision.HandLandmarker.create_from_options(hand_options)
        else:
            detector = vision.PoseLandmarker.create_from_options(vision.PoseLandmarkerOptions(**options))
        resources.callback(detector.close)
        self._mp = mp
        return detector

    def __exit__(self, *_exc) -> None:
        self.close()

    def close(self) -> None:
        """@brief Release the device and detector and discard the retained preview."""
        resources, self._resources = self._resources, None
        self._frame = None
        if resources is not None:
            self._props = self._hand_gesture = self._face_access = self._detector = self._capture = None
            resources.close()

    def read(self) -> VisionFrame | None:
        """@brief Process one frame. Isolated missing frames return `None` for a worker retry."""
        if self._resources is None:
            raise RuntimeError("Open a camera session before reading frames.")
        valid, image = self._capture.read()
        if not valid or image is None or not image.size:
            if self._face_access is not None:
                self._face_access.invalidate()
            self._unavailable_frames += 1
            if self._unavailable_frames >= 15:
                raise RuntimeError(f"Camera {self.camera_index} stopped returning frames.")
            return None
        self._unavailable_frames = 0
        height, width = image.shape[:2]
        if max(height, width) > 640:
            ratio = 640 / max(height, width)
            image = self._cv2.resize(image, (max(1, round(width * ratio)), max(1, round(height * ratio))),
                                     interpolation=self._cv2.INTER_AREA)
        rgb = self._cv2.cvtColor(image, self._cv2.COLOR_BGR2RGB)
        if self._face_access is not None:
            self._frame = VisionFrame(rgb, face=self._face_access.observe(image))
            return self._frame
        frame = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)
        self._timestamp = max(self._timestamp + 1, monotonic_ns() // 1_000_000)
        result = self._detector.detect_for_video(frame, self._timestamp)
        if self.mode == "car":
            hand = _landmarks(result.hand_landmarks[0]) if result.hand_landmarks else ()
            self._frame = VisionFrame(rgb, hand=hand, gesture=hand_command(hand))
        elif self.mode == "stone":
            self._frame = VisionFrame(rgb, hands=tuple(_landmarks(hand) for hand in result.hand_landmarks))
        else:
            pose = _landmarks(result.pose_landmarks[0]) if result.pose_landmarks else ()
            world = _landmarks(result.pose_world_landmarks[0]) if result.pose_world_landmarks else ()
            prop = self._props.observe(rgb, pose) if self._props is not None else None
            hand_threat = self._hand_gesture is not None and self._hand_gesture.observe(
                pose, self._timestamp / 1000., image_height_over_width=rgb.shape[0] / rgb.shape[1])
            self._frame = VisionFrame(rgb, pose=pose, pose_world=world,
                                      prop=prop.kind if prop else None,
                                      stick_raised=bool(prop and prop.raised),
                                      prop_bounds=prop.bounds if prop else None,
                                      hand_threat=hand_threat)
        return self._frame

    def calibrate(self, kind: str) -> None:
        """@brief Register an eligible face or learn a puppy cue from the current preview."""
        if self._resources is not None and self._face_access is not None and kind == "face":
            self._face_access.register()
            return
        if self._resources is None or self._props is None or self._frame is None:
            raise RuntimeError("Start the puppy camera and wait for a preview before calibration.")
        self._props.calibrate(kind, self._frame.rgb)
