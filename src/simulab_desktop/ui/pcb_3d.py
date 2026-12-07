"""@brief Interactive native 3D board inspection with no external program or GPU dependency."""

from math import cos, hypot, pi, sin
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPolygonF, QTransform
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..pcb.native_document import load_board
from ..pcb.scene_3d import Board3DScene, board_3d_scene
from ..pcb.title_block import read_pcb_title


_BACKGROUND = QColor("#17212b")
_FACE_COLORS = (QColor("#28715a"), QColor("#b1783b"), QColor("#e7b964"), QColor("#eaf0e2"))


def _paths(surface):
    def path_for(polygons):
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.OddEvenFill)
        for polygon in polygons:
            for ring in (polygon.outline, *polygon.holes):
                path.addPolygon(QPolygonF([QPointF(*point) for point in ring]))
                path.closeSubpath()
        return path

    # Keep overlapping copper/pad polygons separate so their intersection remains filled.
    return ((path_for(surface.substrate),), *(tuple(path_for((shape,)) for shape in polygons)
                                            for polygons in (surface.copper, surface.pads, surface.silk)))


class Board3DView(QWidget):
    """@brief Orbit, pan and zoom a real board extrusion rendered with Qt."""

    def __init__(self, scene: Board3DScene, parent=None):
        super().__init__(parent)
        self.setObjectName("pcb3DCanvas")
        self.setAccessibleName("Interactive PCB 3D canvas")
        self.setMinimumSize(450, 320)
        self._scene = scene
        self._faces = _paths(scene.front), _paths(scene.back)
        self._walls = []
        for polygon in scene.substrate:
            for ring in (polygon.outline, *polygon.holes):
                for first, last in zip(ring, (*ring[1:], ring[0])):
                    dx, dy = last[0] - first[0], last[1] - first[1]
                    length = hypot(dx, dy)
                    if length:
                        self._walls.append((first, last, dy / length, -dx / length))
        self._drag_at = None
        self._orbiting = False
        self.reset_view()

    def reset_view(self):
        """@brief Fit the board and restore an angled view of its front face."""
        self._set_view(-pi / 7, pi / 3)

    def front_view(self):
        """@brief Fit the board viewed directly from the front copper side."""
        self._set_view(0., 0.)

    def back_view(self):
        """@brief Fit the board viewed directly from the back copper side."""
        self._set_view(pi, pi)

    def _set_view(self, yaw, pitch):
        self._yaw, self._pitch, self._zoom = yaw, pitch, 1.
        self._pan = QPointF()
        self.update()

    def mousePressEvent(self, event):
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            self._drag_at = event.position()
            self._orbiting = event.button() == Qt.MouseButton.LeftButton
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_at is None:
            return
        delta = event.position() - self._drag_at
        self._drag_at = event.position()
        if self._orbiting:
            self._yaw += delta.x() * .012
            self._pitch = min(pi, max(0., self._pitch + delta.y() * .012))
        else:
            self._pan += delta
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag_at is not None:
            self._drag_at = None
            self.unsetCursor()
            event.accept()

    def wheelEvent(self, event):
        before = self._zoom
        self._zoom = min(40., max(.15, before * 1.18 ** (event.angleDelta().y() / 120.)))
        ratio = self._zoom / before
        offset = event.position() - QPointF(self.width() / 2, self.height() / 2)
        self._pan = offset + (self._pan - offset) * ratio
        self.update()
        event.accept()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), _BACKGROUND)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        x1, y1, x2, y2 = self._scene.bounds
        vx, vy = (x1 + x2) / 2, (y1 + y2) / 2
        x_size, y_size = x2 - x1, y2 - y1
        c, s = cos(self._yaw), sin(self._yaw)
        cp, sp = cos(self._pitch), sin(self._pitch)
        fit = min(self.width(), self.height()) * .85 / hypot(x_size, y_size, self._scene.thickness)
        scale = fit * self._zoom
        center = QPointF(self.width() / 2, self.height() / 2) + self._pan
        height = self._scene.thickness / 2

        def transfer(z):
            return QTransform(scale * c, scale * s * cp, -scale * s, scale * c * cp,
                              center.x() - scale * (c * vx - s * vy),
                              center.y() - scale * (cp * (s * vx + c * vy) + z * sp))

        upper, lower = transfer(height), transfer(-height)
        if sp > .0001:
            self._paint_walls(painter, upper, lower, c, s)
        painter.setTransform(upper if cp >= 0 else lower)
        for paths, color in zip(self._faces[0 if cp >= 0 else 1], _FACE_COLORS):
            painter.setBrush(color)
            for path in paths:
                painter.drawPath(path)
        painter.end()

    def _paint_walls(self, painter, upper, lower, c, s):
        faces = []
        for first, last, nx, ny in self._walls:
            if nx * s + ny * c > 0:
                center_x, center_y = (first[0] + last[0]) / 2, (first[1] + last[1]) / 2
                faces.append((center_x * s + center_y * c, first, last, nx, ny))
        for _depth, first, last, nx, ny in sorted(faces, key=lambda face: face[0]):
            shade = int(18 * (1 + nx * .6 - ny * .8))
            painter.setBrush(QColor(46 + shade, 58 + shade, 35 + shade))
            first, last = QPointF(*first), QPointF(*last)
            painter.drawPolygon(QPolygonF([upper.map(first), upper.map(last), lower.map(last), lower.map(first)]))


def show_pcb_3d(board_path: str | Path, parent=None) -> QDialog:
    """@brief Open a nonmodal, interactive 3D view of the active board sheet."""
    path = Path(board_path)
    document = load_board(path)
    view = board_3d_scene(document)
    dialog = QDialog(parent)
    name = read_pcb_title(document).title or path.stem
    dialog.setWindowTitle(f"3D View · {name}")
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    canvas = Board3DView(view, dialog)
    controls = QHBoxLayout()
    for label, action in (("Front", canvas.front_view), ("Back", canvas.back_view), ("Reset View", canvas.reset_view)):
        button = QPushButton(label, dialog)
        button.clicked.connect(action)
        controls.addWidget(button)
    controls.addStretch()
    close = QPushButton("Close", dialog)
    close.clicked.connect(dialog.close)
    controls.addWidget(close)
    instructions = QLabel("Drag to rotate. Right-drag to pan. Scroll to zoom.", dialog)
    details = QLabel(f"PCB thickness {view.thickness:g} mm. Component body models are unavailable in this view.", dialog)
    details.setWordWrap(True)
    layout = QVBoxLayout(dialog)
    layout.addLayout(controls)
    layout.addWidget(canvas, 1)
    layout.addWidget(instructions)
    layout.addWidget(details)
    dialog.resize(860, 620)
    dialog.show()
    return dialog
