"""@brief Provision pinned Google MediaPipe models in the writable application profile."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen

from ..core.local_files import write_atomic_bytes


@dataclass(frozen=True, slots=True)
class _Model:
    path: str
    size: int
    digest: str

    @property
    def filename(self) -> str:
        return self.path.rsplit("/", 1)[1]


# Version 1 downloads linked by the Google AI Edge Pose and Hand Landmarker guides.
_BASE_URL = "https://storage.googleapis.com/mediapipe-models/"
_POSE = _Model("pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task",
               5_777_746, "59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a")
_HAND = _Model("hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task",
               7_819_105, "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1")
_MODELS = {"dog": _POSE, "humanoid": _POSE, "car": _HAND, "stone": _HAND}


def _matches(data: bytes, model: _Model) -> bool:
    return len(data) == model.size and sha256(data).hexdigest() == model.digest


def _valid_file(path: Path, model: _Model) -> bool:
    try:
        with path.open("rb") as stream:
            return _matches(stream.read(model.size + 1), model)
    except OSError:
        return False


def prepared_vision_model(directory: Path, mode: str) -> Path:
    """@brief Resolve a validated installed task model without accessing the network."""
    model = _MODELS[mode]
    path = Path(directory) / model.filename
    if not _valid_file(path, model):
        raise RuntimeError(f"Camera model {model.filename} is missing or damaged. Prepare the camera models and try again.")
    return path


def prepare_vision_models(directory: Path, *, mode: str | None = None) -> tuple[Path, ...]:
    """@brief Download pinned public model files and publish only matching bytes.

    @param directory Caller-owned local model cache.
    @param mode An optional demo mode requesting just its needed model.
    @return Local paths. A verified model is reused without network access.
    """
    models = (_MODELS[mode],) if mode is not None else (_POSE, _HAND)
    paths = []
    for model in models:
        path = Path(directory) / model.filename
        if not _valid_file(path, model):
            try:
                with urlopen(_BASE_URL + model.path, timeout=20) as response:
                    data = response.read(model.size + 1)
                if not _matches(data, model):
                    raise ValueError("The download did not match the pinned model checksum.")
                write_atomic_bytes(path, data)
            except (OSError, ValueError) as error:
                raise RuntimeError(f"Could not prepare camera model {model.filename}. {error}") from error
        paths.append(path)
    return tuple(paths)
