"""Drive the actual Qt PCB plot viewport with ordinary wheel and mouse events."""

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

from simulab_desktop.ui.pcb_widgets import BoardPreview


@pytest.fixture
def preview(qtbot):
    board = BoardPreview()
    qtbot.addWidget(board)
    board.resize(520, 390)
    board.show()
    board.set_plot(b'<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600" viewBox="0 0 800 600">'
                   b'<path d="M 2 2 H 798 V 598 H 2 Z" stroke="black" fill="none"/></svg>')
    return board


def _wheel(viewport, point, delta):
    event = QWheelEvent(QPointF(point), QPointF(viewport.mapToGlobal(point)), QPoint(), QPoint(0, delta),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(viewport, event)


def test_plain_board_wheel_zooms_in_and_out_about_the_cursor(preview):
    initial = preview.transform().m11()
    for point, delta in ((QPoint(274, 174), 240), (QPoint(181, 202), -240)):
        before = preview.mapToScene(point)
        scale_before = preview.transform().m11()
        _wheel(preview.viewport(), point, delta)
        scale_after = preview.transform().m11()
        assert (scale_after - scale_before) * delta > 0
        error = (preview.mapToScene(point) - before).manhattanLength() * scale_after
        assert error <= 2.5
    assert preview.transform().m11() == pytest.approx(initial)


def test_right_drag_pans_a_fitted_pcb_plot_in_both_axes(preview, qtbot):
    viewport = preview.viewport()
    start = viewport.rect().center()
    end = start + QPoint(78, 62)
    before = preview.mapToScene(start)
    initial_scale = preview.transform().m11()
    qtbot.mousePress(viewport, Qt.MouseButton.RightButton, pos=start)
    assert viewport.cursor().shape() == Qt.CursorShape.ArrowCursor
    qtbot.mouseMove(viewport, start + QPoint(1, 1))
    assert viewport.cursor().shape() == Qt.CursorShape.ArrowCursor
    qtbot.mouseMove(viewport, end)
    assert viewport.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    qtbot.mouseRelease(viewport, Qt.MouseButton.RightButton, pos=end)
    assert viewport.cursor().shape() == Qt.CursorShape.ArrowCursor
    scale = preview.transform().m11()
    assert scale == initial_scale
    assert (preview.mapToScene(end) - before).manhattanLength() * scale <= 2.5

    center_before_resize = preview.mapToScene(viewport.rect().center())
    preview.resize(600, 500)
    assert preview.transform().m11() == initial_scale
    center_after_resize = preview.mapToScene(viewport.rect().center())
    assert (center_after_resize - center_before_resize).manhattanLength() * scale <= 2.5
    preview.fit_plot()
    assert preview.transform().m11() > initial_scale


def test_left_blank_drag_leaves_pcb_plot_in_place(preview, qtbot):
    viewport = preview.viewport()
    start = viewport.rect().center()
    end = start + QPoint(78, 62)
    before = preview.mapToScene(start)
    qtbot.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(viewport, end)
    assert viewport.cursor().shape() == Qt.CursorShape.ArrowCursor
    qtbot.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    assert preview.mapToScene(start) == before
