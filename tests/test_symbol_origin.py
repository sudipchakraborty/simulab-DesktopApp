"""Verify the symbol editor's datum with actual canvas mouse and keyboard events."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from simulab_desktop.components import SYMBOL_UNITS_PER_MM, SymbolPrimitive, component_definition, make_component_design
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.editor_grid import format_length_mm
from simulab_desktop.ui.symbol_drawing_view import SymbolDrawingView


@pytest.fixture
def symbol_view(qtbot):
    registry = create_registry()
    model = registry.get("led")
    shape = SymbolPrimitive("rectangle", ((.24, .25), (.85, .72)))
    draft = replace(make_component_design("origin-led", "led", model), lead_length=22.0, artwork=(shape,))
    view = SymbolDrawingView(registry.create("led"), component_definition(draft, model))
    view.set_grid_spacing_mm(1)
    view.set_artwork(draft.artwork, 0)
    view.resize(710, 560)
    qtbot.addWidget(view)
    view.show()
    return view


def _cursor_move(view, point):
    viewport = view.viewport()
    position = view.mapFromScene(point)
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(position), QPointF(viewport.mapToGlobal(position)),
                        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)
    return view.mapToScene(position)


def test_origin_tool_snaps_the_datum_and_cursor_numbers_are_relative(symbol_view, qtbot):
    view = symbol_view
    assert view.origin == QPointF()
    view.set_tool("origin")
    with qtbot.waitSignal(view.origin_changed) as change:
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(QPointF(51, 62)))
    assert change.args == [QPointF(48, 64)]
    assert view.origin == QPointF(48, 64)

    view.set_display_unit("mil")
    with qtbot.waitSignal(view.coordinates_changed) as readout:
        pointer = _cursor_move(view, QPointF(30, 88))
    assert readout.args == [f"X {format_length_mm((pointer.x() - 48) / SYMBOL_UNITS_PER_MM, 'mil', decimals=3)}"
                            f"    Y {format_length_mm((pointer.y() - 64) / SYMBOL_UNITS_PER_MM, 'mil', decimals=3)} mil"]


def test_origin_can_snap_to_a_real_terminal_outside_the_body(symbol_view, qtbot):
    view = symbol_view
    endpoint = view._symbol.pins["A"].scenePos()
    assert endpoint.x() < 0
    view.set_tool("origin")
    with qtbot.waitSignal(view.origin_changed):
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(endpoint) + QPoint(2, -1))
    assert view.origin == endpoint

    view.set_tool("measure")
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(endpoint))
    assert view.measurement_label
    other = view._symbol.pins["K"].scenePos()
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(other))
    assert view.measurement.start == endpoint
    assert view.measurement.end == other
    measured = view.measurement_label
    assert measured
    view.set_origin(QPointF(70, 54))
    assert view.measurement_label == measured


def test_ruler_snaps_to_an_off_grid_datum_and_prefers_a_closer_pin(symbol_view, qtbot):
    view = symbol_view
    view.set_snap(False)
    view.set_tool("origin")
    at = view.mapFromScene(QPointF(65.42, 78.61))
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=at)
    off_grid = view.mapToScene(at)
    assert view.origin == off_grid

    view.set_tool("measure")
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=at + QPoint(3, 2))
    assert view.measurement.start == off_grid
    endpoint = view._symbol.pins["A"].scenePos()
    view.set_origin(endpoint + QPointF(1.3, 1.4))
    qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(endpoint))
    assert view.measurement.end == endpoint
    assert view.measurement.complete


@pytest.mark.parametrize("cancel", ["right click", "escape"])
def test_cancelling_origin_placement_keeps_existing_datum(symbol_view, qtbot, cancel):
    view = symbol_view
    datum = QPointF(48, 30)
    view.set_origin(datum)
    view.set_tool("origin")
    _cursor_move(view, QPointF(65, 80))
    with qtbot.waitSignal(view.cancel_requested):
        if cancel == "right click":
            qtbot.mouseClick(view.viewport(), Qt.MouseButton.RightButton, pos=view.mapFromScene(QPointF(65, 80)))
        else:
            qtbot.keyClick(view, Qt.Key.Key_Escape)
    assert view.origin == datum
    assert view._tool == "select"
