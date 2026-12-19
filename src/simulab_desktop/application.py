"""@brief Desktop entry point with injectable paths and reproducible GUI smoke options."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from .core.registry import create_registry
from .examples import available_examples
from .ui.main_window import MainWindow
from .ui.software_updates import SoftwareUpdateController
from .ui.theme import apply_theme


def main(argv=None):
    """@brief Run the native application; no browser/account/server is required.
    @param argv Optional arguments supplied by the embedding host or launcher.
    @return Qt application exit status.
    """
    parser = argparse.ArgumentParser(description="SimuLab native Python desktop circuit studio")
    parser.add_argument("project", nargs="?", help="Open a SimuLab .sml workspace")
    parser.add_argument("--pcb", type=Path, help="Open a saved PCB project directly in SimuLab's board editor")
    parser.add_argument("--data-dir", type=Path, help="Override local recovery, settings and private build directory")
    parser.add_argument("--plugin", action="append", default=[], help="Trusted local Python plugin file/directory")
    examples = {project.identifier: project for project in available_examples()[0]}
    parser.add_argument("--example", choices=examples)
    parser.add_argument("--no-restore", action="store_true", help="Ignore prior layout/recovery")
    parser.add_argument("--screenshot", type=Path, help="Capture the native window after layout settles")
    parser.add_argument("--quit-after", type=int, help="Exit after N milliseconds for smoke verification")
    options = parser.parse_args(argv)
    application = QApplication.instance() or QApplication(sys.argv[:1])
    application.setApplicationName("SimuLab Desktop")
    application.setOrganizationName("SimuLab")
    apply_theme(application)
    registry = create_registry(options.plugin)
    window = MainWindow(registry, data_dir=options.data_dir, restore=not options.no_restore)
    window.show()
    if options.project:
        window.open_path(Path(options.project), show_error=True)
    elif options.example:
        window.open_example(examples[options.example], confirm=False)
    if options.pcb:
        window._open_pcb_workspace()
        window._pcb_workspace.open_board(options.pcb, confirm=False)
    if options.screenshot:
        def capture():
            options.screenshot.parent.mkdir(parents=True, exist_ok=True)
            window.grab().save(str(options.screenshot))
        QTimer.singleShot(1200, capture)
    if options.quit_after is not None:
        def finish():
            window.dirty = False
            window.close()
            application.quit()
        QTimer.singleShot(max(1500, options.quit_after), finish)
    updates = None
    if options.quit_after is None and not options.screenshot:
        updates = SoftwareUpdateController(window, window.data_dir, options.data_dir, options.plugin)
        updates.start()
    result = application.exec()
    if updates is not None:
        updates.finish()
    return result


if __name__ == "__main__":
    raise SystemExit(main())
