"""@brief Marquee selection, object transforms and resize gestures for a PCB viewport."""

from dataclasses import dataclass
from math import isclose

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainterPath, QPainterPathStroker, QPen, QTransform
from PySide6.QtWidgets import QApplication, QGraphicsItem
from shiboken6 import isValid

from .pcb_object_geometry import IMAGE_EDGE_HANDLE_START, canvas_objects
from .pcb_reference_images import stretched_reference_png


_LEFT = Qt.MouseButton.LeftButton
_RIGHT = Qt.MouseButton.RightButton
_CONTROL = Qt.KeyboardModifier.ControlModifier


@dataclass
class _Gesture:
    mode: str
    screen_start: QPoint
    board_start: QPointF
    handle: int = -1
    additive: bool = False
    running: bool = False
    angle: int = 0
    cursor: QPointF | None = None


class PcbObjectSelection(QObject):
    """@brief Add direct selection and transforms to a native PCB canvas.
    @param preview Board view providing board/scene coordinate transforms.
    @param commit Callback accepting one label and revision-scoped native edit request.
    @param copy_objects Optional callback that serializes a selection from the main document.
    @param parent Optional Qt owner for the controller.
    """

    selection_changed = Signal()
    error = Signal(str)

    def __init__(self, preview, commit, *, copy_objects=None, parent=None):
        super().__init__(parent or preview)
        self.preview = preview
        self._commit = commit
        self._copy_objects = copy_objects
        self._clipboard = ()
        self._clip_bounds = QRectF()
        self._paste_count = 0
        self._info, self._design, self._layers = {}, {}, ()
        self._objects = {}
        self._ids = ()
        self._ready = False
        self._gesture = None
        self._right_press = None
        self._overlay = None
        self._handles = []
        self._selected_path = QPainterPath()
        self._ink = QColor("#00a7b6")
        preview.installEventFilter(self)
        preview.viewport().installEventFilter(self)

    @property
    def selected_ids(self):
        """@brief Return the current selection's persistent native object identifiers."""
        return self._ids

    def set_ready(self, ready):
        """@brief Enable gestures when the displayed board can accept a new transaction."""
        self._ready = bool(ready)
        if not self._ready and self._gesture is not None:
            self._abort()

    def set_design(self, info, design, layers):
        """@brief Bind selection geometry to a freshly displayed board snapshot."""
        self._info, self._design = info, design
        self.set_layers(layers)

    def set_layers(self, layers):
        """@brief Update selection when the host redraws or changes visible layers."""
        self._layers = tuple(layers)
        self._objects = {item.key: item for item in canvas_objects(self._info, self._design, self._layers)}
        self._gesture = None
        self.select_ids(self._ids)

    def has_selection(self):
        """@brief Tell the host whether object actions have a selection to operate on."""
        return bool(self._ids)

    def can_paste(self):
        """@brief Tell the host whether a copied PCB selection is available."""
        return bool(self._clipboard)

    def select_ids(self, ids):
        """@brief Rebind selected object IDs, retaining only items on visible layers."""
        identities = tuple(dict.fromkeys(key for key in ids if key in self._objects))
        old = self._ids
        self._ids = identities
        self._selected_path = QPainterPath()
        for key in identities:
            self._selected_path.addPath(self._objects[key].path)
        self._draw_selection()
        if old != identities:
            self.selection_changed.emit()

    def clear(self):
        """@brief Clear the active gesture and all canvas highlights."""
        self._abort()
        self.select_ids(())
        self.preview._pick_placement(None)
        self.preview._pick_track(None)

    def copy(self):
        """@brief Copy the selected native objects to the reusable PCB clipboard."""
        if self._ready and self._ids and self._copy_objects is not None:
            try:
                copied = self._copy_objects(self._ids)
            except (OSError, ValueError) as error:
                self.error.emit(str(error))
                return
            self._clipboard = tuple(copied)
            self._clip_bounds = self._selected_path.boundingRect()
            self._paste_count = 0
            self.selection_changed.emit()

    def paste(self):
        """@brief Paste independent copies, offset horizontally from the original selection."""
        if self._ready and self._clipboard:
            self._paste_count += 1
            offset = (self._clip_bounds.width() + 2.) * self._paste_count
            self._commit("Paste PCB objects", {"operation": "edit-objects", "action": "paste", "items": self._clipboard,
                                               "dx": offset, "dy": 1.})

    def delete(self):
        """@brief Delete the selection in a single native undo transaction."""
        self._apply("Delete PCB objects", "delete")

    def rotate(self, clockwise=False):
        """@brief Rotate the selection 90 degrees around its centre."""
        if self._ids:
            pivot = self._selected_path.boundingRect().center().toTuple()
            self._apply("Rotate PCB objects", "rotate", pivot=pivot, angle=-90 if clockwise else 90)

    def move(self, dx, dy):
        """@brief Move the selection by a delta expressed in board millimetres."""
        self._apply("Move PCB objects", "move", dx=dx, dy=dy)

    def _apply(self, label, action, **fields):
        if self._ready and self._ids:
            self._commit(label, self._request(action, **fields))

    def _request(self, action, **fields):
        return {"operation": "edit-objects", "action": action, "ids": self._ids, **fields}

    def _abort(self):
        if self._gesture is not None:
            self.preview.drag_preview_finished.emit(None)
            self._gesture = None
            self._draw_selection()

    def _drop_handles(self):
        for item in self._handles:
            if isValid(item):
                self.preview.scene().removeItem(item)
        self._handles.clear()

    def _draw(self, path, *, marquee=False):
        scene_path = self.preview.board_path_to_scene(path)
        if scene_path is None or scene_path.isEmpty():
            if self._overlay is not None and isValid(self._overlay):
                self._overlay.hide()
            return
        pen = QPen(self._ink, 1.5, Qt.PenStyle.DashLine if marquee else Qt.PenStyle.SolidLine)
        pen.setCosmetic(True)
        brush = QColor(0, 167, 182, 35 if marquee else 0)
        if self._overlay is None or not isValid(self._overlay):
            self._overlay = self.preview.scene().addPath(scene_path, pen, brush)
            self._overlay.setZValue(8)
            self._overlay.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        else:
            self._overlay.setPath(scene_path)
            self._overlay.setPen(pen)
            self._overlay.setBrush(brush)
            self._overlay.show()

    def _draw_selection(self):
        self._draw(self._selected_path)
        self._drop_handles()
        if len(self._ids) == 1:
            selected = self._objects[self._ids[0]]
            if selected.locked:
                return
            pen = QPen(self._ink, 1.25)
            pen.setCosmetic(True)
            for handle in selected.handles:
                path = QPainterPath(handle)
                path.lineTo(handle + QPointF(.001, 0.))
                position = self.preview.board_path_to_scene(path)
                if position is not None:
                    item = self.preview.scene().addRect(-3.5, -3.5, 7., 7., pen, QColor("#ecf8f9"))
                    item.setPos(position.pointAtPercent(0.))
                    item.setZValue(9)
                    item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
                    item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                    self._handles.append(item)

    def _selected_handle(self, point):
        if len(self._ids) == 1 and not self._objects[self._ids[0]].locked:
            distances = [((self.preview._viewport_point(handle.x(), handle.y()) - point).manhattanLength(), index)
                         for index, handle in enumerate(self._objects[self._ids[0]].handles)]
            distance, index = min(distances, default=(10, -1))
            if distance <= 9:
                return index
        return -1

    def _pick(self, point, board):
        nearby = self.preview.board_coordinates(point + QPoint(6, 0))
        tolerance = abs(nearby.x() - board.x()) if nearby is not None else .25
        stroker = QPainterPathStroker()
        for item in self._objects.values():
            if item.path.boundingRect().adjusted(-tolerance, -tolerance, tolerance, tolerance).contains(board):
                if item.filled and item.path.contains(board):
                    return item
                stroker.setWidth(tolerance * 2 + item.row.get("width", 0.) if item.kind != "image" else tolerance * 2)
                if stroker.createStroke(item.path).contains(board):
                    return item
        return None

    def _start(self, event, point, board):
        handle = self._selected_handle(point)
        if handle >= 0:
            self._gesture = _Gesture("resize", point, board, handle=handle)
            return True
        picked = self._pick(point, board)
        additive = bool(event.modifiers() & _CONTROL)
        if picked is None:
            if not additive:
                self.clear()
            self._gesture = _Gesture("marquee", point, board, additive=additive)
            return True
        if additive:
            self.select_ids((key for key in self._ids if key != picked.key) if picked.key in self._ids
                            else (*self._ids, picked.key))
            return True
        if picked.key not in self._ids:
            self.select_ids((picked.key,))
        if len(self._ids) == 1 and picked.kind in {"track", "footprint"}:
            return False  # The dedicated canvas gesture provides connected copper feedback.
        self.preview._pick_placement(None)
        self.preview._pick_track(None)
        if not any(self._objects[key].locked for key in self._ids):
            self._gesture = _Gesture("move", point, board)
        return True

    def _drag(self, gesture, board):
        delta = board - gesture.board_start
        if gesture.mode == "marquee":
            outline = QPainterPath()
            outline.addRect(QRectF(gesture.board_start, board).normalized())
            self._draw(outline, marquee=True)
            return None
        if gesture.mode == "resize":
            item = self._objects[self._ids[0]]
            edge_handle = item.kind == "image" and gesture.handle >= IMAGE_EDGE_HANDLE_START
            target = item.handles[gesture.handle] + delta if edge_handle else board
            target = self.preview.snap_board_point(target, decimals=4)
            fields, path = item.resize(gesture.handle, target)
            self._draw(path)
            return self._request("resize", **fields)
        delta = self.preview.snap_board_point(delta, decimals=4)
        transform = QTransform()
        transform.translate(delta.x(), delta.y())
        if gesture.angle:
            center = self._selected_path.boundingRect().center()
            transform.translate(center.x(), center.y())
            transform.rotate(-gesture.angle)
            transform.translate(-center.x(), -center.y())
        self._draw(transform.map(self._selected_path))
        fields = {"dx": delta.x(), "dy": delta.y()}
        if gesture.angle:
            return self._request("rotate", **fields, angle=gesture.angle, pivot=center.toTuple())
        return self._request("move", **fields)

    def _commit_drag(self, gesture, board):
        self._drop_handles()
        request = self._drag(gesture, board)
        if "image_size" in request:
            try:
                changed = self._prepare_image_stretch(request, gesture.handle)
            except ValueError as error:
                changed = False
                self.error.emit(str(error))
            if not changed:
                self.preview.drag_preview_finished.emit(None)
                self._draw_selection()
                return
        self.preview.drag_preview_finished.emit(request)
        label = {"resize": "Resize PCB object", "move": "Move PCB objects", "rotate": "Rotate PCB objects"}
        self._commit(label[request["action"]], request)

    def _prepare_image_stretch(self, request, handle):
        item = self._objects[self._ids[0]]
        image = item.row
        axis = request["image_axis"]
        changed = 0 if axis == "x" else 1
        initial = image["width"] if changed == 0 else image["height"]
        if isclose(request["image_size"][changed], initial):
            return False
        png, size = stretched_reference_png(image["payload"], request["image_size"], axis)
        if isclose(size[changed], initial):
            return False
        # Move the center by half the actual size change so the opposite edge stays put.
        center = QPointF(*image["center"])
        handle_offset = item.handles[handle] - center
        center += handle_offset * (size[changed] / initial - 1.)
        request.update(png=png, image_size=size, image_center=center.toTuple())
        return True

    def _marquee(self, gesture, point, board):
        rect = QRectF(gesture.board_start, board).normalized()
        # Right-to-left boxes also select objects crossing the box boundary.
        crossing = point.x() < gesture.screen_start.x()
        identities = tuple(item.key for item in self._objects.values() if (
            item.path.intersects(rect) if crossing else rect.contains(item.path.boundingRect())))
        self.select_ids((*self._ids, *identities) if gesture.additive else identities)

    def _key(self, event):
        key = event.key()
        gesture = self._gesture
        if key == Qt.Key.Key_Escape and (self._ids or gesture is not None):
            native_drag = self.preview.board_gesture_in_progress()
            self.clear()
            return not native_drag
        if gesture is not None and gesture.mode == "move" and key == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                gesture.angle = (gesture.angle - 90) % 360
                gesture.running = True
                self._drop_handles()
                self.preview.drag_preview_requested.emit(self._drag(gesture, gesture.cursor or gesture.board_start))
            return True
        if event.modifiers() & _CONTROL:
            if key == Qt.Key.Key_C and self.has_selection():
                self.copy()
                return True
            if key == Qt.Key.Key_V and self.can_paste():
                self.paste()
                return True
        elif self._ids and not event.isAutoRepeat():
            if key == Qt.Key.Key_Delete:
                self.delete()
                return True
            if key == Qt.Key.Key_R:
                if self._ids == (self.preview._selected_footprint,):
                    return False  # Preserve the dedicated rotation about the footprint's placement anchor.
                self.rotate(bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
                return True
        return False

    def eventFilter(self, watched, event):
        """@brief Handle selection input while the canvas is in object-selection mode."""
        if not isValid(self.preview):
            return False
        kind = event.type()
        if kind == QEvent.Type.FocusOut and watched is self.preview:
            self._abort()
        if not self._ready:
            return False
        if self.preview.property("pcbDrawingMode") or self.preview.route_mode_active():
            return False
        if watched is self.preview and kind == QEvent.Type.KeyPress:
            return self._key(event)
        if watched is not self.preview.viewport() or kind not in {QEvent.Type.MouseButtonPress,
                QEvent.Type.MouseMove, QEvent.Type.MouseButtonRelease}:
            return False
        point = event.position().toPoint()
        if kind == QEvent.Type.MouseButtonPress and event.button() == _RIGHT:
            self._right_press = point
            self.preview.setProperty("pcbSelectionClearing", False)
            self._abort()
            return False
        if kind == QEvent.Type.MouseButtonRelease and event.button() == _RIGHT:
            start, self._right_press = self._right_press, None
            if (start is not None and not self.preview._pan_active and self._ids
                    and (point - start).manhattanLength() < QApplication.startDragDistance()):
                self.preview.setProperty("pcbSelectionClearing", True)
                self.clear()
            return False  # Right-drag pans the canvas without discarding the selection.
        board = self.preview.board_coordinates(point)
        if board is None:
            return False
        if kind == QEvent.Type.MouseButtonPress and event.button() == _LEFT:
            claimed = self._start(event, point, board)
            if claimed:
                self.preview.setFocus(Qt.FocusReason.MouseFocusReason)
            return claimed
        gesture = self._gesture
        if gesture is None:
            return False
        if kind == QEvent.Type.MouseMove:
            gesture.cursor = board
            if (point - gesture.screen_start).manhattanLength() >= QApplication.startDragDistance():
                if not gesture.running:
                    self._drop_handles()
                gesture.running = True
            if gesture.running:
                request = self._drag(gesture, board)
                if request is not None:
                    self.preview.drag_preview_requested.emit(request)
            return True
        if kind == QEvent.Type.MouseButtonRelease and event.button() == _LEFT:
            self._gesture = None
            dragged = (point - gesture.screen_start).manhattanLength() >= QApplication.startDragDistance()
            if (gesture.running or dragged) and gesture.mode == "marquee":
                self._marquee(gesture, point, board)
            elif dragged or gesture.angle:
                self._commit_drag(gesture, board)
            else:
                if gesture.running:
                    self.preview.drag_preview_finished.emit(None)
                self._draw_selection()
            return True
        return False
