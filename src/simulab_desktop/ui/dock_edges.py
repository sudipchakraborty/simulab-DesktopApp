"""@brief Floating midpoint controls for side docks around an editing surface."""

from PySide6.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QAbstractScrollArea, QDockWidget, QMainWindow, QToolButton


_AREAS = {
    "left": Qt.DockWidgetArea.LeftDockWidgetArea,
    "right": Qt.DockWidgetArea.RightDockWidgetArea,
}
_ARROWS = {"left": Qt.ArrowType.LeftArrow, "right": Qt.ArrowType.RightArrow}
_OPPOSITE = {"left": "right", "right": "left"}
_LAYOUT_EVENTS = {QEvent.Type.LayoutRequest, QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show}


class DockEdgeControls(QObject):
    """@brief Toggle side docks without reserving space in the central layout.

    @param owner Native window that owns the dock widgets and overlay buttons.
    @param area Editing surface whose edges reveal restore controls.
    @param left Dock normally anchored to the left of the viewport.
    @param right Dock normally anchored to the right of the viewport.
    """

    _button_width = 22
    _button_height = 54
    _hover_width = 30

    def __init__(self, owner: QMainWindow, area: QAbstractScrollArea, *, left: QDockWidget, right: QDockWidget):
        super().__init__(owner)
        self._owner = owner
        self._area = area
        self._viewport = area.viewport()
        self._pointer_sources = (self._viewport, area.verticalScrollBar())
        self._docks = {"left": left, "right": right}
        self._hovered = None
        self._buttons = {}
        self._layout_timer = QTimer(self)
        self._layout_timer.setSingleShot(True)
        self._layout_timer.timeout.connect(self._update_controls)
        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.timeout.connect(self._check_pointer)

        for side, dock in self._docks.items():
            button = QToolButton(owner)
            button.setObjectName(f"dock-edge-{side}")
            button.setFixedSize(self._button_width, self._button_height)
            button.setIconSize(QSize(13, 13))
            button.setStyleSheet("QToolButton { padding: 0; }")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setMouseTracking(True)
            button.hide()
            button.clicked.connect(lambda _checked=False, key=side: self._toggle(key))
            button.installEventFilter(self)
            self._buttons[side] = button
            dock.visibilityChanged.connect(self._dock_changed)
            dock.dockLocationChanged.connect(self._dock_changed)
            dock.topLevelChanged.connect(self._dock_changed)

        for source in self._pointer_sources:
            source.setMouseTracking(True)
            source.installEventFilter(self)
        area.installEventFilter(self)
        owner.installEventFilter(self)
        self._layout_timer.start(0)

    def _toggle(self, side):
        dock = self._docks[side]
        dock.setVisible(dock.isHidden())

    def _dock_changed(self, _value):
        self._hovered = None
        self._layout_timer.start(0)

    def _available(self, side):
        dock = self._docks[side]
        return not dock.isFloating() and self._owner.dockWidgetArea(dock) == _AREAS[side]

    def _update_controls(self):
        if not self._viewport.isVisible():
            return
        top_left = self._viewport.mapTo(self._owner, QPoint())
        y = top_left.y() + (self._viewport.height() - self._button_height) // 2
        for side, button in self._buttons.items():
            dock = self._docks[side]
            collapsed = dock.isHidden()
            if not self._available(side) or (collapsed and side != self._hovered):
                button.hide()
                continue
            x = top_left.x()
            if side == "right":
                edge = self._area if collapsed else self._viewport
                x = edge.mapTo(self._owner, QPoint(edge.width() - self._button_width, 0)).x()
            button.move(x, y)
            arrow = _ARROWS[_OPPOSITE[side] if collapsed else side]
            if button.arrowType() != arrow:
                button.setArrowType(arrow)
            label = f"{'Show' if collapsed else 'Hide'} {dock.windowTitle()}"
            if button.toolTip() != label:
                button.setToolTip(label)
                button.setAccessibleName(label)
            button.show()
            button.raise_()

    def _check_pointer(self):
        self._update_hover(QCursor.pos())

    def _update_hover(self, global_point):
        hovered = None
        point = self._area.mapFromGlobal(global_point)
        if self._area.rect().contains(point):
            edge_distance = min(point.x(), self._area.width() - 1 - point.x())
            side = "left" if point.x() < self._area.width() // 2 else "right"
            if edge_distance < self._hover_width and self._docks[side].isHidden() and self._available(side):
                hovered = side
        if self._hovered != hovered:
            self._hovered = hovered
            self._update_controls()

    def eventFilter(self, watched, event):
        """@brief Track real pointer and layout events while preserving canvas interaction."""
        kind = event.type()
        if watched in (self._owner, self._area, self._viewport):
            if kind in _LAYOUT_EVENTS:
                self._layout_timer.start(0)
            elif kind == QEvent.Type.WindowDeactivate:
                self._hovered = None
                self._layout_timer.start(0)
        if watched in self._pointer_sources or watched in self._buttons.values():
            if kind == QEvent.Type.Leave:
                # The pointer may have just crossed from the canvas onto an overlay.
                self._hover_timer.start(0)
            elif kind in (QEvent.Type.Enter, QEvent.Type.MouseMove):
                self._hover_timer.stop()
                if kind != QEvent.Type.MouseMove or event.buttons() == Qt.MouseButton.NoButton:
                    self._update_hover(event.globalPosition().toPoint())
        return super().eventFilter(watched, event)
