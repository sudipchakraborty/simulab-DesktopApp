"""Exercise the hairline progress indicator through the real asynchronous Build UI."""

from threading import Event

from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.main_window import MainWindow


class HeldCompiler:
    def __init__(self):
        self.release = Event()

    def compile(self, _board, _files, *, on_progress, cancel_event):
        on_progress({"stage": "Compiling sketch", "percent": 46, "elapsedMs": 1500})
        if not self.release.wait(9) or cancel_event.is_set():
            raise RuntimeError("Progress test ended before releasing the build")
        return {"success": False, "log": "Progress fixture completed"}


def test_build_progress_stays_thin_and_reports_numeric_status(qtbot, tmp_path):
    compiler = HeldCompiler()
    window = MainWindow(create_registry(), data_dir=tmp_path, compiler=compiler, restore=False)
    qtbot.addWidget(window, before_close_func=lambda app: setattr(app, "dirty", False))
    window.show()
    window.code_window.hide()
    window.place_component("uno")
    assert not window.progress.isVisible()
    try:
        window.build_action.trigger()
        assert window.progress.isVisible()
        assert window.progress.height() == 3
        assert not window.progress.isTextVisible()
        assert (window.progress.minimum(), window.progress.maximum()) == (0, 0)

        qtbot.waitUntil(lambda: window.progress.value() == 46, timeout=5000)
        assert window.progress.height() == 3
        assert (window.progress.minimum(), window.progress.maximum()) == (0, 100)
        assert "46%" in window.progress.toolTip()
        assert "46%" in window.statusBar().currentMessage()
        assert "1.5 s" in window.statusBar().currentMessage()
    finally:
        compiler.release.set()

    qtbot.waitUntil(lambda: not window.progress.isVisible(), timeout=5000)
