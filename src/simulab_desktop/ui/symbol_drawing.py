"""@brief Detached schematic symbol editing workspace."""

from dataclasses import replace

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QToolBar,
    QToolButton, QVBoxLayout, QWidget,
)

from ..components import SYMBOL_ARTWORK_MAX, SYMBOL_STROKE_MAX, SYMBOL_STROKE_MIN, SYMBOL_UNITS_PER_MM
from ..components.artwork import (SYMBOL_BOX_KINDS, SYMBOL_PATH_MAX_POINTS, SYMBOL_TEXT_MAX_LENGTH, move_symbol_control_point,
                                  normalize_symbol_body, symbol_control_points)
from ..core.history import History
from ..core.physics_parameters import LED_CHANNEL_LABELS, led_channels
from ..core.schematic_geometry import LEAD_LENGTH_MAX
from .editor_grid import EditorGridControls, EditorGridSettings, LengthSpinBox
from .editor_icons import set_editor_icon
from .symbol_drawing_view import SymbolDrawingView
from .theme import canvas_colors
from .value_entry import bind_enter_commit


_TOOLS = (
    ("select", "Select", "V"), ("line", "Line", "L"), ("rectangle", "Rectangle", "R"),
    ("ellipse", "Ellipse", "E"), ("triangle", "Triangle", "T"), ("polyline", "Polyline", "P"),
    ("polygon", "Polygon", "G"), ("text", "Text", "N"),
)
_TOOL_HELP = {
    "select": "Drag empty space to select objects, or drag a terminal to move it. Drag a handle to resize.",
    "polyline": "Click to place points. Press Enter or right-click to finish.",
    "polygon": "Click to place at least three points. Press Enter or right-click to close.",
    "text": "Drag a text box, then enter the label in Properties.",
}


def _tool_icon(kind):
    pixmap = QPixmap(36, 36)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(canvas_colors()["ink"]), 1.45, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    if kind == "rectangle":
        painter.drawRect(QRectF(3, 4, 12, 10))
    elif kind == "ellipse":
        painter.drawEllipse(QRectF(3, 3, 12, 12))
    elif kind == "text":
        painter.drawLine(QPointF(4, 4), QPointF(14, 4))
        painter.drawLine(QPointF(9, 4), QPointF(9, 15))
    else:
        vertices = {
            "select": ((4, 2), (14, 10), (9, 11), (12, 15), (10, 16), (7, 12), (4, 14), (4, 2)),
            "line": ((3, 15), (15, 3)),
            "triangle": ((3, 14), (9, 3), (15, 14), (3, 14)),
            "polyline": ((2, 13), (6, 5), (11, 11), (16, 3)),
            "polygon": ((3, 7), (9, 2), (15, 7), (13, 15), (5, 15), (3, 7)),
        }[kind]
        path = QPainterPath(QPointF(*vertices[0]))
        for point in vertices[1:]:
            path.lineTo(QPointF(*point))
        painter.drawPath(path)
    painter.end()
    return QIcon(pixmap)


def _shortcut(widget, key, callback):
    shortcut = QShortcut(key, widget)
    shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
    shortcut.activated.connect(callback)


def _section(text):
    label = QLabel(text)
    font = label.font()
    font.setBold(True)
    label.setFont(font)
    return label


