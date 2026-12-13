"""@brief Stack independently expandable editor panels around resizable dividers."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QSizePolicy, QSplitter, QToolButton, QVBoxLayout, QWidget


class _Panel(QWidget):
    def __init__(self, label, body, parent):
        super().__init__(parent)
        self.body = body
        self.header = QToolButton(self)
        self.header.setText(label)
        self.header.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.header.setCheckable(True)
        self.header.setStyleSheet("QToolButton:checked { background-color: palette(button); color: palette(button-text); }")
        self.header.setObjectName(f"fold-panel-{label.lower().replace(' ', '-')}")
        self.header.toggled.connect(self._toggle)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(0)
        layout.addWidget(self.header)
        layout.addWidget(body, 1)
        self.header.setChecked(True)

    def _toggle(self, expanded):
        self.body.setVisible(expanded)
        self.header.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        label = self.header.text()
        accessible_name = f"{'Collapse' if expanded else 'Expand'} {label}"
        self.header.setAccessibleName(accessible_name)
        self.header.setToolTip(accessible_name)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding if expanded else QSizePolicy.Policy.Fixed)


class FoldablePanels(QSplitter):
    """@brief Share a sidebar's height among independently foldable panels.

    @param panels Ordered pairs of section labels and content widgets.
    @param heights Relative initial heights for the expanded sections.
    @param parent Parent widget.
    """

    expansion_changed = Signal(int, bool)

    def __init__(self, panels, *, heights, parent=None):
        super().__init__(Qt.Orientation.Vertical, parent)
        self.setChildrenCollapsible(False)
        self.setHandleWidth(6)
        self._panels = []
        self._heights = list(heights)
        for index, (label, content) in enumerate(panels):
            panel = _Panel(label, content, self)
            self.addWidget(panel)
            self._panels.append(panel)
            panel.header.toggled.connect(lambda expanded, section=index: self._changed(section, expanded))
        self.setSizes(self._heights)
        self.splitterMoved.connect(self._remember_sizes)

    def is_expanded(self, index):
        """@brief Return the stored expansion of the panel at index, even while hidden.
        @param index Panel index in its original order.
        @return Whether its content is expanded.
        """
        return self._panels[index].header.isChecked()

    def set_expanded(self, index, expanded):
        """@brief Expand or collapse a panel while keeping its header available.
        @param index Panel index in its original order.
        @param expanded Whether to show the panel's content.
        """
        self._panels[index].header.setChecked(expanded)

    def layout_settings(self):
        """@brief Serialize sizes and expansion states for a local profile.
        @return A JSON-ready preference mapping.
        """
        return {"sizes": self._heights.copy(), "expanded": [self.is_expanded(index) for index in range(self.count())]}

    def restore_layout(self, state):
        """@brief Restore a saved panel layout.
        @param state Previously saved profile mapping or an absent value.
        """
        if not isinstance(state, dict):
            return
        sizes = state.get("sizes")
        if isinstance(sizes, list) and len(sizes) == self.count() and all(type(size) is int and 0 < size <= 10000 for size in sizes):
            self._heights = sizes.copy()
        expanded = state.get("expanded")
        if isinstance(expanded, list) and len(expanded) == self.count() and all(type(value) is bool for value in expanded):
            for index, value in enumerate(expanded):
                self.set_expanded(index, value)
        self._apply_sizes()

    def _apply_sizes(self):
        self.setSizes([preferred if self.is_expanded(index) else self.widget(index).sizeHint().height()
                       for index, preferred in enumerate(self._heights)])

    def _changed(self, index, expanded):
        self._apply_sizes()
        self.expansion_changed.emit(index, expanded)

    def _remember_sizes(self, _location, _index):
        if all(self.is_expanded(index) for index in range(self.count())):
            self._heights = self.sizes()
