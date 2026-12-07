"""@brief Native multifile Arduino editor; source is plain portable document data."""

from __future__ import annotations

import re

from PySide6.QtCore import QEvent, QRect, QSignalBlocker, QSize, QStringListModel, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QKeySequence, QPainter, QPalette, QSyntaxHighlighter, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QCompleter, QHBoxLayout, QInputDialog, QLabel, QListWidget,
                               QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy, QSplitter,
                               QTabWidget, QVBoxLayout, QWidget)

from ..core.source_completion import (ARDUINO_SYMBOLS, CPP_KEYWORDS, completion_context,
                                      completion_matches, source_identifiers)


_SOURCE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}\.(ino|h|hpp|cpp|c)\Z")
_RESERVED_NAME = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)\.", re.IGNORECASE)
_ENTRY = "sketch.ino"
_SYNTAX_PATTERNS = (
    re.compile(r"\b(?:" + "|".join(sorted(CPP_KEYWORDS)) + r")\b"),
    re.compile(r"\b(?:" + "|".join(sorted(ARDUINO_SYMBOLS)) + r")\b"),
    re.compile(r'"(?:[^"\\]|\\.)*"'),
    re.compile(r"\b\d+(?:\.\d+)?\b"),
    re.compile(r"//.*"),
)
_DARK_SYNTAX = ("#91baff", "#5cddc0", "#e9c180", "#e7a2d6", "#8fa4a0")
_LIGHT_SYNTAX = ("#184d9f", "#07674e", "#78451a", "#8a3465", "#526660")


class CppHighlighter(QSyntaxHighlighter):
    """@brief Lightweight C/C++ highlighting; it does not parse or execute firmware."""

    def __init__(self, document):
        super().__init__(document)
        self.colors = _DARK_SYNTAX

    def set_light(self, light):
        """@brief Rehighlight visible source with colors suited to its background."""
        colors = _LIGHT_SYNTAX if light else _DARK_SYNTAX
        if self.colors != colors:
            self.colors = colors
            self.rehighlight()

    def highlightBlock(self, text):
        for pattern, color in zip(_SYNTAX_PATTERNS, self.colors):
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color))
            for match in pattern.finditer(text):
                self.setFormat(match.start(), match.end() - match.start(), fmt)
        continued = self.previousBlockState() == 1
        start = 0 if continued else text.find("/*")
        self.setCurrentBlockState(0)
        while start >= 0:
            end = text.find("*/", start if continued else start + 2)
            count = len(text) - start if end < 0 else end + 2 - start
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(self.colors[-1]))
            self.setFormat(start, count, fmt)
            if end < 0:
                self.setCurrentBlockState(1)
                break
            continued = False
            start = text.find("/*", end + 2)


