"""@brief Exercise point placement of existing model terminals in the symbol view."""

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from simulab_desktop.components import component_definition, make_component_design
from simulab_desktop.core.registry import create_registry
from simulab_desktop.ui.symbol_drawing_view import SymbolDrawingView


@pytest.fixture
def pin_canvas(qtbot):
    registry = create_registry()
    component = registry.create("led")
    model = registry.get("led")
    design = make_component_design("pin-placement-test", "led", model)
    view = SymbolDrawingView(component, component_definition(design, model))
    qtbot.addWidget(view)
    view.resize(600, 400)
    view.show()
    view.set_grid_spacing_mm(1.25)
    view.set_artwork((), -1)
    size = view.symbol_size()
    view.set_artwork((), -1, pin_positions={"A": (40 / size.width(), 20 / size.height()),
                                           "K": (80 / size.width(), 20 / size.height())})
    view.set_tool("pin")
    qtbot.waitExposed(view)
    return view


def test_place_pin_snaps_selected_terminal_on_release(pin_canvas, qtbot):
    view = pin_canvas
    view.select_pin("A")
    click = view.mapFromScene(QPointF(106, 64))
    qtbot.mouseMove(view.viewport(), pos=click)
    assert view.viewport().cursor().shape() == Qt.CursorShape.ArrowCursor
    with qtbot.waitSignal(view.pin_position_moved, raising=True) as moved:
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=click)
    pin, target = moved.args
    assert pin == "A"
    assert target == (100, 60)


def test_no_drop_without_selection_or_at_occupied_endpoint(pin_canvas, qtbot):
    view = pin_canvas
    viewport = view.viewport()
    occupied = view.mapFromScene(QPointF(*view.pin_endpoint("K")))
    blank = view.mapFromScene(QPointF(106, 64))
    with qtbot.assertNotEmitted(view.pin_position_moved):
        qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=blank)
        view.select_pin("A")
        hover = QMouseEvent(QEvent.Type.MouseMove, QPointF(occupied), QPointF(viewport.mapToGlobal(occupied)),
                            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, hover)
        assert viewport.cursor().shape() == Qt.CursorShape.ForbiddenCursor
        qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=occupied)
        qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=view.mapFromScene(QPointF(*view.pin_endpoint("A"))))


@pytest.mark.parametrize("cancel", ("right-click", "escape"))
def test_pin_placement_has_a_cancel_gesture(pin_canvas, qtbot, cancel):
    view = pin_canvas
    view.select_pin("A")
    with qtbot.assertNotEmitted(view.pin_position_moved), qtbot.waitSignal(view.cancel_requested, raising=True):
        if cancel == "right-click":
            qtbot.mouseClick(view.viewport(), Qt.MouseButton.RightButton, pos=view.viewport().rect().center())
        else:
            qtbot.keyClick(view, Qt.Key.Key_Escape)
    assert view._tool == "select"
