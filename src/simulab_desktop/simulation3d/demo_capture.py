"""@brief Cancellable, latest-frame camera worker for interactive 3D examples."""

from dataclasses import dataclass
from importlib.util import find_spec
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread
from time import monotonic

from .vision import CameraTracker, VisionFrame
from .vision_assets import prepare_vision_models, prepared_vision_model


@dataclass(frozen=True, slots=True)
class CameraUpdate:
    """@brief A received frame or a camera/calibration status update."""

    kind: str
    text: str = ""
    frame: VisionFrame | None = None
    time: float = 0.


class DemoCamera:
    """@brief Own the capture device on one worker and expose bounded state to the UI."""

    def __init__(self, mode, camera_index, model_dir, *, tracker_factory=CameraTracker):
        self._stop = Event()
        options = {"cancelled": self._stop.is_set} if tracker_factory is CameraTracker else {}
        self._create_tracker = lambda: tracker_factory(mode, camera_index, model_dir=model_dir, **options)
        self._prepare = (mode, model_dir) if tracker_factory is CameraTracker else None
        self._lock = Lock()
        self._latest = None
        self._updates = []
        self._requests = Queue(maxsize=1)
        self._thread = Thread(target=self._run, name="SimuLab 3D camera", daemon=True)

    @property
    def is_running(self) -> bool:
        """@brief Report device ownership until the worker has released its camera."""
        return self._thread.is_alive()

    def start(self) -> None:
        """@brief Start capture after the learner has enabled it."""
        self._thread.start()

    def stop(self) -> None:
        """@brief Discard pending frames and release capture on the owning worker."""
        self._stop.set()
        with self._lock:
            self._latest = None
            self._updates.clear()

    def calibrate(self, kind: str) -> bool:
        """@brief Request one calibration from the worker's latest frame."""
        try:
            self._requests.put_nowait(kind)
        except Full:
            return False
        return True

    def poll(self) -> tuple[CameraUpdate, ...]:
        """@brief Drain status events and only the most recent preview frame."""
        with self._lock:
            updates = tuple(self._updates)
            if self._latest is not None:
                updates += (self._latest,)
            self._latest = None
            self._updates.clear()
        return updates

    def _send(self, update: CameraUpdate) -> None:
        with self._lock:
            if self._stop.is_set():
                return
            if update.kind == "frame":
                self._latest = update
            else:
                self._updates.append(update)

    def _run(self) -> None:
        if self._stop.is_set():
            return
        try:
            if self._prepare is not None:
                self._prepare_models(*self._prepare)
            if self._stop.is_set():
                return
            with self._create_tracker() as tracker:
                while not self._stop.is_set():
                    began = monotonic()
                    self._calibrate(tracker)
                    if (frame := tracker.read()) is not None:
                        self._send(CameraUpdate("frame", frame=frame, time=monotonic()))
                    self._stop.wait(max(0., .055 - (monotonic() - began)))
        except Exception as error:
            self._send(CameraUpdate("error", str(error) or type(error).__name__))

    def _prepare_models(self, mode, model_dir):
        if find_spec("cv2") is None or (mode != "face" and find_spec("mediapipe") is None):
            raise RuntimeError("Install camera support with Setup.ps1 -Live3D, then reopen SimuLab.")
        if mode == "face":
            return
        try:
            prepared_vision_model(model_dir, mode)
        except RuntimeError:
            self._send(CameraUpdate("preparing", "Downloading the camera model for this example…"))
            prepare_vision_models(model_dir, mode=mode)

    def _calibrate(self, tracker) -> None:
        try:
            kind = self._requests.get_nowait()
        except Empty:
            return
        try:
            tracker.calibrate(kind)
        except (OSError, ValueError, RuntimeError) as error:
            self._send(CameraUpdate("calibration-error", str(error)))
        else:
            label = {"background": "Background reference captured", "treat": "Biscuit learned",
                     "stick": "Stick learned", "face": "Face registered. Sample saved in the faces folder."}
            self._send(CameraUpdate("calibrated", label[kind]))
