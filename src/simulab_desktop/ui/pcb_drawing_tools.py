"""@brief PCB drawing tools and their board-coordinate pointer controller."""

from functools import partial
from math import copysign, degrees, hypot

from PySide6.QtCore import QBuffer, QEvent, QIODevice, QPointF, QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QImageReader, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFormLayout, QGridLayout, QInputDialog,
    QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from ..pcb.native_artwork import artwork_layers
from ..pcb.native_document import arc_geometry


_TOOLS = (
    ("line", "Line", "Click the start and end, or drag. Hold Shift for a horizontal or vertical line."),
    ("polyline", "Polyline", "Click vertices. Double-click or press Enter to finish."),
    ("rectangle", "Rectangle", "Click opposite corners, or drag. Shift makes a square. Ctrl draws from the center."),
    ("circle", "Circle", "Click the center and edge, or drag from a corner. Ctrl-drag draws from the center."),
    ("arc", "Arc", "Click the start, a point on the arc, and the end."),
    ("polygon", "Polygon", "Click vertices. Double-click or press Enter to close the shape."),
    ("text", "Text", "Click to place the label."),
    ("image", "Image", "Click to set the center of the reference image."),
    ("dimension", "Dimension", "Click the two endpoints to mark the measured distance."),
    ("pour", "Copper Pour", "Click vertices. Double-click or press Enter to pour copper."),
)
_LABELS = {kind: label for kind, label, _ in _TOOLS}
_INSTRUCTIONS = {kind: hint for kind, _, hint in _TOOLS}
_VERTICES = {"polyline": 2, "polygon": 3, "pour": 3}
_DRAGGABLE = {"line", "rectangle", "circle", "dimension"}
_CONSTRAINED = _DRAGGABLE | {"polyline"}


def _drawing_endpoints(kind, anchor, cursor, modifiers, *, dragging):
    """@brief Apply the same keyboard constraints to the ghost and saved drawing."""
    shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
    centered = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
    delta = cursor - anchor
    dx, dy = delta.x(), delta.y()
    if shift and kind in ("line", "polyline", "dimension"):
        cursor = anchor + (QPointF(dx, 0.) if abs(dx) >= abs(dy) else QPointF(0., dy))
    elif kind == "rectangle":
        if shift:
            side = max(abs(dx), abs(dy))
            delta = QPointF(copysign(side, dx), copysign(side, dy))
        cursor = anchor + delta
        if centered:
            anchor = anchor - delta
    elif kind == "circle" and dragging and not centered:
        diameter = max(abs(dx), abs(dy))
        anchor = anchor + QPointF(copysign(diameter / 2, dx), copysign(diameter / 2, dy))
        cursor = anchor + QPointF(diameter / 2, 0.)
    return anchor, cursor


