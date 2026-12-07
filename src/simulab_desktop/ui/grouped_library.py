"""@brief Compact, searchable library selection with ordinary QComboBox value semantics."""

from PySide6.QtCore import QEvent, QObject, QPoint, QSignalBlocker, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QComboBox, QFrame, QLineEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout


_GROUP_ROLE = Qt.ItemDataRole.UserRole + 1


class LibraryFolderState(QObject):
    """@brief Share manual expansion state between library refreshes and filtered views.
    @param tree Library tree whose headings begin collapsed.
    """

    def __init__(self, tree):
        super().__init__(tree)
        self._tree = tree
        self._open = set()
        self._searching = False
        tree.itemExpanded.connect(self._expanded)
        tree.itemCollapsed.connect(self._collapsed)

    @staticmethod
    def identify(heading, key):
        """@brief Associate a displayed heading with its stable category key.
        @param heading Tree item for a group, excluding its child entries.
        @param key Catalogue category retained across tree rebuilds.
        """
        heading.setData(0, _GROUP_ROLE, key)

    def _expanded(self, heading):
        if not self._searching and (key := heading.data(0, _GROUP_ROLE)) is not None:
            self._open.add(key)

    def _collapsed(self, heading):
        if not self._searching and (key := heading.data(0, _GROUP_ROLE)) is not None:
            self._open.discard(key)

    def apply(self, *, searching):
        """@brief Expand visible matches during search or restore the manual category choices.
        @param searching Whether a nonempty search is currently filtering the tree.
        """
        self._searching = searching
        with QSignalBlocker(self._tree):
            for row in range(self._tree.topLevelItemCount()):
                heading = self._tree.topLevelItem(row)
                if (key := heading.data(0, _GROUP_ROLE)) is not None:
                    heading.setExpanded(not heading.isHidden() if searching else key in self._open)


class GroupedLibraryComboBox(QComboBox):
    """@brief Present categorized items and search without editing the selected value."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._popup = QFrame(self, Qt.WindowType.Popup)
        self._popup.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self._popup)
        layout.setContentsMargins(6, 6, 6, 6)
        self._search = QLineEdit()
        self._search.setObjectName("librarySearch")
        self._search.setPlaceholderText("Search library…")
        self._search.setAccessibleName("Search library")
        self._search.installEventFilter(self)
        self._search.textChanged.connect(self._populate)
        self._search.returnPressed.connect(self._accept_current)
        layout.addWidget(self._search)
        self._tree = QTreeWidget()
        self._tree.setObjectName("libraryResults")
        self._tree.setAccessibleName("Matching library items")
        self._tree.setHeaderHidden(True)
        self._tree.setUniformRowHeights(True)
        self._folders = LibraryFolderState(self._tree)
        self._tree.itemClicked.connect(self._accept)
        self._tree.itemActivated.connect(self._accept)
        layout.addWidget(self._tree)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self._popup, self.hidePopup)

    def add_grouped_item(self, text: str, value, group: str) -> None:
        """@brief Append an ordinary selectable value to a named popup group.
        @param text Visible item name.
        @param value Stable data retrieved through currentData or findData.
        @param group Heading in the searchable popup.
        """
        self.addItem(text, value)
        self.setItemData(self.count() - 1, group, _GROUP_ROLE)

    def clear(self) -> None:
        """@brief Clear the menu and close any popup containing its former indices."""
        self.hidePopup()
        super().clear()

    def showPopup(self) -> None:
        """@brief Open the grouped menu inside the current monitor's work area."""
        if not self.count():
            return
        with QSignalBlocker(self._search):
            self._search.clear()
        self._populate()
        available = self.screen().availableGeometry()
        width = min(max(self.width(), 320), available.width())
        height = min(350, available.height())
        lower = self.mapToGlobal(QPoint(0, self.height()))
        upper = self.mapToGlobal(QPoint())
        x = min(max(lower.x(), available.left()), available.right() - width + 1)
        y = lower.y() if lower.y() + height <= available.bottom() + 1 else upper.y() - height
        self._popup.setGeometry(x, max(y, available.top()), width, height)
        self._popup.show()
        self._search.setFocus()

    def hidePopup(self) -> None:
        """@brief Close the menu and release the combo's native popup state."""
        self._popup.hide()
        super().hidePopup()

    def eventFilter(self, watched, event):
        if watched is self._search and event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Down:
            self._tree.setFocus()
            return True
        return super().eventFilter(watched, event)

    def _populate(self, _text=""):
        terms = self._search.text().casefold().split()
        with QSignalBlocker(self._tree):
            self._tree.clear()
        headings = {}
        rows = sorted(range(self.count()), key=lambda row: (self.itemData(row, _GROUP_ROLE) or "").casefold())
        current = first = None
        for row in rows:
            text = self.itemText(row)
            group = self.itemData(row, _GROUP_ROLE) or ""
            haystack = f"{text} {self.itemData(row)} {group}".casefold()
            if not text or not all(term in haystack for term in terms):
                continue
            parent = self._tree
            if group:
                if group not in headings:
                    headings[group] = QTreeWidgetItem(self._tree, [group])
                    headings[group].setFlags(Qt.ItemFlag.ItemIsEnabled)
                    self._folders.identify(headings[group], group)
                parent = headings[group]
            item = QTreeWidgetItem(parent, [text])
            item.setData(0, Qt.ItemDataRole.UserRole, row)
            if row == self.currentIndex():
                current = item
            if first is None:
                first = item
        self._folders.apply(searching=bool(terms))
        if current is not None and current.parent() is not None and not current.parent().isExpanded():
            current = None
        if item := current or (first if terms else next(iter(headings.values()), first)):
            self._tree.setCurrentItem(item)
            self._tree.scrollToItem(item)

    def _accept_current(self):
        if item := self._tree.currentItem():
            self._accept(item)

    def _accept(self, item, _column=0):
        row = item.data(0, Qt.ItemDataRole.UserRole)
        if row is not None and self._popup.isVisible():
            self.hidePopup()
            self.setCurrentIndex(row)
            self.activated.emit(row)
