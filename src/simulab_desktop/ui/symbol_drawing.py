"""@brief Detached schematic symbol editing workspace."""

from dataclasses import replace
from math import ceil

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPainterPath, QPalette, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QPushButton, QScrollArea, QSizePolicy, QSplitter,
    QStackedWidget, QToolBar, QToolButton, QVBoxLayout, QWidget,
)

from ..components import SYMBOL_ARTWORK_MAX, SYMBOL_STROKE_MAX, SYMBOL_STROKE_MIN, SYMBOL_UNITS_PER_MM
from ..components.artwork import (DEFAULT_SYMBOL_BODY_BOUNDS, DEFAULT_SYMBOL_TEXT_FONT_FAMILY,
                                  SYMBOL_ARTWORK_COORDINATE_MAX, SYMBOL_ARTWORK_COORDINATE_MIN, SYMBOL_BOX_KINDS,
                                  SYMBOL_PATH_MAX_POINTS,
                                  SYMBOL_TEXT_MAX_LENGTH, move_symbol_control_point, normalize_symbol_body,
                                  symbol_control_points, translate_symbol_primitive)
from ..components.design import (PIN_APPEARANCE_KEY, PIN_POSITION_MAX, PIN_POSITION_MIN, SYMBOL_DIMENSION_MAX,
                                 PinAppearance, normalize_symbol_origin)
from ..core.history import History
from ..core.physics_parameters import LED_CHANNEL_LABELS, led_channels
from ..core.schematic_geometry import LEAD_LENGTH_MAX
from .editor_grid import EditorGridControls, EditorGridSettings, LengthSpinBox
from .editor_icons import set_editor_icon
from .symbol_shape_dimensions import rebase_shape, resize_shape_dimension, shape_dimensions
from .symbol_drawing_view import SymbolDrawingView
from .symbol_font_family import SymbolFontFamilyControl
from .symbol_pin_clipboard import copy_pin_appearance, read_pin_appearance
from .symbol_terminal_properties import SymbolTerminalProperties
from .theme import canvas_colors
from .value_entry import bind_enter_commit


_TOOL_GROUPS = (
    ("Tools", (("select", "Select", "V"), ("pin", "Place Pin", "I"), ("origin", "Set Origin", "O"),
               ("measure", "Measure", "M"))),
    ("Geometry", (("line", "Line", "L"), ("rectangle", "Rectangle", "R"), ("ellipse", "Ellipse", "E"),
                  ("triangle", "Triangle", "T"), ("polyline", "Polyline", "P"), ("polygon", "Polygon", "G"))),
    ("Annotation", (("text", "Text", "N"),)),
)
_TOOLS = tuple(tool for _, tools in _TOOL_GROUPS for tool in tools)
_PIN_FLIPS = (("Flip Horizontal", "symbolPinFlipHorizontal", (-1, 0, 0, 1)),
              ("Flip Vertical", "symbolPinFlipVertical", (1, 0, 0, -1)))
_PIN_ROTATIONS = (("Rotate 90° Clockwise", "symbolPinRotateClockwise", (0, -1, 1, 0)),
                  ("Rotate 90° Counterclockwise", "symbolPinRotateCounterclockwise", (0, 1, -1, 0)))
_EMPTY_PROPERTIES = "Select or draw an object to edit its properties."
_PIN_GROUP_HELP = "Drag any highlighted pin to move the group."


def _tool_icon(kind, palette):
    role = QPalette.ColorRole.ButtonText
    icon = QIcon(_tool_pixmap(kind, palette.color(role)))
    icon.addPixmap(_tool_pixmap(kind, palette.color(QPalette.ColorRole.HighlightedText)), QIcon.Mode.Normal, QIcon.State.On)
    icon.addPixmap(_tool_pixmap(kind, palette.color(QPalette.ColorGroup.Disabled, role)), QIcon.Mode.Disabled)
    return icon


