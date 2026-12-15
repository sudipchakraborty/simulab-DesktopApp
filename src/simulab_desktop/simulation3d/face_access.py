"""@brief Local camera-face enrollment and matching for a simulated gate."""

from collections.abc import Callable
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from time import monotonic
from uuid import uuid4

from ..core.local_files import file_write_lock, write_atomic_bytes
from ..paths import resource_path


_ALIGNED_SIZE = (112, 112)
_MODEL_FILE_NAMES = ("face_detection_yunet_2023mar.onnx", "face_recognition_sface_2021dec_int8.onnx")
_MAX_REFERENCES = 32
_MAX_SAMPLE_BYTES = 100_000
_MAX_REGISTRATION_AGE = .75


@dataclass(frozen=True, slots=True)
class FaceObservation:
    """@brief Frame-local face count, preview bounds, and enrollment or match readiness."""

    bounds: tuple[int, int, int, int] | None = None
    matched: bool = False
    face_count: int = 0
    registered_count: int = 0
    registerable: bool = False


class _OpenCvFaces:
    def __init__(self):
        try:
            import cv2
            import numpy as np
        except (ImportError, OSError) as error:
            raise RuntimeError("Install camera support with Setup.ps1 -Live3D, then reopen SimuLab.") from error
        self._cv2, self._np = cv2, np
        camera_models = resource_path("simulation3d", "face-models")
        detector_path, recognizer_path = (str(camera_models / filename) for filename in _MODEL_FILE_NAMES)
        try:
            self._detector = cv2.FaceDetectorYN.create(detector_path, "", (320, 320), .83, .3)
            self._recognizer = cv2.FaceRecognizerSF.create(recognizer_path, "")
        except (AttributeError, cv2.error) as error:
            raise RuntimeError("Could not load the bundled OpenCV face models. Reinstall SimuLab's camera support.") from error

    def locate(self, bgr):
        height, width = bgr.shape[:2]
        self._detector.setInputSize((width, height))
        _, faces = self._detector.detect(bgr)
        count = 0 if faces is None else len(faces)
        if count != 1:
            return count, None, None
        face = faces[0]
        x, y, face_width, face_height = (round(float(value)) for value in face[:4])
        left, top = max(0, x), max(0, y)
        right, bottom = min(x + face_width, width), min(y + face_height, height)
        bounds = (left, top, max(0, right - left), max(0, bottom - top))
        if min(bounds[2:]) < 56 or bounds[2] < .8 * face_width or bounds[3] < .8 * face_height:
            return count, bounds, None
        return count, bounds, self._recognizer.alignCrop(bgr, face)

    def feature(self, image):
        feature = self._recognizer.feature(image).flatten()
        length = self._np.linalg.norm(feature)
        if not isfinite(length) or length <= 1e-8:
            raise ValueError("The detected face did not produce a usable match sample.")
        return feature / length

    def similarity(self, first, second):
        return float(self._np.dot(first, second))

    def encode(self, aligned) -> bytes:
        ready, encoded = self._cv2.imencode(".png", aligned)
        if not ready:
            raise RuntimeError("The face image could not be encoded.")
        return encoded.tobytes()

    def decode(self, encoded: bytes):
        if (encoded[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
                or (int.from_bytes(encoded[16:20]), int.from_bytes(encoded[20:24])) != _ALIGNED_SIZE):
            return None
        try:
            return self._cv2.imdecode(self._np.frombuffer(encoded, dtype=self._np.uint8), self._cv2.IMREAD_COLOR)
        except self._cv2.error:
            return None


class FaceAccess:
    """@brief Track one visible face and match it against enrolled, locally stored crops.

    @param face_directory App-owned local folder for explicitly registered face PNGs.
    @param threshold Minimum cosine similarity accepted by this classroom demo.
    @param clock Monotonic seconds used to expire old camera observations.
    @param backend Optional detector and embedding provider for local test inputs.

    Keep a single owner for each instance. This visual match does not check liveness.
    """

    def __init__(self, face_directory: Path, *, threshold: float = .45, clock: Callable[[], float] = monotonic,
                 backend=None):
        if not 0. < threshold <= 1.:
            raise ValueError("Enter a face match threshold between zero and one.")
        self._directory = Path(face_directory)
        self._threshold = threshold
        self._clock = clock
        self._backend = backend if backend is not None else _OpenCvFaces()
        self._references = self._load_references()
        self._latest = None

    def _load_references(self):
        references = {}
        for path in sorted(self._directory.glob("face-*.png"))[:_MAX_REFERENCES]:
            try:
                with path.open("rb") as stream:
                    data = stream.read(_MAX_SAMPLE_BYTES + 1)
                if len(data) <= _MAX_SAMPLE_BYTES and (image := self._backend.decode(data)) is not None:
                    references[path] = self._backend.feature(image)
            except (OSError, ValueError):
                continue
        return references

    def invalidate(self) -> None:
        """@brief Drop the pending registration after a missing or interrupted frame."""
        self._latest = None

    def observe(self, bgr) -> FaceObservation:
        """@brief Detect and optionally match exactly one face from an OpenCV camera frame.

        @param bgr BGR image from the local camera.
        @return Observation for the gate playback and camera preview.
        """
        self.invalidate()
        count, bounds, aligned = self._backend.locate(bgr)
        if count != 1 or aligned is None:
            return FaceObservation(bounds=bounds, face_count=count, registered_count=len(self._references))
        try:
            feature = self._backend.feature(aligned)
        except ValueError:
            return FaceObservation(bounds=bounds, face_count=count, registered_count=len(self._references))
        self._latest = aligned, feature, self._clock()
        matched = any(self._backend.similarity(feature, reference) >= self._threshold
                      for reference in self._references.values())
        return FaceObservation(bounds, matched, count, len(self._references), True)

    def register(self) -> Path:
        """@brief Save the latest fresh, unambiguous aligned face as a local PNG.

        @return Destination of the newly registered image.
        """
        if self._latest is None or self._clock() - self._latest[2] > _MAX_REGISTRATION_AGE:
            raise ValueError("Show one face fully in the live camera preview, then register it again.")
        image, feature, _ = self._latest
        self._directory.mkdir(parents=True, exist_ok=True)
        anchor = self._directory / "registration"
        with file_write_lock(anchor, namespace="face", conflict_message="Another face is being registered. Try again."):
            if sum(1 for _ in self._directory.glob("face-*.png")) >= _MAX_REFERENCES:
                raise ValueError(f"The face folder already contains {_MAX_REFERENCES} samples.")
            path = self._directory / f"face-{uuid4().hex}.png"
            write_atomic_bytes(path, self._backend.encode(image))
        self._references[path] = feature
        return path
