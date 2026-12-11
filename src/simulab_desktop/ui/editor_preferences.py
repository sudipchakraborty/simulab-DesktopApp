"""@brief Application-wide authoring defaults and a reusable canvas cursor overlay."""

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QCursor, QPainter, QPalette, QPen
from PySide6.QtWidgets import QApplication, QWidget

from .schematic_colors import SchematicColorProfile


DEFAULT_SCHEMATIC_ROTATION_STEP = 90


class EditorPreferences(QObject):
    """@brief Store display defaults apart from geometry and project data."""

    unit_changed = Signal(str)
    cursor_mode_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._unit = "mm"
        self._cursor_mode = "arrow"
        self._rotation_step = DEFAULT_SCHEMATIC_ROTATION_STEP
        self._schematic_colors = SchematicColorProfile()

    @property
    def unit(self) -> str:
        """@brief Return the default physical display unit."""
        return self._unit

    @property
    def cursor_mode(self) -> str:
        """@brief Return the selected canvas pointer style."""
        return self._cursor_mode

    @property
    def rotation_step(self) -> int:
        """@brief Return the clockwise schematic rotation per Space press in degrees."""
        return self._rotation_step

    @property
    def schematic_colors(self) -> SchematicColorProfile:
        """@return Active application-wide schematic color choices."""
        return self._schematic_colors

    def set_schematic_colors(self, overrides) -> None:
        """@brief Apply saved RGB schematic colors with defaults for omitted roles.
        @param overrides Optional mapping of role names to RGB colors.
        """
        self._schematic_colors = SchematicColorProfile(overrides)

    def set_rotation_step(self, degrees: int) -> None:
        """@brief Set the schematic rotation increment, using 90 degrees for invalid saved values.
        @param degrees Whole-degree step from 1 through 359.
        """
        self._rotation_step = (degrees if type(degrees) is int and 1 <= degrees <= 359
                               else DEFAULT_SCHEMATIC_ROTATION_STEP)

    def set_unit(self, unit: str) -> None:
        """@brief Apply a measurement default to open and future editors.
        @param unit Display unit, mm or mil.
        """
        if unit in ("mm", "mil"):
            self._unit = unit
            self.unit_changed.emit(unit)

    def set_cursor_mode(self, mode: str) -> None:
        """@brief Apply a pointer mode while leaving active drag/resize cues intact.
        @param mode Arrow, small crosshair, or large crosshair, by stable ID.
        """
        if mode in ("arrow", "small", "large") and mode != self._cursor_mode:
            self._cursor_mode = mode
            self.cursor_mode_changed.emit(mode)


def editor_preferences() -> EditorPreferences:
    """@brief Get the preferences owned by the active Qt application.
    @return Shared editor defaults or a detached set when created without a Qt application.
    """
    application = QApplication.instance()
    if application is None:
        return EditorPreferences()
    preferences = getattr(application, "_simulab_editor_preferences", None)
    if preferences is None:
        preferences = application._simulab_editor_preferences = EditorPreferences(application)
    return preferences


class CanvasCrosshair(QWidget):
    """@brief Apply an authoring cursor to an existing canvas or graphics viewport.
    @param target Widget receiving normal editor input and temporary tool cursors.
    @param preferences Optional injected source of cursor defaults.
    """

    _POINTERS = (Qt.CursorShape.ArrowCursor, Qt.CursorShape.CrossCursor)

    def __init__(self, target: QWidget, preferences: EditorPreferences | None = None):
        super().__init__(target)
        self.setObjectName("canvasCrosshairOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()
        self.setGeometry(target.rect())
        self._target = target
        self._preferences = preferences if preferences is not None else editor_preferences()
        self._requested = target.cursor().shape()
        self._point = None
        self._applied = None
        target.setMouseTracking(True)
        target.installEventFilter(self)
        self._preferences.cursor_mode_changed.connect(self._refresh)
        self._refresh()

    def _refresh(self, _mode=None):
        mode = self._preferences.cursor_mode
        ordinary = self._requested in self._POINTERS
        visible = ordinary and mode == "large" and self._point is not None
        cursor = self._requested
        if visible:
            cursor = Qt.CursorShape.BlankCursor
        elif ordinary and mode == "small":
            cursor = Qt.CursorShape.CrossCursor
        if self._target.cursor().shape() != cursor:
            self._applied = cursor
            self._target.setCursor(cursor)
        if visible:
            self.raise_()
            self.show()
            self.update()
        else:
            self.hide()

    def eventFilter(self, target, event):
        """@brief Observe pointer and tool transitions without intercepting interaction."""
        kind = event.type()
        if target is not self._target:
            return False
        if kind == QEvent.Type.MouseMove:
            self._point = event.position().toPoint()
            self._refresh()
        elif kind == QEvent.Type.Enter:
            point = self._target.mapFromGlobal(QCursor.pos())
            self._point = point if self._target.rect().contains(point) else None
            self._refresh()
        elif kind in (QEvent.Type.Leave, QEvent.Type.Hide):
            self._point = None
            self._refresh()
        elif kind == QEvent.Type.Resize:
            self.setGeometry(self._target.rect())
        elif kind == QEvent.Type.CursorChange:
            cursor = self._target.cursor().shape()
            if cursor != self._applied:
                self._applied = None
                self._requested = cursor
                self._refresh()
        return False

    def paintEvent(self, event):
        """@brief Draw a line in each axis across the current viewport."""
        if self._point is None:
            return
        painter = QPainter(self)
        color = self.palette().color(QPalette.ColorRole.Highlight)
        color.setAlpha(185)
        pen = QPen(color, 1)
        pen.setCosmetic(True)
        painter.setPen(pen)
        x, y = self._point.x(), self._point.y()
        painter.drawLine(0, y, self.width() - 1, y)
        painter.drawLine(x, 0, x, self.height() - 1)