class LineNumbers(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QSize(self.editor.gutter_width(), 0)

    def paintEvent(self, event):
        self.editor.paint_gutter(event)


class SourceEditor(QPlainTextEdit):
    """@brief Native code input with an optional project completion provider.
    @param parent Qt owner.
    @param suggest Optional callable accepting a receiver and prefix, returning suggestions.
    """

    def __init__(self, parent=None, *, suggest=None):
        super().__init__(parent)
        self._suggest = suggest or (lambda receiver, prefix: completion_matches(receiver, prefix, ()))
        self.setFont(QFont("Consolas", 11))
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 2)
        self.highlighter = CppHighlighter(self.document())
        self._update_syntax_colors()
        self.gutter = LineNumbers(self)
        self.blockCountChanged.connect(self._margins)
        self.updateRequest.connect(self._gutter_update)
        self._margins()
        self._choices = QStringListModel(self)
        self.completer = QCompleter(self._choices, self)
        self.completer.setWidget(self)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseSensitive)
        self.completer.setMaxVisibleItems(9)
        self.completer.activated[str].connect(self._insert_completion)

    def _update_syntax_colors(self):
        self.highlighter.set_light(self.palette().color(QPalette.ColorRole.Base).lightness() > 127)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange) and hasattr(self, "gutter"):
            self._update_syntax_colors()
            self.gutter.update()

    def gutter_width(self):
        return 18 + self.fontMetrics().horizontalAdvance("9") * len(str(max(1, self.blockCount())))

    def _margins(self, *_args):
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)

    def _gutter_update(self, rect, dy):
        if dy:
            self.gutter.scroll(0, dy)
        else:
            self.gutter.update(0, rect.y(), self.gutter.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._margins()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        rect = self.contentsRect()
        self.gutter.setGeometry(QRect(rect.left(), rect.top(), self.gutter_width(), rect.height()))

    def paint_gutter(self, event):
        painter = QPainter(self.gutter)
        painter.fillRect(event.rect(), self.palette().color(QPalette.ColorRole.AlternateBase))
        block = self.firstVisibleBlock()
        number = block.blockNumber()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                painter.setPen(self.palette().color(QPalette.ColorRole.PlaceholderText))
                painter.drawText(0, top, self.gutter.width() - 7, self.fontMetrics().height(), Qt.AlignmentFlag.AlignRight, str(number + 1))
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            number += 1

    def keyPressEvent(self, event):
        key = event.key()
        popup = self.completer.popup()
        if popup.isVisible() and key in (Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Escape, Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            choice = popup.currentIndex().data() if key != Qt.Key.Key_Escape else None
            popup.hide()
            if choice:
                self._insert_completion(choice)
            event.accept()
            return
        modifiers = event.modifiers()
        if key == Qt.Key.Key_Tab and not modifiers:
            self.insertPlainText("  ")
            return
        manual = key == Qt.Key.Key_Space and modifiers == Qt.KeyboardModifier.ControlModifier
        if manual:
            event.accept()
        else:
            super().keyPressEvent(event)
        typing = not modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
                                  | Qt.KeyboardModifier.MetaModifier)
        if manual or (typing and (event.text() or key == Qt.Key.Key_Backspace)):
            self._suggest_here(manual)
        else:
            popup.hide()

    def _completion_context(self):
        cursor = self.textCursor()
        if cursor.hasSelection() or cursor.positionInBlock() > 1024:
            return None
        cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor)
        line = cursor.selectedText()
        if cursor.block().previous().userState() == 1:
            end = line.find("*/")
            if end < 0:
                return None
            line = line[end + 2:]
        return completion_context(line)

    def _suggest_here(self, manual):
        context = self._completion_context()
        matches = self._suggest(*context) if context and (manual or context[0] or len(context[1]) >= 2) else []
        popup = self.completer.popup()
        if not matches:
            popup.hide()
            return
        self._choices.setStringList(matches)
        self.completer.setCompletionPrefix(context[1])
        caret = self.cursorRect()
        caret.setWidth(max(170, popup.sizeHintForColumn(0) + popup.verticalScrollBar().sizeHint().width() + 12))
        self.completer.complete(caret)
        popup.setCurrentIndex(self.completer.completionModel().index(0, 0))

    def _insert_completion(self, completion):
        context = self._completion_context()
        if context is None or not completion.startswith(context[1]):
            return
        self.insertPlainText(completion[len(context[1]):])