class SymbolDrawingDialog(QDialog):
    """@brief Edit a copied drawing with independent selection, history, and viewport state.

    @param component Preview instance used by the schematic renderer.
    @param definition Validated registry definition for the current component draft.
    @param artwork Ordered drawing primitives to copy into an editable draft.
    @param parent Optional owning component editor.
    @param grid_settings Optional shared display-unit and grid settings from the editor.
    @param pin_lengths Optional explicit pin lengths in schematic units, keyed by pin ID.
    @param initial_object Optional initial row in the detached drawing object list.
    """

    def __init__(self, component, definition, artwork, parent=None, *, grid_settings=None, pin_lengths=None,
                 initial_object=None):
        super().__init__(parent)
        self.setObjectName("symbolDrawingDialog")
        self.setWindowTitle("Edit Symbol Drawing")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        available = self.screen().availableGeometry()
        self.resize(min(1120, available.width() - 24), min(740, available.height() - 36))
        self._artwork = tuple(artwork)
        style = definition.get("symbol", {})
        self._body_bounds = normalize_symbol_body(style.get("bodyBounds"))
        self._pin_lengths = dict(pin_lengths) if pin_lengths is not None else {
            pin["id"]: pin["drawnLeadLength"] for pin in definition.get("pins", ()) if "drawnLeadLength" in pin
        }
        self._pin_positions = {
            pin["id"]: tuple(pin["drawnPinPosition"]) for pin in definition.get("pins", ()) if "drawnPinPosition" in pin
        }
        self._pin_id = ""
        self.grid_settings = grid_settings if grid_settings is not None else EditorGridSettings(self)
        self.view = SymbolDrawingView(component, definition, self, preferences=self.grid_settings.preferences)
        self.view.set_grid_spacing_mm(self.grid_settings.spacing_mm)
        self.grid_settings.spacing_changed.connect(self.view.set_grid_spacing_mm)
        self._active = 0 if artwork or self.view.has_body else -1
        if initial_object is not None:
            self._active = initial_object
        self._selection = (self._active,) if self._active >= 0 else ()
        self._tool = "select"
        self._history = History(self._draft_state(self._artwork, self._body_bounds, self._selection), limit=60)
        self._outline_color = style.get("outlineColor") or canvas_colors()["ink"]
        self._icons = {kind: _tool_icon(kind) for kind, _, _ in _TOOLS}

        self.status = QLabel()
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        self.coordinates = QLabel()
        self.coordinates.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.coordinates.setMinimumWidth(126)

        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        layout.addWidget(self._toolbar())

        workspace = QHBoxLayout()
        workspace.setSpacing(8)
        workspace.addWidget(self._tool_rail())
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(self.view)
        side = self._side_panel(definition)
        side.setMinimumWidth(228)
        split.addWidget(side)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 0)
        split.setSizes([740, 275])
        workspace.addWidget(split, 1)
        layout.addLayout(workspace, 1)

        footer = QHBoxLayout()
        footer.addWidget(self.status, 1)
        footer.addWidget(self.coordinates)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Apply Drawing")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        footer.addWidget(buttons)
        layout.addLayout(footer)

        self.view.selected.connect(self._select)
        self.view.placed.connect(self._add_shape)
        self.view.moved.connect(self._change_shape)
        self.view.selection_boxed.connect(self._select_group)
        self.view.group_moved.connect(self._change_group)
        self.view.pin_selected.connect(self._select_pin)
        self.view.pin_resized.connect(self._change_pin_length)
        self.view.pin_position_moved.connect(self._change_pin_position)
        self.view.point_selected.connect(self.vertex.setCurrentIndex)
        self.view.coordinates_changed.connect(self.coordinates.setText)
        self.grid_settings.unit_changed.connect(self._update_display_units)
        self._update_display_units(self.grid_settings.unit)
        self.view.gesture_changed.connect(self._show_tool_help)
        self.view.cancel_requested.connect(self._cancel_tool)
        self.shapes.itemSelectionChanged.connect(self._objects_selected)
        _shortcut(self, QKeySequence.StandardKey.Undo, lambda: self._restore(self._history.undo()))
        _shortcut(self, QKeySequence.StandardKey.Redo, lambda: self._restore(self._history.redo()))
        _shortcut(self, "Ctrl+D", self._duplicate_shape)
        _shortcut(self, Qt.Key.Key_Home, self.view.fit_symbol)
        for widget in (self.view, self.shapes):
            _shortcut(widget, Qt.Key.Key_Delete, self._remove_shape)
            for kind, _, key in _TOOLS:
                _shortcut(widget, key, lambda kind=kind: self._activate_tool(kind))
        self._activate_tool("select" if self._active >= 0 else "line")
        self._refresh()

    @property
    def artwork(self):
        """@brief Return the edited primitives for the owning component's draft."""
        return self._artwork

    @property
    def body_bounds(self):
        """@brief Return normalized bounds of a resized body, or None for the default bounds."""
        return self._body_bounds

    @property
    def pin_lengths(self):
        """@brief Return explicit draft pin lengths in schematic units, keyed by pin ID."""
        return dict(self._pin_lengths)

    @property
    def pin_positions(self):
        """@brief Return free terminal positions normalized to the drawing bounds, keyed by pin ID."""
        return dict(self._pin_positions)

    @staticmethod
    def _tool_button(label, name, callback, *, hint="", checked=None, icon=None, icon_only=False):
        button = QToolButton()
        button.setText(label)
        button.setObjectName(name)
        if hint:
            button.setToolTip(hint)
        if icon:
            set_editor_icon(button, icon, label=not icon_only)
            button.setAccessibleName(hint if icon_only else label)
        if checked is None:
            button.clicked.connect(callback)
        else:
            button.setCheckable(True)
            button.setChecked(checked)
            button.toggled.connect(callback)
        return button

    def _toolbar(self):
        bar = QToolBar()
        self.undo = self._tool_button("Undo", "symbolUndo", lambda: self._restore(self._history.undo()),
                                      hint="Undo (Ctrl+Z)", icon="undo", icon_only=True)
        self.redo = self._tool_button("Redo", "symbolRedo", lambda: self._restore(self._history.redo()),
                                      hint="Redo (Ctrl+Y)", icon="redo", icon_only=True)
        self.duplicate = self._tool_button("Duplicate", "symbolDuplicate", self._duplicate_shape,
                                           hint="Duplicate the selected shape (Ctrl+D)", icon="duplicate", icon_only=True)
        self.remove = self._tool_button("Delete", "removeSymbolShape", self._remove_shape,
                                        hint="Delete the selected shape (Delete)", icon="delete", icon_only=True)
        for button in (self.undo, self.redo, self.duplicate, self.remove):
            bar.addWidget(button)
        bar.addSeparator()
        bar.addWidget(self._tool_button("Grid", "symbolGrid", self.view.set_grid_visible, checked=True,
                                        hint="Show the drawing grid", icon="grid", icon_only=True))
        bar.addWidget(self._tool_button("Snap", "symbolSnap", self.view.set_snap, checked=True,
                                        hint="Snap points and drag offsets to the grid", icon="snap"))
        bar.addWidget(EditorGridControls(self.grid_settings, "symbol"))
        bar.addSeparator()
        self.zoom_level = QLabel("100%")
        self.zoom_level.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_level.setMinimumWidth(46)
        self.view.zoom_changed.connect(lambda zoom: self.zoom_level.setText(f"{zoom:.0%}"))
        bar.addWidget(self._tool_button("−", "symbolZoomOut", lambda: self.view.zoom_by(1 / 1.25),
                                        hint="Zoom out", icon="zoom-out", icon_only=True))
        bar.addWidget(self.zoom_level)
        bar.addWidget(self._tool_button("+", "symbolZoomIn", lambda: self.view.zoom_by(1.25), hint="Zoom in",
                                        icon="zoom-in", icon_only=True))
        bar.addWidget(self._tool_button("Fit", "symbolFit", self.view.fit_symbol,
                                        hint="Fit the symbol (Home). Wheel zooms. Middle-drag pans.", icon="fit"))
        return bar

    def _tool_rail(self):
        rail = QWidget()
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        group = QButtonGroup(rail)
        self._tool_buttons = {}
        for kind, label, key in _TOOLS:
            button = self._tool_button(label, f"symbolTool{kind.title()}", lambda _, kind=kind: self._activate_tool(kind),
                                       hint=f"{label} ({key})")
            button.setCheckable(True)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setIcon(self._icons[kind])
            button.setIconSize(QSize(18, 18))
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            group.addButton(button)
            layout.addWidget(button)
            self._tool_buttons[kind] = button
        layout.addStretch(1)
        return rail

    def _side_panel(self, definition):
        column = QSplitter(Qt.Orientation.Vertical)
        column.setChildrenCollapsible(False)
        objects = QWidget()
        object_layout = QVBoxLayout(objects)
        object_layout.setContentsMargins(3, 0, 0, 6)
        object_layout.addWidget(_section("Objects"))
        self.shapes = QListWidget()
        self.shapes.setObjectName("symbolDrawingShapes")
        self.shapes.setAccessibleName("Drawing objects")
        self.shapes.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        object_layout.addWidget(self.shapes)
        layer = QHBoxLayout()
        self.lower = self._tool_button("Move Back", "symbolMoveBack", lambda: self._reorder(-1),
                                       hint="Draw the selected shape behind the previous shape")
        self.raise_ = self._tool_button("Move Forward", "symbolMoveForward", lambda: self._reorder(1),
                                        hint="Draw the selected shape above the next shape")
        layer.addWidget(self.lower)
        layer.addWidget(self.raise_)
        layer.addStretch()
        object_layout.addLayout(layer)
        real_pins = tuple(pin for pin in definition.get("pins", ())
                          if not pin.get("electricalType", "").startswith("virtual"))
        pin_form = QFormLayout()
        self.pin_choice = QComboBox()
        self.pin_choice.setObjectName("symbolPinChoice")
        self.pin_choice.addItem("Select a terminal…", "")
        for pin in real_pins:
            pin_id = pin["id"]
            label = pin.get("displayLabel") or pin.get("label") or pin_id
            self.pin_choice.addItem(f"{pin_id} · {label}" if pin_id != label else label, pin_id)
        self.pin_choice.currentIndexChanged.connect(lambda _: self._select_pin(self.pin_choice.currentData()))
        self.pin_length = self._number_field("symbolPinLength", 0, LEAD_LENGTH_MAX, 1)
        self.pin_length.setToolTip("Length from the fixed electrical connection to the inner end of the lead")
        self.pin_length.value_mm_changed.connect(
            lambda length: self._change_pin_length(self._pin_id, length * SYMBOL_UNITS_PER_MM))
        self.pin_reset = self._tool_button("Reset", "symbolPinLengthReset", self._reset_pin_length,
                                           hint="Restore the original lead length")
        pin_controls = QHBoxLayout()
        pin_controls.addWidget(self.pin_length, 1)
        pin_controls.addWidget(self.pin_reset)
        if real_pins:
            pin_form.addRow("Terminal", self.pin_choice)
            pin_form.addRow("Length", pin_controls)
            object_layout.addLayout(pin_form)
        else:
            for field in (self.pin_choice, self.pin_length, self.pin_reset):
                field.setParent(objects)
                field.hide()
        column.addWidget(objects)
        column.addWidget(self._inspector(definition))
        column.setSizes([190, 330])
        column.setStretchFactor(0, 1)
        column.setStretchFactor(1, 2)
        return column

    def _inspector(self, definition):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(3, 6, 0, 0)
        self.properties = _section("Properties")
        layout.addWidget(self.properties)
        self.inspector_stack = QStackedWidget()
        layout.addWidget(self.inspector_stack, 1)
        empty = QLabel("Select or draw an object to edit its properties.")
        empty.setObjectName("muted")
        empty.setWordWrap(True)
        empty.setAlignment(Qt.AlignmentFlag.AlignTop)
        empty.setMargin(8)
        self.inspector_stack.addWidget(empty)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.inspector_stack.addWidget(scroll)
        fields = QWidget()
        form = QFormLayout(fields)
        self._inspector_form = form
        form.setContentsMargins(8, 8, 8, 8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        scroll.setWidget(fields)
        self.inspector = fields

        self.vertex = QComboBox()
        self.vertex.setObjectName("symbolPointChoice")
        self.vertex.setAccessibleName("Control point")
        self.vertex.currentIndexChanged.connect(self._show_point)
        point_controls = QHBoxLayout()
        point_controls.addWidget(self.vertex, 1)
        self.insert_point = self._tool_button("+", "symbolInsertPoint", self._insert_vertex,
                                              hint="Insert a point halfway along the adjacent segment")
        self.insert_point.setAccessibleName("Insert point")
        self.remove_point = self._tool_button("−", "symbolRemovePoint", self._remove_vertex,
                                              hint="Delete the selected control point")
        self.remove_point.setAccessibleName("Remove point")
        point_controls.addWidget(self.insert_point)
        point_controls.addWidget(self.remove_point)
        form.addRow("Point", point_controls)
        self.x = self._number_field("symbolPointX", 0, 1000, 1)
        self.y = self._number_field("symbolPointY", 0, 1000, 1)
        self.x.setToolTip("Horizontal position from the left edge")
        self.y.setToolTip("Vertical position from the top edge")
        self.x.value_mm_changed.connect(lambda value: self._change_coordinate(0, value))
        self.y.value_mm_changed.connect(lambda value: self._change_coordinate(1, value))
        form.addRow("X", self.x)
        form.addRow("Y", self.y)

        self.text = QLineEdit()
        self.text.setObjectName("symbolShapeText")
        self.text.setMaxLength(SYMBOL_TEXT_MAX_LENGTH)
        self.text.editingFinished.connect(self._update_text)
        bind_enter_commit(self.text, self._update_text)
        form.addRow("Text", self.text)
        self.text_label = form.labelForField(self.text)

        self.stroke_width = self._number_field("symbolShapeStrokeWidth", SYMBOL_STROKE_MIN, SYMBOL_STROKE_MAX, .5)
        self.stroke_width.value_mm_changed.connect(lambda value: self._update_style(width=value * SYMBOL_UNITS_PER_MM))
        form.addRow("Stroke width", self.stroke_width)
        self.stroke = self._color_button("Default", "symbolShapeStroke", lambda: self._pick("stroke"))
        self.clear_stroke = self._color_button("Reset", "symbolShapeClearStroke", lambda: self._update_style(stroke=""))
        self.stroke_label = QLabel("Stroke")
        self._stroke_row = self._color_row(self.stroke, self.clear_stroke)
        form.addRow(self.stroke_label, self._stroke_row)
        self.fill = self._color_button("Transparent", "symbolShapeFill", lambda: self._pick("fill"))
        self.clear_fill = self._color_button("Clear", "symbolShapeClearFill", lambda: self._update_style(fill=""))
        self._fill_row = self._color_row(self.fill, self.clear_fill)
        form.addRow("Fill", self._fill_row)

        self.channel = QComboBox(fields)
        self.channel.setAccessibleName("LED channel")
        self.channel.setToolTip("Illuminate the selected shape with this LED channel during simulation.")
        channels = led_channels(definition)
        self.channel.addItem("None", "")
        for key in channels:
            self.channel.addItem(LED_CHANNEL_LABELS[key], key)
        self.channel.currentIndexChanged.connect(lambda _: self._update_style(channel=self.channel.currentData()))
        if channels:
            form.addRow("LED channel", self.channel)
        else:
            self.channel.hide()
        return panel

    @staticmethod
    def _number_field(name, minimum, maximum, step):
        field = LengthSpinBox(minimum / SYMBOL_UNITS_PER_MM, maximum / SYMBOL_UNITS_PER_MM,
                              step_mm=step / SYMBOL_UNITS_PER_MM)
        field.setObjectName(name)
        field.setKeyboardTracking(False)
        bind_enter_commit(field)
        return field

    def _update_display_units(self, unit):
        for field in (self.x, self.y, self.stroke_width, self.pin_length):
            field.set_unit(unit)
        self.view.set_display_unit(unit)

    @staticmethod
    def _color_button(label, name, callback):
        button = QPushButton(label)
        button.setObjectName(name)
        button.setAutoDefault(False)
        button.clicked.connect(callback)
        return button

    @staticmethod
    def _color_row(swatch, reset):
        row = QHBoxLayout()
        row.addWidget(swatch, 1)
        row.addWidget(reset)
        return row

    def _activate_tool(self, tool):
        button = self._tool_buttons[tool]
        if button.isEnabled():
            self._tool = tool
            button.setChecked(True)
            self.view.set_tool(tool)
            self._show_tool_help()

    def _show_tool_help(self):
        label = self._tool_buttons[self._tool].text()
        message = _TOOL_HELP.get(self._tool, "Drag inside the drawing bounds.")
        if self._tool == "select" and self._pin_id:
            message = "Drag the terminal endpoint to move it. Drag the inner handle or enter a length to resize."
        elif self._tool == "select" and len(self._selection) > 1:
            message = f"{len(self._selection)} objects selected. Drag a selected object to move the group."
        count = self.view.path_vertex_count()
        self.status.setText(f"{label}  ·  {message}" + (f"  ({count} points)" if count else ""))

    def _cancel_tool(self):
        if not self.view.cancel_gesture() and self._tool != "select":
            self._activate_tool("select")

    def accept(self):
        self.view.finish_path()
        super().accept()

    def _refresh(self):
        selection, pin_id = self._selection, self._pin_id
        with QSignalBlocker(self.shapes):
            self.shapes.clear()
            for index, shape in enumerate(self.artwork, start=1):
                self.shapes.addItem(QListWidgetItem(self._icons[shape.kind], f"{index}   {shape.kind.title()}"))
            if self.view.has_body:
                self.shapes.addItem(QListWidgetItem(self._icons["rectangle"], "Symbol body"))
        full = len(self.artwork) >= SYMBOL_ARTWORK_MAX
        for tool, button in self._tool_buttons.items():
            button.setEnabled(tool == "select" or not full)
        if full:
            self._activate_tool("select")
        self.undo.setEnabled(self._history.can_undo)
        self.redo.setEnabled(self._history.can_redo)
        self.view.set_artwork(self.artwork, self._active, body_bounds=self.body_bounds,
                              pin_lengths=self._pin_lengths, pin_positions=self._pin_positions)
        if pin_id:
            self._select_pin(pin_id)
        else:
            self._select_group(selection)

    def _objects_selected(self):
        if self._tool != "select":
            self._activate_tool("select")
        self._select_group(tuple(sorted(self.shapes.row(item) for item in self.shapes.selectedItems())))

    def _select_group(self, indices):
        if len(indices) < 2:
            self._select(indices[0] if indices else -1)
            return
        self._select(-1)
        self._selection = tuple(index for index in indices if self.view.object_at(index) is not None)
        if len(self._selection) == 1:
            self._select(self._selection[0])
            return
        with QSignalBlocker(self.shapes):
            for index in self._selection:
                self.shapes.item(index).setSelected(True)
        self.remove.setEnabled(any(index < len(self.artwork) for index in self._selection))
        self.properties.setText(f"{len(self._selection)} objects selected")
        self.view.select_group(self._selection)
        self._show_tool_help()

    def _select(self, index):
        point_index = self.vertex.currentIndex() if index == self._active else 0
        self._active = index
        self._selection = (index,) if index >= 0 else ()
        self._pin_id = ""
        self._show_pin_length()
        shape = self.view.object_at(index)
        editable_shape = 0 <= index < len(self.artwork)
        is_text = bool(shape and shape.kind == "text")
        with QSignalBlocker(self.shapes), QSignalBlocker(self.vertex), QSignalBlocker(self.stroke_width), \
                QSignalBlocker(self.channel), QSignalBlocker(self.text):
            self.shapes.setCurrentRow(index)
            self.vertex.clear()
            if shape:
                if shape.kind in SYMBOL_BOX_KINDS:
                    labels = ("Top left", "Top right", "Bottom right", "Bottom left",
                              "Top edge", "Right edge", "Bottom edge", "Left edge")
                else:
                    vertex_count = len(shape.points)
                    edge_count = len(symbol_control_points(shape)) - vertex_count
                    labels = ([f"Point {number}" for number in range(1, vertex_count + 1)]
                              + [f"Segment {number}" for number in range(1, edge_count + 1)])
                self.vertex.addItems(list(labels))
                self.vertex.setCurrentIndex(max(0, min(point_index, self.vertex.count() - 1)))
            self.stroke_width.set_value_mm((shape.width if shape else 1.8) / SYMBOL_UNITS_PER_MM)
            self.channel.setCurrentIndex(self.channel.findData(shape.channel if shape else ""))
            self.text.setText(shape.text if is_text else "")
        title = shape.kind.title() if editable_shape else "Symbol body"
        self.properties.setText(f"{title} properties" if shape else "Properties")
        self.inspector_stack.setCurrentIndex(1 if shape else 0)
        self.inspector.setEnabled(shape is not None)
        self.remove.setEnabled(editable_shape)
        self.duplicate.setEnabled(editable_shape and len(self.artwork) < SYMBOL_ARTWORK_MAX)
        self.lower.setEnabled(editable_shape and index > 0)
        self.raise_.setEnabled(0 <= index < len(self.artwork) - 1)
        self.stroke_width.setEnabled(editable_shape)
        self.stroke.setEnabled(editable_shape)
        self.channel.setEnabled(editable_shape)
        can_fill = editable_shape and shape.kind not in ("line", "polyline", "text")
        self.fill.setEnabled(can_fill)
        self.clear_fill.setEnabled(self.fill.isEnabled() and bool(shape.fill))
        self.clear_stroke.setEnabled(editable_shape and bool(shape.stroke))
        self.text.setVisible(is_text)
        self.text_label.setVisible(is_text)
        self._inspector_form.setRowVisible(self.stroke_width, editable_shape and not is_text)
        self._inspector_form.setRowVisible(self._stroke_row, editable_shape)
        self._inspector_form.setRowVisible(self._fill_row, can_fill)
        self.stroke_label.setText("Color" if is_text else "Stroke")
        self._swatch(self.stroke, shape.stroke if shape else "", "Default")
        self._swatch(self.fill, shape.fill if shape else "", "Transparent")
        self._show_point()
        self.view.select_shape(index)
        self._show_tool_help()

    def _select_pin(self, pin_id):
        if self._tool != "select":
            self._activate_tool("select")
        self._select(-1)
        if pin_id:
            self._pin_id = pin_id
            self.view.select_pin(pin_id)
            self._show_pin_length()
            self._show_tool_help()

    def _show_pin_length(self):
        with QSignalBlocker(self.pin_choice):
            self.pin_choice.setCurrentIndex(self.pin_choice.findData(self._pin_id))
        self.pin_length.setEnabled(bool(self._pin_id))
        self.pin_reset.setEnabled(self._pin_id in self._pin_lengths)
        self.pin_length.set_value_mm(self.view.pin_length(self._pin_id) / SYMBOL_UNITS_PER_MM)

    def _show_point(self):
        point = self.vertex.currentIndex()
        size = self.view.symbol_size()
        shape = self.view.object_at(self._active)
        coordinates = symbol_control_points(shape)[point] if shape and point >= 0 else (0, 0)
        path = shape if shape and shape.kind in ("polygon", "polyline") and 0 <= point < len(shape.points) else None
        self.insert_point.setVisible(path is not None)
        self.remove_point.setVisible(path is not None)
        self.insert_point.setEnabled(bool(path and len(path.points) < SYMBOL_PATH_MAX_POINTS))
        self.remove_point.setEnabled(bool(path and len(path.points) > (3 if path.kind == "polygon" else 2)))
        self.view.inspect_point(point)
        for axis, (field, limit, ratio) in enumerate(zip((self.x, self.y), (size.width(), size.height()), coordinates, strict=True)):
            with QSignalBlocker(field):
                field.setEnabled(not (shape and shape.kind in SYMBOL_BOX_KINDS and point >= 4 and axis == point % 2))
                field.set_range_mm(0, limit / SYMBOL_UNITS_PER_MM)
                field.set_value_mm(ratio * limit / SYMBOL_UNITS_PER_MM)

    def _change_coordinate(self, axis, value):
        point = self.vertex.currentIndex()
        shape = self.view.object_at(self._active)
        if shape is None or point < 0:
            return
        size = self.view.symbol_size()
        coordinates = list(symbol_control_points(shape)[point])
        coordinates[axis] = value * SYMBOL_UNITS_PER_MM / (size.width() if axis == 0 else size.height())
        changed = move_symbol_control_point(shape, point, tuple(coordinates))
        if changed == shape:
            self._show_point()
        else:
            self._change_shape(self._active, changed)

    def _insert_vertex(self):
        if not self.insert_point.isEnabled():
            return
        shape = self.artwork[self._active]
        index = self.vertex.currentIndex()
        if shape.kind == "polyline":
            index = min(index, len(shape.points) - 2)
        start, end = shape.points[index], shape.points[(index + 1) % len(shape.points)]
        midpoint = tuple((a + b) / 2 for a, b in zip(start, end, strict=True))
        points = shape.points[:index + 1] + (midpoint,) + shape.points[index + 1:]
        self._change_shape(self._active, replace(shape, points=points))
        self.vertex.setCurrentIndex(index + 1)

    def _remove_vertex(self):
        if not self.remove_point.isEnabled():
            return
        shape = self.artwork[self._active]
        index = self.vertex.currentIndex()
        points = shape.points[:index] + shape.points[index + 1:]
        self._change_shape(self._active, replace(shape, points=points))

    def _restore(self, state):
        if state is not None:
            self._artwork, self._body_bounds, self._selection, lengths, positions = state
            self._pin_lengths = dict(lengths)
            self._pin_positions = dict(positions)
            self._active = self._selection[0] if len(self._selection) == 1 else -1
            self._refresh()

    def _draft_state(self, artwork, bounds, selection):
        return (artwork, bounds, selection, tuple(sorted(self._pin_lengths.items())),
                tuple(sorted(self._pin_positions.items())))

    def _commit_state(self, artwork, bounds, selection):
        self._restore(self._history.commit(self._draft_state(artwork, bounds, selection)))

    def _commit(self, artwork, selected):
        # Selection during browsing is transient. Include it with the next edit for undo/redo.
        if artwork != self.artwork:
            selection = ((selected,) if selected >= 0 else ()) if isinstance(selected, int) else tuple(selected)
            self._pin_id = ""
            self._commit_state(artwork, self.body_bounds, selection)

    def _change_pin_length(self, pin_id, length):
        if not pin_id or length == self._pin_lengths.get(pin_id):
            return
        self._pin_lengths[pin_id] = length
        self._commit_state(self.artwork, self.body_bounds, ())

    def _change_pin_position(self, pin_id, point):
        size = self.view.symbol_size()
        position = (round(point[0] / size.width(), 8), round(point[1] / size.height(), 8))
        if position != self._pin_positions.get(pin_id):
            self._pin_id = pin_id
            self._pin_positions[pin_id] = position
            self._commit_state(self.artwork, self.body_bounds, ())

    def _reset_pin_length(self):
        if self._pin_id in self._pin_lengths:
            del self._pin_lengths[self._pin_id]
            self._commit_state(self.artwork, self.body_bounds, ())

    def _add_shape(self, shape):
        if len(self.artwork) < SYMBOL_ARTWORK_MAX:
            self._commit((*self.artwork, shape), len(self.artwork))

    def _remove_shape(self):
        if len(self._selection) > 1:
            members = set(self._selection)
            self._commit(tuple(shape for index, shape in enumerate(self.artwork) if index not in members), ())
        elif 0 <= self._active < len(self.artwork):
            items = self.artwork[:self._active] + self.artwork[self._active + 1:]
            self._commit(items, min(self._active, len(items) - 1))

    def _duplicate_shape(self):
        if not 0 <= self._active < len(self.artwork) or len(self.artwork) >= SYMBOL_ARTWORK_MAX:
            return
        shape = self.artwork[self._active]
        xs, ys = zip(*shape.points, strict=True)
        dx = .05 if max(xs) <= .95 else -.05 if min(xs) >= .05 else 0
        dy = .05 if max(ys) <= .95 else -.05 if min(ys) >= .05 else 0
        self._add_shape(replace(shape, points=tuple((round(x + dx, 6), round(y + dy, 6)) for x, y in shape.points)))

    def _reorder(self, offset):
        destination = self._active + offset
        if 0 <= self._active < len(self.artwork) and 0 <= destination < len(self.artwork):
            items = list(self.artwork)
            items.insert(destination, items.pop(self._active))
            self._commit(tuple(items), destination)

    def _change_shape(self, index, shape):
        if 0 <= index < len(self.artwork):
            self._commit(self.artwork[:index] + (shape,) + self.artwork[index + 1:], index)
        elif self.view.has_body and index == len(self.artwork):
            bounds = normalize_symbol_body((*shape.points[0], *shape.points[1]))
            if bounds != self.body_bounds:
                self._commit_state(self.artwork, bounds, (index,))

    def _change_group(self, changes):
        artwork = tuple(changes.get(index, shape) for index, shape in enumerate(self.artwork))
        body = changes.get(len(self.artwork))
        bounds = normalize_symbol_body((*body.points[0], *body.points[1])) if body is not None else self.body_bounds
        if (artwork, bounds) != (self.artwork, self.body_bounds):
            self._commit_state(artwork, bounds, tuple(changes))

    def _update_style(self, **style):
        if 0 <= self._active < len(self.artwork):
            self._change_shape(self._active, replace(self.artwork[self._active], **style))

    def _update_text(self):
        if not 0 <= self._active < len(self.artwork) or self.artwork[self._active].kind != "text":
            return
        value = self.text.text().strip()
        if value and value.isprintable():
            self._update_style(text=value)
        else:
            self.text.setText(self.artwork[self._active].text)

    def _pick(self, field):
        if 0 <= self._active < len(self.artwork):
            current = getattr(self.artwork[self._active], field)
            color = QColorDialog.getColor(QColor(current or self._outline_color), self, f"Shape {field} color")
            if color.isValid():
                self._update_style(**{field: color.name()})

    @staticmethod
    def _swatch(button, color, fallback):
        if color:
            swatch = QPixmap(14, 14)
            swatch.fill(QColor(color))
            button.setIcon(QIcon(swatch))
        else:
            button.setIcon(QIcon())
        button.setText(color.upper() if color else fallback)
