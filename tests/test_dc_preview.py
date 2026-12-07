"""Exercise latest-only DC solves without relying on worker speed."""

from PySide6.QtCore import QObject, Signal

from simulab_desktop.services.dc_preview import DcPreview


class PreviewTransport(QObject):
    message = Signal(dict)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.commands = []
        self.closed = False
        self.fail_on_send = False

    def send(self, command, *, project):
        self.commands.append((command, project))
        if self.fail_on_send:
            self.failed.emit("Worker could not start.")
        return len(self.commands)

    def close(self):
        self.closed = True

    def reply(self, request, lit):
        self.message.emit({"type": "dc-snapshot", "id": request, "projection": {"ledStates": {"led": lit}}})


def test_preview_coalesces_mouse_input_and_ignores_stale_results(qtbot):
    transport = PreviewTransport()
    preview = DcPreview(runtime=transport)
    observed = []
    preview.updated.connect(observed.append)

    preview.solve({"pressed": False})
    qtbot.waitUntil(lambda: len(transport.commands) == 1)
    preview.solve({"pressed": True})
    preview.solve({"pressed": False})
    assert len(transport.commands) == 1
    transport.reply(1, True)
    qtbot.waitUntil(lambda: len(transport.commands) == 2)
    assert transport.commands == [("solve-dc", {"pressed": False})] * 2
    assert observed == []

    transport.reply(2, False)
    assert observed == [{"ledStates": {"led": False}}]
    preview.close()
    assert transport.closed


def test_clear_discards_a_stale_command_error_without_restarting_worker(qtbot):
    transport = PreviewTransport()
    preview = DcPreview(runtime=transport)
    errors = []
    preview.failed.connect(errors.append)

    preview.solve({"old": True})
    qtbot.waitUntil(lambda: len(transport.commands) == 1)
    preview.clear()
    preview.solve({"old": False})
    transport.message.emit({"type": "error", "id": 1, "message": "Stale solve failed."})
    qtbot.waitUntil(lambda: len(transport.commands) == 2)
    assert not transport.closed and errors == []

    transport.message.emit({"type": "error", "id": 2, "message": "Current solve failed."})
    assert errors == ["Current solve failed."]


def test_preview_recovers_after_worker_start_failure(qtbot):
    transport = PreviewTransport()
    transport.fail_on_send = True
    preview = DcPreview(runtime=transport)
    errors = []
    preview.failed.connect(errors.append)

    preview.solve({})
    qtbot.waitUntil(lambda: bool(errors))
    assert errors == ["Worker could not start."]

    transport.fail_on_send = False
    preview.solve({})
    qtbot.waitUntil(lambda: len(transport.commands) == 2)
    observed = []
    preview.updated.connect(observed.append)
    transport.reply(2, False)
    assert observed == [{"ledStates": {"led": False}}]
