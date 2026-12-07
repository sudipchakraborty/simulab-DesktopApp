"""@brief Concurrent independent MCU firmware sessions with per-controller ownership."""

from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QTimer, Signal

from .runtime import RuntimeProcess


@dataclass(frozen=True)
class ControllerImage:
    """@brief In-memory image selected for a specific controller instance and target."""

    target: str
    image_format: str
    filename: str
    data: bytes


@dataclass
class _Execution:
    runtime: RuntimeProcess
    label: str
    component_ids: frozenset[str]
    state: str = "loading"
    snapshot: dict = field(default_factory=dict)
    projection: dict = field(default_factory=dict)


class ControllerRuntimeGroup(QObject):
    """@brief Run genuine engines on explicitly partitioned circuits and merge their views.
    @param parent Owning Qt host.
    """

    changed = Signal()
    reported = Signal(str)
    # Each payload is one drained frame from the named, current controller execution.
    bus_frame = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._images: dict[str, ControllerImage] = {}
        self._executions: dict[str, _Execution] = {}
        self._start_pending = False
        self._refresh = QTimer(self)
        self._refresh.setSingleShot(True)
        self._refresh.setInterval(33)
        self._refresh.timeout.connect(self.changed.emit)

    def image(self, controller_id: str) -> ControllerImage | None:
        """@brief Return the image owned by this controller, if assigned."""
        return self._images.get(controller_id)

    def remember(self, controller_id: str, image: ControllerImage) -> None:
        """@brief Retain a validated in-memory assignment independently of its engine."""
        self._images[controller_id] = image

    def labels(self) -> dict[str, str]:
        """@brief Return assigned filenames keyed by stable controller ID."""
        return {identity: image.filename for identity, image in self._images.items()}

    def states(self) -> dict[str, str]:
        """@brief Return the recorded per-engine lifecycle states."""
        return {identity: execution.state for identity, execution in self._executions.items()}

    def _schedule_refresh(self):
        if not self._refresh.isActive():
            self._refresh.start()

    def prepare(self, controller_id: str, label: str, project: dict, component_ids: frozenset[str],
                speed: str, *, replace=False) -> None:
        """@brief Load a controller's assignment in its dedicated engine.
        @param controller_id Stable ID of the controller whose image is already assigned.
        @param label User-facing controller label for diagnostics.
        @param project Target-checked engine circuit containing exactly this controller.
        @param component_ids Original schematic members, before generated engine branches.
        @param speed Execution pacing to apply after loading.
        @param replace Recreate an execution even when one is already loaded.
        """
        if not replace and controller_id in self._executions:
            return
        image = self._images[controller_id]
        if image.image_format == "hex":
            image.data.decode("ascii")
        self._close_execution(controller_id)
        runtime = RuntimeProcess(parent=self, report_command_errors=False)
        execution = _Execution(runtime, label, component_ids)
        self._executions[controller_id] = execution
        runtime.message.connect(lambda reply: self._message(controller_id, execution, reply))
        runtime.failed.connect(lambda error: self._failed(controller_id, execution, error))
        runtime.load_image(project, image.target, image.data, image_format=image.image_format)
        if execution.state != "error":
            runtime.send("speed", mode=speed)
        self._schedule_refresh()

    def _message(self, controller_id, execution, reply):
        if self._executions.get(controller_id) is not execution:
            return
        kind = reply.get("type")
        if kind == "error":
            if execution.state == "loading" or reply.get("id") == 0:
                self._failed(controller_id, execution, reply.get("message", "Execution failed."))
            else:
                self.reported.emit(f"{execution.label}: {reply.get('message', 'Engine request rejected.')}")
            return
        if kind == "instrument-error":
            self.reported.emit(f"{execution.label}: {reply.get('message', 'Instrument request rejected.')}")
        if kind != "snapshot":
            return
        execution.snapshot = reply.get("snapshot", {})
        execution.state = execution.snapshot.get("state", "ready")
        execution.projection = reply.get("projection", {})
        if "busMonitor" in execution.projection:
            self.bus_frame.emit(controller_id, execution.projection)
        self._schedule_refresh()
        self._start_ready()

    def _failed(self, controller_id, execution, error):
        if self._executions.get(controller_id) is execution:
            execution.state = "error"
            self._start_pending = False
            execution.projection = {}
            self.reported.emit(f"{execution.label}: {error}")
            self._schedule_refresh()

    def start(self) -> None:
        """@brief Start or resume the group after all assigned images load successfully."""
        self._start_pending = True
        self._start_ready()

    def _start_ready(self):
        if not self._start_pending:
            return
        states = set(self.states().values())
        if "error" in states or not states:
            self._start_pending = False
            return
        if "loading" in states:
            return
        self._start_pending = False
        for execution in self._executions.values():
            if execution.state in {"ready", "stopped", "paused"}:
                execution.runtime.send("resume" if execution.state == "paused" else "start")

    def command(self, command: str, **payload) -> None:
        """@brief Broadcast speed or lifecycle changes to compatible live sessions."""
        if command in {"pause", "stop", "reset"}:
            self._start_pending = False
        for execution in self._executions.values():
            if execution.state == "error" or (command == "pause" and execution.state != "running"):
                continue
            execution.runtime.send(command, **payload)

    def send_to_component(self, command: str, component_id: str, **payload) -> bool:
        """@brief Send the instrument or device action only to its owning engine."""
        for execution in self._executions.values():
            if execution.state in {"ready", "running", "paused", "stopped"} and component_id in execution.component_ids:
                execution.runtime.send(command, componentId=component_id, **payload)
                return True
        return False

    def gpio_by_controller(self) -> dict[str, dict]:
        """@brief Return current genuine GPIO values for each execution separately."""
        return {identity: execution.snapshot.get("gpio", {}) for identity, execution in self._executions.items()
                if execution.state != "error"}

    def latest_time(self) -> float:
        """@brief Return the greatest current emulated time across the independent clocks."""
        return max((execution.snapshot.get("timeMicros", 0) for execution in self._executions.values()), default=0)

    def projection(self) -> dict:
        """@brief Merge component-indexed values without mixing controller-local GPIO or time."""
        result = {key: {} for key in ("ledStates", "pinStates", "components", "instruments")}
        for execution in self._executions.values():
            if execution.state in {"error", "stopped"}:
                continue
            for field, values in result.items():
                values.update((identity, value) for identity, value in execution.projection.get(field, {}).items()
                              if identity in execution.component_ids)
        return result

    def _close_execution(self, controller_id):
        execution = self._executions.pop(controller_id, None)
        if execution is not None:
            execution.runtime.invalidate()
            execution.runtime.deleteLater()

    def invalidate(self, retain_targets: dict[str, str] | None = None) -> None:
        """@brief Stop stale sessions and optionally retain same-instance, same-target images.
        @param retain_targets Controller IDs and targets still present after a circuit edit.
        """
        self._refresh.stop()
        self._start_pending = False
        for controller_id in tuple(self._executions):
            self._close_execution(controller_id)
        available = retain_targets or {}
        self._images = {identity: image for identity, image in self._images.items()
                        if available.get(identity) == image.target}
