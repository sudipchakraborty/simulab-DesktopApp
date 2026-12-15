"""@brief Render an independent pinhole camera from the live 3D scene geometry."""

from dataclasses import dataclass
from math import cos, radians, sin, sqrt, tan

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPen, QPolygonF

from .simulation3d_canvas import SceneVisual, _face_color, _face_normal


_UP = (0., 0., 1.)
_NEAR = .15


def _dot(left, right):
    return sum(a * b for a, b in zip(left, right, strict=True))


def _cross(left, right):
    x, y, z = left
    u, v, w = right
    return y * w - z * v, z * u - x * w, x * v - y * u


def _unit(vector):
    length = sqrt(_dot(vector, vector))
    if length < 1e-8:
        raise ValueError("The camera needs a direction that is not vertical.")
    return tuple(value / length for value in vector)


def _subtract(left, right):
    return tuple(a - b for a, b in zip(left, right, strict=True))


def _clip_near(vertices):
    """@brief Clip a camera-space polygon against the near plane before projection."""
    clipped = []
    previous = vertices[-1]
    for current in vertices:
        previous_visible, visible = previous[2] >= _NEAR, current[2] >= _NEAR
        if visible != previous_visible:
            fraction = (_NEAR - previous[2]) / (current[2] - previous[2])
            clipped.append(tuple(a + (b - a) * fraction for a, b in zip(previous, current, strict=True)))
        if visible:
            clipped.append(current)
        previous = current
    return clipped


@dataclass(frozen=True, slots=True)
class SceneCamera:
    """@brief Position a fixed perspective camera relative to an asset's saved pose.

    @param eye Local camera lens position, in metres.
    @param target Local point at the center of the camera view.
    @param field_of_view Horizontal field of view in degrees.
    """

    eye: tuple[float, float, float]
    target: tuple[float, float, float]
    field_of_view: float = 76.

    def placed(self, position: tuple[float, float, float], yaw: float) -> "SceneCamera":
        """@brief Convert an asset-local camera to the scene's world coordinates."""
        angle = radians(yaw)
        cosine, sine = cos(angle), sin(angle)
        px, py, pz = position
        eye, target = ((px + cosine * x - sine * y, py + sine * x + cosine * y, pz + z)
                       for x, y, z in (self.eye, self.target))
        return SceneCamera(eye, target, self.field_of_view)

    def capture(self, visuals: list[SceneVisual], *, width: int, height: int, caption: str = "",
                timestamp: str = "") -> QImage:
        """@brief Return a live scene image from this camera without using the editor view."""
        if width <= 0 or height <= 0 or not 0 < self.field_of_view < 180:
            raise ValueError("Use a positive image size and a camera field of view below 180 degrees.")
        forward = _unit(_subtract(self.target, self.eye))
        right = _unit(_cross(forward, _UP))
        up = _cross(right, forward)
        focal = width / (2. * tan(radians(self.field_of_view) / 2.))
        center_x, center_y = width / 2., height / 2.
        viewport = QRectF(0, 0, width, height)
        faces = []
        for item in visuals:
            for face in item.faces:
                if len(face.vertices) < 3:
                    continue
                normal = _face_normal(face.vertices)
                if _dot(normal, _subtract(self.eye, face.vertices[0])) <= 0:
                    continue
                relative = [_subtract(vertex, self.eye) for vertex in face.vertices]
                projected = _clip_near([(_dot(point, right), _dot(point, up), _dot(point, forward))
                                        for point in relative])
                if len(projected) < 3:
                    continue
                polygon = QPolygonF([QPointF(center_x + focal * x / depth, center_y - focal * y / depth)
                                     for x, y, depth in projected])
                if viewport.intersects(polygon.boundingRect()):
                    faces.append((sum(point[2] for point in projected) / len(projected), polygon, face.color, normal))

        image = QImage(width, height, QImage.Format.Format_RGB32)
        painter = QPainter(image)
        try:
            sky = QLinearGradient(0., 0., 0., float(height))
            sky.setColorAt(0., QColor("#7dabc4"))
            sky.setColorAt(1., QColor("#dfdfd1"))
            painter.fillRect(viewport, sky)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            for _, polygon, color, normal in sorted(faces, key=lambda entry: entry[0], reverse=True):
                shade = _face_color(normal, color, False)
                painter.setBrush(shade)
                painter.setPen(QPen(shade.darker(115), .55))
                painter.drawPolygon(polygon)
            self._paint_caption(painter, width, height, caption, timestamp)
        finally:
            painter.end()
        return image

    @staticmethod
    def _paint_caption(painter, width, height, caption, timestamp):
        font = QFont("Segoe UI")
        font.setPixelSize(13)
        painter.setFont(font)
        for text, bottom_right in ((caption, False), (timestamp, True)):
            if not text:
                continue
            label_width = painter.fontMetrics().horizontalAdvance(text) + 20
            x, y = (width - label_width - 10, height - 36) if bottom_right else (10, 10)
            painter.fillRect(QRectF(x, y, label_width, 26), QColor(12, 22, 28, 205))
            painter.setPen(QColor("#f0f8f6"))
            painter.drawText(QPointF(x + 10, y + 17), text)
