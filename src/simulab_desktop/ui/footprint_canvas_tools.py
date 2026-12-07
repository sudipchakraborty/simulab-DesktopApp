"""@brief Shared move, resize, and marquee gestures for footprint canvases."""

from dataclasses import dataclass, replace
from math import atan2, ceil, degrees, floor

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPalette, QPen, QTransform
from PySide6.QtWidgets import QApplication


BODY_OUTLINE = -2
_EDIT_LIMIT = 1000
_MIN_LENGTH = 0.000001
_HANDLE_SIZE = 7
_SIDES = ((-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1))
_RESIZE_CURSORS = (Qt.CursorShape.SizeHorCursor, Qt.CursorShape.SizeFDiagCursor,
                   Qt.CursorShape.SizeVerCursor, Qt.CursorShape.SizeBDiagCursor)


@dataclass(frozen=True)
class EditableBounds:
    """@brief The editable physical bounding box of a pad or centred outline.
    @param x Horizontal centre in millimetres.
    @param y Vertical centre in millimetres.
    @param width Width along the object's local X axis.
    @param height Height along the object's local Y axis.
    @param rotation Counter-clockwise orientation in degrees.
    @param round_shape Keep width and height equal when resizing a circle.
    @param minimum_width Smallest width allowed by the existing drill or outline.
    @param minimum_height Smallest height allowed by the existing drill or outline.
    @param fixed_center Keep the centre stationary during a resize gesture.
    """

    x: float
    y: float
    width: float
    height: float
    rotation: float = 0.0
    round_shape: bool = False
    minimum_width: float = _MIN_LENGTH
    minimum_height: float = _MIN_LENGTH
    fixed_center: bool = False

    def _transform(self):
        return QTransform().translate(self.x, self.y).rotate(-self.rotation)

    def _handle(self, sides):
        return self._transform().map(QPointF(sides[0] * self.width / 2, sides[1] * self.height / 2))

    def _resize(self, sides, delta, snap):
        target = self._handle(sides) + delta
        if snap:
            target = QPointF(round(target.x() / snap) * snap, round(target.y() / snap) * snap)
        transform = self._transform()
        local = transform.inverted()[0].map(target)
        horizontal, vertical = sides

        def bound(value, minimum):
            return max(minimum, min(_EDIT_LIMIT, round(value, 6)))

        if self.round_shape:
            diameter = 2 * (horizontal * local.x() + vertical * local.y()) / (abs(horizontal) + abs(vertical))
            diameter = bound(diameter, max(self.minimum_width, self.minimum_height))
            return replace(self, width=diameter, height=diameter)

        def length(size, position, side, minimum):
            if not side:
                return size
            return bound(2 * side * position if self.fixed_center else size / 2 + side * position, minimum)

        width = length(self.width, local.x(), horizontal, self.minimum_width)
        height = length(self.height, local.y(), vertical, self.minimum_height)
        if self.fixed_center:
            return replace(self, width=width, height=height)
        center = transform.map(QPointF(horizontal * (width - self.width) / 2, vertical * (height - self.height) / 2))
        if max(abs(center.x()), abs(center.y())) > _EDIT_LIMIT:
            return self
        return replace(self, x=round(center.x(), 6), y=round(center.y(), 6), width=width, height=height)


