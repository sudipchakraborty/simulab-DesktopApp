"""@brief Draw reversible PCB edit feedback over a confirmed board plot."""

from PySide6.QtCore import QObject, QPointF, QRectF, QThreadPool, Qt, QTimer
from PySide6.QtGui import QColor, QPainterPath, QPen, QTransform

from ..pcb.native_board import NativeDragSnapshot
from ..services.tasks import BackgroundTask


class LiveRoutePreview(QObject):
    """@brief Process one live routing frame at a time and coalesce pending pointer positions."""

    def __init__(self, parent, display):
        super().__init__(parent)
        self._display = display
        self._source = None
        self._snapshot = None
        self._generation = 0
        self._latest = None
        self._pending = None
        self._task = None
        self._displayed = None
        self.saving = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._start)

    def set_source(self, source):
        """@brief Retire drafts when switching the board, layers or displayed revision."""
        self.clear()
        self._source = source
        self._snapshot = None

    def submit(self, request):
        """@brief Suspend preview or request current geometry in native board coordinates."""
        if request is None:
            self.clear()
        elif self._source is not None and request != self._latest:
            self._latest = self._pending = request
            if self._task is None and not self._timer.isActive():
                self._timer.start()

    def clear(self, *, keep_displayed=False):
        """@brief Invalidate in-flight work and restore the saved artwork when appropriate."""
        self._generation += 1
        self._timer.stop()
        self._latest = self._pending = None
        self.saving = False
        if not keep_displayed and self._displayed is not None:
            self._displayed = None
            self._display(None)

    def finish(self, request):
        """@brief Hold the last connected frame until the definitive plot or error arrives."""
        self.clear(keep_displayed=request is not None)
        self.saving = request is not None

    def _start(self):
        if self._pending is None or self._task is not None:
            return
        request, self._pending = self._pending, None
        board, revision, layers, mirror, monochrome = self._source
        generation, snapshot = self._generation, self._snapshot

        def render(_progress):
            source = snapshot if snapshot is not None else NativeDragSnapshot(board, revision)
            try:
                svg = source.render(request, layers, mirror=mirror, monochrome=monochrome)
            except ValueError:
                svg = None
            return generation, source, request, svg

        task = self._task = BackgroundTask(render)
        task.signals.result.connect(self._completed)
        task.signals.finished.connect(self._finished)
        QThreadPool.globalInstance().start(task)

    def _completed(self, result):
        generation, snapshot, request, svg = result
        if generation == self._generation:
            self._snapshot = snapshot
            if svg is not None:
                self._displayed = request
                self._display(svg)

    def _finished(self):
        self._task = None
        if self._pending is not None:
            self._timer.start()


def _bounds(placement):
    left, top, right, bottom = placement["bounds"]
    return QRectF(left, top, right - left, bottom - top)


def placement_transform(old, new):
    """@brief Map footprint artwork between two board-space placements.
    @param old Confirmed footprint anchor, angle and side.
    @param new Tentative footprint anchor, angle and side.
    @return A transform from the old board-space geometry to the new placement.
    """
    old_angle = old.get("angle", 0)
    new_angle = new.get("angle", old_angle)
    transform = QTransform()
    transform.translate(new["x"], new["y"])
    if new.get("side") != old.get("side"):
        transform.rotate(-new_angle)
        transform.scale(1, -1)
        transform.rotate(old_angle)
    else:
        transform.rotate(old_angle - new_angle)
    transform.translate(-old["x"], -old["y"])
    return transform


def _pad_artwork(placement, pads):
    artwork = QPainterPath()
    for pad in pads:
        footprint = pad.get("footprint_uuid")
        if (footprint and footprint != placement.get("uuid")) or (
                not footprint and pad.get("reference") != placement["reference"]):
            continue
        width, height = pad.get("size", (0.8, 0.8))
        rect = QRectF(-width / 2, -height / 2, width, height)
        shape = QPainterPath()
        if pad.get("round", True):
            radius = min(width, height) / 2
            shape.addRoundedRect(rect, radius, radius)
        else:
            shape.addRect(rect)
        transform = QTransform().translate(pad["x"], pad["y"]).rotate(-pad.get("angle", 0))
        artwork.addPath(transform.map(shape))
    return artwork


