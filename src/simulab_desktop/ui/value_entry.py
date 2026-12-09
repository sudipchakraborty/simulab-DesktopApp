"""@brief Confirm typed values through the owning editor's existing commit action."""

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QAbstractSpinBox, QLineEdit, QWidget


class _EnterCommit(QObject):
    def __init__(self, field, commit):
        super().__init__(field)
        self.field = field
        self.commit = commit
        field.installEventFilter(self)
        if isinstance(field, QAbstractSpinBox):
            field.lineEdit().installEventFilter(self)

    def eventFilter(self, _target, event):
        if (event.type() != QEvent.Type.KeyPress or event.key() not in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                or event.modifiers() not in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier)):
            return False
        field = self.field
        if not event.isAutoRepeat() and field.isEnabled():
            if isinstance(field, (QLineEdit, QAbstractSpinBox)):
                if field.isReadOnly() or not field.hasAcceptableInput():
                    return True
                if isinstance(field, QAbstractSpinBox):
                    field.interpretText()
            if self.commit is not None:
                self.commit()
        return True


def bind_enter_commit(field: QWidget, commit: Callable[[], None] | None = None) -> None:
    """@brief Confirm a single-line editor with Return or keypad Enter.
    @param field Input widget managed by the current editor or inspector.
    @param commit Host action to run after input validation and spin-box interpretation.
        Omit for fields whose native value-change signal already updates the draft.
    """
    field._enter_commit = _EnterCommit(field, commit)
