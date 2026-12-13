"""Check the startup canvas fit and the manual View command with a saved circuit."""

import pytest
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QKeySequence, QWheelEvent
from PySide6.QtWidgets import QApplication

from simulab_desktop.components import SYMBOL_UNITS_PER_MM
from simulab_desktop.core.documents import new_workspace, save_document
from simulab_desktop.core.registry import create_registry
from simulab_desktop.core.sheets import PAPER_SIZES_MM
from simulab_desktop.ui.canvas import CircuitScene, CircuitView
from simulab_desktop.ui.main_window import MainWindow


def test_saved_legacy_circuit_opens_fitted_and_can_refit_from_view(qtbot, tmp_path):
    registry = create_registry()
    workspace = new_workspace(registry)
    circuit = workspace["circuit"]
    assert "sheets" not in circuit
    resistor = registry.create("resistor-rectangle", 1320, 260)
    circuit["components"].append(resistor)
    project_path = tmp_path / "legacy-circuit.sml"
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


def test_wheel_zoom_works_after_fitting_a_large_portrait_sheet(qtbot):
    scene = CircuitScene(create_registry())
    width, height = (dimension * SYMBOL_UNITS_PER_MM for dimension in PAPER_SIZES_MM["A2"])
    scene.set_project({**scene.project, "sheets": [
        {"id": "sheet-1", "name": "Large drawing", "width": width, "height": height,
         "paperSize": "A2", "orientation": "portrait"},
    ]})
    view = CircuitView(scene)
    qtbot.addWidget(view)
    view.resize(600, 380)
    view.show()
    view.fit_sheet()
    fitted = view.transform().m11()
    assert fitted < .08
    viewport = view.viewport()
    point = viewport.rect().center()

    def wheel(delta):
        event = QWheelEvent(QPointF(point), QPointF(viewport.mapToGlobal(point)), QPoint(), QPoint(0, delta),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(viewport, event)

    wheel(120)
    assert view.transform().m11() > fitted
    wheel(-120)
    assert view.transform().m11() == pytest.approx(fitted)

    for _ in range(50):
        wheel(120)
    assert view.transform().m11() == pytest.approx(7.0)
    for _ in range(50):
        wheel(-120)
    assert view.transform().m11() == pytest.approx(fitted)
