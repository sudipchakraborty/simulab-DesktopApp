"""@brief Layer preview and physical footprint assignment widgets for the PCB workspace."""

from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import QByteArray, QPoint, QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QTransform
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtSvgWidgets import QGraphicsSvgItem
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QGraphicsScene, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..footprints import load_footprint
from ..pcb.kicad import BoardAirwires
from ..pcb.project import FootprintBinding, catalog_assignment_candidates
from .pcb_canvas_editing import BoardCanvasGestures
from .pcb_edit_preview import LiveRoutePreview, PendingBoardArtwork
from .theme import DARK_WHITE_CANVAS


_LIGHT_PLOT_GUIDES = ("#006890", "#007b69")
_CANVAS_THEMES = {
    "dark": ("#101821", "#1c2731", "#78d4ef", "#59e8bd"),
    DARK_WHITE_CANVAS: ("#ffffff", "#ffffff", *_LIGHT_PLOT_GUIDES),
    "light": ("#e4ebef", "#f8fafc", *_LIGHT_PLOT_GUIDES),
    "contrast": ("#090909", "#000000", "#88eeff", "#78ffc5"),
}
_SVG_COLOR = re.compile(rb'(?<=")#[0-9a-fA-F]{6}(?=")')
_PLOT_PALETTES = {
    "light": {
        b"#f2e991": b"#706016", b"#a6b9ec": b"#424d90", b"#dbdfbc": b"#555c35",
        b"#99c9a3": b"#31634c", b"#9cbecf": b"#3a6071", b"#a1aebb": b"#4b5b6c",
        b"#bfcacb": b"#506667", b"#87ac9e": b"#426b5b", b"#a5a4cf": b"#575683",
    },
    "contrast": {
        b"#be504d": b"#ff776e", b"#4d7cbf": b"#75adff", b"#f2e991": b"#fff2a4",
        b"#dbdfbc": b"#f4f7dc",
    },
}


def command_button(text, name, operation) -> QPushButton:
    """@brief Create a command button that does not capture Enter in editor fields."""
    button = QPushButton(text)
    button.setObjectName(name)
    button.setAutoDefault(False)
    button.clicked.connect(operation)
    return button


