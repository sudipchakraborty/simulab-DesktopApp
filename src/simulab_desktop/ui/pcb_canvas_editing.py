"""@brief Pointer and keyboard editing over a board view with millimetre coordinates."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QContextMenuEvent, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QGraphicsView

from ..pcb.manual_route import route_leg, route_segments
from ..pcb.native_edits import footprint_request
from .editor_preferences import editor_preferences
from .pcb_edit_preview import placement_drag_artwork, placement_transform


_ROUTE_COLORS = {"F.Cu": "#ec765c", "B.Cu": "#6ca8f5"}


@dataclass
class _FootprintDrag:
    """@brief Keep artwork and rotation together until the pointer releases the footprint."""

    identity: str
    start: QPoint
    cursor: QPoint
    artwork: QPainterPath
    rotation: int = 0


class BoardCanvasGestures(QGraphicsView):
    """@brief Convert board gestures to persistent edit requests for the host workspace.

    @param highlight_footprint Callback receiving board-space footprint bounds and an optional focus flag.
    """

    footprint_selected = Signal(object)
    footprint_move_requested = Signal(str, float, float)
    footprint_transform_requested = Signal(str, float, float, float)
    footprint_rotate_requested = Signal(str, int)
    footprint_flip_requested = Signal(str)
    footprint_context_requested = Signal(str, QPoint)
    track_selected = Signal(object)
    track_context_requested = Signal(str, QPoint)
    track_move_requested = Signal(str, float, float)
    track_delete_requested = Signal()
    route_requested = Signal(str, str, object)
    layered_route_requested = Signal(str, str, object)
    route_mode_ended = Signal()
    route_layer_changed = Signal(str)
    route_via_armed = Signal(bool)
    routing_prompt = Signal(str)
    drag_preview_requested = Signal(object)
    drag_preview_finished = Signal(object)

    def __init__(self, highlight_footprint):
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.viewport().setMouseTracking(True)
        self._highlight_footprint = highlight_footprint
        self._board_to_scene = None
        self._footprints = {}
        self._selected_footprint = None
        self._tracks = {}
        self._selected_track = None
        self._track_highlight = None
        self._editing_enabled = True
        self._placement_enabled = True
        self._track_editing_enabled = True
        self._placement_press = None
        self._placement_ghost = None
        self._track_press = None
        self._track_ghost = None
        self._connected_drag = False
        self._pan_press = None
        self._pan_active = False
        self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        self._route_mode = False
        self._routing_enabled = True
        self._route_pads = ()
        self._route_start = None
        self._route_steps = []
        self._route_ghosts = {}
        self._route_layer = "F.Cu"
        self._route_layers = ("F.Cu", "B.Cu")
        self._route_width = .2
        self._route_geometry = "free"
        self._route_first_layer = self._route_layer
        self._route_next_layer = None
        self._route_cursor = None
        self._preferences = editor_preferences()
        self._preferences.grid_resolution_changed.connect(self._refresh_route_sketch)

    @staticmethod
    def _identity(placement):
        return placement.get("uuid") or placement.get("reference")

    def set_footprints(self, placements) -> None:
        """@brief Set the displayed footprint locations for picking and editing.
        @param placements Native board placement rows with identity, bounds, anchor and lock state.
        """
        self._clear_drag()
        self._footprints = {self._identity(part): part for part in placements}
        self.select_placement(self._selected_footprint)

    def select_placement(self, identity: str | None, *, focus: bool = False) -> None:
        """@brief Synchronize selection from the host without emitting another selection request.
        @param identity Footprint UUID, legacy reference, or None.
        @param focus Center and zoom to the selected footprint.
        """
        placement = self._footprints.get(identity)
        self._selected_footprint = identity if placement is not None else None
        self._highlight_footprint(placement.get("bounds") if placement else None, focus=focus)

    def set_editing_enabled(self, enabled: bool) -> None:
        """@brief Temporarily gate board edits while the host commits or refreshes its board.
        @param enabled Allow mutating gestures on the loaded board.
        """
        self._editing_enabled = enabled
        if not enabled:
            self._clear_drag()
            self._clear_track_drag()
            self._clear_route()
        self.show_pointer()

    def set_route_pads(self, pads) -> None:
        """@brief Install selectable copper pad anchors from the native board.
        @param pads Rows with UUID, coordinate, reference, pad number and assigned net.
        """
        self._clear_route()
        self._route_pads = tuple(pads)

    def set_placement_enabled(self, enabled: bool) -> None:
        """@brief Gate footprint transforms independently while copper edits are pending.
        @param enabled Allow drag, rotation and flip requests.
        """
        self._placement_enabled = enabled
        if not enabled:
            self._clear_drag()

    def set_routing_enabled(self, enabled: bool) -> None:
        """@brief Gate routing independently when the host is saving other board edits.
        @param enabled Allow new route sketches on the currently shown board.
        """
        self._routing_enabled = enabled
        if not enabled:
            self._clear_route()
        self.show_pointer()

    def set_track_editing_enabled(self, enabled: bool) -> None:
        """@brief Gate moving copper segments independently of placement and routing.
        @param enabled Accept native copper drag gestures on the loaded board.
        """
        self._track_editing_enabled = enabled
        if not enabled:
            self._clear_track_drag()

    def route_in_progress(self) -> bool:
        """@brief Return whether a pad has been picked to start the current route."""
        return self._route_start is not None

    def route_mode_active(self) -> bool:
        """@brief Return whether pointer clicks currently sketch copper."""
        return self._route_mode and self._editing_enabled and self._routing_enabled

    def show_pointer(self) -> None:
        """@brief Synchronize the cursor with the active canvas tool."""
        if self._pan_active:
            shape = Qt.CursorShape.ClosedHandCursor
        elif self.route_mode_active() or self.property("pcbDrawingMode"):
            shape = Qt.CursorShape.CrossCursor
        else:
            shape = Qt.CursorShape.ArrowCursor
        self.viewport().setCursor(shape)

    def board_gesture_in_progress(self) -> bool:
        """@brief Return whether replacing the plot would interrupt a drag or route sketch."""
        return (self._placement_press is not None or self._track_press is not None or self._pan_active
                or self.route_in_progress())

    def set_tracks(self, tracks) -> None:
        """@brief Install the visible straight copper segments for selection and highlighting.
        @param tracks Native board traces with UUID, endpoints, width and layer.
        """
        self._clear_track_drag()
        self._tracks = {track["uuid"]: track for track in tracks}
        self.select_track(self._selected_track)

    def select_track(self, identity: str | None) -> None:
        """@brief Highlight a trace selected by the host without emitting a selection event.
        @param identity Trace UUID, or None to clear the highlight.
        """
        if self._track_highlight is not None:
            self.scene().removeItem(self._track_highlight)
            self._track_highlight = None
        track = self._tracks.get(identity)
        self._selected_track = identity if track else None
        if track is not None and self._board_to_scene is not None:
            start = self._board_to_scene.map(QPointF(*track["start"]))
            end = self._board_to_scene.map(QPointF(*track["end"]))
            pen = QPen(QColor("#fbc66e"), 3)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setCosmetic(True)
            self._track_highlight = self.scene().addLine(start.x(), start.y(), end.x(), end.y(), pen)
            self._track_highlight.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self._track_highlight.setZValue(3)

    def set_route_mode(self, enabled: bool) -> None:
        """@brief Switch between footprint selection and manual route sketching.
        @param enabled Guide clicks through connected pads and optional trace corners.
        """
        self._clear_drag()
        self._clear_track_drag()
        self._clear_route()
        self._route_mode = enabled
        self.show_pointer()
        if enabled:
            self.setFocus(Qt.FocusReason.OtherFocusReason)
            self._prompt_route_start()

    def set_route_options(self, layer: str, width: float, geometry: str, layers) -> None:
        """@brief Update the copper layer, width and bend style used by the route sketch.
        @param layer Desired enabled copper layer. During a sketch it becomes the next via destination.
        @param width Track width in millimeters.
        @param geometry Free-angle, diagonal-first or orthogonal-first routing.
        @param layers Enabled copper layer names in board order.
        """
        self._route_width, self._route_geometry, self._route_layers = width, geometry, tuple(layers)
        if self._route_start is None:
            self._route_layer = layer
            if self._route_mode:
                self._prompt_route_start()
        elif layer != self._route_layer:
            self._arm_via(layer)
        elif self._route_next_layer is not None:
            self._arm_via(None)
        self._refresh_route_sketch()

    def toggle_route_via(self) -> None:
        """@brief Arm the next click to place a through-via and continue on another copper layer."""
        if not self._route_mode or not self._editing_enabled or not self._routing_enabled:
            return
        if self._route_start is None:
            self.route_via_armed.emit(False)
            self.routing_prompt.emit("Start a trace from a pad before placing a via.")
            return
        if self._route_next_layer is not None:
            self._arm_via(None)
        elif len(self._route_layers) > 1:
            index = self._route_layers.index(self._route_layer)
            self._arm_via(self._route_layers[(index + 1) % len(self._route_layers)])

    def _arm_via(self, layer):
        self._route_next_layer = layer
        self.route_via_armed.emit(layer is not None)
        self.route_layer_changed.emit(layer or self._route_layer)
        if layer is None:
            self._prompt_route_continue()
        else:
            self.routing_prompt.emit(f"Click where the through-via should go to switch to {layer}. Press V to cancel the via.")
        self._refresh_route_sketch()

    def _prompt_route_start(self):
        self.routing_prompt.emit(f"Click a connected pad on {self._route_layer} to start a trace. Right-drag pans the board.")

    def _prompt_route_continue(self):
        self.routing_prompt.emit(f"Routing on {self._route_layer}. Click to place a corner or finish on a matching pad. V places a via.")

    def board_coordinates(self, point: QPoint, *, snap_decimals: int | None = None) -> QPointF | None:
        """@brief Convert a viewport position to board coordinates, including mirrored views.
        @param point Position relative to the viewport.
        @param snap_decimals Optional decimal places for the base editing grid in millimetres.
        @return Absolute board position in millimetres, if the geometry is loaded.
        """
        if self._board_to_scene is None:
            return None
        inverse, invertible = self._board_to_scene.inverted()
        if not invertible:
            return None
        position = inverse.map(self.mapToScene(point))
        return self.snap_board_point(position, decimals=snap_decimals) if snap_decimals is not None else position

    def snap_board_point(self, position: QPointF, *, decimals: int = 3) -> QPointF:
        """@brief Subdivide the PCB tool's base editing grid using the global resolution.
        @param position Free point or displacement in board millimetres.
        @param decimals Decimal places of the tool's base editing increment.
        @return Point or displacement on the effective snap grid.
        """
        resolution = self._preferences.grid_resolution
        if resolution == 1:
            return QPointF(round(position.x(), decimals), round(position.y(), decimals))
        subdivisions_per_mm = 10 ** decimals * resolution
        return QPointF(round(position.x() * subdivisions_per_mm) / subdivisions_per_mm,
                       round(position.y() * subdivisions_per_mm) / subdivisions_per_mm)

    def board_path_to_scene(self, path: QPainterPath) -> QPainterPath | None:
        """@brief Transform a path in millimetres for drawing above the board plot.
        @param path Path in absolute board coordinates.
        @return Mirrored or unmirrored scene path, or None before a board is shown.
        """
        return self._board_to_scene.map(path) if self._board_to_scene is not None else None

    def _reset_edit_gestures(self) -> None:
        self._clear_drag()
        self._clear_track_drag()
        self._clear_route()
        self._clear_pan()
        if self._track_highlight is not None:
            self.scene().removeItem(self._track_highlight)
            self._track_highlight = None

    def _viewport_point(self, x, y) -> QPoint:
        return self.mapFromScene(self._board_to_scene.map(QPointF(x, y)))

    def _placement_at(self, point):
        if self._board_to_scene is None:
            return None
        candidates = []
        for identity, placement in self._footprints.items():
            bounds = placement.get("bounds")
            if not bounds:
                continue
            left, top, right, bottom = bounds
            scene_bounds = self._board_to_scene.mapRect(QRectF(left, top, right - left, bottom - top))
            area = self.mapFromScene(scene_bounds).boundingRect()
            if area.adjusted(-4, -4, 4, 4).contains(point):
                distance = (self._viewport_point(placement["x"], placement["y"]) - point).manhattanLength()
                candidates.append((not area.contains(point), identity != self._selected_footprint, distance, identity))
        return min(candidates, default=(None, None, None, None))[-1]

    def _pick_placement(self, identity):
        if identity != self._selected_footprint:
            self.select_placement(identity)
            self.footprint_selected.emit(identity)

    def _track_at(self, point):
        if self._board_to_scene is None:
            return None
        nearest = None
        closest = float("inf")
        scale = abs(self._board_to_scene.m11()) * self.transform().m11()
        for identity, track in self._tracks.items():
            start = QPointF(self._viewport_point(*track["start"]))
            end = QPointF(self._viewport_point(*track["end"]))
            direction = end - start
            along = QPointF.dotProduct(direction, direction)
            if not along:
                continue
            relative = QPointF(point) - start
            fraction = min(1.0, max(0.0, QPointF.dotProduct(relative, direction) / along))
            offset = relative - direction * fraction
            distance = QPointF.dotProduct(offset, offset)
            if distance < closest and distance <= (5 + track["width"] * scale / 2) ** 2:
                nearest, closest = identity, distance
        return nearest

    def _pick_track(self, identity):
        if identity != self._selected_track:
            self.select_track(identity)
            self.track_selected.emit(identity)

    def _track_drag_delta(self, point):
        identity, origin = self._track_press
        track = self._tracks.get(identity)
        if (not self._editing_enabled or not self._track_editing_enabled or not track or track.get("locked")
                or (point - origin).manhattanLength() < QApplication.startDragDistance()):
            return None
        first, last = self.board_coordinates(origin), self.board_coordinates(point)
        if first is None or last is None:
            return None
        return self.snap_board_point(last - first)

    def _draw_track_drag(self, delta):
        if self._connected_drag:
            self.drag_preview_requested.emit(self._track_drag_request(delta))
            return
        if delta is None or delta.isNull():
            if self._track_ghost is not None:
                self._track_ghost.hide()
            if self._track_highlight is not None:
                self._track_highlight.show()
            return
        track = self._tracks[self._track_press[0]]
        start, end = (self._board_to_scene.map(QPointF(*track[key]) + delta) for key in ("start", "end"))
        if self._track_ghost is None:
            scale = min(abs(self._board_to_scene.m11()), abs(self._board_to_scene.m22()))
            pen = QPen(QColor("#fbc66e"), max(track["width"] * scale, 2 / self.transform().m11()))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            self._track_ghost = self.scene().addLine(start.x(), start.y(), end.x(), end.y(), pen)
            self._track_ghost.setZValue(4)
            self._track_ghost.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        else:
            self._track_ghost.setLine(start.x(), start.y(), end.x(), end.y())
            self._track_ghost.show()
        if self._track_highlight is not None:
            self._track_highlight.hide()

    def _track_drag_request(self, delta):
        if delta is not None and not delta.isNull():
            return {"operation": "move-track", "uuid": self._track_press[0], "dx": delta.x(), "dy": delta.y()}
        return None

    def _clear_track_drag(self, *, completed=None):
        was_dragging = self._track_press is not None
        if was_dragging:
            self.drag_preview_finished.emit(completed)
        self._track_press = None
        if self._track_ghost is not None:
            self.scene().removeItem(self._track_ghost)
            self._track_ghost = None
        if was_dragging and self._track_highlight is not None and completed is None:
            self._track_highlight.show()

    def _pan_to(self, point):
        delta = point - self._pan_press
        if not self._pan_active:
            if delta.manhattanLength() < QApplication.startDragDistance():
                return
            self._pan_active = True
            self.show_pointer()
        self._pan_press = point
        for bar, shift in ((self.horizontalScrollBar(), delta.x()), (self.verticalScrollBar(), delta.y())):
            bar.setValue(bar.value() - shift)

    def _clear_pan(self):
        self._pan_press = None
        if self._pan_active:
            self._pan_active = False
            self.show_pointer()

    def _can_transform(self, placement):
        return (self._editing_enabled and self._placement_enabled
                and not (placement.get("locked") or placement.get("group_locked")))

    def _clear_drag(self, *, completed=None):
        if self._placement_press is not None:
            self.drag_preview_finished.emit(completed)
        self._placement_press = None
        if self._placement_ghost is not None:
            self.scene().removeItem(self._placement_ghost)
            self._placement_ghost = None

    def _drag_target(self, point):
        drag = self._placement_press
        moved = (point - drag.start).manhattanLength() >= QApplication.startDragDistance()
        if not moved and not drag.rotation:
            return None
        placement = self._footprints[drag.identity]
        if not self._can_transform(placement):
            return None
        x, y = placement["x"], placement["y"]
        if moved:
            original, target = self.board_coordinates(drag.start), self.board_coordinates(point)
            if original is None or target is None:
                return None
            delta = target - original
            x, y = self.snap_board_point(QPointF(x, y) + delta).toTuple()
        angle = (placement.get("angle", 0) + drag.rotation) % 360
        return {"x": x, "y": y, "angle": angle, "side": placement.get("side")}

    def _draw_drag(self, target):
        if self._connected_drag:
            self.drag_preview_requested.emit(self._footprint_drag_request(target))
            return
        if target is None:
            if self._placement_ghost is not None:
                self._placement_ghost.hide()
            return
        drag = self._placement_press
        placement = self._footprints[drag.identity]
        transform = placement_transform(placement, target)
        artwork = self._board_to_scene.map(transform.map(drag.artwork))
        if self._placement_ghost is None:
            pen = QPen(QColor("#f09639"), 1.8, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            self._placement_ghost = self.scene().addPath(artwork, pen, QColor(245, 151, 57, 60))
            self._placement_ghost.setZValue(4)
            self._placement_ghost.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        else:
            self._placement_ghost.setPath(artwork)
            self._placement_ghost.show()

    def _footprint_drag_request(self, target):
        if target is None:
            return None
        drag = self._placement_press
        properties = {"x": target["x"], "y": target["y"]}
        if drag.rotation:
            properties["angle"] = target["angle"]
        return footprint_request(drag.identity, properties)

    def _pad_at(self, point):
        center = self.board_coordinates(point)
        if center is None:
            return None
        picked = None
        nearest = 100
        scale = min(abs(self._board_to_scene.m11()), abs(self._board_to_scene.m22())) * self.transform().m11()
        radius = 11 / scale
        x, y = center.x(), center.y()
        for pad in self._route_pads:
            if abs(x - pad["x"]) > radius or abs(y - pad["y"]) > radius:
                continue
            offset = self._viewport_point(pad["x"], pad["y"]) - point
            distance = offset.x() ** 2 + offset.y() ** 2
            if distance <= nearest:
                nearest, picked = distance, pad
        return picked

    def _clear_route(self):
        self._route_start = None
        self._route_steps.clear()
        self._route_cursor = None
        if self._route_next_layer is not None:
            self._route_next_layer = None
            self.route_via_armed.emit(False)
            self.route_layer_changed.emit(self._route_layer)
        for ghost in self._route_ghosts.values():
            self.scene().removeItem(ghost)
        self._route_ghosts.clear()

    @staticmethod
    def _pad_position(pad):
        return pad["x"], pad["y"]

    def _route_origin(self):
        return self._route_steps[-1][0][-1] if self._route_steps else self._pad_position(self._route_start)

    def _leg_points(self, target):
        origin = self._route_origin()
        if self._route_geometry == "free":
            return (target,) if target != origin else ()
        return route_leg(origin, target, diagonal_first=self._route_geometry == "45")

    def _route_waypoints(self):
        points, transitions = [], []
        for leg, layer in self._route_steps:
            points.extend(leg)
            if layer is not None:
                transitions.append((len(points) - 1, layer))
        return points, transitions

    def _pad_on_route_layer(self, pad):
        return self._route_layer in pad.get("layers", self._route_layers)

    def _refresh_route_sketch(self):
        if self._route_mode and self._route_cursor is not None:
            self._draw_route(self._route_cursor)

    def _show_route_path(self, key, path, pen):
        ghost = self._route_ghosts.get(key)
        if ghost is None:
            ghost = self.scene().addPath(path, pen)
            ghost.setZValue(4)
            ghost.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self._route_ghosts[key] = ghost
        else:
            ghost.setPath(path)
            ghost.setPen(pen)

    def _draw_route(self, point):
        cursor = self.board_coordinates(point, snap_decimals=3)
        if cursor is None:
            return
        self._route_cursor = point
        candidate = self._pad_at(point) if self._route_next_layer is None else None
        target = self._pad_position(candidate) if candidate else cursor.toTuple()
        paths = {}

        def scene(position):
            return self._board_to_scene.map(QPointF(*position))

        if self._route_start is not None:
            points, changes = self._route_waypoints()
            for leg in route_segments(self._pad_position(self._route_start), target, self._route_first_layer,
                                      self._route_width, (*points, *self._leg_points(target)[:-1]), changes):
                path = paths.setdefault(leg["layer"], QPainterPath())
                path.moveTo(scene(leg["start"]))
                path.lineTo(scene(leg["end"]))
            markers = QPainterPath()
            radius = 5 / self.transform().m11()
            for index, _layer in changes:
                markers.addEllipse(scene(points[index]), radius, radius)
            if self._route_next_layer is not None:
                markers.addEllipse(scene(target), radius, radius)
            paths["vias"] = markers
        if candidate:
            valid = candidate.get("net") and self._pad_on_route_layer(candidate)
            valid = valid and (self._route_start is None or self._route_start["net"] == candidate["net"])
            radius = 6 / self.transform().m11()
            marker = QPainterPath()
            marker.addEllipse(scene(target), radius, radius)
            paths["pad" if valid else "invalid"] = marker
        for key, path in paths.items():
            copper = key.endswith(".Cu")
            if copper:
                scale = min(abs(self._board_to_scene.m11()), abs(self._board_to_scene.m22()))
                pen = QPen(QColor(_ROUTE_COLORS.get(key, "#b991f6")), self._route_width * scale)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            else:
                color = {"vias": "#ffce81", "pad": "#7de29b", "invalid": "#f37a93"}[key]
                pen = QPen(QColor(color), 1.8)
                pen.setCosmetic(True)
            self._show_route_path(key, path, pen)
        for key in tuple(self._route_ghosts.keys() - paths.keys()):
            self.scene().removeItem(self._route_ghosts.pop(key))

    @staticmethod
    def _pad_name(pad):
        return pad.get("label") or f"{pad['reference']}.{pad['number']}"

    def _sketch_route(self, point):
        pad = self._pad_at(point)
        if self._route_start is None:
            if not pad or not pad.get("net"):
                self.routing_prompt.emit("Select a pad with a net to start a trace.")
                return
            if not self._pad_on_route_layer(pad):
                self.routing_prompt.emit(f"{self._pad_name(pad)} is unavailable on {self._route_layer}. Select its copper layer.")
                return
            self._route_start = pad
            self._route_first_layer = self._route_layer
            self._prompt_route_continue()
        elif pad is None or self._route_next_layer is not None:
            corner = self.board_coordinates(point, snap_decimals=3)
            if corner is not None:
                leg = self._leg_points(corner.toTuple())
                if leg:
                    self._route_steps.append((leg, self._route_next_layer))
                    if self._route_next_layer is not None:
                        self._route_layer = self._route_next_layer
                        self._arm_via(None)
        elif pad.get("net") != self._route_start["net"]:
            self.routing_prompt.emit(f"{self._pad_name(pad)} is on a different net. Choose a matching pad.")
        elif not self._pad_on_route_layer(pad):
            self.routing_prompt.emit(f"{self._pad_name(pad)} is unavailable on {self._route_layer}. Use a via to switch layers.")
        elif pad["uuid"] != self._route_start["uuid"]:
            origin = self._route_start["uuid"]
            points, transitions = self._route_waypoints()
            points.extend(self._leg_points(self._pad_position(pad))[:-1])
            if len(points) > 256:
                self.routing_prompt.emit("This route has over 256 waypoints. Remove a corner with Backspace.")
                return
            self._clear_route()
            if transitions:
                self.layered_route_requested.emit(origin, pad["uuid"], {"waypoints": tuple(points),
                    "transitions": tuple(transitions), "width": self._route_width, "layer": self._route_first_layer})
            else:
                self.route_requested.emit(origin, pad["uuid"], tuple(points))
            return
        self._draw_route(point)

    def _undo_route_corner(self):
        if self._route_next_layer is not None:
            self._arm_via(None)
        elif self._route_steps:
            _leg, via = self._route_steps.pop()
            if via is not None:
                self._route_layer = next((layer for _, layer in reversed(self._route_steps) if layer is not None),
                                         self._route_first_layer)
                self.route_layer_changed.emit(self._route_layer)
            self._refresh_route_sketch()

    def _cancel_route(self):
        if self._route_start is None:
            self.set_route_mode(False)
            self.route_mode_ended.emit()
        else:
            self._clear_route()
            self._prompt_route_start()

    def mousePressEvent(self, event):
        button, point = event.button(), event.position().toPoint()
        if button == Qt.MouseButton.RightButton:
            self._clear_drag()
            self._clear_track_drag()
            self._pan_press = point
            event.accept()
            return
        if button == Qt.MouseButton.LeftButton:
            if self._route_mode and self._editing_enabled and self._routing_enabled:
                event.accept()
                return
            identity = self._placement_at(point)
            self._pick_placement(identity)
            track = self._track_at(point) if identity is None else None
            self._pick_track(track)
            if identity is not None:
                self.setFocus(Qt.FocusReason.MouseFocusReason)
                placement = self._footprints[identity]
                if self._can_transform(placement):
                    artwork = placement_drag_artwork(placement, self._route_pads)
                    self._placement_press = _FootprintDrag(identity, point, point, artwork)
                event.accept()
                return
            if track is not None:
                self.setFocus(Qt.FocusReason.MouseFocusReason)
                if self._editing_enabled and self._track_editing_enabled and not self._tracks[track].get("locked"):
                    self._track_press = track, point
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        point = event.position().toPoint()
        if self._pan_press is not None:
            self._pan_to(point)
        elif self._placement_press is not None:
            self._placement_press.cursor = point
            self._draw_drag(self._drag_target(point))
        elif self._track_press is not None:
            self._draw_track_drag(self._track_drag_delta(point))
        elif self._route_mode and self._editing_enabled and self._routing_enabled:
            self._draw_route(point)
        else:
            super().mouseMoveEvent(event)
            return
        event.accept()

    def mouseReleaseEvent(self, event):
        button, point = event.button(), event.position().toPoint()
        if button == Qt.MouseButton.RightButton:
            if self._pan_press is not None:
                self._pan_to(point)
                panned = self._pan_active
                self._clear_pan()
                if not panned and self._editing_enabled and not self.property("pcbDrawingMode"):
                    self._right_click(point, event.globalPosition().toPoint())
        elif button == Qt.MouseButton.LeftButton and self._placement_press is not None:
            drag = self._placement_press
            target = self._drag_target(point)
            self._clear_drag(completed=self._footprint_drag_request(target) if self._connected_drag else None)
            if target is not None:
                if drag.rotation:
                    self.footprint_transform_requested.emit(drag.identity, target["x"], target["y"], target["angle"])
                else:
                    self.footprint_move_requested.emit(drag.identity, target["x"], target["y"])
        elif button == Qt.MouseButton.LeftButton and self._track_press is not None:
            identity = self._track_press[0]
            delta = self._track_drag_delta(point)
            self._clear_track_drag(completed=self._track_drag_request(delta) if self._connected_drag else None)
            if delta is not None and not delta.isNull():
                self.track_move_requested.emit(identity, delta.x(), delta.y())
        elif button == Qt.MouseButton.LeftButton and self._route_mode and self._editing_enabled and self._routing_enabled:
            self._sketch_route(point)
        else:
            super().mouseReleaseEvent(event)
            return
        event.accept()

    def _right_click(self, point, global_point):
        if self._route_mode and self._routing_enabled:
            self.set_route_mode(False)
            self.route_mode_ended.emit()
        elif self.property("pcbSelectionClearing"):
            return
        elif identity := self._placement_at(point):
            self._pick_track(None)
            self._pick_placement(identity)
            self.footprint_context_requested.emit(identity, global_point)
        elif track := self._track_at(point):
            self._pick_placement(None)
            self._pick_track(track)
            self.track_context_requested.emit(track, global_point)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self._route_mode:
            identity = self._placement_at(event.position().toPoint())
            if identity:
                self._clear_drag()
                self._pick_placement(identity)
                self.select_placement(identity, focus=True)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        identity = self._selected_footprint
        if (event.reason() == QContextMenuEvent.Reason.Keyboard and self._editing_enabled and not self._route_mode
                and not self.property("pcbDrawingMode")):
            center = self.viewport().mapToGlobal(self.viewport().rect().center())
            if identity is not None:
                self.footprint_context_requested.emit(identity, center)
            elif self._selected_track is not None:
                self.track_context_requested.emit(self._selected_track, center)
        event.accept()

    def keyPressEvent(self, event):
        key, modifiers = event.key(), event.modifiers()
        if key == Qt.Key.Key_Escape and self._pan_press is not None:
            self._clear_pan()
            event.accept()
            return
        if key == Qt.Key.Key_Escape and (self._placement_press is not None or self._track_press is not None or self._route_mode):
            self._clear_drag()
            self._clear_track_drag()
            if self._route_mode:
                self._cancel_route()
            event.accept()
            return
        drag = self._placement_press
        if key == Qt.Key.Key_Space and drag is not None and modifiers == Qt.KeyboardModifier.NoModifier:
            if not event.isAutoRepeat():
                drag.rotation = (drag.rotation - 90) % 360
                self._draw_drag(self._drag_target(drag.cursor))
            event.accept()
            return
        if self._editing_enabled and modifiers == Qt.KeyboardModifier.NoModifier and not event.isAutoRepeat():
            if self._route_mode and key in (Qt.Key.Key_Backspace, Qt.Key.Key_V):
                if key == Qt.Key.Key_Backspace:
                    self._undo_route_corner()
                else:
                    self.toggle_route_via()
                event.accept()
                return
            track = self._tracks.get(self._selected_track)
            if not self._route_mode and key == Qt.Key.Key_Delete and track and not track.get("locked"):
                self.track_delete_requested.emit()
                event.accept()
                return
        identity = self._selected_footprint
        placement = self._footprints.get(identity)
        if (placement and self._can_transform(placement) and not self._route_mode
                and not event.isAutoRepeat() and modifiers in (Qt.KeyboardModifier.NoModifier,
                                                                 Qt.KeyboardModifier.ShiftModifier)):
            if key == Qt.Key.Key_R:
                self.footprint_rotate_requested.emit(identity, -90 if modifiers else 90)
                event.accept()
                return
            if key == Qt.Key.Key_F and not modifiers:
                self.footprint_flip_requested.emit(identity)
                event.accept()
                return
        super().keyPressEvent(event)

    def focusOutEvent(self, event):
        self._clear_drag()
        self._clear_track_drag()
        self._clear_pan()
        super().focusOutEvent(event)

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.UngrabMouse:
            self._clear_drag()
            self._clear_track_drag()
            self._clear_pan()
        return super().viewportEvent(event)