class PcbDrawingTools(QWidget):
    """@brief Draw native artwork or a pour boundary over an existing PCB view.

    @param preview Board view with viewport-to-board and board-path transforms.
    @param commit Callback receiving a command label and board edit request.
    @param check_board Optional callback invoking the workspace design-rule check.
    @param zone_options Optional callback returning layer, net and clearance for a pour or None on cancel.
    @param parent Widget containing the drawing toolbar.
    """

    tool_activated = Signal()
    tool_ended = Signal()

    def __init__(self, preview, commit, *, check_board=None, zone_options=None, parent=None):
        super().__init__(parent)
        self.setObjectName("pcbDrawingTools")
        self._preview = preview
        self._viewport = preview.viewport()
        self._commit = commit
        self._zone_options = zone_options
        self._kind = None
        self._points = []
        self._payload = {}
        self._ghost = None
        self._press = None
        self._cursor = None
        self._eat_release = False
        self._ready = False

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 3, 0, 0)
        column.setSpacing(4)
        form = QFormLayout()
        column.addLayout(form)
        self.layer = QComboBox()
        self.layer.setObjectName("pcbDrawingLayer")
        self.layer.setAccessibleName("Artwork layer")
        self.layer.setToolTip("Layer that receives the new drawing objects.")
        layer_label = QLabel("Draw on")
        layer_label.setBuddy(self.layer)
        form.addRow(layer_label, self.layer)

        grid = QGridLayout()
        grid.setSpacing(3)
        column.addLayout(grid)
        self.buttons = {}
        for index, (kind, label, hint) in enumerate(_TOOLS):
            button = QPushButton(label)
            button.setObjectName(f"pcbDraw_{kind}")
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setToolTip(hint)
            button.clicked.connect(partial(self.activate, kind))
            if kind == "pour":
                button.setEnabled(zone_options is not None)
            grid.addWidget(button, index // 2, index % 2)
            self.buttons[kind] = button
        if check_board is not None:
            check = QPushButton("Check Board")
            check.setObjectName("pcbDrawCheckBoard")
            check.setAutoDefault(False)
            check.setToolTip("Run the local PCB design-rule checks.")
            check.clicked.connect(lambda: self._check(check_board))
            column.addWidget(check)

        self.hint = QLabel()
        self.hint.setObjectName("pcbDrawingHint")
        self.hint.setWordWrap(True)
        self.hint.hide()
        column.addWidget(self.hint)
        preview.installEventFilter(self)
        self._viewport.installEventFilter(self)
        self.set_layers(("Dwgs.User", "F.SilkS", "B.SilkS", "Edge.Cuts"))
        self.set_ready(False)

    def _check(self, action):
        self.cancel()
        action()

    def set_layers(self, layers):
        """@brief Update available drawing layers and preserve the current choice if present."""
        available = artwork_layers(layers)
        current = self.layer.currentText()
        if self._choices() != available:
            with QSignalBlocker(self.layer):
                self.layer.clear()
                self.layer.addItems(available)
                self.layer.setCurrentIndex(max(0, self.layer.findText(current)))
        self._sync_buttons()

    def _choices(self):
        return tuple(self.layer.itemText(i) for i in range(self.layer.count()))

    def _sync_buttons(self):
        has_drawing_layer = bool(self.layer.count())
        can_place_label = any(layer != "Edge.Cuts" for layer in self._choices())
        self.layer.setEnabled(has_drawing_layer)
        for kind, button in self.buttons.items():
            if kind == "pour":
                available = self._zone_options is not None
            elif kind in ("text", "image", "dimension"):
                available = can_place_label
            else:
                available = has_drawing_layer
            button.setEnabled(available)

    def set_ready(self, ready):
        """@brief Permit drawing only while the PCB has an editable, current revision."""
        self._ready = bool(ready)
        if not self._ready:
            self.cancel()
        self.setEnabled(self._ready)

    def cancel(self):
        """@brief Return to the regular PCB pointer mode and discard pending drawing points."""
        was_drawing = self._kind is not None
        self._kind = None
        self._points.clear()
        self._payload.clear()
        self._press = None
        self._cursor = None
        if isValid(self._preview):
            self._preview.setProperty("pcbDrawingMode", False)
            self._preview.show_pointer()
        self._clear_ghost()
        for button in self.buttons.values():
            button.setChecked(False)
        self.hint.hide()
        if was_drawing:
            self.tool_ended.emit()

    def _set_hint(self, text):
        self.hint.setText(text)
        self.hint.show()

    def activate(self, kind, *_):
        """@brief Select a drawing tool, or toggle the current one off."""
        if not self._ready or kind not in self.buttons or not self.buttons[kind].isEnabled():
            return
        was_active = self._kind == kind
        self.cancel()
        if was_active:
            return
        if kind == "text":
            text, accepted = QInputDialog.getText(self, "PCB Text", "Label")
            if not accepted or not text.strip():
                return
            self._payload["text"] = text.strip()
        elif kind == "image":
            image = self._choose_image()
            if image is None:
                return
            self._payload.update(image)
        self._kind = kind
        self.buttons[kind].setChecked(True)
        self._preview.setProperty("pcbDrawingMode", True)
        self._preview.show_pointer()
        self._set_hint(_INSTRUCTIONS[kind])
        self.tool_activated.emit()
        self._preview.setFocus(Qt.FocusReason.OtherFocusReason)

    def _choose_image(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Place PCB Reference Image", "",
                                                  "Raster images (*.png *.jpg *.jpeg *.bmp *.gif *.webp);;All files (*)")
        if not filename:
            return None
        reader = QImageReader(filename)
        reader.setAutoTransform(True)
        try:
            size = reader.size()
            if not size.isValid() or size.width() * size.height() > 64_000_000:
                raise ValueError("Choose a readable raster image smaller than 64 megapixels.")
            if max(size.width(), size.height()) > 2048:
                size.scale(2048, 2048, Qt.AspectRatioMode.KeepAspectRatio)
                reader.setScaledSize(size)
            image = reader.read()
            if image.isNull():
                raise ValueError(reader.errorString())
            # Store at a consistent physical resolution in the PCB reference record.
            image.setDotsPerMeterX(11811)
            image.setDotsPerMeterY(11811)
            encoded = QBuffer()
            if not encoded.open(QIODevice.OpenModeFlag.WriteOnly):
                raise ValueError("The reference image could not be prepared for embedding.")
            try:
                if not image.save(encoded, "PNG"):
                    raise ValueError("The reference image could not be encoded as PNG.")
            finally:
                encoded.close()
            if encoded.size() > 5 * 1024 * 1024:
                raise ValueError("Choose an image that fits within 5 MB when embedded as PNG.")
        except ValueError as error:
            QMessageBox.warning(self, "PCB Reference Image", str(error))
            return None
        width, accepted = QInputDialog.getDouble(self, "PCB Reference Image", "Width (mm)", 20., .1, 500., 2)
        if not accepted:
            return None
        return {"png": bytes(encoded.data()), "image_width": width, "image_height": width * image.height() / image.width()}

    def _clear_ghost(self):
        if self._ghost is not None:
            if isValid(self._ghost) and (scene := self._ghost.scene()) is not None:
                scene.removeItem(self._ghost)
            self._ghost = None

    def _show_preview(self, cursor, modifiers, *, dragging=False):
        kind, points = self._kind, list(self._points)
        if cursor is None:
            return
        dragging = dragging and not points and self._press is not None and kind in _DRAGGABLE
        if dragging:
            points = [self._press[1]]
        path = QPainterPath()
        if kind == "image":
            w, h = self._payload["image_width"], self._payload["image_height"]
            path.addRect(QRectF(cursor.x() - w / 2, cursor.y() - h / 2, w, h))
        elif kind == "text":
            path.addRect(QRectF(cursor.x() - .25, cursor.y() - .25, .5, .5))
        elif points:
            if kind in _CONSTRAINED:
                points[-1], cursor = self._constrained_points(points[-1], cursor, modifiers, dragging=dragging)
            first = points[0]
            if kind == "rectangle":
                path.addRect(QRectF(first, cursor).normalized())
            elif kind == "circle":
                radius = hypot(cursor.x() - first.x(), cursor.y() - first.y())
                path.addEllipse(first, radius, radius)
            elif kind == "arc" and len(points) > 1:
                geometry = arc_geometry(self._xy(first), self._xy(points[1]), self._xy(cursor))
                if geometry:
                    (x, y), radius, initial, sweep = geometry
                    path.arcMoveTo(QRectF(x - radius, y - radius, 2 * radius, 2 * radius), -degrees(initial))
                    path.arcTo(QRectF(x - radius, y - radius, 2 * radius, 2 * radius), -degrees(initial), -degrees(sweep))
                else:
                    path.moveTo(first)
                    path.lineTo(points[1])
                    path.lineTo(cursor)
            else:
                path.moveTo(first)
                for p in (*points[1:], cursor):
                    path.lineTo(p)
                if kind in ("polygon", "pour") and len(points) > 1:
                    path.closeSubpath()
        mapped = self._preview.board_path_to_scene(path)
        if mapped is None or mapped.isEmpty():
            self._clear_ghost()
            return
        if self._ghost is None or not isValid(self._ghost):
            color = "#ed8f67" if kind == "pour" else "#86dcc1"
            pen = QPen(QColor(color), 1.4, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            self._ghost = self._preview.scene().addPath(mapped, pen)
            self._ghost.setZValue(6)
            self._ghost.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        else:
            self._ghost.setPath(mapped)

    def _constrained_points(self, anchor, cursor, modifiers, *, dragging):
        first, last = _drawing_endpoints(self._kind, anchor, cursor, modifiers, dragging=dragging)
        if first != anchor:
            first = self._preview.snap_board_point(first, decimals=4)
        if last != cursor:
            last = self._preview.snap_board_point(last, decimals=4)
        return first, last

    def _finish(self):
        kind = self._kind
        points = tuple(point.toTuple() for point in self._points)
        if kind in _VERTICES and len(points) < _VERTICES[kind]:
            self._set_hint(f"Place at least {_VERTICES[kind]} vertices.")
            return
        layer = self.layer.currentText()
        if kind in ("text", "image", "dimension") and layer == "Edge.Cuts":
            layer = next((choice for choice in self._choices() if choice != "Edge.Cuts"), "")
        request = {"operation": "draw-artwork", "kind": kind, "layer": layer, "points": points, **self._payload}
        self.cancel()
        if kind == "pour":
            options = self._zone_options()
            if options is None:
                return
            request = {"operation": "copper-pour", "points": points, **options}
        self._commit(f"Place {_LABELS[kind]}", request)

    def _point(self, cursor, modifiers, *, dragging=False):
        if cursor is None:
            return
        if self._points:
            anchor = self._points[-1]
            if self._kind in _CONSTRAINED:
                anchor, cursor = self._constrained_points(anchor, cursor, modifiers, dragging=dragging)
            if cursor == anchor:
                return
            self._points[-1] = anchor
        self._points.append(cursor)
        need = 1 if self._kind in ("text", "image") else 3 if self._kind == "arc" else 2
        if self._kind not in _VERTICES and len(self._points) == need:
            self._finish()

    def eventFilter(self, watched, event):
        """@brief Own drawing gestures while leaving right-drag and wheel movement with the board view."""
        if not isValid(self._preview) or not isValid(self._viewport):
            return False
        event_type = event.type()
        if (watched is self._preview and self._kind and self._cursor is not None
                and event_type in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease)):
            modifier = {Qt.Key.Key_Shift: Qt.KeyboardModifier.ShiftModifier,
                        Qt.Key.Key_Control: Qt.KeyboardModifier.ControlModifier}.get(event.key())
            if modifier is not None:
                modifiers = event.modifiers()
                modifiers = modifiers | modifier if event_type == QEvent.Type.KeyPress else modifiers & ~modifier
                self._show_preview(self._cursor, modifiers, dragging=self._press is not None)
                return True
        if watched is self._preview and self._kind and event_type == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.cancel()
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._kind in _VERTICES:
                self._finish()
                return True
            if event.key() == Qt.Key.Key_Backspace:
                if self._points:
                    self._points.pop()
                    self._clear_ghost()
                return True
        if watched is not self._viewport:
            return super().eventFilter(watched, event)
        if event_type == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self._eat_release = False
        if self._eat_release and event_type == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            self._eat_release = False
            return True
        if not self._kind or not self._ready:
            return super().eventFilter(watched, event)
        if event_type == QEvent.Type.MouseMove and not event.buttons() & Qt.MouseButton.RightButton:
            self._cursor = self._preview.board_coordinates(event.position().toPoint(), snap_decimals=4)
            self._show_preview(self._cursor, event.modifiers(), dragging=bool(event.buttons() & Qt.MouseButton.LeftButton))
            return True
        if event_type not in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick):
            return super().eventFilter(watched, event)
        if event.button() != Qt.MouseButton.LeftButton:
            return super().eventFilter(watched, event)
        position = event.position().toPoint()
        cursor = self._preview.board_coordinates(position, snap_decimals=4)
        if event_type == QEvent.Type.MouseButtonPress:
            self._preview.setFocus(Qt.FocusReason.MouseFocusReason)
            self._press = (position, cursor) if cursor is not None else None
        elif event_type == QEvent.Type.MouseButtonDblClick and self._kind in _VERTICES:
            self._point(cursor, event.modifiers())
            self._eat_release = True
            self._finish()
        elif event_type == QEvent.Type.MouseButtonRelease:
            press, self._press = self._press, None
            dragged = (self._kind in _DRAGGABLE and not self._points and press and cursor is not None
                       and (position - press[0]).manhattanLength() >= QApplication.startDragDistance())
            if dragged:
                self._points.append(press[1])
            self._point(cursor, event.modifiers(), dragging=bool(dragged))
        return True