class BoardPreview(BoardCanvasGestures):
    """@brief Display the selected layers from a vector KiCad plot.

    The wheel zooms around the pointer, and right-drag pans along both axes.
    """

    def __init__(self):
        super().__init__(self.select_footprint)
        self.setObjectName("pcbPreview")
        self.setAccessibleName("PCB layout canvas")
        self.setMinimumSize(320, 250)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setBackgroundBrush(QColor("#101821"))
        self.setScene(QGraphicsScene(self))
        self._pending_artwork = PendingBoardArtwork(self.scene())
        self.setResizeAnchor(self.ViewportAnchor.AnchorViewCenter)
        self.setToolTip("Right-drag to pan. Left-drag to move footprints or tracks.\n"
                        "Hold a footprint and tap Space to rotate clockwise.\n"
                        "R rotates, Shift+R reverses, and F flips.")
        self._renderer = QSvgRenderer(self)
        self._plot_item = self._plot_surface = None
        self._plot_svg = self._drag_svg = None
        self._drag_item = self._drag_renderer = None
        self._live_route = LiveRoutePreview(self, self._show_drag_plot)
        self.drag_preview_requested.connect(self._live_route.submit)
        self.drag_preview_finished.connect(self._live_route.finish)
        self._airwire_item = None
        self._show_airwires = True
        self._auto_fit = True
        self._fit_layout = False
        self._layout_rect = QRectF()
        self._selection_bounds = None
        self._outline_item = None
        self._monochrome = False
        self._theme = "dark"

    def set_canvas_theme(self, name) -> None:
        """@brief Set the board canvas and guide colors without changing board data."""
        self._theme = name if name in _CANVAS_THEMES else "dark"
        outer, surface, guide, _selection = _CANVAS_THEMES[self._theme]
        self.setBackgroundBrush(QColor(outer))
        if self._plot_surface is not None:
            self._plot_surface.setBrush(QColor("#ffffff" if self._monochrome else surface))
        if self._airwire_item is not None:
            pen = self._airwire_item.pen()
            pen.setColor(QColor("#006890" if self._monochrome else guide))
            self._airwire_item.setPen(pen)
        if self._plot_svg is not None:
            self._renderer.load(self._themed_svg(self._plot_svg))
            self._plot_item.update()
        if self._drag_renderer is not None:
            self._drag_renderer.load(self._themed_svg(self._drag_svg))
            self._drag_item.update()
        self.select_footprint(self._selection_bounds)

    def _themed_svg(self, svg):
        palette = _PLOT_PALETTES.get("light" if self._theme == DARK_WHITE_CANVAS else self._theme)
        if palette:
            svg = _SVG_COLOR.sub(lambda match: palette.get(match[0], match[0]), svg)
        return QByteArray(svg)

    def set_drag_preview_source(self, board, revision, layers, *, mirror=False, monochrome=False) -> None:
        """@brief Bind connected drag previews to the same native revision as the saved plot."""
        self._connected_drag = bool(board and revision and layers)
        source = (board, revision, tuple(layers), mirror, monochrome) if self._connected_drag else None
        self._live_route.set_source(source)

    def clear_drag_preview(self) -> None:
        """@brief Restore the saved board after an incomplete or rejected drag."""
        self._live_route.clear()

    def _show_drag_plot(self, svg):
        if self._drag_item is not None:
            self.scene().removeItem(self._drag_item)
            self._drag_item = None
            self._drag_renderer.deleteLater()
            self._drag_renderer = None
        self._drag_svg = None
        if svg is not None:
            renderer = QSvgRenderer(self._themed_svg(svg), self)
            if renderer.isValid():
                self._drag_svg = svg
                self._drag_renderer = renderer
                self._drag_item = QGraphicsSvgItem()
                self._drag_item.setSharedRenderer(renderer)
                self._drag_item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                self.scene().addItem(self._drag_item)
                self._pending_artwork.clear()
            else:
                renderer.deleteLater()
        show_saved = self._drag_item is None
        for item in (self._plot_item, self._outline_item, self._track_highlight):
            if item is not None:
                item.setVisible(show_saved)
        if self._airwire_item is not None:
            self._airwire_item.setVisible(show_saved and self._show_airwires)

    def set_pending_artwork(self, placements=(), pads=(), copper=None) -> None:
        """@brief Update tentative placement and copper feedback above the saved board.
        @param placements Original and tentative placement pairs.
        @param pads Saved pad anchors for tentative footprints.
        @param copper Optional pending operation and affected track records.
        """
        if self._drag_item is None and not self._live_route.saving:
            self._pending_artwork.show(self._board_to_scene, placements, pads, copper)

    def update_placement(self, identity, placement) -> None:
        """@brief Keep picking and selection on the tentative footprint location.
        @param identity KiCad UUID identifying the displayed footprint.
        @param placement Footprint geometry with the tentative edit applied.
        """
        self._footprints[identity] = placement
        if identity == self._selected_footprint:
            self.select_placement(identity)

    def set_plot(
        self, svg: bytes, *, airwires: BoardAirwires | None = None, mirror: bool = False,
        layout_bounds: tuple[float, float, float, float] | None = None, monochrome: bool = False,
        plot_origin: tuple[float, float] | None = None,
    ) -> None:
        """@brief Parse and display the KiCad SVG without rasterizing at screen resolution.
        @param svg SVG plot produced by the selected PCB layers.
        @param airwires Optional unrouted copper connections for the saved board.
        @param mirror Whether KiCad mirrored the plot across the vertical axis.
        @param layout_bounds Optional bounds of placed footprints and copper in board coordinates, in millimeters.
        @param monochrome Whether the screen plot requires a light surface for black artwork.
        @param plot_origin Board-space plot origin used if the airwire inspection is unavailable.
        """
        renderer = QSvgRenderer(self._themed_svg(svg), self)
        if not renderer.isValid() or renderer.viewBoxF().isEmpty():
            renderer.deleteLater()
            raise ValueError("KiCad returned an unreadable PCB preview.")
        scene = self.scene()
        previous_area = scene.sceneRect()
        previous_center = self.mapToScene(self.viewport().rect().center())
        self._reset_edit_gestures()
        self.set_drag_preview_source(None, None, ())
        self._pending_artwork.clear()
        scene.clear()
        self._airwire_item = None
        self._outline_item = None
        self._renderer.deleteLater()
        self._renderer = renderer
        self._plot_svg = svg
        self._monochrome = monochrome
        item = self._plot_item = QGraphicsSvgItem()
        item.setSharedRenderer(renderer)
        area = item.boundingRect()
        surface = "#ffffff" if monochrome else _CANVAS_THEMES[self._theme][1]
        self._plot_surface = scene.addRect(area, Qt.PenStyle.NoPen, QColor(surface))
        scene.addItem(item)
        self._layout_rect = QRectF()
        self._board_to_scene = None
        origin = airwires.plot_origin if airwires is not None else plot_origin
        if origin is not None:
            view_box = renderer.viewBoxF()
            plot_to_scene = QTransform()
            plot_to_scene.translate(area.x(), area.y())
            plot_to_scene.scale(area.width() / view_box.width(), area.height() / view_box.height())
            plot_to_scene.translate(-view_box.x(), -view_box.y())
            x_origin, y_origin = origin
            mirror_span = view_box.left() + view_box.right()
            board_to_plot = QTransform((-1 if mirror else 1), 0, 0, 1,
                                      mirror_span + x_origin if mirror else -x_origin, -y_origin)
            self._board_to_scene = board_to_plot * plot_to_scene
            self._layout_rect = self._board_rect(layout_bounds, minimum_margin=2.0)
            path = QPainterPath()
            connections = airwires.connections if airwires is not None else ()
            for (x1, y1), (x2, y2) in connections:
                if (x1, y1) == (x2, y2):
                    path.addEllipse(x1 - 0.35, y1 - 0.35, 0.7, 0.7)
                else:
                    path.moveTo(x1, y1)
                    path.lineTo(x2, y2)
            if not path.isEmpty():
                guide = "#006890" if monochrome else _CANVAS_THEMES[self._theme][2]
                pen = QPen(QColor(guide), 1.75, Qt.PenStyle.DashLine)
                pen.setCosmetic(True)
                self._airwire_item = scene.addPath(self._board_to_scene.map(path), pen)
                self._airwire_item.setZValue(1)
                self._airwire_item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                self._airwire_item.setVisible(self._show_airwires)
        self.select_footprint(self._selection_bounds)
        self.select_track(self._selected_track)
        scene.setSceneRect(area)
        if self._auto_fit or previous_area != area:
            self._fit()
        else:
            self._ensure_pan_space()
            self.centerOn(previous_center)

    def set_airwires_visible(self, visible: bool) -> None:
        """@brief Toggle the screen-only ratsnest overlay without regenerating the plot."""
        self._show_airwires = visible
        if self._airwire_item is not None:
            self._airwire_item.setVisible(visible and self._drag_item is None)

    def clear_plot(self) -> None:
        """@brief Remove the previous board layer plot."""
        self._reset_edit_gestures()
        self.set_drag_preview_source(None, None, ())
        self._pending_artwork.clear()
        self.set_route_pads(())
        self.set_footprints(())
        self.set_tracks(())
        self.scene().clear()
        self._plot_item = self._plot_surface = None
        self._plot_svg = None
        self._airwire_item = None
        self._outline_item = None
        self._selection_bounds = None
        self._board_to_scene = None
        self._layout_rect = QRectF()
        self._auto_fit = True
        self._fit_layout = False
        self.scene().setSceneRect(QRectF())
        self.setSceneRect(QRectF())
        self.resetTransform()

    def fit_plot(self) -> None:
        """@brief Fit the entire vector plot inside the viewport."""
        self._auto_fit = True
        self._fit_layout = False
        self._fit()

    def fit_layout(self) -> None:
        """@brief Fit the placed components and copper, using the outline when the board is empty."""
        self._auto_fit = True
        self._fit_layout = True
        self._fit()

    def _fit(self) -> None:
        area = self._layout_rect if self._fit_layout and not self._layout_rect.isEmpty() else self.scene().sceneRect()
        self._fit_region(area)

    def _fit_region(self, area: QRectF) -> None:
        if area.isEmpty():
            return
        viewport = self.maximumViewportSize()
        scale = min((viewport.width() - 24) / area.width(), (viewport.height() - 24) / area.height())
        if scale > 0:
            self.setTransform(QTransform.fromScale(scale, scale))
            self._ensure_pan_space()
            self.centerOn(area.center())

    def _board_rect(self, bounds, *, minimum_margin: float) -> QRectF:
        if not bounds or self._board_to_scene is None:
            return QRectF()
        left, top, right, bottom = bounds
        region = QRectF(left, top, right - left, bottom - top)
        margin = max(minimum_margin, max(region.width(), region.height()) * 0.1)
        return self._board_to_scene.mapRect(region.adjusted(-margin, -margin, margin, margin))

    def select_footprint(self, bounds, *, focus: bool = False) -> None:
        """@brief Highlight a placed footprint by its bounds in board-space millimeters.
        @param bounds Left, top, right, bottom coordinates, or None to clear the selection.
        @param focus Whether to also zoom to the highlighted part.
        """
        self._selection_bounds = bounds
        if self._outline_item is not None:
            self.scene().removeItem(self._outline_item)
            self._outline_item = None
        region = self._board_rect(bounds, minimum_margin=0.45)
        if region.isEmpty():
            return
        color = "#007b69" if self._monochrome else _CANVAS_THEMES[self._theme][3]
        pen = QPen(QColor(color), 1.6, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        self._outline_item = self.scene().addRect(region, pen)
        self._outline_item.setZValue(2)
        self._outline_item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self._outline_item.setVisible(self._drag_item is None)
        if focus:
            self._auto_fit = False
            self._fit_region(self._board_rect(bounds, minimum_margin=4.0))

    def select_track(self, identity):
        """@brief Keep saved trace highlighting off the current transient route."""
        super().select_track(identity)
        if self._track_highlight is not None and self._drag_item is not None:
            self._track_highlight.hide()

    def _ensure_pan_space(self) -> None:
        """@brief Pad the scrollable view without changing the actual plot bounds."""
        viewport = self.maximumViewportSize()
        scale = self.transform().m11()
        padx, pady = viewport.width() / scale, viewport.height() / scale
        self.setSceneRect(self.scene().sceneRect().adjusted(-padx, -pady, padx, pady))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._auto_fit:
            self._fit()
        elif not self.scene().sceneRect().isEmpty():
            self._ensure_pan_space()

    def mouseMoveEvent(self, event):
        horizontal, vertical = self.horizontalScrollBar(), self.verticalScrollBar()
        before = horizontal.value(), vertical.value()
        super().mouseMoveEvent(event)
        dragging_edit = self._placement_press is not None or self._track_press is not None
        if dragging_edit or (horizontal.value(), vertical.value()) != before:
            self._auto_fit = False

    def zoom_by(self, factor: float, *, anchor: QPoint | None = None) -> None:
        """@brief Scale a loaded plot around a viewport position or its center.
        @param factor Positive scale multiplier.
        @param anchor Optional viewport coordinates of the point to keep under the pointer.
        """
        if self.scene().sceneRect().isEmpty():
            return
        center = self.viewport().rect().center()
        anchor = center if anchor is None else anchor
        focus = self.mapToScene(anchor)
        original_center = self.mapToScene(center)
        scale = min(10000, max(0.0001, self.transform().m11() * factor))
        self._auto_fit = False
        self.setTransform(QTransform.fromScale(scale, scale))
        self._ensure_pan_space()
        self.centerOn(original_center)
        self.centerOn(self.mapToScene(center) + focus - self.mapToScene(anchor))

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120 or event.pixelDelta().y() / 80
        if not steps:
            super().wheelEvent(event)
            return
        self.zoom_by(1.2 ** max(-12, min(12, steps)), anchor=event.position().toPoint())
        event.accept()


class FootprintAssignments(QGroupBox):
    """@brief Associate each simulated part with physical pads and a footprint.

    @param footprint_directory Default directory for SimuLab footprints.
    """

    changed = Signal()
    refresh_requested = Signal()
    issue = Signal(str)

    def __init__(self, footprint_directory: str | Path):
        super().__init__("Footprint Assignments")
        self._directory = Path(footprint_directory)
        self._parts: list[dict] = []
        self._bindings: dict[str, FootprintBinding] = {}
        self._selected: dict | None = None
        self._loading = False
        self.setMinimumWidth(296)
        layout = QVBoxLayout(self)

        self.parts = QListWidget()
        self.parts.setObjectName("pcbComponentList")
        self.parts.setMinimumHeight(68)
        self.parts.setMaximumHeight(120)
        self.parts.currentRowChanged.connect(self._show_part)
        layout.addWidget(self.parts, 1)
        commands = QHBoxLayout()
        self.reload = command_button("Refresh Parts", "pcbRefreshParts", self.refresh_requested.emit)
        self.suggest = command_button("Use Catalog Footprint", "pcbUseSuggested", self._use_suggestion)
        commands.addWidget(self.reload)
        commands.addWidget(self.suggest)
        layout.addLayout(commands)

        location = QHBoxLayout()
        self.source = QLineEdit()
        self.source.setObjectName("pcbFootprintSource")
        self.source.setPlaceholderText("Library:Footprint")
        self.source.setAccessibleName("Footprint library ID or file path")
        self.source.textChanged.connect(self._change_source)
        self.browse = command_button("Browse…", "pcbBrowseFootprint", self._browse)
        location.addWidget(self.source, 1)
        location.addWidget(self.browse)
        layout.addLayout(location)

        self.exclude = QCheckBox("Exclude selected part from PCB")
        self.exclude.setObjectName("pcbExcludeComponent")
        self.exclude.toggled.connect(self._edit_binding)
        layout.addWidget(self.exclude)

        self.pins = QTableWidget(0, 3)
        self.pins.setObjectName("pcbPinMapping")
        self.pins.setHorizontalHeaderLabels(["Simulator pin", "Wired", "Pad number(s)"])
        self.pins.setMinimumHeight(96)
        self.pins.verticalHeader().hide()
        self.pins.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.pins.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.pins.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.pins.itemChanged.connect(self._edit_binding)
        layout.addWidget(self.pins, 2)

        self.hint = QLabel()
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self._show_part(-1)

    @property
    def bindings(self) -> dict[str, FootprintBinding]:
        """@brief Return the editable binding set by stable simulator component ID."""
        return dict(self._bindings)

    @property
    def can_assign_footprint(self) -> bool:
        """@brief Check whether the selected simulation part is included in the PCB."""
        return self._selected is not None and not self.exclude.isChecked()

    def use_imported_footprint(self, path: Path) -> None:
        """@brief Assign a saved KiCad footprint and retain mappings only for the same source.
        @param path Stable local .kicad_mod path produced by the import store.
        """
        if not self.can_assign_footprint:
            return
        binding = self._bindings.get(self._selected["id"])
        if binding is None or binding.source != str(path):
            self._set_binding(FootprintBinding(str(path)))

    def unassigned_catalog_parts(self) -> list[dict]:
        """@brief Find unassigned circuit parts with a compatible catalog choice."""
        return catalog_assignment_candidates(self._parts, self._bindings)

    def assign_unassigned_catalog(self, candidates: list[dict]) -> None:
        """@brief Fill the confirmed subset of missing catalog assignments.
        @param candidates Part rows returned by unassigned_catalog_parts and accepted by the user.
        """
        for part in candidates:
            self._bindings[part["id"]] = part["catalog_binding"]
        self.set_parts(self._parts, self._bindings)
        self.changed.emit()

    def set_parts(self, parts: list[dict], bindings: dict[str, FootprintBinding]) -> None:
        """@brief Refresh simulator parts without losing saved bindings or the current selection.
        @param parts Physically placeable parts with their pin labels and supported suggestions.
        @param bindings Optional explicit source and pad mapping for each stable component ID.
        """
        last_id = self._selected["id"] if self._selected else None
        self._bindings = dict(bindings)
        self._parts = parts
        self._loading = True
        try:
            self.parts.clear()
            for row, _part in enumerate(parts):
                item = QListWidgetItem()
                self.parts.addItem(item)
                self._describe(row)
            current = next((row for row, part in enumerate(parts) if part["id"] == last_id), 0)
            self.parts.setCurrentRow(current if parts else -1)
        finally:
            self._loading = False
        self._show_part(self.parts.currentRow())

    def _describe(self, row: int) -> None:
        part = self._parts[row]
        binding = self._bindings.get(part["id"])
        if binding is None:
            state = "Suggested" if part.get("suggested") else "Catalog choice available" if part.get("catalog_binding") else "Needs footprint"
        elif binding.excluded:
            state = "Excluded"
        else:
            state = "Assigned" if binding.source else "Needs footprint"
        name = part.get("label") or part["name"]
        item = self.parts.item(row)
        item.setText(f"{name}  ·  {state}")
        item.setToolTip(f"{part['name']} · {part['id']}")

    def _show_part(self, row: int) -> None:
        if self._loading:
            return
        self._loading = True
        try:
            self._selected = part = self._parts[row] if 0 <= row < len(self._parts) else None
            binding = self._bindings.get(part["id"], part.get("suggested")) if part else None
            binding = binding or FootprintBinding()
            self.source.setText(binding.source)
            self.exclude.setChecked(binding.excluded)
            self.exclude.setEnabled(part is not None)
            self.pins.setRowCount(0)
            for index, pin in enumerate(part["pins"] if part else ()):
                self.pins.insertRow(index)
                label = pin["label"] if pin["label"] == pin["id"] else f"{pin['label']} ({pin['id']})"
                pin_item = QTableWidgetItem(label)
                pin_item.setData(Qt.ItemDataRole.UserRole, pin["id"])
                pin_item.setFlags(pin_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.pins.setItem(index, 0, pin_item)
                wired = QTableWidgetItem("Yes" if pin["used"] else "—")
                wired.setFlags(wired.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.pins.setItem(index, 1, wired)
                self.pins.setItem(index, 2, QTableWidgetItem(", ".join(binding.pins.get(pin["id"], ()))))
            self._update_controls()
        finally:
            self._loading = False

    def _update_controls(self) -> None:
        enabled = self.can_assign_footprint
        self.source.setEnabled(enabled)
        self.browse.setEnabled(enabled)
        self.pins.setEnabled(enabled)
        entry = self._selected or {}
        self.suggest.setEnabled(enabled and bool(entry.get("catalog_binding")))
        self.suggest.setText("Use Connector" if entry.get("catalog_mounting") == "connector" else "Use Catalog Footprint")
        note = entry.get("catalog_note", "")
        self.suggest.setToolTip(note)
        self.hint.setToolTip(note)
        if not self._selected:
            self.hint.setText("Place parts in the simulation, then refresh this list.")
        elif self.exclude.isChecked():
            self.hint.setText("This part will be omitted when the board is updated.")
        elif entry.get("catalog_binding"):
            guidance = entry.get("catalog_configuration_warning") or (
                "Review the connector wiring before assigning it." if entry["catalog_mounting"] == "connector"
                else "Verify the package against your part."
            )
            self.hint.setText(f"{entry['catalog_label']}\n{guidance}")
        else:
            self.hint.setText("Map wired pins to pad numbers. Use commas for multiple pads.")

    def _edit_binding(self, *_args) -> None:
        if self._loading or not self._selected:
            return
        mapping = {}
        for row in range(self.pins.rowCount()):
            pin = self.pins.item(row, 0).data(Qt.ItemDataRole.UserRole)
            pads = tuple(pad.strip() for pad in self.pins.item(row, 2).text().split(",") if pad.strip())
            if pads:
                mapping[pin] = pads
        part_id = self._selected["id"]
        self._bindings[part_id] = FootprintBinding(self.source.text().strip(), mapping, self.exclude.isChecked())
        self._describe(self.parts.currentRow())
        self._update_controls()
        self.changed.emit()

    def _change_source(self, text: str) -> None:
        if self._loading or not self._selected:
            return
        binding = self._bindings.get(self._selected["id"], self._selected.get("suggested")) or FootprintBinding()
        if text.strip() != binding.source:
            with QSignalBlocker(self.pins):
                for row in range(self.pins.rowCount()):
                    self.pins.item(row, 2).setText("")
        self._edit_binding()

    def _set_binding(self, binding: FootprintBinding) -> None:
        self._bindings[self._selected["id"]] = binding
        row = self.parts.currentRow()
        self._show_part(row)
        self._describe(row)
        self.changed.emit()

    def _use_suggestion(self) -> None:
        if self._selected and self._selected.get("catalog_binding"):
            self._set_binding(self._selected["catalog_binding"])

    def _browse(self) -> None:
        if self._selected is None:
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Assign a footprint", str(self._directory),
            "PCB footprints (*.simulab-footprint.json *.kicad_mod);;SimuLab footprint (*.simulab-footprint.json);;KiCad footprint (*.kicad_mod)",
        )
        if not path:
            return
        mapping = {}
        if path.casefold().endswith(".simulab-footprint.json"):
            try:
                footprint = load_footprint(path)
            except (OSError, ValueError) as error:
                self.issue.emit(str(error))
                return
            for pad in footprint.pads:
                if pad.pin_id:
                    mapping[pad.pin_id] = (*mapping.get(pad.pin_id, ()), pad.number)
        self._set_binding(FootprintBinding(path, mapping))
