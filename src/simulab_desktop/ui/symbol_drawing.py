"""@brief Detached schematic symbol editing workspace."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from math import ceil

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPainterPath, QPalette, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QColorDialog, QComboBox, QDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QPushButton, QScrollArea, QSizePolicy, QSplitter,
    QStackedWidget, QToolBar, QToolButton, QVBoxLayout, QWidget,
)

from ..components import SYMBOL_ARTWORK_MAX, SYMBOL_STROKE_MAX, SYMBOL_STROKE_MIN, SYMBOL_UNITS_PER_MM
from ..components.artwork import (DEFAULT_SYMBOL_BODY_BOUNDS, DEFAULT_SYMBOL_TEXT_FONT_FAMILY,
                                  SYMBOL_ARTWORK_COORDINATE_MAX, SYMBOL_ARTWORK_COORDINATE_MIN, SYMBOL_BOX_KINDS,
                                  SYMBOL_PATH_MAX_POINTS,
                                  SYMBOL_TEXT_MAX_LENGTH, move_symbol_control_point, normalize_symbol_body,
                                  symbol_control_points, translate_symbol_primitive)
from ..components.design import (PIN_APPEARANCE_KEY, PIN_CAPTION_OFFSET_LIMIT, PIN_NUMBER_MAX_LENGTH, PIN_POSITION_MAX,
                                 PIN_POSITION_MIN, SYMBOL_DIMENSION_MAX, SYMBOL_PIN_LIMIT, PinAppearance, PinDesign,
                                 authored_pin_definition, normalize_symbol_origin)
from ..components.symbol_defaults import NEW_PIN_LEAD_LENGTH, new_pin_appearance
from ..core.history import History
from ..core.physics_parameters import LED_CHANNEL_LABELS, led_channels
from ..core.schematic_geometry import LEAD_LENGTH_MAX
from .bulk_properties import BulkPropertiesPanel
from .editor_grid import EditorGridControls, EditorGridSettings, LengthSpinBox
from .editor_icons import set_editor_icon
from .symbol_bulk_properties import BulkPin, BulkShape, symbol_bulk_fields
from .symbol_shape_dimensions import rebase_shape, resize_shape_dimension, shape_dimensions
from .symbol_drawing_view import SymbolDrawingView
from .symbol_font_family import SymbolFontFamilyControl
from .symbol_pin_clipboard import CopiedPin, copy_pin_appearance, read_pin_appearance
from .symbol_selection_clipboard import CopiedSymbolSelection, CopiedTerminal, copy_symbol_selection, read_symbol_selection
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
_PIN_SIDE_BY_DIRECTION = {(-1, 0): "right", (0, 1): "top", (0, -1): "bottom"}
_BULK_SHAPE_STYLE = {"stroke_width": "width", "stroke_color": "stroke", "text_color": "stroke"}
_BULK_BODY_STYLE = {"stroke_width": "outlineWidth", "stroke_color": "bodyOutlineColor", "fill": "bodyColor"}
_BULK_PIN_STYLE = {"stroke_width": "width", "stroke_color": "stroke", "display_number": "number"}
_SHAPE_DIMENSIONS = ("width", "height", "length", "text_size")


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
    @param save_drawing Optional callback that receives the drawing, closing flag and autosave flag.
        Return None for success or an error message to keep the dialog open.
    """

    def __init__(self, component, definition, artwork, parent=None, *, grid_settings=None, pin_lengths=None,
                 initial_object=None, save_drawing: Callable[[SymbolDrawingDialog, bool, bool], str | None] | None = None):
        super().__init__(parent)
        self._save_drawing = save_drawing
        self._saving_drawing = False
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
        self._original_pin_definitions = tuple(definition.get("pins", ()))
        self._added_pins: tuple[PinDesign, ...] = ()
        self._pin_paste_point: QPointF | None = None
        self._pins = {pin["id"]: pin for pin in self._original_pin_definitions
                      if not pin.get("electricalType", "").startswith("virtual")}
        self._virtual_pins = {pin["id"]: pin for pin in self._original_pin_definitions if pin["id"] not in self._pins}
        self._pin_labels = {key: pin.get("displayLabel", pin.get("label", key)) for key, pin in self._pins.items()}
        self._pin_appearance = {pin["id"]: PinAppearance(**pin[PIN_APPEARANCE_KEY])
                                for pin in definition.get("pins", ()) if PIN_APPEARANCE_KEY in pin}
        self._body_style = {"shape": style.get("shape", "none"),
                            "bodyPinLayout": style.get("bodyPinLayout", False),
                            "bodyOutlineColor": style.get("bodyOutlineColor", ""),
                            "outlineWidth": style.get("outlineWidth", 1.2),
                            "bodyColor": style.get("bodyColor", "#1d2c3a")}
        self._default_body_color = self._body_style["bodyColor"]
        self._default_pin_width = style.get("leadWidth", 1.8)
        self._bulk_fields = {}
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

        self._save_error = QLabel()
        self._save_error.setObjectName("symbolDrawingSaveError")
        self._save_error.setTextFormat(Qt.TextFormat.PlainText)
        self._save_error.setWordWrap(True)
        self._save_error.hide()
        layout.addWidget(self._save_error)
        footer = QHBoxLayout()
        footer.addWidget(self.status, 1)
        footer.addWidget(self.coordinates)
        save_button = QPushButton("Save")
        save_button.setObjectName("symbolDrawingSave")
        save_button.setAutoDefault(False)
        save_button.setEnabled(save_drawing is not None)
        save_button.setToolTip("Save drawing changes and keep editing")
        set_editor_icon(save_button, "save")
        save_button.clicked.connect(lambda: self._save(closing=False))
        footer.addWidget(save_button)
        close_button = QPushButton("Close")
        close_button.setObjectName("symbolDrawingClose")
        close_button.setAutoDefault(False)
        close_button.clicked.connect(self.close)
        footer.addWidget(close_button)
        layout.addLayout(footer)

        self.view.selected.connect(self._select)
        self.view.placed.connect(self._add_shape)
        self.view.moved.connect(self._change_shape)
        self.view.selection_boxed.connect(self._select_group)
        self.view.group_moved.connect(self._change_group)
        self.view.mixed_selection_boxed.connect(self._select_mixed_group)
        self.view.mixed_group_moved.connect(self._change_mixed_group)
        self.view.pin_selected.connect(self._select_pin)
        self.view.pin_selection_boxed.connect(self._select_pins)
        self.view.pin_resized.connect(self._change_pin_length)
        self.view.pin_position_moved.connect(self._change_pin_position)
        self.view.pin_caption_moved.connect(self._change_pin_caption_position)
        self.view.new_pin_placed.connect(self._add_new_pin)
        self._pin_menu = self._make_pin_menu()
        self.view.pin_context_requested.connect(self._open_pin_menu)
        self._canvas_menu = self._make_canvas_menu()
        self.view.canvas_context_requested.connect(self._open_canvas_menu)
        self._selection_menu = self._make_selection_menu()
        self.view.selection_context_requested.connect(self._open_selection_menu)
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
            _shortcut(widget, QKeySequence.StandardKey.Copy, self._copy_selection)
            _shortcut(widget, QKeySequence.StandardKey.Cut, self._cut_selection)
            _shortcut(widget, QKeySequence.StandardKey.Paste, self._paste_selection)
            for kind, _, key in _TOOLS:
                _shortcut(widget, key, lambda kind=kind: self._activate_tool(kind))
        self._activate_tool("select" if self._active >= 0 or self._pins or self._virtual_pins else "line")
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
    def added_pins(self) -> tuple[PinDesign, ...]:
        """@brief Return the independent terminals added during this drawing session."""
        return self._added_pins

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
                                           hint="Duplicate the selection (Ctrl+D)", icon="duplicate", icon_only=True)
        self.copy_selection = self._tool_button("Copy", "symbolCopySelection", self._copy_selection,
                                                hint="Copy the selection (Ctrl+C)")
        self.paste_selection = self._tool_button("Paste", "symbolPasteSelection", self._paste_selection,
                                                 hint="Paste artwork and matching terminals (Ctrl+V)")
        self.remove = self._tool_button("Delete", "removeSymbolShape", self._remove_shape,
                                        hint="Delete the selection (Delete)", icon="delete", icon_only=True)
        for button in (self.undo, self.redo, self.copy_selection, self.paste_selection, self.duplicate, self.remove):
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
                                           hint="Select all artwork and placed pins (Ctrl+A)")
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
        self._pin_form = pin_form = QFormLayout()
        self.pin_choice = QComboBox()
        self.pin_choice.setObjectName("symbolPinChoice")
        self.pin_choice.addItem("Select a terminal…", "")
        self.pin_choice.setToolTip("Select an existing terminal to move it with Place Pin")
        self.pin_choice.currentIndexChanged.connect(lambda _: self._select_pin(self.pin_choice.currentData()))
        self.pin_length = self._number_field("symbolPinLength", 0, LEAD_LENGTH_MAX, 1)
        self.pin_length.setToolTip("Length from the fixed electrical connection to the inner end of the lead")
        self.pin_length.value_mm_changed.connect(
            lambda length: self._change_pin_length(self._pin_id, length * SYMBOL_UNITS_PER_MM))
        self.pin_reset = self._tool_button("Reset", "symbolPinLengthReset", self._reset_pin_length,
                                           hint="Restore the original lead length")
        self._pin_length_row = pin_controls = QHBoxLayout()
        pin_controls.addWidget(self.pin_length, 1)
        pin_controls.addWidget(self.pin_reset)
        pin_form.addRow("Terminal", self.pin_choice)
        pin_form.addRow("Length", pin_controls)
        object_layout.addLayout(pin_form)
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
        for transforms in (_PIN_FLIPS, _PIN_ROTATIONS):
            menu.addSeparator()
            for label, name, matrix in transforms:
                action = menu.addAction(label, lambda checked=False, matrix=matrix: self._transform_pin(matrix))
                action.setObjectName(name)
        return menu

    def _open_pin_menu(self, pin_id, global_position):
        if pin_id in self._pins:
            self._select_pin(pin_id)
            self._pin_menu.popup(global_position)

    def _make_canvas_menu(self):
        menu = QMenu(self)
        menu.setObjectName("symbolCanvasContextMenu")
        self._paste_pin_action = menu.addAction("Paste Pin", self._paste_pin)
        self._paste_pin_action.setObjectName("symbolPinPaste")
        return menu

    def _open_canvas_menu(self, global_position, point):
        self._pin_paste_point = QPointF(point)
        self._paste_pin_action.setEnabled(self._can_add_new_pin(point)
                                          and read_pin_appearance(QApplication.clipboard()) is not None)
        self._canvas_menu.popup(global_position)

    def _make_selection_menu(self):
        menu = QMenu(self)
        menu.setObjectName("symbolSelectionContextMenu")
        menu.addAction("Copy", self._copy_selection)
        menu.addAction("Cut", self._cut_selection)
        self._paste_group_action = menu.addAction("Paste", self._paste_selection)
        menu.addSeparator()
        menu.addAction("Delete", self._remove_shape)
        return menu

    def _open_selection_menu(self, global_position):
        self._paste_group_action.setEnabled(read_symbol_selection(QApplication.clipboard()) is not None)
        self._selection_menu.popup(global_position)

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
        self.bulk_properties = BulkPropertiesPanel()
        self.bulk_properties.property_changed.connect(self._apply_bulk_property)
        self.inspector_stack.addWidget(self.bulk_properties)
        self.virtual_caption_properties = QWidget()
        caption_layout = QVBoxLayout(self.virtual_caption_properties)
        caption_layout.setContentsMargins(8, 8, 8, 0)
        self.reset_virtual_caption = QPushButton("Reset caption position")
        self.reset_virtual_caption.setObjectName("symbolResetVirtualCaption")
        self.reset_virtual_caption.setAutoDefault(False)
        self.reset_virtual_caption.clicked.connect(self._reset_virtual_caption_position)
        caption_layout.addWidget(self.reset_virtual_caption, alignment=Qt.AlignmentFlag.AlignLeft)
        caption_layout.addStretch()
        self.inspector_stack.addWidget(self.virtual_caption_properties)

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
        self.bulk_properties.set_unit(unit)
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
            was_placing_pin = self._tool == "pin"
            self._tool = tool
            button.setChecked(True)
            self.view.set_tool(tool)
            self.pin_choice.setItemText(0, "New Pin" if tool == "pin" else "Select a terminal…")
            if tool == "pin":
                self._select(-1)
            elif was_placing_pin and self._pin_id:
                self._show_pin_length()
                self._show_pin_properties()
            elif was_placing_pin:
                self._select(-1)
            self._update_status()

    def _update_status(self):
        count = self.view.path_vertex_count()
        message = f"{count} points" if count else ""
        if self._tool == "measure":
            message = self.view.measurement_label
        self.status.setText(message)

    def _cancel_tool(self):
        self._activate_tool("select")

    def accept(self) -> None:
        """@brief Save the edited drawing before accepting the dialog."""
        self._save(closing=True)

    def closeEvent(self, event) -> None:
        """@brief Save the drawing when the window or Close button requests closure."""
        event.setAccepted(not self.isVisible() or self._save(closing=True))

    def autosave(self) -> str | None:
        """@brief Save completed edits without interrupting an active tool or focused input."""
        if not self._saving_drawing and not self._save(closing=False, automatic=True):
            return self._save_error.text()
        return None

    def _save(self, *, closing: bool, automatic=False) -> bool:
        if self._saving_drawing:
            return False
        self._saving_drawing = True
        try:
            if not automatic:
                if (focused := self.focusWidget()) is not None:
                    focused.clearFocus()
                self.view.finish_path()
            error = self._save_drawing(self, closing, automatic) if self._save_drawing is not None else None
            if error is not None:
                self.status.clear()
                self._save_error.setText(f"Could not save drawing. {error}")
                self._save_error.show()
                return False
            self._save_error.hide()
            if closing:
                super().accept()
            elif not automatic:
                self.status.setText("Drawing saved.")
            return True
        finally:
            self._saving_drawing = False

    def _refresh(self):
        selection, pin_id, pin_group = self._selection, self._pin_id, self._pin_group
        pin_definitions = (*self._original_pin_definitions,
                           *(authored_pin_definition(pin) for pin in self._added_pins))
        self._pins = {pin["id"]: pin for pin in pin_definitions
                      if not pin.get("electricalType", "").startswith("virtual")}
        self.view.set_artwork(self.artwork, self._active, body_bounds=self.body_bounds,
                              pin_lengths=self._pin_lengths, pin_positions=self._pin_positions,
                              pin_appearance=self._pin_appearance, pin_labels=self._pin_labels,
                              body_style=self.body_style, frame_size=self._frame_size,
                              pin_definitions=pin_definitions)
        with QSignalBlocker(self.shapes):
            self.shapes.clear()
            for index, shape in enumerate(self.artwork, start=1):
                self.shapes.addItem(QListWidgetItem(self._icons[shape.kind], f"{index}   {shape.kind.title()}"))
            if self.view.has_body:
                self.shapes.addItem(QListWidgetItem(self._icons["rectangle"], "Symbol body"))
        self.select_all.setEnabled(bool(self.shapes.count() or self.view.placed_pin_ids()))
        full = len(self.artwork) >= SYMBOL_ARTWORK_MAX
        for tool, button in self._tool_buttons.items():
            button.setEnabled(tool in ("select", "measure", "origin", "pin") or not full)
        if not self._tool_buttons[self._tool].isEnabled():
            self._activate_tool("select")
        self.undo.setEnabled(self._history.can_undo)
        self.redo.setEnabled(self._history.can_redo)
        size = self.view.symbol_size()
        origin_x, origin_y = self._drawing_origin or (0, 0)
        self.view.set_origin(QPointF(origin_x * size.width(), origin_y * size.height()))
        self.reset_origin.setEnabled(self._drawing_origin is not None)
        with QSignalBlocker(self.pin_choice):
            self.pin_choice.clear()
            self.pin_choice.addItem("New Pin" if self._tool == "pin" else "Select a terminal…", "")
            for key in self._pins:
                self.pin_choice.addItem(self._pin_choice_label(key), key)
        if selection and pin_group:
            self._select_mixed_group(selection, pin_group)
        elif pin_group:
            self._select_pins(pin_group)
        elif pin_id in self._pins or pin_id in self._virtual_pins:
            self._select_pin(pin_id)
        else:
            self._select_group(selection)

    def _objects_selected(self):
        if self._tool != "select":
            self._activate_tool("select")
        self._select_group(tuple(sorted(self.shapes.row(item) for item in self.shapes.selectedItems())))

    def _select_all_objects(self):
        self._activate_tool("select")
        self._select_mixed_group(tuple(range(self.shapes.count())), self.view.placed_pin_ids())

    def _selected_pin_ids(self):
        placed = set(self.view.placed_pin_ids())
        selected = self._pin_group or ((self._pin_id,) if self._pin_id else ())
        return tuple(pin_id for pin_id in selected if pin_id in placed)

    def _update_selection_commands(self):
        count = len(self._selection)
        selected = bool(count or self._selected_pin_ids())
        self.copy_selection.setEnabled(selected)
        self.remove.setEnabled(selected)
        self.duplicate.setEnabled(selected and len(self.artwork) + count <= SYMBOL_ARTWORK_MAX)

    def _select_group(self, indices):
        self._select_mixed_group(indices, ())

    def _select_mixed_group(self, indices, pin_ids):
        indices = tuple(index for index in indices if self.view.object_at(index) is not None)
        pin_ids = tuple(pin_id for pin_id in pin_ids if pin_id in self._pins)
        if not indices and pin_ids:
            self._select_pins(pin_ids)
            return
        if not pin_ids and len(indices) < 2:
            self._select(indices[0] if indices else -1)
            return
        self._select(-1, updating_group=True)
        self._selection = indices
        self._pin_group = pin_ids
        with QSignalBlocker(self.shapes):
            for index in self._selection:
                self.shapes.item(index).setSelected(True)
        if pin_ids:
            objects = "object" if len(indices) == 1 else "objects"
            pins = "pin" if len(pin_ids) == 1 else "pins"
            self.properties.setText(f"{len(indices)} {objects} and {len(pin_ids)} {pins} selected")
            self.view.select_mixed_group(indices, pin_ids)
        else:
            self.properties.setText(f"{len(indices)} objects selected")
            self.view.select_group(indices)
        self._show_bulk_properties()
        self._update_selection_commands()
        self._update_status()

    def _select(self, index, *, updating_group=False):
        point_index = self.vertex.currentIndex() if index == self._active else 0
        self._active = index
        self._selection = (index,) if index >= 0 else ()
        self._pin_id = ""
        self._pin_group = ()
        self._empty_properties.setText("Click the canvas to place a new pin." if self._tool == "pin"
                                       else _EMPTY_PROPERTIES)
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
        if not updating_group:
            self.inspector_stack.setCurrentIndex(1 if shape else 0)
        self.inspector.setEnabled(shape is not None)
        self._update_selection_commands()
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
        if self._tool not in ("select", "pin") or (self._tool == "pin" and pin_id in self._virtual_pins):
            self._activate_tool("select")
        if not pin_id or self._selection or self._pin_group:
            self._select(-1)
        if pin_id:
            self._pin_id = pin_id
            self.view.select_pin(pin_id)
            self._show_pin_length()
            self._show_pin_properties()
            self._update_selection_commands()
            self._update_status()

    def _select_pins(self, pin_ids):
        pin_group = tuple(dict.fromkeys(pin_id for pin_id in pin_ids if pin_id in self._pins))
        if len(pin_group) < 2:
            self._select_pin(pin_group[0] if pin_group else "")
            return
        if self._tool != "select":
            self._activate_tool("select")
        self._select(-1, updating_group=True)
        self._pin_group = pin_group
        self.view.select_pins(pin_group)
        self.properties.setText(f"{len(pin_group)} pins selected")
        self._show_bulk_properties()
        self._update_selection_commands()
        self._update_status()

    def _show_bulk_properties(self):
        shapes = []
        for index in self._selection:
            shape = self.view.object_at(index)
            is_body = index == len(self.artwork)
            if is_body:
                shape = replace(shape, stroke=self._body_style["bodyOutlineColor"])
            shapes.append(BulkShape(shape, self._shape_coordinate_limits(index), is_body=is_body))
        pins = tuple(BulkPin(self._pin_labels[pin_id], self._pin_appearance.get(pin_id, PinAppearance()),
                             self.view.pin_length(pin_id), pin_id in self._pin_lengths)
                     for pin_id in self._selected_pin_ids())
        channels = tuple((self.channel.itemText(index), self.channel.itemData(index))
                         for index in range(1, self.channel.count()))
        size = self.view.symbol_size()
        fields = symbol_bulk_fields(shapes, pins, (size.width(), size.height()),
                                    pin_width=self._default_pin_width, channels=channels)
        self._bulk_fields = {field.key: field for field in fields}
        self.bulk_properties.show_fields(fields)
        self.inspector_stack.setCurrentWidget(self.bulk_properties)

    def _apply_bulk_property(self, key, value):
        """@brief Validate a shared edit and apply it to the selection in one undo step."""
        if self.inspector_stack.currentWidget() is not self.bulk_properties or key not in self._bulk_fields:
            return
        field = self._bulk_fields[key]
        if field.kind == "length" and value is not None:
            value = round(value * SYMBOL_UNITS_PER_MM, 8)
        if key in ("pin_name", "text"):
            value = value.strip()
            if not value or not value.isprintable():
                self._show_bulk_properties()
                return

        selection, pins = self._selection, self._selected_pin_ids()
        try:
            artwork, bounds, body_styles = self._bulk_shape_edits(selection, key, value)
            appearances = self._bulk_pin_appearances(pins, key, value)
        except ValueError:
            self._show_bulk_properties()
            return

        changed_length = key == "lead_length" and any(self._pin_lengths.get(pin) != value for pin in pins)
        changed_name = key == "pin_name" and any(self._pin_labels[pin] != value for pin in pins)
        changed_shapes = (artwork, bounds) != (self.artwork, self.body_bounds) or bool(body_styles)
        if not (changed_length or changed_name or changed_shapes or appearances):
            return

        self._history.replace_current(self._draft_state(self.artwork, self.body_bounds, selection))
        if bounds != self.body_bounds:
            self._preserve_pin_leads(bounds)
        self._body_style.update(body_styles)
        for pin_id, appearance in appearances.items():
            self._store_pin_appearance(pin_id, appearance)
        if changed_length:
            for pin_id in pins:
                if value is None:
                    self._pin_lengths.pop(pin_id, None)
                else:
                    self._pin_lengths[pin_id] = value
        if changed_name:
            self._pin_labels.update(dict.fromkeys(pins, value))
        self._commit_state(artwork, bounds, selection)

    def _bulk_shape_edits(self, indices, key, value):
        artwork, bounds, body_styles = list(self.artwork), self.body_bounds, {}
        size = self.view.symbol_size()
        for index in indices:
            shape = self.view.object_at(index)
            if key in _SHAPE_DIMENSIONS:
                limits = self._shape_coordinate_limits(index)
                changed = resize_shape_dimension(shape, size.width(), size.height(), key, value,
                                                 coordinate_limits=limits)
                if index < len(artwork):
                    artwork[index] = changed
                elif changed != shape:
                    bounds = normalize_symbol_body((*changed.points[0], *changed.points[1]))
            elif index < len(artwork):
                attr = _BULK_SHAPE_STYLE.get(key, key)
                artwork[index] = replace(shape, **{attr: value})
            else:
                attr = _BULK_BODY_STYLE[key]
                new_value = self._default_body_color if key == "fill" and not value else value
                if self._body_style[attr] != new_value:
                    body_styles[attr] = new_value
        return tuple(artwork), bounds, body_styles

    def _bulk_pin_appearances(self, pin_ids, key, value):
        if key in ("lead_length", "pin_name"):
            return {}
        attr = _BULK_PIN_STYLE.get(key, key)
        appearances = {}
        for pin_id in pin_ids:
            original = self._pin_appearance.get(pin_id, PinAppearance())
            changed = replace(original, **{attr: value})
            if changed != original:
                appearances[pin_id] = changed
        return appearances

    def _pin_choice_label(self, pin_id):
        label = self._pin_labels.get(pin_id) or pin_id
        identifier = self._pins[pin_id].get("symbolPinNumber", pin_id)
        title = f"{identifier} · {label}" if identifier != label else label
        appearance = self._pin_appearance.get(pin_id)
        return f"{title} (unplaced)" if appearance is not None and appearance.placed is False else title

    def _show_pin_properties(self):
        pin_id = self._pin_id
        appearance = self._pin_appearance.get(pin_id, PinAppearance())
        if pin_id in self._virtual_pins:
            pin = self._virtual_pins[pin_id]
            self.properties.setText(pin.get("displayLabel", pin.get("label", pin_id)))
            self.reset_virtual_caption.setEnabled(appearance.name_offset is not None or appearance.number_offset is not None)
            self.inspector_stack.setCurrentWidget(self.virtual_caption_properties)
            return
        pin = self._pins[pin_id]
        pads = pin.get("padNumbers", (pin.get("padNumber", pin.get("symbolPinNumber", pin_id)),))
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
        if self._tool == "pin":
            appearance = new_pin_appearance(appearance)
        self.terminal_properties.show_pin(
            self._pin_labels[pin_id], appearance,
            number=", ".join(map(str, pads)), endpoint=relative, limits=ranges,
            can_reset_position=pin_id in self._pin_positions and not pin.get("schematicOnly"), colors=self._pin_colors,
            font_sizes=self.view.pin_font_sizes(pin_id),
        )

    def _shape_coordinate_limits(self, index=None):
        if index is None:
            index = self._active
        if self.view.has_body and index == len(self.artwork):
            if self.body_bounds is None or all(0 <= coordinate <= 1 for coordinate in self.body_bounds):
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
        has_lead = self._pin_id in self._pins
        with QSignalBlocker(self.pin_choice):
            self.pin_choice.setCurrentIndex(self.pin_choice.findData(self._pin_id if has_lead else ""))
        self._pin_form.setRowVisible(self._pin_length_row, has_lead or self._tool == "pin")
        self.pin_length.setEnabled(has_lead)
        self.pin_reset.setEnabled(has_lead and self._pin_id in self._pin_lengths)
        length = (self.view.pin_placement_length(self._pin_id) if self._tool == "pin"
                  else self.view.pin_length(self._pin_id))
        self.pin_length.set_value_mm(length / SYMBOL_UNITS_PER_MM)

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
             body_style, selected_pin, self._drawing_origin, self._pin_group, self._frame_size, self._added_pins) = state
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
                self._drawing_origin, self._pin_group, self._frame_size, self._added_pins)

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
        if position is None:
            return
        appearance = self._pin_appearance.get(pin_id, PinAppearance())
        placed = new_pin_appearance(appearance) if self._tool == "pin" else appearance
        if placed.placed is False:
            placed = replace(placed, placed=None)
        current_length = self.view.pin_length(pin_id)
        length = self.view.pin_placement_length(pin_id) if self._tool == "pin" else current_length
        if position == self._pin_positions.get(pin_id) and placed == appearance and length == current_length:
            return
        self._pin_id = pin_id
        self._pin_positions[pin_id] = position
        self._store_pin_appearance(pin_id, placed)
        if length != current_length:
            self._pin_lengths[pin_id] = length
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
        if self._pin_id in self._pin_positions and not self._pins[self._pin_id].get("schematicOnly"):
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

    def _reset_virtual_caption_position(self):
        if self._pin_id in self._virtual_pins:
            self._set_pin_appearance(self._pin_id, {"name_offset": None, "number_offset": None})

    def _copy_pin(self):
        if (direction := self.view.pin_direction(self._pin_id)) is not None:
            appearance = self._pin_appearance.get(self._pin_id, PinAppearance())
            copy_pin_appearance(QApplication.clipboard(), replace(appearance, direction=_pin_axis(direction)),
                                self.view.pin_length(self._pin_id), label=self._pin_labels[self._pin_id])

    def _paste_pin(self):
        point, self._pin_paste_point = self._pin_paste_point, None
        copied = read_pin_appearance(QApplication.clipboard())
        if point is not None and copied is not None:
            self._add_new_pin(point, copied=copied)

    def _can_add_new_pin(self, point: QPointF) -> bool:
        return (len(self._original_pin_definitions) + len(self._added_pins) < SYMBOL_PIN_LIMIT
                and self.view.new_pin_position_available(point))

    def _next_pin_number(self) -> str:
        """@brief Allocate a default label number outside the existing pad and display numbers."""
        numbers = set()
        for pin_id, pin in self._pins.items():
            appearance = self._pin_appearance.get(pin_id)
            values = (pin_id, pin.get("padNumber"), pin.get("symbolPinNumber"),
                      appearance.number if appearance else None, *pin.get("padNumbers", ()))
            for value in values:
                digits = str(value)
                if digits.isascii() and digits.isdecimal() and len(digits) <= PIN_NUMBER_MAX_LENGTH:
                    numbers.add(int(digits))
        number = max(numbers, default=0) + 1
        if len(str(number)) > PIN_NUMBER_MAX_LENGTH:
            number = 1
        while number in numbers or f"user-pin-{number}" in self._pins:
            number += 1
        return str(number)

    def _add_new_pin(self, point: QPointF, *, copied: CopiedPin | None = None):
        """@brief Start an independent terminal at the snapped position and keep it in drawing history."""
        if not self._can_add_new_pin(point):
            return
        position = self._normalized_pin_position(point.toTuple())
        if position is None:
            return
        number = self._next_pin_number()
        pin_id = f"user-pin-{number}"
        default_label = f"Pin {number}" if len(number) <= 44 else number
        label = copied.label if copied and copied.label else default_label
        appearance = copied.appearance if copied else new_pin_appearance(PinAppearance())
        length = copied.length if copied and copied.length is not None else NEW_PIN_LEAD_LENGTH
        side = _PIN_SIDE_BY_DIRECTION.get(appearance.direction, "left")
        pin = PinDesign(pin_id, label, side, lead_length=length, drawn_position=position,
                        appearance=appearance, schematic_only=True, schematic_number=number)

        self._history.replace_current(self._draft_state(self.artwork, self.body_bounds, self._selection))
        self._added_pins += (pin,)
        self._pin_positions[pin_id] = position
        self._pin_lengths[pin_id] = length
        self._pin_labels[pin_id] = label
        self._store_pin_appearance(pin_id, appearance)
        self._pin_id = pin_id if copied else ""
        self._pin_group = ()
        self._commit_state(self.artwork, self.body_bounds, ())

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
        caption_only = pin_id in self._virtual_pins and style.keys() <= {"name_offset", "number_offset"}
        if pin_id not in self._pins and not caption_only:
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
        self._store_pin_appearance(pin_id, appearance)
        self._commit_state(self.artwork, self.body_bounds, ())

    def _store_pin_appearance(self, pin_id, appearance):
        if appearance.overrides():
            self._pin_appearance[pin_id] = appearance
        else:
            self._pin_appearance.pop(pin_id, None)

    def _reset_pin_length(self):
        if self._pin_id in self._pin_lengths:
            del self._pin_lengths[self._pin_id]
            self._commit_state(self.artwork, self.body_bounds, ())

    def _add_shape(self, shape):
        if len(self.artwork) < SYMBOL_ARTWORK_MAX:
            self._commit((*self.artwork, shape), len(self.artwork))

    def _remove_shape(self):
        pins = self._selected_pin_ids()
        if not self._selection and not pins:
            return
        members = set(self._selection)
        artwork = tuple(shape for index, shape in enumerate(self.artwork) if index not in members)
        removing_body = self.view.has_body and len(self.artwork) in members
        if removing_body or pins:
            self._history.replace_current(self._draft_state(self.artwork, self.body_bounds, self._selection))
        if removing_body:
            self._body_style.update(shape="none", bodyPinLayout=True)
        if pins:
            for pin_id in pins:
                appearance = self._pin_appearance.get(pin_id, PinAppearance())
                self._store_pin_appearance(pin_id, replace(appearance, placed=False))
            self._pin_id = ""
            self._pin_group = ()
        if removing_body or pins:
            self._commit_state(artwork, self.body_bounds, ())
        else:
            selected = min(self._active, len(artwork) - 1) if len(members) == 1 else -1
            self._commit(artwork, selected)

    def _duplicate_shape(self):
        if not self.duplicate.isEnabled():
            return
        if not 0 <= self._active < len(self.artwork):
            self._paste_layout(self._capture_selection())
            return
        shape = self.artwork[self._active]
        delta = tuple(.05 if max(values) <= SYMBOL_ARTWORK_COORDINATE_MAX - .05 else -.05
                      for values in zip(*shape.points, strict=True))
        self._add_shape(translate_symbol_primitive(shape, delta))

    def _capture_selection(self):
        frame = self.view.symbol_size()
        shapes = tuple(self.view.object_at(index) for index in self._selection)
        pins = {}
        for pin_id in self._selected_pin_ids():
            direction = self.view.pin_direction(pin_id)
            appearance = self._pin_appearance.get(pin_id, PinAppearance())
            if direction is not None:
                appearance = replace(appearance, direction=_pin_axis(direction))
            length = self.view.pin_length(pin_id)
            pins[pin_id] = CopiedTerminal(self.view.pin_endpoint(pin_id),
                                          length if length <= LEAD_LENGTH_MAX else None,
                                          replace(appearance, number=None, placed=None))
        return CopiedSymbolSelection((frame.width(), frame.height()), shapes, pins)

    def _copy_selection(self):
        selection = self._capture_selection()
        if len(selection.artwork) > SYMBOL_ARTWORK_MAX:
            self.status.setText("The selection contains too many drawing objects to copy.")
            return False
        if not selection.artwork and not selection.terminals:
            return False
        copy_symbol_selection(QApplication.clipboard(), selection)
        return True

    def _cut_selection(self):
        if self._copy_selection():
            self._remove_shape()

    def _paste_selection(self):
        selection = read_symbol_selection(QApplication.clipboard())
        if selection is not None:
            self._paste_layout(selection)

    def _paste_layout(self, selection):
        if len(self.artwork) + len(selection.artwork) > SYMBOL_ARTWORK_MAX:
            self.status.setText("There is no room for all copied drawing objects.")
            return
        terminals = {key: item for key, item in selection.terminals.items() if key in self._pins}
        if not selection.artwork and not terminals:
            self.status.setText("There are no matching terminals in this symbol.")
            return
        frame = self.view.symbol_size()
        old_width, old_height = selection.size
        step_x, step_y = self.view.selection_paste_delta()
        for step in range(1, 9):
            dx, dy = step_x * step, step_y * step
            points = {key: (item.position[0] + dx, item.position[1] + dy) for key, item in terminals.items()}
            if not self.view.pin_positions_available(points):
                continue
            normalized = {key: self._normalized_pin_position(point) for key, point in points.items()}
            if None in normalized.values():
                continue
            try:
                artwork = tuple(replace(shape, points=tuple(
                    ((x * old_width + dx) / frame.width(), (y * old_height + dy) / frame.height())
                    for x, y in shape.points)) for shape in selection.artwork)
            except ValueError:
                break
            if artwork and all(shape in self.artwork for shape in artwork):
                continue
            self._apply_pasted_layout(artwork, normalized, terminals)
            return
        self.status.setText("The copied selection does not fit near its original position.")

    def _apply_pasted_layout(self, artwork, positions, terminals):
        self._history.replace_current(self._draft_state(self.artwork, self.body_bounds, self._selection))
        self._pin_positions.update(positions)
        for pin_id, item in terminals.items():
            previous = self._pin_appearance.get(pin_id, PinAppearance())
            direction = self._pin_direction_override(pin_id, item.appearance.direction)
            appearance = replace(item.appearance, number=previous.number, direction=direction, placed=None)
            self._store_pin_appearance(pin_id, appearance)
            if item.length is not None:
                self._pin_lengths[pin_id] = item.length
        selection = tuple(range(len(self.artwork), len(self.artwork) + len(artwork)))
        self._pin_id = next(iter(terminals)) if len(terminals) == 1 and not selection else ""
        self._pin_group = () if self._pin_id else tuple(terminals)
        self._commit_state((*self.artwork, *artwork), self.body_bounds, selection)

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
            self._history.replace_current(self._draft_state(self.artwork, self.body_bounds, self._selection))
            if bounds != self.body_bounds:
                self._preserve_pin_leads(bounds)
            self._commit_state(artwork, bounds, tuple(changes))

    def _change_mixed_group(self, changes, points):
        if not points or changes.keys() != set(self._selection) or points.keys() != set(self._pin_group):
            return
        if len(changes) == self.shapes.count() and points.keys() == set(self.view.placed_pin_ids()):
            points = self.view.carry_virtual_pin_positions(points)
        positions = {pin_id: self._normalized_pin_position(point) for pin_id, point in points.items()}
        if None in positions.values():
            return
        artwork = tuple(changes.get(index, shape) for index, shape in enumerate(self.artwork))
        body = changes.get(len(self.artwork))
        bounds = normalize_symbol_body((*body.points[0], *body.points[1])) if body is not None else self.body_bounds
        self._history.replace_current(self._draft_state(self.artwork, self.body_bounds, self._selection))
        if bounds != self.body_bounds:
            self._preserve_pin_leads(bounds)
        self._pin_positions.update(positions)
        self._commit_state(artwork, bounds, self._selection)

    def _preserve_pin_leads(self, bounds):
        for pin_id in self.view.placed_pin_ids():
            length = self.view.pin_length(pin_id)
            direction = self.view.pin_direction(pin_id)
            if length <= LEAD_LENGTH_MAX and direction is not None:
                self._pin_lengths[pin_id] = length
                appearance = self._pin_appearance.get(pin_id, PinAppearance())
                self._store_pin_appearance(pin_id, replace(appearance, direction=_pin_axis(direction)))
        for pin_id in self.view.pin_ids():
            shift = self.view.pin_caption_body_shift(pin_id, bounds)
            if not shift:
                continue
            appearance = self._pin_appearance.get(pin_id, PinAppearance())
            offsets = {}
            for key in ("name_offset", "number_offset"):
                x, y = getattr(appearance, key) or (0.0, 0.0)
                limit = PIN_CAPTION_OFFSET_LIMIT
                offsets[key] = (min(limit, max(-limit, x - shift)), y)
            self._store_pin_appearance(pin_id, replace(appearance, **offsets))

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
