"""Exercise the schematic ruler's pin snapping and saved display unit."""

from copy import deepcopy
import json

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QMenu, QToolButton

from simulab_desktop.core.editing import connect
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.main_window import MainWindow


def _window(qtbot, path, *, restore=False):
    window = MainWindow(create_registry(), data_dir=path, restore=restore)
    qtbot.addWidget(window, before_close_func=lambda widget: setattr(widget, "dirty", False))
    window.show()
    window.code_window.hide()
    QApplication.processEvents()
    return window


def test_measure_tool_snaps_to_exact_pins_and_right_click_clears(qtbot, tmp_path, monkeypatch):
    window = _window(qtbot, tmp_path)
    window.place_component("resistor-rectangle", 220, 180)
    window.place_component("resistor-rectangle", 268, 244)
    first, second = window.project["components"]
    endpoints = [{"componentId": part["id"], "pinId": "1"} for part in (first, second)]
    window.commit_project(connect(window.project, *endpoints, window.registry))
    scene, view = window.scene, window.view
    view.fit_sheet()
    view.resetTransform()
    view.centerOn(260, 235)
    start, end = (scene.pin_position(endpoint) for endpoint in endpoints)
    viewport = view.viewport()
    original = deepcopy(window.project)
    window.dirty = False
    edits = []
    scene.project_edited.connect(edits.append)
    opened_menus = []
    monkeypatch.setattr(QMenu, "exec", lambda menu, *_: opened_menus.append(menu))

    measure = window.quick_parts.findChild(QToolButton, "quick-part-measure")
    assert measure is not None and not measure.icon().isNull()
    qtbot.mouseClick(measure, Qt.MouseButton.LeftButton)
    first_click = view.mapFromScene(start) + QPoint(2, -1)
    second_click = view.mapFromScene(end) + QPoint(1, -2)
    assert viewport.rect().contains(first_click) and viewport.rect().contains(second_click)
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=first_click)
    assert view.measurement.start == start and not view.measurement.complete

    move = QMouseEvent(QEvent.Type.MouseMove, QPointF(second_click), QPointF(viewport.mapToGlobal(second_click)),
                       Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, move)
    assert view.measurement.end == end
    assert view.measurement.label == "5 mm" and not view.measurement.complete
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=second_click)
    assert view.measurement.complete and view.measurement.end == end
    assert view.measurement.label == "5 mm" and not scene.wiring

    qtbot.mouseClick(viewport, Qt.MouseButton.RightButton, pos=second_click)
    assert view.measurement.start is None and view.measurement.end is None
    assert view.measurement.label == "" and not view.measurement.complete
    assert not opened_menus and not edits and not window.dirty
    assert window.project == original


@pytest.mark.parametrize(("offset", "locked_offset"), [((96, -48), (96, 0)), ((48, -96), (0, -96))])
def test_shift_locks_the_live_measurement_to_the_nearest_axis(qtbot, tmp_path, offset, locked_offset):
    window = _window(qtbot, tmp_path)
    window.place_component("resistor-rectangle", 220, 260)
    window.place_component("resistor-rectangle", 220 + offset[0], 260 + offset[1])
    view = window.view
    view.fit_sheet()
    view.resetTransform()
    view.centerOn(260, 235)
    viewport = view.viewport()
    start, end = (window.scene.pin_position({"componentId": part["id"], "pinId": "1"})
                  for part in window.project["components"])
    locked_end = start + QPointF(*locked_offset)
    first_click = view.mapFromScene(start) + QPoint(2, -1)
    second_click = view.mapFromScene(end) + QPoint(1, -2)
    assert viewport.rect().contains(first_click) and viewport.rect().contains(second_click)

    view.begin_measurement()
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, pos=first_click)
    assert view.measurement.start == start and not view.measurement.complete
    move = QMouseEvent(QEvent.Type.MouseMove, QPointF(second_click), QPointF(viewport.mapToGlobal(second_click)),
                       Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, move)
    assert view.measurement.end == end

    qtbot.keyPress(view, Qt.Key.Key_Shift)
    assert view.measurement.end == locked_end and view.measurement.label == "6 mm"
    qtbot.keyRelease(view, Qt.Key.Key_Shift)
    assert view.measurement.end == end

    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, pos=second_click)
    assert view.measurement.complete and view.measurement.end == locked_end
    assert view.measurement.label == "6 mm"
    qtbot.keyRelease(view, Qt.Key.Key_Shift)
    assert view.measurement.end == locked_end


def test_measurement_configuration_persists_and_supports_free_points(qtbot, tmp_path, monkeypatch):
    window = _window(qtbot, tmp_path)
    view = window.view
    view.fit_sheet()
    view.resetTransform()
    view.centerOn(400, 290)
    first_click, second_click = QPoint(173, 193), QPoint(221, 257)
    first, second = (view.mapToScene(point) for point in (first_click, second_click))
    assert all(view.viewport().rect().contains(point) for point in (first_click, second_click))

    view.begin_measurement()
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=first_click)
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=second_click)
    assert view.measurement.complete and view.measurement.label == "5 mm"
    assert view.measurement.start == first and view.measurement.end == second

    def configure(dialog):
        unit = dialog.findChild(QComboBox, "schematic-measurement-unit")
        assert unit.currentData() == "mm"
        unit.setCurrentIndex(unit.findData("mil"))
        return QDialog.DialogCode.Accepted

    edit_menu = next(action.menu() for action in window.menuBar().actions() if action.text() == "&Edit")
    configure_action = next(action for action in edit_menu.actions() if action.text().startswith("Global parameters"))
    with monkeypatch.context() as settings:
        settings.setattr(QDialog, "exec", configure)
        configure_action.trigger()
    assert view.measurement.label.endswith(" mil")
    assert float(view.measurement.label.removesuffix(" mil")) == pytest.approx(5 / 0.0254, abs=0.01)
    config = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert config["schematicMeasurementUnit"] == "mil"
    assert not window.dirty and window.close()

    reopened = _window(qtbot, tmp_path, restore=True)
    assert reopened.view.measurement.unit == "mil"
    assert reopened.view.measurement.start is None and reopened.view.measurement.end is None
