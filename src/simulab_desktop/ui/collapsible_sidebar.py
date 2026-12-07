"""@brief Resizable left sidebar with a midpoint collapse tab."""

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import QApplication, QSplitter, QSplitterHandle, QToolButton, QVBoxLayout


class _SidebarHandle(QSplitterHandle):
    def __init__(self, orientation, owner):
        super().__init__(orientation, owner)
        self._press = None
        self._dragging = False
        self.tab = QToolButton(self)
        self.tab.setFixedSize(16, 45)
        self.tab.setIconSize(QSize(10, 10))
        self.tab.setStyleSheet("QToolButton { padding: 0; }")
        self.tab.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.tab.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tab.clicked.connect(owner.toggle_sidebar)
        self.tab.installEventFilter(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addStretch()
        layout.addWidget(self.tab, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch()

    def eventFilter(self, watched, event):
        """@brief Let a midpoint click toggle and a drag from the same tab resize."""
        if watched is not self.tab:
            return super().eventFilter(watched, event)
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self._press = event.globalPosition().x(), self.splitter().sizes()[0]
            self._dragging = False
        elif kind == QEvent.Type.MouseMove and self._press is not None and event.buttons() & Qt.MouseButton.LeftButton:
            start_x, start_width = self._press
            distance = round(event.globalPosition().x() - start_x)
            if self._dragging or abs(distance) >= QApplication.startDragDistance():
                self._dragging = True
                self.moveSplitter(start_width + distance)
                return True
        elif kind == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.MiddleButton:
                self.splitter().toggle_sidebar()
                return True
            if event.button() == Qt.MouseButton.LeftButton:
                self._press = None
                if self._dragging:
                    self._dragging = False
                    self.tab.setDown(False)
                    return True
        return super().eventFilter(watched, event)


class CollapsibleSidebar(QSplitter):
    """@brief Place a collapsible tool pane to the left of a resizable editing surface.

    @param sidebar Widget containing the tools to collapse.
    @param content Editor that receives the sidebar's space when the tools are hidden.
    @param title Accessible description of the sidebar content.
    @param width Initial preferred sidebar width in logical pixels.
    @param parent Optional owning widget.
    """

    def __init__(self, sidebar, content, *, title, width=176, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._title = title
        self._sidebar_width = width
        self.setHandleWidth(19)
        self.setChildrenCollapsible(False)
        self.addWidget(sidebar)
        self.addWidget(content)
        self.setCollapsible(0, True)
        self.setStretchFactor(1, 1)
        self.setSizes((width, max(content.sizeHint().width(), width)))
        self.handle(1).tab.setObjectName("sidebarMidpointToggle")
        self.splitterMoved.connect(self._update_tab)
        self._update_tab()

    def createHandle(self):
        """@brief Create a divider that supports resize and midpoint toggle gestures."""
        return _SidebarHandle(self.orientation(), self)

    def toggle_sidebar(self):
        """@brief Collapse the tool pane or restore its last expanded width."""
        width, content_width = self.sizes()
        total = width + content_width
        if width:
            self._sidebar_width = width
            self.setSizes((0, total))
        else:
            self.setSizes((self._sidebar_width, max(0, total - self._sidebar_width)))
        self._update_tab()

    def _update_tab(self, *_args):
        width = self.sizes()[0]
        if width:
            self._sidebar_width = width
        tab = self.handle(1).tab
        tab.setArrowType(Qt.ArrowType.LeftArrow if width else Qt.ArrowType.RightArrow)
        label = f"{'Hide' if width else 'Show'} {self._title}"
        tab.setToolTip(label)
        tab.setAccessibleName(label)