class FootprintCanvasTools:
    """@brief Reuse footprint selection and edit gestures with an injected view.
    @param parent Canvas widget used for cursor, palette and repaint requests.
    @param transform Callable returning the current world-to-view transform.
    @param pick Callable to identify a pad or outline at a view point.
    @param selection_changed Callable receiving the selected primary pad index or None.
    @param commit Callable receiving changed bounds once at gesture release.
    @param snap Callable returning current snap spacing in millimetres, or zero.
    """

    def __init__(self, parent, *, transform, pick, selection_changed, commit, snap):
        self._parent = parent
        self._transform, self._pick = transform, pick
        self._selection_changed, self._commit = selection_changed, commit
        self._snap = snap
        self._items = {}
        self._paths = {}
        self._primary = None
        self.selected = ()
        self.pending = {}
        self._start = None
        self._end = None
        self._active = None
        self._sides = None

    @property
    def active(self) -> bool:
        """@brief Report whether a left-button gesture is still in progress."""
        return self._start is not None

    def set_items(self, items, paths, primary) -> None:
        """@brief Inject editable bounds, real shapes and the inspector's primary pad.
        @param items Mapping of editor IDs to EditableBounds records.
        @param paths Mapping of pad IDs to their current world-coordinate paths.
        @param primary Inspector's selected pad ID, or None.
        """
        if items != self._items:
            self.cancel()
        self._items, self._paths = items, paths
        if primary != self._primary:
            self.selected = () if primary is None else (primary,)
            self._primary = primary
        self.selected = tuple(key for key in self.selected if key in items)

    def clear_selection(self) -> None:
        """@brief Forget the selection when loading a new document."""
        self.selected = ()
        self._primary = None
        self.cancel()

    def _select(self, selected, primary):
        self.selected, self._primary = selected, primary
        self._selection_changed(primary)

    def _handles(self):
        if len(self.selected) != 1:
            return
        key, = self.selected
        box = self.pending.get(key, self._items[key])
        transform = self._transform()
        # Closely spaced handles would capture ordinary clicks through a tiny pad.
        if min(box.width, box.height) * transform.m11() >= 2 * _HANDLE_SIZE:
            for sides in _SIDES:
                yield key, sides, transform.map(box._handle(sides))

    def _handle_at(self, point):
        for key, sides, position in self._handles():
            delta = point - position
            if max(abs(delta.x()), abs(delta.y())) <= _HANDLE_SIZE / 2 + 2:
                return key, sides
        return None

    def _cursor(self, key, sides):
        # Transform the axis itself so rotated pads get the correct screen cursor.
        angle = degrees(atan2(sides[1], sides[0])) - self._items[key].rotation
        return _RESIZE_CURSORS[round(angle / 45) % 4]

    def press(self, point: QPointF) -> None:
        """@brief Begin a resize, move, or marquee gesture at a viewport point."""
        handle = self._handle_at(point)
        key, sides = handle if handle is not None else (self._pick(point), None)
        if key is not None:
            selected = self.selected if key in self.selected else (key,)
            self._select(selected, None if key == BODY_OUTLINE else key)
        self._active, self._sides = key, sides
        self._start = self._end = point
        self.pending = {}
        self._parent.update()

    def move(self, point: QPointF) -> None:
        """@brief Update hover feedback or the current gesture preview."""
        if self.active:
            self._end = point
            self.pending = self._changes(point)
            handle = (self._active, self._sides) if self._sides else None
        else:
            handle = self._handle_at(point)
        self._parent.setCursor(self._cursor(*handle) if handle else Qt.CursorShape.ArrowCursor)
        self._parent.update()

    def _real_drag(self, point):
        return (point - self._start).manhattanLength() >= QApplication.startDragDistance()

    def _changes(self, point):
        key = self._active
        if key is None or not self._real_drag(point):
            return {}
        inverse = self._transform().inverted()[0]
        delta = inverse.map(point) - inverse.map(self._start)
        box = self._items[key]
        if self._sides:
            updated = box._resize(self._sides, delta, self._snap())
            return {key: updated} if updated != box else {}
        if key == BODY_OUTLINE:
            return {}
        moving = {item: self._items[item] for item in self.selected}
        dx = self._bounded_delta(box.x, delta.x(), [item.x for item in moving.values()])
        dy = self._bounded_delta(box.y, delta.y(), [item.y for item in moving.values()])
        if not dx and not dy:
            return {}
        return {item: replace(bounds, x=round(bounds.x + dx, 6), y=round(bounds.y + dy, 6))
                for item, bounds in moving.items()}

    def _bounded_delta(self, origin, delta, positions):
        minimum, maximum = -_EDIT_LIMIT - min(positions), _EDIT_LIMIT - max(positions)
        spacing = self._snap()
        if spacing:
            low = ceil((origin + minimum) / spacing)
            high = floor((origin + maximum) / spacing)
            if low <= high:
                index = round((origin + delta) / spacing)
                return max(low, min(high, index)) * spacing - origin
        return max(minimum, min(maximum, delta))

    def release(self, point: QPointF) -> None:
        """@brief Finish a gesture and commit its geometry as a single change."""
        if self._active is None:
            selected = ()
            if self._real_drag(point):
                rect = self._transform().inverted()[0].mapRect(QRectF(self._start, point).normalized())
                selected = tuple(key for key, path in self._paths.items() if path.intersects(rect))
            primary = self._primary if self._primary in selected else next(iter(selected), None)
            self._select(selected, primary)
        else:
            changed = self._changes(point)
            if changed:
                self._commit(changed)
        self.cancel()
        self.move(point)

    def cancel(self) -> None:
        """@brief Discard the uncommitted move, resize, or marquee."""
        self._start = self._end = self._active = self._sides = None
        self.pending = {}
        self._parent.setCursor(Qt.CursorShape.ArrowCursor)
        self._parent.update()

    def paint(self, painter) -> None:
        """@brief Draw the selection handles and marquee in viewport pixels."""
        palette = self._parent.palette()
        accent = palette.color(QPalette.ColorRole.Highlight)
        painter.setPen(QPen(accent, 1))
        painter.setBrush(palette.color(QPalette.ColorRole.Base))
        for _key, _sides, point in self._handles():
            half = _HANDLE_SIZE / 2
            painter.drawRect(QRectF(point.x() - half, point.y() - half, _HANDLE_SIZE, _HANDLE_SIZE))
        if self.active and self._active is None and self._real_drag(self._end):
            painter.setPen(QPen(accent, 1, Qt.PenStyle.DashLine))
            accent.setAlpha(45)
            painter.setBrush(accent)
            painter.drawRect(QRectF(self._start, self._end).normalized())