def _tool_pixmap(kind, color):
    pixmap = QPixmap(36, 36)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(color, 1.45, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    if kind == "rectangle":
        painter.drawRect(QRectF(3, 4, 12, 10))
    elif kind == "ellipse":
        painter.drawEllipse(QRectF(3, 3, 12, 12))
    elif kind == "text":
        painter.drawLine(QPointF(4, 4), QPointF(14, 4))
        painter.drawLine(QPointF(9, 4), QPointF(9, 15))
    elif kind == "measure":
        painter.drawRect(QRectF(2, 5, 14, 8))
        for x, length in ((5, 3), (8, 2), (11, 3), (14, 2)):
            painter.drawLine(QPointF(x, 5), QPointF(x, 5 + length))
    elif kind == "pin":
        painter.drawEllipse(QRectF(2.5, 6.5, 5, 5))
        painter.drawLine(QPointF(7.5, 9), QPointF(15, 9))
    elif kind == "origin":
        painter.drawEllipse(QRectF(6, 6, 6, 6))
        for start, end in (((2, 9), (6, 9)), ((12, 9), (16, 9)), ((9, 2), (9, 6)), ((9, 12), (9, 16))):
            painter.drawLine(QPointF(*start), QPointF(*end))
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
    return pixmap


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


def _pin_axis(vector):
    x, y = vector.toTuple()
    if abs(x) >= abs(y):
        return (1 if x >= 0 else -1), 0
    return 0, (1 if y >= 0 else -1)


def _transform_vector(vector, matrix):
    x, y = vector
    xx, xy, yx, yy = matrix
    return xx * x + xy * y, yx * x + yy * y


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
        self._frame_size = None
        style = definition.get("symbol", {})
        self._body_bounds = normalize_symbol_body(style.get("bodyBounds"))
        self._drawing_origin = normalize_symbol_origin(style.get("drawingOrigin"))
        self._pin_lengths = dict(pin_lengths) if pin_lengths is not None else {
            pin["id"]: pin["drawnLeadLength"] for pin in definition.get("pins", ()) if "drawnLeadLength" in pin
        }
        self._pin_positions = {
            pin["id"]: tuple(pin["drawnPinPosition"]) for pin in definition.get("pins", ()) if "drawnPinPosition" in pin
        }
        self._pins = {pin["id"]: pin for pin in definition.get("pins", ())
                      if not pin.get("electricalType", "").startswith("virtual")}
        self._pin_labels = {key: pin.get("displayLabel", pin.get("label", key)) for key, pin in self._pins.items()}
        self._pin_appearance = {key: PinAppearance(**pin[PIN_APPEARANCE_KEY]) for key, pin in self._pins.items()
                                if PIN_APPEARANCE_KEY in pin}
        self._body_style = {"shape": style.get("shape", "none"),
                            "bodyPinLayout": style.get("bodyPinLayout", False),
                            "bodyOutlineColor": style.get("bodyOutlineColor", ""),
                            "outlineWidth": style.get("outlineWidth", 1.2),
                            "bodyColor": style.get("bodyColor", "#1d2c3a")}
        self._default_body_color = self._body_style["bodyColor"]
        self._pin_colors = {"stroke": style.get("leadColor") or canvas_colors()["ink"],
                            "text_color": style.get("textColor") or canvas_colors()["ink"]}
        self._pin_id = ""
        self._pin_group = ()
        self.grid_settings = grid_settings if grid_settings is not None else EditorGridSettings(self, schematic=True)
        self.view = SymbolDrawingView(component, definition, self, preferences=self.grid_settings.preferences)
        if self.grid_settings.schematic_grid is None:
            self.view.set_grid_spacing_mm(self.grid_settings.spacing_mm)
            self.grid_settings.spacing_changed.connect(self.view.set_grid_spacing_mm)
        else:
            self.view.set_schematic_grid(self.grid_settings.schematic_grid)
            self.grid_settings.preferences.schematic_grid_changed.connect(self.view.set_schematic_grid)
        self._active = 0 if artwork or self.view.has_body else -1
        if initial_object is not None:
            self._active = initial_object
        self._selection = (self._active,) if self._active >= 0 else ()
        self._tool = "select"
        self._history = History(self._draft_state(self._artwork, self._body_bounds, self._selection), limit=60)
        self._outline_color = style.get("outlineColor") or canvas_colors()["ink"]
        self._icons = {kind: _tool_icon(kind, self.palette()) for kind, _, _ in _TOOLS}

        self.status = QLabel()
        self.status.setObjectName("muted")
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
        self.view.pin_selection_boxed.connect(self._select_pins)
        self.view.pin_resized.connect(self._change_pin_length)
        self.view.pin_position_moved.connect(self._change_pin_position)
        self.view.pin_caption_moved.connect(self._change_pin_caption_position)
        self._pin_menu = self._make_pin_menu()
        self.view.pin_context_requested.connect(self._open_pin_menu)
        self.view.pins_moved.connect(self._change_pin_group_positions)
        self.view.origin_changed.connect(self._change_origin)
        self.view.point_selected.connect(self.vertex.setCurrentIndex)
        self.view.coordinates_changed.connect(self.coordinates.setText)
        self.grid_settings.unit_changed.connect(self._update_display_units)
        self._update_display_units(self.grid_settings.unit)
        preferences = self.grid_settings.preferences
        preferences.measurement_unit_changed.connect(self.view.set_measurement_unit)
        self.view.set_measurement_unit(preferences.measurement_unit)
        self.view.gesture_changed.connect(self._update_status)
        self.view.cancel_requested.connect(self._cancel_tool)
        self.shapes.itemSelectionChanged.connect(self._objects_selected)
        _shortcut(self, Qt.Key.Key_Escape, self._cancel_tool)
        _shortcut(self, QKeySequence.StandardKey.Undo, lambda: self._restore(self._history.undo()))
        _shortcut(self, QKeySequence.StandardKey.Redo, lambda: self._restore(self._history.redo()))
        _shortcut(self, "Ctrl+D", self._duplicate_shape)
        _shortcut(self, Qt.Key.Key_Home, self.view.fit_symbol)
        _shortcut(self.view, QKeySequence.StandardKey.SelectAll, self._select_all_objects)
        for widget in (self.view, self.shapes):
            _shortcut(widget, Qt.Key.Key_Delete, self._remove_shape)
            for kind, _, key in _TOOLS:
                _shortcut(widget, key, lambda kind=kind: self._activate_tool(kind))
        self._activate_tool("select" if self._active >= 0 or self._pins else "line")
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
    def frame_size(self) -> tuple[int, int] | None:
        """@brief Return the expanded drawing frame in scene units, if an edit required one."""
        return self._frame_size

    @property
    def drawing_origin(self):
        """@brief Return the persisted datum as a normalized pair, or None for the default."""
        return self._drawing_origin

    @property
    def pin_lengths(self):
        """@brief Return explicit draft pin lengths in schematic units, keyed by pin ID."""
        return dict(self._pin_lengths)

    @property
    def pin_positions(self):
        """@brief Return free terminal positions normalized to the drawing bounds, keyed by pin ID."""
        return dict(self._pin_positions)

    @property
    def pin_labels(self):
        """@brief Return visible terminal names by stable electrical pin ID."""
        return dict(self._pin_labels)

    @property
    def pin_appearance(self):
        """@brief Return authored terminal appearance overrides by pin ID."""
        return dict(self._pin_appearance)

    @property
    def body_style(self):
        """@brief Return the generated body shape, pin layout option, and paint style."""
        return dict(self._body_style)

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
                                        hint="Delete selected drawing objects (Delete)", icon="delete", icon_only=True)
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
        self.reset_origin = self._tool_button("Reset Origin", "symbolResetOrigin", lambda: self.view.set_origin(QPointF()),
                                               hint="Restore the top-left drawing origin")
        bar.addWidget(self.reset_origin)
        return bar

    def _tool_rail(self):
        rail = QWidget()
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        group = QButtonGroup(rail)
        self._tool_buttons = {}
        for title, tools in _TOOL_GROUPS:
            if self._tool_buttons:
                layout.addSpacing(6)
            layout.addWidget(_section(title))
            for kind, label, key in tools:
                button = self._tool_button(label, f"symbolTool{kind.title()}",
                                           lambda _, kind=kind: self._activate_tool(kind), hint=f"{label} ({key})")
                button.setCheckable(True)
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
                button.setIcon(self._icons[kind])
                button.setIconSize(QSize(18, 18))
                button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                group.addButton(button)
                layout.addWidget(button)
                self._tool_buttons[kind] = button
        layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(rail)
        scroll.setFixedWidth(rail.sizeHint().width() + scroll.verticalScrollBar().sizeHint().width() + 3)
        return scroll

    def _side_panel(self, definition):
        column = QSplitter(Qt.Orientation.Vertical)
        column.setChildrenCollapsible(False)
        objects = QWidget()
        object_layout = QVBoxLayout(objects)
        object_layout.setContentsMargins(3, 0, 0, 6)
        heading = QHBoxLayout()
        heading.addWidget(_section("Objects"))
        heading.addStretch()
        self.select_all = self._tool_button("Select All", "symbolSelectAll", self._select_all_objects,
                                           hint="Select all drawing objects (Ctrl+A)")
        heading.addWidget(self.select_all)
        object_layout.addLayout(heading)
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
        pin_form = QFormLayout()
        self.pin_choice = QComboBox()
        self.pin_choice.setObjectName("symbolPinChoice")
        self.pin_choice.addItem("Select a terminal…", "")
        for pin_id in self._pins:
            self.pin_choice.addItem(self._pin_choice_label(pin_id), pin_id)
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
        if self._pins:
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

    def _make_pin_menu(self):
        menu = QMenu(self)
        menu.setObjectName("symbolPinContextMenu")
        menu.addAction("Copy", self._copy_pin).setObjectName("symbolPinCopy")
        self._paste_pin_action = menu.addAction("Paste", self._paste_pin)
        self._paste_pin_action.setObjectName("symbolPinPaste")
        for transforms in (_PIN_FLIPS, _PIN_ROTATIONS):
            menu.addSeparator()
            for label, name, matrix in transforms:
                action = menu.addAction(label, lambda checked=False, matrix=matrix: self._transform_pin(matrix))
                action.setObjectName(name)
        return menu

    def _open_pin_menu(self, pin_id, global_position):
        if pin_id in self._pins:
            self._select_pin(pin_id)
            self._paste_pin_action.setEnabled(read_pin_appearance(QApplication.clipboard()) is not None)
            self._pin_menu.popup(global_position)

    def _inspector(self, definition):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(3, 6, 0, 0)
        self.properties = _section("Properties")
        layout.addWidget(self.properties)
        self.inspector_stack = QStackedWidget()
        layout.addWidget(self.inspector_stack, 1)
        empty = self._empty_properties = QLabel(_EMPTY_PROPERTIES)
        empty.setObjectName("muted")
        empty.setWordWrap(True)
        empty.setAlignment(Qt.AlignmentFlag.AlignTop)
        empty.setMargin(8)
        self.inspector_stack.addWidget(empty)
        shape_page = QWidget()
        shape_layout = QVBoxLayout(shape_page)
        shape_layout.setContentsMargins(0, 0, 0, 0)
        self.inspector_stack.addWidget(shape_page)
        colors = QFormLayout()
        colors.setContentsMargins(8, 3, 8, 0)
        colors.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.stroke = self._color_button("Default", "symbolShapeStroke", lambda: self._pick("stroke"))
        self.stroke.setToolTip("Choose a color for the selected line or outline")
        self.clear_stroke = self._color_button("Reset", "symbolShapeClearStroke", lambda: self._update_style(stroke=""))
        self.clear_stroke.setToolTip("Use the symbol's default color")
        self.stroke_label = QLabel("Line color")
        self.stroke_label.setBuddy(self.stroke)
        colors.addRow(self.stroke_label, self._color_row(self.stroke, self.clear_stroke))
        self.text_font = SymbolFontFamilyControl(DEFAULT_SYMBOL_TEXT_FONT_FAMILY)
        self.text_font.setObjectName("symbolShapeFontFamily")
        self.text_font.family_changed.connect(lambda family: self._update_style(font_family=family))
        colors.addRow("Font family", self.text_font)
        self._shape_header = colors
        shape_layout.addLayout(colors)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        shape_layout.addWidget(scroll, 1)
        fields = QWidget()
        form = QFormLayout(fields)
        self._inspector_form = form
        form.setContentsMargins(8, 8, 8, 8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        scroll.setWidget(fields)
        self.inspector = fields

        self.terminal_properties = SymbolTerminalProperties()
        self.terminal_properties.label_changed.connect(self._change_pin_label)
        self.terminal_properties.appearance_changed.connect(self._change_pin_style)
        self.terminal_properties.position_changed.connect(self._change_pin_coordinate)
        self.terminal_properties.position_reset.connect(self._reset_pin_position)
        self.inspector_stack.addWidget(self.terminal_properties)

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
        self._point_row = point_controls
        self.x = self._number_field("symbolPointX", 0, 1000, 1)
        self.y = self._number_field("symbolPointY", 0, 1000, 1)
        self.x.setToolTip("Horizontal position from the drawing origin. Press Enter to apply.")
        self.y.setToolTip("Vertical position from the drawing origin. Press Enter to apply.")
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

        self._dimension_fields = {}
        for key, label in (("width", "Width"), ("height", "Height"), ("length", "Length"),
                           ("text_size", "Text height")):
            field = self._number_field(f"symbolShape{key.title().replace('_', '')}", 0, 1000, 1)
            field.value_mm_changed.connect(lambda value, key=key: self._change_dimension(key, value))
            form.addRow(label, field)
            self._dimension_fields[key] = field

        self.stroke_width = self._number_field("symbolShapeStrokeWidth", SYMBOL_STROKE_MIN, SYMBOL_STROKE_MAX, .5)
        self.stroke_width.value_mm_changed.connect(lambda value: self._update_style(width=value * SYMBOL_UNITS_PER_MM))
        form.addRow("Stroke width", self.stroke_width)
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
                              step_mm=step / SYMBOL_UNITS_PER_MM, replace_on_click=True)
        field.setObjectName(name)
        field.setKeyboardTracking(False)
        bind_enter_commit(field)
        return field

    def _update_display_units(self, unit):
        for field in (self.x, self.y, self.stroke_width, self.pin_length, *self._dimension_fields.values()):
            field.set_unit(unit)
        self.terminal_properties.set_unit(unit)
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
        if button.isEnabled() and (tool != "pin" or self._pins):
            self._tool = tool
            button.setChecked(True)
            self.view.set_tool(tool)
            if tool == "pin" and not self._pin_id:
                self._select_pin(next(iter(self._pins)))
            self._update_status()

    def _update_status(self):
        count = self.view.path_vertex_count()
        message = f"{count} points" if count else ""
        if self._tool == "measure":
            message = self.view.measurement_label
        self.status.setText(message)

    def _cancel_tool(self):
        self._activate_tool("select")

    def accept(self):
        self.view.finish_path()
        super().accept()

    def _refresh(self):
        selection, pin_id, pin_group = self._selection, self._pin_id, self._pin_group
        self.view.set_artwork(self.artwork, self._active, body_bounds=self.body_bounds,
                              pin_lengths=self._pin_lengths, pin_positions=self._pin_positions,
                              pin_appearance=self._pin_appearance, pin_labels=self._pin_labels,
                              body_style=self.body_style, frame_size=self._frame_size)
        with QSignalBlocker(self.shapes):
            self.shapes.clear()
            for index, shape in enumerate(self.artwork, start=1):
                self.shapes.addItem(QListWidgetItem(self._icons[shape.kind], f"{index}   {shape.kind.title()}"))
            if self.view.has_body:
                self.shapes.addItem(QListWidgetItem(self._icons["rectangle"], "Symbol body"))
        self.select_all.setEnabled(self.shapes.count() > 0)
        full = len(self.artwork) >= SYMBOL_ARTWORK_MAX
        for tool, button in self._tool_buttons.items():
            button.setEnabled(bool(self._pins) if tool == "pin" else tool in ("select", "measure", "origin") or not full)
        if not self._tool_buttons[self._tool].isEnabled():
            self._activate_tool("select")
        self.undo.setEnabled(self._history.can_undo)
        self.redo.setEnabled(self._history.can_redo)
        size = self.view.symbol_size()
        origin_x, origin_y = self._drawing_origin or (0, 0)
        self.view.set_origin(QPointF(origin_x * size.width(), origin_y * size.height()))
        self.reset_origin.setEnabled(self._drawing_origin is not None)
        with QSignalBlocker(self.pin_choice):
            for index in range(1, self.pin_choice.count()):
                self.pin_choice.setItemText(index, self._pin_choice_label(self.pin_choice.itemData(index)))
        if pin_group:
            self._select_pins(pin_group)
        elif pin_id:
            self._select_pin(pin_id)
        else:
            self._select_group(selection)

    def _objects_selected(self):
        if self._tool != "select":
            self._activate_tool("select")
        self._select_group(tuple(sorted(self.shapes.row(item) for item in self.shapes.selectedItems())))

    def _select_all_objects(self):
        self._activate_tool("select")
        self._select_group(tuple(range(self.shapes.count())))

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
        self.remove.setEnabled(bool(self._selection))
        self.properties.setText(f"{len(self._selection)} objects selected")
        self.view.select_group(self._selection)
        self._update_status()

    def _select(self, index):
        point_index = self.vertex.currentIndex() if index == self._active else 0
        self._active = index
        self._selection = (index,) if index >= 0 else ()
        self._pin_id = ""
        self._pin_group = ()
        self._empty_properties.setText(_EMPTY_PROPERTIES)
        self._show_pin_length()
        shape = self.view.object_at(index)
        editable_shape = 0 <= index < len(self.artwork)
        is_body = bool(shape) and not editable_shape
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
        self.remove.setEnabled(shape is not None)
        self.duplicate.setEnabled(editable_shape and len(self.artwork) < SYMBOL_ARTWORK_MAX)
        self.lower.setEnabled(editable_shape and index > 0)
        self.raise_.setEnabled(0 <= index < len(self.artwork) - 1)
        self.stroke_width.setEnabled(shape is not None)
        self.stroke.setEnabled(shape is not None)
        self.channel.setEnabled(editable_shape)
        can_fill = bool(shape) and shape.kind not in ("line", "polyline", "text")
        self.fill.setEnabled(can_fill)
        self.clear_fill.setText("Reset" if is_body else "Clear")
        self.clear_fill.setEnabled(can_fill and bool(shape.fill)
                                   and (not is_body or shape.fill != self._default_body_color))
        stroke_color = self._body_style["bodyOutlineColor"] if is_body else shape.stroke if shape else ""
        self.clear_stroke.setEnabled(bool(stroke_color))
        self.text.setVisible(is_text)
        self.text_label.setVisible(is_text)
        self.text_font.set_family(shape.font_family if is_text else "")
        self._shape_header.setRowVisible(self.text_font, is_text)
        self._inspector_form.setRowVisible(self._point_row, not is_text)
        self._inspector_form.setRowVisible(self.stroke_width, bool(shape) and not is_text)
        self._inspector_form.setRowVisible(self._fill_row, can_fill)
        color_label = "Text color" if is_text else "Line color"
        self.stroke_label.setText(color_label)
        self.stroke.setAccessibleName(color_label)
        self._swatch(self.stroke, stroke_color, "Default", inherited=shape.stroke if is_body else self._outline_color)
        self._swatch(self.fill, shape.fill if shape else "", "Transparent")
        self._show_point()
        self._show_dimensions(shape)
        self.view.select_shape(index)
        self._update_status()

    def _select_pin(self, pin_id):
        if self._tool not in ("select", "pin"):
            self._activate_tool("select")
        if not pin_id or self._selection or self._pin_group:
            self._select(-1)
        if pin_id:
            self._pin_id = pin_id
            self.view.select_pin(pin_id)
            self._show_pin_length()
            self._show_pin_properties()
            self._update_status()

    def _select_pins(self, pin_ids):
        pin_group = tuple(dict.fromkeys(pin_id for pin_id in pin_ids if pin_id in self._pins))
        if len(pin_group) < 2:
            self._select_pin(pin_group[0] if pin_group else "")
            return
        if self._tool != "select":
            self._activate_tool("select")
        self._select(-1)
        self._pin_group = pin_group
        self.view.select_pins(pin_group)
        self.properties.setText(f"{len(pin_group)} pins selected")
        self._empty_properties.setText(_PIN_GROUP_HELP)
        self._update_status()

    def _pin_choice_label(self, pin_id):
        label = self._pin_labels.get(pin_id) or pin_id
        return f"{pin_id} · {label}" if pin_id != label else label

    def _show_pin_properties(self):
        pin_id = self._pin_id
        pin = self._pins[pin_id]
        pads = pin.get("padNumbers", (pin.get("padNumber", pin_id),))
        size = self.view.symbol_size()
        endpoint = self.view.pin_endpoint(pin_id)
        origin = self.view.origin
        limits = tuple((min(actual, extent * PIN_POSITION_MIN), max(actual, extent * PIN_POSITION_MAX))
                       for actual, extent in zip(endpoint, (size.width(), size.height()), strict=True))
        offsets = (origin.x(), origin.y())
        relative = tuple(value - offset for value, offset in zip(endpoint, offsets, strict=True))
        ranges = tuple((lower - offset, upper - offset) for (lower, upper), offset in zip(limits, offsets, strict=True))
        self.properties.setText("Terminal properties")
        self.inspector_stack.setCurrentIndex(2)
        self.terminal_properties.show_pin(
            self._pin_labels[pin_id], self._pin_appearance.get(pin_id, PinAppearance()),
            number=", ".join(map(str, pads)), endpoint=relative, limits=ranges,
            can_reset_position=pin_id in self._pin_positions, colors=self._pin_colors,
            font_sizes=self.view.pin_font_sizes(pin_id),
        )

    def _shape_coordinate_limits(self):
        if self.view.has_body and self._active == len(self.artwork):
            return 0.0, 1.0
        return SYMBOL_ARTWORK_COORDINATE_MIN, SYMBOL_ARTWORK_COORDINATE_MAX

    def _show_dimensions(self, shape):
        size = self.view.symbol_size()
        limits = self._shape_coordinate_limits()
        dimensions = shape_dimensions(shape, size.width(), size.height(), coordinate_limits=limits) if shape else {}
        for key, field in self._dimension_fields.items():
            self._inspector_form.setRowVisible(field, key in dimensions)
            if key in dimensions:
                value, maximum = dimensions[key]
                if limits[1] == 1.0 and key in ("width", "height"):
                    frame_extent = size.width() if key == "width" else size.height()
                    maximum += max(0, SYMBOL_DIMENSION_MAX - frame_extent)
                field.set_range_mm(min(.01, value) / SYMBOL_UNITS_PER_MM, maximum / SYMBOL_UNITS_PER_MM)
                field.set_value_mm(value / SYMBOL_UNITS_PER_MM)

    def _change_dimension(self, key, value):
        shape = self.view.object_at(self._active)
        if shape is None:
            return
        size = self.view.symbol_size()
        width, height = int(size.width()), int(size.height())
        requested = value * SYMBOL_UNITS_PER_MM
        limits = self._shape_coordinate_limits()
        dimension = shape_dimensions(shape, width, height, coordinate_limits=limits).get(key)
        if dimension is None:
            return
        current, limit = dimension
        if limits[1] == 1.0 and key in ("width", "height") and requested > limit:
            growth = ceil(round(requested - current, 8))
            frame = (min(SYMBOL_DIMENSION_MAX, width + growth), height) if key == "width" else (
                width, min(SYMBOL_DIMENSION_MAX, height + growth))
            scale = (width / frame[0], height / frame[1])
            rebased = rebase_shape(shape, scale)
            changed = resize_shape_dimension(rebased, *frame, key, requested)
            if changed != rebased:
                self._expand_frame(frame, scale)
                self._change_shape(self._active, changed)
            return
        changed = resize_shape_dimension(shape, width, height, key, requested, coordinate_limits=limits)
        self._change_shape(self._active, changed)

    def _expand_frame(self, frame, scale):
        # The frame grows to the right or down. Rebase existing geometry to keep its scene placement.
        scale_x, scale_y = scale
        self._artwork = tuple(rebase_shape(shape, scale) for shape in self._artwork)
        if self.view.has_body or self._body_style["bodyPinLayout"]:
            left, top, right, bottom = self._body_bounds or DEFAULT_SYMBOL_BODY_BOUNDS
            self._body_bounds = normalize_symbol_body((left * scale_x, top * scale_y, right * scale_x, bottom * scale_y))
        if self._drawing_origin is not None:
            origin_x, origin_y = self._drawing_origin
            self._drawing_origin = normalize_symbol_origin((round(origin_x * scale_x, 8), round(origin_y * scale_y, 8)))
        for pin_id in self.view.pin_ids():
            x, y = self.view.pin_endpoint(pin_id)
            self._pin_positions[pin_id] = (round(x / frame[0], 8), round(y / frame[1], 8))
            if pin_id in self._pins and pin_id not in self._pin_lengths:
                length = self.view.pin_length(pin_id)
                if length <= LEAD_LENGTH_MAX:
                    self._pin_lengths[pin_id] = length
        self._frame_size = frame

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
        is_text = shape is not None and shape.kind == "text"
        coordinates = symbol_control_points(shape)[point] if shape and point >= 0 else (0, 0)
        minimum, maximum = self._shape_coordinate_limits()
        maxima = (maximum, maximum)
        if is_text:
            xs, ys = zip(*shape.points, strict=True)
            coordinates = (min(xs), min(ys))
            maxima = tuple(maximum - (max(values) - min(values)) for values in (xs, ys))
        path = shape if shape and shape.kind in ("polygon", "polyline") and 0 <= point < len(shape.points) else None
        self.insert_point.setVisible(path is not None)
        self.remove_point.setVisible(path is not None)
        self.insert_point.setEnabled(bool(path and len(path.points) < SYMBOL_PATH_MAX_POINTS))
        self.remove_point.setEnabled(bool(path and len(path.points) > (3 if path.kind == "polygon" else 2)))
        self.view.inspect_point(point)
        origin = self.view.origin
        fields = zip((self.x, self.y), (size.width(), size.height()), coordinates, maxima, (origin.x(), origin.y()), strict=True)
        for axis, (field, extent, ratio, maximum, offset) in enumerate(fields):
            with QSignalBlocker(field):
                restricted = shape and shape.kind in SYMBOL_BOX_KINDS and point >= 4 and axis == point % 2
                field.setEnabled(not restricted or is_text)
                field.set_range_mm((minimum * extent - offset) / SYMBOL_UNITS_PER_MM,
                                   (maximum * extent - offset) / SYMBOL_UNITS_PER_MM)
                field.set_value_mm((ratio * extent - offset) / SYMBOL_UNITS_PER_MM)

    def _change_coordinate(self, axis, value):
        point = self.vertex.currentIndex()
        shape = self.view.object_at(self._active)
        if shape is None or point < 0:
            return
        size = self.view.symbol_size()
        origin = self.view.origin
        target = (value * SYMBOL_UNITS_PER_MM + (origin.x(), origin.y())[axis]) / (size.width(), size.height())[axis]
        minimum, maximum = self._shape_coordinate_limits()
        if shape.kind == "text":
            delta = [0.0, 0.0]
            delta[axis] = target - min(vertex[axis] for vertex in shape.points)
            changed = translate_symbol_primitive(shape, tuple(delta), minimum=minimum, maximum=maximum)
        else:
            coordinates = list(symbol_control_points(shape)[point])
            coordinates[axis] = target
            changed = move_symbol_control_point(shape, point, tuple(coordinates), minimum=minimum, maximum=maximum)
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
            (self._artwork, self._body_bounds, self._selection, lengths, positions, labels, appearances,
             body_style, selected_pin, self._drawing_origin, self._pin_group, self._frame_size) = state
            self._pin_lengths = dict(lengths)
            self._pin_positions = dict(positions)
            self._pin_labels = dict(labels)
            self._pin_appearance = dict(appearances)
            self._body_style = dict(body_style)
            self._pin_id = "" if self._pin_group else selected_pin or self._pin_id
            self._active = self._selection[0] if len(self._selection) == 1 else -1
            self._refresh()

    def _draft_state(self, artwork, bounds, selection):
        return (artwork, bounds, selection, tuple(sorted(self._pin_lengths.items())),
                tuple(sorted(self._pin_positions.items())), tuple(sorted(self._pin_labels.items())),
                tuple(sorted(self._pin_appearance.items())), tuple(sorted(self._body_style.items())), self._pin_id,
                self._drawing_origin, self._pin_group, self._frame_size)

    def _commit_state(self, artwork, bounds, selection):
        self._restore(self._history.commit(self._draft_state(artwork, bounds, selection)))

    def _commit(self, artwork, selected):
        # Selection during browsing is transient. Include it with the next edit for undo/redo.
        if artwork != self.artwork:
            selection = ((selected,) if selected >= 0 else ()) if isinstance(selected, int) else tuple(selected)
            self._pin_id = ""
            self._pin_group = ()
            self._commit_state(artwork, self.body_bounds, selection)

    def _change_origin(self, point):
        size = self.view.symbol_size()
        datum = normalize_symbol_origin((round(point.x() / size.width(), 8), round(point.y() / size.height(), 8)))
        if datum == self._drawing_origin:
            return
        if self._tool == "origin":
            self._activate_tool("select")
        self._drawing_origin = datum
        self._commit_state(self.artwork, self.body_bounds, self._selection)

    def _change_pin_length(self, pin_id, length):
        if not pin_id or length == self._pin_lengths.get(pin_id):
            return
        self._pin_lengths[pin_id] = length
        self._commit_state(self.artwork, self.body_bounds, ())

    def _normalized_pin_position(self, point):
        size = self.view.symbol_size()
        position = (round(point[0] / size.width(), 8), round(point[1] / size.height(), 8))
        return position if all(PIN_POSITION_MIN <= axis <= PIN_POSITION_MAX for axis in position) else None

    def _change_pin_position(self, pin_id, point):
        position = self._normalized_pin_position(point)
        if position is not None and position != self._pin_positions.get(pin_id):
            self._pin_id = pin_id
            self._pin_positions[pin_id] = position
            self._commit_state(self.artwork, self.body_bounds, ())

    def _change_pin_group_positions(self, points):
        if len(self._pin_group) < 2 or points.keys() != set(self._pin_group):
            return
        positions = {pin_id: self._normalized_pin_position(point) for pin_id, point in points.items()}
        if None in positions.values() or len(set(positions.values())) != len(positions):
            return
        if all(position == self._pin_positions.get(pin_id) for pin_id, position in positions.items()):
            return
        # Undo restores the selected pins together with the pre-drag geometry.
        self._history.replace_current(self._draft_state(self.artwork, self.body_bounds, ()))
        self._pin_positions.update(positions)
        self._commit_state(self.artwork, self.body_bounds, ())

    def _change_pin_coordinate(self, axis, coordinate):
        if not self._pin_id:
            return
        point = list(self.view.pin_endpoint(self._pin_id))
        origin = self.view.origin
        point[axis] = coordinate + (origin.x(), origin.y())[axis]
        if self.view.pin_position_available(point):
            self._change_pin_position(self._pin_id, point)
        else:
            self._show_pin_properties()

    def _reset_pin_position(self):
        if self._pin_id in self._pin_positions:
            del self._pin_positions[self._pin_id]
            self._commit_state(self.artwork, self.body_bounds, ())

    def _change_pin_label(self, label):
        if not self._pin_id:
            return
        if label and label.isprintable() and label != self._pin_labels[self._pin_id]:
            self._pin_labels[self._pin_id] = label
            self._commit_state(self.artwork, self.body_bounds, ())
        else:
            self._show_pin_properties()

    def _change_pin_style(self, style):
        self._set_pin_appearance(self._pin_id, style)

    def _change_pin_caption_position(self, pin_id, role, offset):
        if role in ("name", "number"):
            self._set_pin_appearance(pin_id, {f"{role}_offset": offset})

    def _copy_pin(self):
        if (direction := self.view.pin_direction(self._pin_id)) is not None:
            appearance = self._pin_appearance.get(self._pin_id, PinAppearance())
            copy_pin_appearance(QApplication.clipboard(), replace(appearance, direction=_pin_axis(direction)),
                                self.view.pin_length(self._pin_id))

    def _paste_pin(self):
        pin_id = self._pin_id
        copied = read_pin_appearance(QApplication.clipboard())
        if pin_id in self._pins and copied is not None:
            appearance, length = copied
            number = self._pin_appearance.get(pin_id, PinAppearance()).number
            direction = self._pin_direction_override(pin_id, appearance.direction)
            self._apply_pin_appearance(pin_id, replace(appearance, number=number, direction=direction), length=length)

    def _transform_pin(self, matrix):
        pin_id = self._pin_id
        if (direction := self.view.pin_direction(pin_id)) is None:
            return
        direction = _transform_vector(_pin_axis(direction), matrix)
        appearance = self._pin_appearance.get(pin_id, PinAppearance())
        style = {"direction": self._pin_direction_override(pin_id, direction)}
        for key in ("name_offset", "number_offset"):
            if (offset := getattr(appearance, key)) is not None:
                style[key] = _transform_vector(offset, matrix)
        self._set_pin_appearance(pin_id, style)

    def _pin_direction_override(self, pin_id, direction):
        baseline = self.view.pin_baseline_direction(pin_id)
        return None if baseline is not None and baseline.toTuple() == direction else direction

    def _set_pin_appearance(self, pin_id, style):
        if pin_id not in self._pins:
            return
        try:
            appearance = replace(self._pin_appearance.get(pin_id, PinAppearance()), **style)
        except ValueError:
            if pin_id == self._pin_id:
                self._show_pin_properties()
            return
        self._apply_pin_appearance(pin_id, appearance)

    def _apply_pin_appearance(self, pin_id, appearance, *, length=None):
        length_changed = length is not None and length != self.view.pin_length(pin_id)
        if not length_changed and appearance == self._pin_appearance.get(pin_id, PinAppearance()):
            return
        if length_changed:
            self._pin_lengths[pin_id] = length
        if appearance.overrides():
            self._pin_appearance[pin_id] = appearance
        else:
            self._pin_appearance.pop(pin_id, None)
        self._commit_state(self.artwork, self.body_bounds, ())

    def _reset_pin_length(self):
        if self._pin_id in self._pin_lengths:
            del self._pin_lengths[self._pin_id]
            self._commit_state(self.artwork, self.body_bounds, ())

    def _add_shape(self, shape):
        if len(self.artwork) < SYMBOL_ARTWORK_MAX:
            self._commit((*self.artwork, shape), len(self.artwork))

    def _remove_shape(self):
        if not self._selection:
            return
        members = set(self._selection)
        artwork = tuple(shape for index, shape in enumerate(self.artwork) if index not in members)
        removing_body = self.view.has_body and len(self.artwork) in members
        if removing_body:
            self._body_style.update(shape="none", bodyPinLayout=True)
            self._commit_state(artwork, self.body_bounds, ())
        else:
            selected = min(self._active, len(artwork) - 1) if len(members) == 1 else -1
            self._commit(artwork, selected)

    def _duplicate_shape(self):
        if not 0 <= self._active < len(self.artwork) or len(self.artwork) >= SYMBOL_ARTWORK_MAX:
            return
        shape = self.artwork[self._active]
        delta = tuple(.05 if max(values) <= SYMBOL_ARTWORK_COORDINATE_MAX - .05 else -.05
                      for values in zip(*shape.points, strict=True))
        self._add_shape(translate_symbol_primitive(shape, delta))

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
        elif self.view.has_body and self._active == len(self.artwork):
            keys = {"stroke": "bodyOutlineColor", "width": "outlineWidth", "fill": "bodyColor"}
            updated = {keys[key]: self._default_body_color if key == "fill" and not value else value
                       for key, value in style.items() if key in keys}
            if any(self._body_style[key] != value for key, value in updated.items()):
                self._body_style.update(updated)
                self._commit_state(self.artwork, self.body_bounds, (self._active,))

    def _update_text(self):
        if not 0 <= self._active < len(self.artwork) or self.artwork[self._active].kind != "text":
            return
        value = self.text.text().strip()
        if value and value.isprintable():
            self._update_style(text=value)
        else:
            self.text.setText(self.artwork[self._active].text)

    def _pick(self, field):
        shape = self.view.object_at(self._active)
        if shape:
            current = getattr(shape, field)
            title = self.stroke_label.text() if field == "stroke" else "Fill color"
            color = QColorDialog.getColor(QColor(current or self._outline_color), self, title)
            if color.isValid():
                self._update_style(**{field: color.name()})

    @staticmethod
    def _swatch(button, color, fallback, *, inherited=""):
        if color or inherited:
            swatch = QPixmap(14, 14)
            swatch.fill(QColor(color or inherited))
            button.setIcon(QIcon(swatch))
        else:
            button.setIcon(QIcon())
        button.setText(color.upper() if color else fallback)