def placement_drag_artwork(placement, pads):
    """@brief Build the outline, pad shapes and orientation tick for a held footprint.
    @param placement Board-space geometry recorded when the pointer picked the part.
    @param pads Confirmed board pad rows.
    @return The untransformed drag artwork in board coordinates.
    """
    artwork = QPainterPath()
    artwork.addRect(_bounds(placement))
    artwork.addPath(_pad_artwork(placement, pads))
    direction = QPainterPath(QPointF(0, 0))
    direction.lineTo(0.9, 0)
    direction.lineTo(0.55, -0.35)
    heading = QTransform().translate(placement["x"], placement["y"]).rotate(-placement.get("angle", 0))
    artwork.addPath(heading.map(direction))
    return artwork


def preview_placement(current, edits):
    """@brief Transform footprint position and pick bounds for a queued canvas edit.
    @param current Current optimistic footprint geometry and properties.
    @param edits Absolute positions and properties to preview.
    @return Updated placement without changing the input snapshot.
    """
    updated = {**current, **edits}
    if current.get("bounds"):
        bounds = placement_transform(current, updated).mapRect(_bounds(current))
        updated["bounds"] = [bounds.left(), bounds.top(), bounds.right(), bounds.bottom()]
    return updated


class PendingBoardArtwork:
    """@brief Own the temporary scene items shown while a board edit is checked.
    @param scene Graphics scene displaying the confirmed board.
    """

    def __init__(self, scene):
        self._scene = scene
        self._items = []

    def clear(self):
        """@brief Remove tentative artwork before replacing the confirmed plot."""
        for item in self._items:
            self._scene.removeItem(item)
        self._items.clear()

    def show(self, board_to_scene, placements, pads, copper):
        """@brief Draw pending locations and routing changes in board coordinates.
        @param board_to_scene Board millimeter to plot-space transform.
        @param placements Pairs of original and optimistic placements.
        @param pads Pad anchors of the last confirmed plot.
        @param copper Optional outline or copper operation and its geometry.
        """
        self.clear()
        if board_to_scene is None:
            return
        for old, new in placements:
            if not old.get("bounds"):
                continue
            transform = placement_transform(old, new)
            if not transform.isIdentity():
                old_area = QPainterPath()
                old_area.addRect(_bounds(old))
                self._draw(board_to_scene.map(old_area), QColor(152, 175, 190, 120), fill=QColor(20, 30, 37, 125))
            path = QPainterPath()
            path.addRect(_bounds(old))
            self._draw(board_to_scene.map(transform.map(path)), QColor("#ffbe66"), fill=QColor(250, 161, 54, 45))
            pad_artwork = _pad_artwork(old, pads)
            if not pad_artwork.isEmpty():
                self._draw(board_to_scene.map(transform.map(pad_artwork)), QColor("#ffbe66"),
                           fill=QColor(255, 183, 100, 175), dashed=False)
        if copper:
            kind, geometry = copper
            if kind == "outline":
                outline = QPainterPath()
                outline.addRect(QRectF(geometry["x"], geometry["y"], geometry["width"], geometry["height"]))
                self._draw(board_to_scene.map(outline), QColor("#ffbe66"))
                return
            for track in geometry:
                if track.get("via"):
                    radius = max(track["width"], .5) / 2
                    path = QPainterPath()
                    path.addEllipse(QPointF(*track["start"]), radius, radius)
                    self._draw(board_to_scene.map(path), QColor("#ffce81"), dashed=False)
                    continue
                path = QPainterPath(QPointF(*track["start"]))
                path.lineTo(QPointF(*track["end"]))
                color = (QColor("#df8c89") if kind == "remove-copper"
                         else QColor({"B.Cu": "#7aabff", "F.Cu": "#ff805d"}.get(track["layer"], "#b991f6")))
                self._draw(board_to_scene.map(path), color,
                           width=max(track["width"] * abs(board_to_scene.m11()), 0.15),
                           dashed=kind == "remove-copper")

    def _draw(self, path, color, *, fill=None, width=None, dashed=True):
        pen = QPen(color, width if width is not None else 1.4,
                   Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine)
        pen.setCosmetic(width is None)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        item = self._scene.addPath(path, pen, fill if fill is not None else Qt.BrushStyle.NoBrush)
        item.setZValue(2)
        item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self._items.append(item)
