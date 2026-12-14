"""@brief Fit a detached component symbol drawn by the canvas renderer."""

from math import ceil, floor

from PySide6.QtCore import QPointF, QRectF, QSizeF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QTransform
from PySide6.QtWidgets import QGraphicsScene, QGraphicsView

from ..core.grid_geometry import visible_grid_step
from .canvas import ComponentItem, visible_scene_bounds
from .editor_preferences import CanvasCrosshair, editor_preferences
from .schematic_grid import paint_themed_schematic_grid
from .theme import canvas_colors


class ComponentSymbolView(QGraphicsView):
    """@brief Display a component using the native renderer without canvas interactions.
    @param parent Optional Qt owner.
    @param preview_grid Display the shared schematic grid across the preview.
    @param preferences Optional editor display preferences.
    @param schematic_presentation Render placed schematic annotations instead of model authoring details.
    @param show_authoring_heading Show the generated title inside a preview body.
    @param split_pin_captions Give the editor separate items for the visible pin numbers and names.
    """

    zoom_changed = Signal(float)

    def __init__(self, parent=None, *, preview_grid=True, preferences=None, schematic_presentation=False,
                 show_authoring_heading=True, split_pin_captions=False):
        super().__init__(parent)
        self._auto_fit = True
        self._symbol = None
        self.setAccessibleName("Component symbol preview")
        self.setInteractive(False)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setToolTip("Ctrl+wheel zooms. Wheel scrolls.")
        self.setScene(QGraphicsScene(self))
        self._preview_grid = preview_grid
        self._schematic_presentation = schematic_presentation
        self._show_authoring_heading = show_authoring_heading
        self._split_pin_captions = split_pin_captions
        self._editor_preferences = preferences if preferences is not None else editor_preferences()
        self._crosshair = CanvasCrosshair(self.viewport(), self._editor_preferences)
        if preview_grid:
            self._editor_preferences.schematic_grid_changed.connect(self._refresh_viewport)
            self._editor_preferences.grid_resolution_changed.connect(self._refresh_viewport)
        self.refresh_theme()

    def set_component(self, component, definition):
        """@brief Render a preview from instance attributes and the host catalog definition.
        @param component Component with a label, properties and rotation. Placement coordinates are ignored.
        @param definition Pin and symbol data supplied by the catalog.
        """
        center = self.mapToScene(self.viewport().rect().center())
        scene = self.scene()
        scene.clear()
        self._symbol = ComponentItem({**component, "position": {"x": 0, "y": 0}}, definition, None,
                                     schematic_presentation=self._schematic_presentation,
                                     show_authoring_heading=self._show_authoring_heading,
                                     split_pin_captions=self._split_pin_captions)
        scene.addItem(self._symbol)
        scene.setSceneRect(visible_scene_bounds(scene.items()).adjusted(-16, -16, 16, 16))
        if self._auto_fit:
            self.fit_symbol()
        else:
            self.centerOn(center)

    def clear_component(self):
        """@brief Remove the rendered symbol and reset fitting for the next part."""
        self._symbol = None
        self.scene().clear()
        self.resetTransform()
        self._auto_fit = True

    def refresh_theme(self):
        """@brief Refresh the background and the native symbol's paint cache."""
        self.setBackgroundBrush(QColor(canvas_colors()["page"]))
        if self._symbol is not None:
            self._symbol.refresh_theme()

    def symbol_size(self):
        """@brief Return the symbol drawing area dimensions in schematic units."""
        return QSizeF(self._symbol.width, self._symbol.height) if self._symbol is not None else QSizeF()

    def paint_symbol_grid(self, painter, exposed, step, *, full_canvas=True):
        """@brief Draw aligned grid dots over the drawing area or entire visible canvas.
        @param painter Active view painter using scene coordinates.
        @param exposed Scene rectangle that needs repainting.
        @param step Horizontal and vertical grid pitch in schematic units.
        @param full_canvas Extend the grid beyond the editable symbol frame.
        """
        if self._symbol is None:
            return
        visible = exposed if full_canvas else QRectF(QPointF(), self.symbol_size()).intersected(exposed)
        if visible.isEmpty():
            return
        min_step = min(step)
        stride = visible_grid_step(min_step, self.transform().m11(), minimum_pixels=4) / min_step
        x_step, y_step = (pitch * stride for pitch in step)
        first_column, first_row = ceil(visible.left() / x_step), ceil(visible.top() / y_step)
        if not full_canvas:
            first_column, first_row = max(1, first_column), max(1, first_row)
        columns = range(first_column, floor(visible.right() / x_step) + 1)
        rows = range(first_row, floor(visible.bottom() / y_step) + 1)
        color = QColor(canvas_colors()["border"])
        color.setAlpha(110)
        pen = QPen(color, 1)
        pen.setCosmetic(True)
        painter.save()
        painter.setPen(pen)
        painter.drawPoints([QPointF(x * x_step, y * y_step) for x in columns for y in rows])
        painter.restore()

    def _refresh_viewport(self, _settings):
        self.viewport().update()

    def drawBackground(self, painter, rect):
        """@brief Draw the configured schematic grid behind the component preview."""
        super().drawBackground(painter, rect)
        if self._preview_grid and self._symbol is not None:
            preferences = self._editor_preferences
            grid = preferences.schematic_grid.with_resolution(preferences.grid_resolution)
            paint_themed_schematic_grid(painter, rect, grid)

    def fit_symbol(self):
        """@brief Show the whole symbol and resume fitting on resize."""
        self._auto_fit = True
        bounds = self.sceneRect()
        if self._symbol is None or bounds.isEmpty():
            return
        size = self.maximumViewportSize()
        zoom = min(1.7, (size.width() - 4) / bounds.width(), (size.height() - 4) / bounds.height())
        if zoom > 0:
            self.setTransform(QTransform.fromScale(zoom, zoom))
            self.centerOn(bounds.center())
            self.zoom_changed.emit(zoom)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._auto_fit:
            self.fit_symbol()

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120 or event.pixelDelta().y() / 80
        if not steps or not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            super().wheelEvent(event)
            return
        self._auto_fit = False
        zoom = min(4.0, max(0.1, self.transform().m11() * 1.2 ** max(-12, min(12, steps))))
        point = event.position().toPoint()
        focus = self.mapToScene(point)
        self.setTransform(QTransform.fromScale(zoom, zoom))
        center = self.mapToScene(self.viewport().rect().center())
        self.centerOn(center + focus - self.mapToScene(point))
        self.zoom_changed.emit(zoom)
