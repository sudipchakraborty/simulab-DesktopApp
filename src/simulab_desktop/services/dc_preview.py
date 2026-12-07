"""@brief Latest-only asynchronous access to the standalone DC solver."""

from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Signal

from .runtime import RuntimeProcess


class DcPreview(QObject):
    """@brief Solve circuit snapshots through an independent, lazily started runtime.

    @param parent Qt owner.
    @param runtime Optional dedicated transport implementing send, close, message and failed.
    """

    updated = Signal(dict)
    failed = Signal(str)

    def __init__(self, parent=None, *, runtime: RuntimeProcess | None = None):
        super().__init__(parent)
        self._runtime = None
        self._generation = 0
        self._queued: tuple[int, dict] | None = None
        self._inflight: tuple[int, int | None] | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._send_latest)
        if runtime is not None:
            self._attach(runtime)

    def solve(self, project: dict):
        """@brief Queue the latest circuit, including its current switch positions.
        @param project Detached engine projection provided by the circuit host.
        """
        self._generation += 1
        self._queued = self._generation, project
        self._schedule()

    def clear(self):
        """@brief Invalidate pending results while keeping the worker reusable."""
        self._generation += 1
        self._queued = None
        self._timer.stop()

    def close(self):
        """@brief Discard pending results and release the owned worker process."""
        self.clear()
        self._inflight = None
        if self._runtime is not None:
            self._runtime.close()

    def _attach(self, runtime):
        self._runtime = runtime
        runtime.message.connect(self._on_message)
        runtime.failed.connect(self._on_transport_failure)

    def _schedule(self):
        if self._inflight is None and self._queued is not None:
            self._timer.start()

    def _send_latest(self):
        if self._queued is None or self._inflight is not None:
            return
        generation, project = self._queued
        self._queued = None
        if self._runtime is None:
            self._attach(RuntimeProcess(parent=self, report_command_errors=False))
        self._inflight = generation, None
        request = self._runtime.send("solve-dc", project=project)
        if self._inflight == (generation, None):
            self._inflight = generation, request

    def _on_message(self, reply):
        kind = reply.get("type")
        if kind not in {"dc-snapshot", "error"} or self._inflight is None:
            return
        generation, request = self._inflight
        if request is None or request != reply.get("id"):
            return
        self._inflight = None
        self._schedule()
        if generation != self._generation:
            return
        projection = reply.get("projection")
        if kind == "error":
            self.failed.emit(str(reply.get("message", "Could not solve the DC circuit.")))
        elif isinstance(projection, dict):
            self.updated.emit(projection)
        else:
            self.failed.emit("DC runtime returned an invalid projection.")

    def _on_transport_failure(self, message):
        affected = self._queued is not None or (
            self._inflight is not None and self._inflight[0] == self._generation
        )
        self._queued = None
        self._inflight = None
        self._timer.stop()
        if affected:
            self.failed.emit(message)
