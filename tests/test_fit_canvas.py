"""Check the startup canvas fit and the manual View command with a saved circuit."""

from PySide6.QtCore import QRectF
from PySide6.QtGui import QKeySequence

from simulab_desktop.core.documents import new_workspace, save_document
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.main_window import MainWindow


def test_saved_legacy_circuit_opens_fitted_and_can_refit_from_view(qtbot, tmp_path):
    registry = create_registry()
    workspace = new_workspace(registry)
    circuit = workspace["circuit"]
    assert "sheets" not in circuit
    resistor = registry.create("resistor-rectangle", 1320, 260)
    circuit["components"].append(resistor)
    project_path = tmp_path / "legacy.simulab.json"
    save_document(project_path, workspace, registry)

    window = MainWindow(registry, data_dir=tmp_path / "app", restore=False)
    qtbot.addWidget(window)
    window.resize(1120, 760)
    assert window.open_path(project_path, confirm=False)
    window.show()
    window.code_window.hide()
    view = window.view
    page_and_drawing = QRectF(0, 0, 1200, 800).united(
        window.scene.parts[resistor["id"]].sceneBoundingRect()
    )

    def canvas_is_visible():
        visible = view.mapToScene(view.viewport().rect()).boundingRect()
        return visible.contains(page_and_drawing)

    qtbot.waitUntil(canvas_is_visible, timeout=2000)
    view_menu = next(action.menu() for action in window.menuBar().actions()
                     if action.text().replace("&", "") == "View")
    actions = {action.text().replace("&", "").casefold(): action for action in view_menu.actions()}

    actions["fit circuit"].trigger()
    assert not canvas_is_visible()

    fit_canvas = actions["fit canvas"]
    assert fit_canvas.shortcut() == QKeySequence("Ctrl+0")
    fit_canvas.trigger()
    assert canvas_is_visible()