class CodePanel(QWidget):
    """@brief Multifile source workspace with injected build and project ownership."""

    changed = Signal()
    file_renamed = Signal(str, str)
    build_requested = Signal()
    run_requested = Signal()
    stop_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.editors: dict[str, SourceEditor] = {}
        self._identifiers: dict[SourceEditor, frozenset[str]] = {}
        self._updating = False
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self._confirm_remove_file)
        self.tabs.setDocumentMode(True)
        self.tabs.currentChanged.connect(self._sync_file_selection)
        self.explorer = QListWidget()
        self.explorer.setObjectName("source-file-explorer")
        self.explorer.setAccessibleName("Source files")
        self.explorer.currentRowChanged.connect(self._select_explorer_file)
        self.add_file_button = self._button("Add", "source-add-file", self._add_file, "Add source file")
        self.rename_file_button = self._button("Rename", "source-rename-file", self._rename_file, "Rename selected file")
        self.delete_file_button = self._button("Delete", "source-delete-file",
                                              lambda: self._confirm_remove_file(self.tabs.currentIndex()), "Delete selected file")
        explorer_buttons = QHBoxLayout()
        for button in (self.add_file_button, self.rename_file_button, self.delete_file_button):
            explorer_buttons.addWidget(button)
        explorer_area = QWidget()
        sidebar = QVBoxLayout(explorer_area)
        sidebar.setContentsMargins(0, 0, 4, 0)
        sidebar.addWidget(QLabel("Project Files"))
        sidebar.addWidget(self.explorer, 1)
        sidebar.addLayout(explorer_buttons)

        self.build_button = self._button("Build", "source-build", self.build_requested.emit, "Compile current source (Ctrl+B)")
        self.run_button = self._button("Run", "source-run", self.run_requested.emit, "Build and run current source (F5)")
        self.stop_button = self._button("Stop", "source-stop", self.stop_requested.emit, "Stop execution (Shift+F5)")
        find_button = self._button("Find", "source-find", self._find_text, "Find text in the active file (Ctrl+F)")
        self._find_action = QAction("Find in source", self)
        self._find_action.setShortcut(QKeySequence.StandardKey.Find)
        self._find_action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._find_action.triggered.connect(self._find_text)
        self.addAction(self._find_action)
        self.build_status = QLabel()
        self.build_status.setObjectName("muted")
        self.build_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.position = QLabel()
        self.position.setObjectName("muted")
        header = QHBoxLayout()
        for button in (self.build_button, self.run_button, self.stop_button, find_button):
            header.addWidget(button)
        header.addWidget(self.build_status, 1)
        self._output_toggle = self._button("Output", "source-output", self._toggle_output, "Show compiler output")
        self._output_toggle.setCheckable(True)
        header.addWidget(self._output_toggle)
        self.build_output = QPlainTextEdit()
        self.build_output.setReadOnly(True)
        self.build_output.setMaximumBlockCount(1000)
        self.build_output.setFont(QFont("Consolas", 10))
        self.build_output.setAccessibleName("Compiler output")
        self.build_output.setPlaceholderText("Compiler output appears here after a build.")
        self.build_output.hide()
        pane = QSplitter(Qt.Orientation.Vertical)
        pane.addWidget(self.tabs)
        pane.addWidget(self.build_output)
        pane.setStretchFactor(0, 4)
        pane.setStretchFactor(1, 1)
        workspace = QSplitter(Qt.Orientation.Horizontal)
        workspace.addWidget(explorer_area)
        workspace.addWidget(pane)
        workspace.setSizes([215, 605])
        workspace.setStretchFactor(1, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 6)
        layout.addLayout(header)
        layout.addWidget(workspace, 1)
        layout.addWidget(self.position)
        self._sync_file_selection()

    @staticmethod
    def _button(label, name, callback, tooltip):
        button = QPushButton(label)
        button.setObjectName(name)
        button.setToolTip(tooltip)
        button.clicked.connect(callback)
        return button

    def set_build_status(self, text: str):
        """@brief Display the real build status provided by the host."""
        self.build_status.setText(text)
        self.build_status.setToolTip(text)

    def set_build_busy(self, busy: bool):
        """@brief Keep stop available while the host builds or runs code."""
        self.build_button.setEnabled(not busy)
        self.run_button.setEnabled(not busy)

    def append_build_output(self, text: str):
        """@brief Append and display actual compiler output supplied by the host."""
        if text:
            self.build_output.appendPlainText(text.rstrip("\n"))
            self._output_toggle.setChecked(True)
            self.build_output.show()

    def clear_build_output(self):
        """@brief Clear the previous build's output before another build starts."""
        self.build_output.clear()

    def _toggle_output(self, visible):
        self.build_output.setVisible(visible)

    def set_files(self, files: list[dict], active_file="sketch.ino"):
        """@brief Replace source tabs atomically without emitting user-edit signals."""
        self._updating = True
        while self.tabs.count():
            editor = self.tabs.widget(0)
            self.tabs.removeTab(0)
            editor.deleteLater()
        self.editors.clear()
        self._identifiers.clear()
        self.explorer.clear()
        for source in files:
            self._insert_file(source["name"], source["content"])
        if active_file in self.editors:
            self.tabs.setCurrentWidget(self.editors[active_file])
        self._updating = False
        self._sync_file_selection()

    def _insert_file(self, name, content=""):
        editor = SourceEditor(suggest=self._suggest)
        editor.setPlainText(content)
        editor.textChanged.connect(lambda: self._source_changed(editor))
        editor.cursorPositionChanged.connect(self._update_position)
        self.editors[name] = editor
        self.explorer.addItem(name)
        index = self.tabs.addTab(editor, name)
        return editor, index

    def _source_changed(self, editor):
        self._identifiers.pop(editor, None)
        if not self._updating:
            self.changed.emit()

    def _suggest(self, receiver, prefix):
        if receiver:
            return completion_matches(receiver, prefix, ())
        symbols = set()
        for editor in self.editors.values():
            if editor not in self._identifiers:
                self._identifiers[editor] = source_identifiers(editor.toPlainText())
            symbols.update(self._identifiers[editor])
        return completion_matches("", prefix, symbols)

    def _select_explorer_file(self, index):
        if not self._updating and index >= 0:
            self.tabs.setCurrentIndex(index)

    def _sync_file_selection(self, *_args):
        if self._updating:
            return
        with QSignalBlocker(self.explorer):
            self.explorer.setCurrentRow(self.tabs.currentIndex())
        editable = self.tabs.currentIndex() >= 0 and self.active_file().casefold() != _ENTRY
        self.rename_file_button.setEnabled(editable)
        self.delete_file_button.setEnabled(editable)
        self._update_position()

    def _update_position(self):
        editor = self.tabs.currentWidget()
        if editor is None:
            self.position.setText("Arduino C/C++ · UTF-8")
            return
        cursor = editor.textCursor()
        self.position.setText(f"Ln {cursor.blockNumber() + 1}, Col {cursor.positionInBlock() + 1} · Arduino C/C++ · UTF-8")

    def _find_text(self):
        editor = self.tabs.currentWidget()
        if editor is None:
            return
        text, accepted = QInputDialog.getText(self, "Find in active file", "Find", text=editor.textCursor().selectedText())
        if not accepted or not text:
            return
        cursor = editor.textCursor()
        if not editor.find(text):
            editor.moveCursor(QTextCursor.MoveOperation.Start)
            if not editor.find(text):
                editor.setTextCursor(cursor)
                self.position.setText(f"No matches for {text}")
        editor.setFocus()

    def files(self) -> list[dict]:
        """@brief Return detached portable source text in tab order."""
        return [{"name": name, "content": editor.toPlainText()} for name, editor in self.editors.items()]

    def active_file(self) -> str:
        index = self.tabs.currentIndex()
        return self.tabs.tabText(index) if index >= 0 else _ENTRY

    def _valid_name(self, name, *, except_name=None):
        return (_SOURCE_NAME.fullmatch(name) is not None and _RESERVED_NAME.match(name) is None
                and name.casefold() not in {current.casefold() for current in self.editors if current != except_name})

    def _add_file(self):
        if len(self.editors) >= 32:
            self.position.setText("A workspace can contain at most 32 source files.")
            return
        name, accepted = QInputDialog.getText(self, "New source file", "Filename (.ino, .h, .hpp, .cpp, .c)")
        if not accepted:
            return
        if not self._valid_name(name):
            self.position.setText("Use a unique portable source filename.")
            return
        editor, index = self._insert_file(name)
        self.tabs.setCurrentIndex(index)
        editor.setFocus()
        self.changed.emit()

    def _rename_file(self):
        old_name = self.active_file()
        if old_name.casefold() == _ENTRY:
            return
        name, accepted = QInputDialog.getText(self, "Rename source file", "Filename", text=old_name)
        if not accepted or name == old_name:
            return
        if not self._valid_name(name, except_name=old_name):
            self.position.setText("Use a unique portable source filename.")
            return
        index = self.tabs.currentIndex()
        self.editors = {name if old == old_name else old: item for old, item in self.editors.items()}
        self.tabs.setTabText(index, name)
        self.explorer.item(index).setText(name)
        self.file_renamed.emit(old_name, name)
        self.changed.emit()

    def _confirm_remove_file(self, index):
        name = self.tabs.tabText(index)
        if name.casefold() == _ENTRY:
            self.position.setText(f"{_ENTRY} is the required entry point.")
            return
        if name and QMessageBox.question(self, "Delete source file?", f"Delete {name} from this workspace?",
                                         QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                         QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Yes:
            self._remove_file(index)

    def _remove_file(self, index):
        name = self.tabs.tabText(index)
        if name.casefold() == _ENTRY or name not in self.editors:
            return
        editor = self.editors.pop(name)
        self._identifiers.pop(editor, None)
        with QSignalBlocker(self.explorer):
            self.explorer.takeItem(index)
        self.tabs.removeTab(index)
        editor.deleteLater()
        self._sync_file_selection()
        self.changed.emit()
