"""@brief Modeless view of the selected library component's schematic appearance."""

from copy import deepcopy

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout

from .component_symbol_view import ComponentSymbolView


def preview_position(pointer: QPoint, frame: QSize, work_area: QRect, gap=12) -> QPoint:
    """@brief Position a preview beside a click, flipping at the usable screen edges.
    @param pointer Click position in global, device-independent coordinates.
    @param frame Full decorated preview size.
    @param work_area Available geometry of the screen containing the click.
    @param gap Space between the pointer and the floating preview.
    @return Clamped top-left frame position in global coordinates.
    """
    last_x = max(work_area.left(), work_area.right() + 1 - frame.width())
    last_y = max(work_area.top(), work_area.bottom() + 1 - frame.height())
    x = pointer.x() + gap
    if x > last_x:
        x = pointer.x() - gap - frame.width()
    y = pointer.y() + gap
    if y > last_y:
        y = pointer.y() - gap - frame.height()
    return QPoint(max(work_area.left(), min(x, last_x)), max(work_area.top(), min(y, last_y)))


class ComponentPreviewWindow(QDialog):
    """@brief Follow component selection while leaving focus with the editor.
    @param parent Workspace window that owns the tool.
    """

    def __init__(self, parent):
        super().__init__(parent, Qt.WindowType.Tool)
        self.setObjectName("component-preview")
        self.setWindowTitle("Component Preview")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.resize(246, 260)
        self._target = None
        self._content = None

        self.name = QLabel()
        self.name.setObjectName("component-preview-name")
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        self.name.setWordWrap(True)
        self.image = ComponentSymbolView(self, schematic_presentation=True)
        self.image.setObjectName("component-preview-image")
        self.image.setMinimumSize(210, 165)
        self.image.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout = QVBoxLayout(self)
        layout.addWidget(self.name)
        layout.addWidget(self.image, 1)

    def display(self, component, definition, *, origin, pointer: QPoint | None = None):
        """@brief Open beside a click or refresh the currently visible selection.
        @param component Instance or catalog defaults for the selected symbol.
        @param definition Graphic definition of that symbol.
        @param origin The selection source, such as the canvas or library.
        @param pointer Global mouse position. Omit it to update the current preview without reopening.
        """
        target = origin, component["id"]
        switched = target != self._target
        if pointer is None and (switched or not self.isVisible()):
            if switched:
                self.clear(origin)
            return
        self._target = target
        content = {key: component[key] for key in ("id", "kind", "label", "rotation", "properties")}
        if switched or self._content != (content, definition):
            if switched:
                self.image.clear_component()
            self.image.set_component(content, definition)
            self._content = deepcopy((content, definition))
            self.name.setText(component["label"])
        if pointer is not None and self.parentWidget().isVisible():
            self._place_beside(pointer)
            self.show()

    def clear(self, origin=None):
        """@brief Hide and release the current preview if it came from the supplied source."""
        if self._target is None or (origin is not None and self._target[0] != origin):
            return
        self._target = self._content = None
        self.hide()
        self.image.clear_component()

    def _place_beside(self, pointer):
        screen = QGuiApplication.screenAt(pointer) or self.parentWidget().screen()
        area = screen.availableGeometry()
        self.winId()
        margins = self.windowHandle().frameMargins()
        trim = QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        self.resize(self.size().boundedTo(area.size() - trim))
        self.move(preview_position(pointer, self.size() + trim, area))
