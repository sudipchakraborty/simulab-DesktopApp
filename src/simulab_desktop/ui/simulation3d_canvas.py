"""@brief Interactive orthographic viewport for articulated simulation geometry."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from math import atan, ceil, cos, floor, hypot, log10, pi, sin, sqrt
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

if TYPE_CHECKING:
    from ..simulation3d.models import Face


MODEL_MIME_TYPE = "application/x-simulab3d-model"
_MODEL_ID = re.compile(r"[a-z][a-z0-9-]{0,63}")
_ISOMETRIC = (-pi / 4, atan(sqrt(.5)))
_AXES = (("X", (1, 0, 0), "#ef8585"), ("Y", (0, 1, 0), "#7bd4ad"), ("Z", (0, 0, 1), "#8fb9fa"))
_ACCENT = QColor("#74d5ff")
_TILE_COLORS = (QColor("#425159"), QColor("#4a5a62"))
_TILE_SEAM = QColor("#303d46")
_FOCUS = QColor("#e6eff7")


@dataclass(frozen=True, slots=True)
class SceneVisual:
    """@brief Renderable faces of one selectable scene object.

    @param id Identifier provided by the scene controller.
    @param name User-visible object name.
    @param faces World-space polygons in metres. +Z is up.
    """

    id: str
    name: str
    faces: tuple["Face", ...]


@dataclass(frozen=True, slots=True)
class _Projection:
    center: QPointF
    scale: float
    target: tuple[float, float, float]
    c: float
    s: float
    rise: float
    reach: float

    def vector(self, x, y, z) -> QPointF:
        across, forward = self.c * x + self.s * y, -self.s * x + self.c * y
        return QPointF(across * self.scale, (self.rise * forward - self.reach * z) * self.scale)

    def point(self, x, y, z) -> QPointF:
        tx, ty, tz = self.target
        return self.center + self.vector(x - tx, y - ty, z - tz)

    def depth(self, x, y, z) -> float:
        return self.reach * (-self.s * x + self.c * y) + self.rise * z

    def ground_delta(self, delta: QPointF) -> tuple[float, float]:
        across = delta.x() / self.scale
        forward = delta.y() / (self.scale * self.rise) if abs(self.rise) >= .025 else 0.
        return self.c * across - self.s * forward, self.s * across + self.c * forward

    def ground_point(self, position: QPointF) -> tuple[float, float]:
        tx, ty, _tz = self.target
        dx, dy = self.ground_delta(position - self.point(tx, ty, 0))
        return tx + dx, ty + dy


def _face_normal(vertices):
    first, second, third = vertices[:3]
    ax, ay, az = (b - a for a, b in zip(first, second))
    bx, by, bz = (b - a for a, b in zip(first, third))
    return ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx


def _face_color(normal, color, selected):
    nx, ny, nz = normal
    length = hypot(nx, ny, nz)
    incident = abs(-.30 * nx - .37 * ny + .88 * nz) / length if length else 0.
    return QColor(color).lighter(round(76 + 39 * incident + (12 if selected else 0)))


class SceneCanvas(QWidget):
    """@brief Display and interact with scene meshes without an OpenGL dependency.

    @param presentation Show a large, undecorated rendering for a presentation viewport.
    `selectionChanged` carries the clicked object ID, or an empty string for the ground.
    `objectMoveRequested` carries a Shift-drag object ID and the ground-plane displacement in metres.
    `modelDropped` carries a palette model ID and the ground-plane placement in metres.
    """

    selectionChanged = Signal(str)
    objectMoveRequested = Signal(str, float, float)
    modelDropped = Signal(str, float, float)

    def __init__(self, parent=None, *, presentation: bool = False):
        super().__init__(parent)
        self.setObjectName("simulation3dCanvas")
        self.setAccessibleName("3D simulation canvas")
        self.setToolTip("Drag to orbit. Middle- or right-drag to pan. Scroll to zoom. Shift-drag to move an object.")
        self.setMinimumSize(360, 260)
        self.setAcceptDrops(True)
        self._presentation = presentation
        self._scene: tuple[SceneVisual, ...] = ()
        self._selection = ""
        self._target = (0., 0., 0.)
        self._extent = (3.6, 3.6)
        self._zoom = 1.
        self._azimuth, self._elevation = _ISOMETRIC
        self._pan = QPointF()
        self._pick_regions: list[tuple[QPolygonF, str]] = []
        self._press_at = None
        self._last_at = None
        self._gesture = ""
        self._dragged = False
        self._moving_id = ""
        self._move_delta = (0., 0.)

    def set_scene(self, objects: Iterable[SceneVisual]) -> None:
        """@brief Replace the displayed geometry while preserving the camera.

        @param objects Renderable instances and their current world-space faces.
        """
        self._scene = tuple(objects)
        self.update()

    def set_selection(self, object_id: str) -> None:
        """@brief Highlight one object without emitting a selection event.

        @param object_id Selected scene ID, or an empty string.
        """
        self._selection = object_id
        self.update()

    def fit_view(self, *, minimum_extent=(.25, .25)) -> None:
        """@brief Center and fit displayed objects at the current camera angle.

        @param minimum_extent Minimum width and height of the projected working area in metres.
        """
        points = [vertex for item in self._scene for face in item.faces for vertex in face.vertices]
        if points:
            c, s = cos(self._azimuth), sin(self._azimuth)
            rise, reach = sin(self._elevation), cos(self._elevation)
            projected = _Projection(QPointF(), 1., (0., 0., 0.), c, s, rise, reach)
            screen = [projected.vector(*point) for point in points]
            depths = [projected.depth(*point) for point in points]
            xmin, xmax = min(point.x() for point in screen), max(point.x() for point in screen)
            ymin, ymax = min(point.y() for point in screen), max(point.y() for point in screen)
            horizontal = (xmin + xmax) / 2
            vertical = (ymin + ymax) / 2
            depth = (min(depths) + max(depths)) / 2
            forward = rise * vertical + reach * depth
            self._target = (c * horizontal - s * forward, s * horizontal + c * forward,
                            rise * depth - reach * vertical)
            self._extent = (max(minimum_extent[0], xmax - xmin), max(minimum_extent[1], ymax - ymin))
        else:
            self._target, self._extent = (0., 0., 0.), (3.6, 3.6)
        self._pan, self._zoom = QPointF(), 1.
        self.update()

    def keep_visible(self, position: tuple[float, float, float]) -> None:
        """@brief Pan when a moving object leaves the central area, preserving the user's camera angle."""
        if self._gesture:
            return
        point = self._projection().point(*position)
        viewport = QRectF(self.rect()).adjusted(self.width() * .22, self.height() * .22,
                                               -self.width() * .22, -self.height() * .22)
        x = min(viewport.right(), max(viewport.left(), point.x()))
        y = min(viewport.bottom(), max(viewport.top(), point.y()))
        correction = QPointF(x, y) - point
        if not correction.isNull():
            self._pan += correction
            self.update()

    def top_view(self) -> None:
        """@brief View the ground plane from +Z."""
        self._set_angle(0., pi / 2)

    def front_view(self) -> None:
        """@brief View the model elevations from the front."""
        self._set_angle(0., 0.)

    def isometric_view(self) -> None:
        """@brief Restore the diagonal three-quarter view."""
        self._set_angle(*_ISOMETRIC)

    def _set_angle(self, azimuth, elevation):
        self._azimuth, self._elevation = azimuth, elevation
        self.update()

    def _projection(self):
        width, height = self._extent
        fill = .94 if self._presentation else .82
        scale = fill * min(self.width() / width, self.height() / height) * self._zoom
        return _Projection(QPointF(self.width() / 2, self.height() / 2) + self._pan,
                           scale, self._target, cos(self._azimuth), sin(self._azimuth),
                           sin(self._elevation), cos(self._elevation))

    def _pick(self, position):
        for polygon, object_id in reversed(self._pick_regions):
            if polygon.containsPoint(position, Qt.FillRule.OddEvenFill):
                return object_id
        return ""

    def _select(self, object_id):
        if object_id != self._selection:
            self.set_selection(object_id)
            self.selectionChanged.emit(object_id)

    def mousePressEvent(self, event):
        button = event.button()
        if button not in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            return super().mousePressEvent(event)
        self._press_at = self._last_at = event.position()
        self._dragged = False
        modifiers = event.modifiers()
        if button != Qt.MouseButton.LeftButton or modifiers & Qt.KeyboardModifier.ControlModifier:
            self._gesture = "pan"
        elif modifiers & Qt.KeyboardModifier.ShiftModifier:
            self._moving_id = self._pick(self._press_at)
            self._gesture = "move" if self._moving_id else "orbit"
            if self._moving_id:
                self._select(self._moving_id)
        else:
            self._gesture = "orbit"
        event.accept()

    def _advance_drag(self, position):
        if not self._dragged:
            if (position - self._press_at).manhattanLength() < 4:
                return
            self._dragged = True
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        delta = position - self._last_at
        self._last_at = position
        if self._gesture == "pan":
            self._pan += delta
        elif self._gesture == "move":
            self._move_delta = self._projection().ground_delta(position - self._press_at)
        else:
            azimuth = (self._azimuth + delta.x() * .012) % (2 * pi)
            elevation = min(pi / 2, max(-pi / 2, self._elevation + delta.y() * .012))
            self._azimuth, self._elevation = azimuth, elevation
        self.update()

    def mouseMoveEvent(self, event):
        if self._press_at is None:
            return super().mouseMoveEvent(event)
        self._advance_drag(event.position())
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._press_at is None:
            return super().mouseReleaseEvent(event)
        self._advance_drag(event.position())
        gesture, dragged, moving_id, move_delta = self._gesture, self._dragged, self._moving_id, self._move_delta
        self._press_at = self._last_at = None
        self._gesture, self._moving_id, self._move_delta = "", "", (0., 0.)
        self.unsetCursor()
        if gesture == "orbit" and not dragged:
            self._select(self._pick(event.position()))
        elif gesture == "move" and dragged and any(move_delta):
            self.objectMoveRequested.emit(moving_id, *move_delta)
        self.update()
        event.accept()

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120
        if not steps:
            steps = event.pixelDelta().y() / 42
        before = self._zoom
        self._zoom = min(40., max(.12, before * 1.18 ** min(20., max(-20., steps))))
        offset = event.position() - QPointF(self.width() / 2, self.height() / 2)
        self._pan = offset + (self._pan - offset) * (self._zoom / before)
        self.update()
        event.accept()

    @staticmethod
    def _model_id(event) -> str:
        mime = event.mimeData()
        if not mime.hasFormat(MODEL_MIME_TYPE):
            return ""
        data = mime.data(MODEL_MIME_TYPE)
        if not 1 <= data.size() <= 64:
            return ""
        identifier = bytes(data).decode("ascii", "replace")
        return identifier if _MODEL_ID.fullmatch(identifier) else ""

    def dragEnterEvent(self, event):
        if self._model_id(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        identifier = self._model_id(event)
        if not identifier:
            event.ignore()
            return
        self.modelDropped.emit(identifier, *self._projection().ground_point(event.position()))
        event.acceptProposedAction()

    def paintEvent(self, _event):
        painter = QPainter(self)
        background = QLinearGradient(0, 0, 0, self.height())
        background.setColorAt(0, QColor("#2a2622" if self._presentation else "#182531"))
        background.setColorAt(1, QColor("#0f0e0d" if self._presentation else "#0f1822"))
        painter.fillRect(self.rect(), background)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        projection = self._projection()
        if not self._presentation:
            self._paint_floor(painter, projection)
        self._paint_faces(painter, projection)
        if not self._presentation:
            self._paint_compass(painter, projection)
        if not self._scene:
            painter.setPen(_FOCUS)
            painter.drawText(self.rect().adjusted(14, 14, -14, -14), Qt.AlignmentFlag.AlignTop,
                             "Choose a model to add it to the scene.")
        painter.end()

    def _paint_floor(self, painter, projection):
        """@brief Draw opaque floor tiles on the same ground plane used for model placement."""
        width, height = self.width(), self.height()
        rise = abs(projection.rise)
        painter.setPen(QPen(_TILE_SEAM, 1))
        if rise < .025:
            axis = projection.point(*projection.target[:2], 0).y()
            painter.drawLine(QPointF(0, axis), QPointF(width, axis))
            return

        # Enlarge tiles as needed to keep seams legible at shallow angles and wide zoom levels.
        desired_size = max(.5, max(28., max(width, height) / 48) / (projection.scale * rise))
        base = 10 ** floor(log10(desired_size))
        size = next(base * multiple for multiple in (1, 2, 5, 10) if base * multiple >= desired_size)
        corners = [projection.ground_point(QPointF(x, y)) for x, y in
                   ((-2, -2), (width + 2, -2), (width + 2, height + 2), (-2, height + 2))]
        ground_x, ground_y = zip(*corners)
        columns = range(floor(min(ground_x) / size), ceil(max(ground_x) / size))
        rows = range(floor(min(ground_y) / size), ceil(max(ground_y) / size))
        step_x = projection.vector(size, 0, 0)
        step_y = projection.vector(0, size, 0)
        viewport = QRectF(0, 0, width, height)
        for row in rows:
            cell = projection.point(columns.start * size, row * size, 0)
            for column in columns:
                polygon = QPolygonF([cell, cell + step_x, cell + step_x + step_y, cell + step_y])
                if polygon.boundingRect().intersects(viewport):
                    painter.setBrush(_TILE_COLORS[(row + column) % 2])
                    painter.drawPolygon(polygon)
                cell += step_x

    def _paint_faces(self, painter, projection):
        faces = []
        for item in self._scene:
            dx, dy = self._move_delta if item.id == self._moving_id else (0., 0.)
            for face in item.faces:
                vertices = face.vertices
                if len(vertices) < 3:
                    continue
                normal = _face_normal(vertices)
                if projection.depth(*normal) <= 0:
                    continue
                points = [(x + dx, y + dy, z) for x, y, z in vertices]
                depth = sum(projection.depth(*point) for point in points) / len(points)
                polygon = QPolygonF([projection.point(*point) for point in points])
                if polygon.boundingRect().intersects(painter.viewport()):
                    faces.append((depth, polygon, item.id, normal, face.color))
        faces.sort(key=lambda face: face[0])
        self._pick_regions = []
        for _depth, polygon, identifier, normal, color in faces:
            selected = identifier == self._selection
            fill = _face_color(normal, color, selected)
            painter.setBrush(fill)
            painter.setPen(QPen(_ACCENT if selected else fill.darker(125), 1 if selected else .65))
            painter.drawPolygon(polygon)
            self._pick_regions.append((polygon, identifier))

    def _paint_compass(self, painter, projection):
        center = QPointF(53, self.height() - 54)
        for label, direction, color in _AXES:
            span = projection.vector(*direction) * (26 / projection.scale)
            if span.manhattanLength() < 3:
                continue
            arrow_end = center + span
            painter.setPen(QPen(QColor(color), 2))
            painter.drawLine(center, arrow_end)
            painter.drawText(arrow_end + span * .23 + QPointF(-4, 4), label)
