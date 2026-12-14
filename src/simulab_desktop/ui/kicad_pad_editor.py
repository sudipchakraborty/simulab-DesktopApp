"""@brief Draft editor for standard pad geometry in a KiCad footprint."""

from collections import Counter
from dataclasses import replace
from math import hypot
import re

from PySide6.QtCore import QByteArray, QPointF, Qt, QSignalBlocker, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QScrollArea,
                               QSizePolicy, QSplitter, QStackedWidget, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from ..core.history import History
from ..footprints.geometry import KiCadPadGeometry
from .editor_grid import EditorGridControls, EditorGridSettings, LengthSpinBox, format_length_mm
from .editor_icons import set_editor_icon
from .footprint_spacing import PadSpacingControls
from .kicad_pad_canvas import KiCadPadCanvas, kicad_pad_with_bounds
from .value_entry import bind_enter_commit


_TYPES = {
    "through_hole": "Plated through-hole", "smd_front": "SMD (front)", "smd_bottom": "SMD (back)",
    "mounting_hole": "Non-plated hole", "connector_front": "Edge connector (front)",
    "connector_bottom": "Edge connector (back)",
}
_SHAPES = {"circle": "Round", "rect": "Rectangle", "oval": "Oval", "roundrect": "Rounded rectangle"}
_MEASUREMENTS = (
    ("x", "X position", -1000, 1000, " mm"),
    ("y", "Y position", -1000, 1000, " mm"),
    ("rotation", "Rotation", -360, 360, "°"),
    ("width", "Width", 0.000001, 1000, " mm"),
    ("height", "Height", 0.000001, 1000, " mm"),
    ("drill_width", "Drill width", 0, 1000, " mm"),
    ("drill_height", "Drill height", 0, 1000, " mm"),
    ("corner_ratio", "Corner radius ratio", 0.000001, 0.5, ""),
)
_PAD_NUMBER = re.compile(r"[A-Za-z0-9_.+-]{1,32}")


class KiCadPadEditor(QDialog):
    """@brief Compose a pad navigator, geometry canvas and numerical inspector.

    @param pads Immutable editable geometry supplied by the KiCad adapter.
    @param parent Optional owning dialog or widget.
    @param note Editing guidance for advanced geometry kept in the source.
    @param reserved_numbers Electrical pad numbers, including unsupported pads.
    @param preview_svg KiCad's actual, unedited top-view plot.
    @param source_name Display name identifying the footprint being edited.
    @param outlines Read-only footprint artwork for the canvas.
    @param colors Optional existing preview colors for this component.
    @param save_requested Optional save callback for an editor embedded in a footprint window.
    @param close_requested Optional close callback for Escape in an embedded editor.
    @param external_edit_requested Optional callback to open the complete footprint in KiCad.
    """

    draft_changed = Signal()

    def __init__(self, pads, parent=None, *, note="", reserved_numbers=(), preview_svg=b"", source_name="",
                 outlines=(), colors=None, save_requested=None, close_requested=None, external_edit_requested=None):
        super().__init__(parent)
        self._save_requested = save_requested
        self._close_requested = close_requested
        self._external_edit_requested = external_edit_requested
        self.setObjectName("modelKiCadPadEditor")
        self.setWindowTitle("PCB Footprint · Edit KiCad Pads")
        if save_requested is None:
            self.setWindowFlag(Qt.WindowType.WindowMinMaxButtonsHint)
            self.resize(1040, 610)
        else:
            self.setWindowFlags(Qt.WindowType.Widget)
        self._original = {pad.index: pad for pad in pads}
        self._current = dict(self._original)
        self._history = History(self._current)
        self._reserved_numbers = set(reserved_numbers) | {pad.number for pad in self._original.values()}
        self._selection = next(iter(self._current), None)
        self._grid_settings = EditorGridSettings(self, spacing_mm=0.1)
        self._last_coordinate = QPointF()
        self._issue = QLabel()
        self._issue.setWordWrap(True)
        self._issue.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        if source_name:
            source = QLabel(source_name)
            source.setTextFormat(Qt.TextFormat.PlainText)
            font = source.font()
            font.setBold(True)
            source.setFont(font)
            layout.addWidget(source)
        layout.addLayout(self._toolbar())
        workspace = QSplitter(Qt.Orientation.Horizontal)
        workspace.setChildrenCollapsible(False)
        workspace.addWidget(self._navigator())
        workspace.addWidget(self._drawing_area(preview_svg, outlines, colors))
        workspace.addWidget(self._inspector())
        workspace.setSizes([158, 550, 298])
        workspace.setStretchFactor(1, 1)
        layout.addWidget(workspace, 1)
        if note:
            guidance = QLabel(note)
            guidance.setObjectName("muted")
            guidance.setTextFormat(Qt.TextFormat.PlainText)
            guidance.setWordWrap(True)
            layout.addWidget(guidance)
        layout.addWidget(self._issue)
        layout.addLayout(self._footer())
        self._grid_settings.spacing_changed.connect(self._set_grid_spacing)
        self._grid_settings.bind_default_snap(self.snap)
        self._grid_settings.preferences.grid_resolution_changed.connect(self._set_grid_spacing)
        self._grid_settings.unit_changed.connect(self._set_unit)
        self._bind_shortcuts()
        self._refresh()
        self._set_unit(self._grid_settings.unit)
        self._set_grid_spacing()

    @property
    def edits(self):
        """@brief Return geometry changes keyed by original pad index."""
        return {index: pad for index, pad in self._current.items()
                if index in self._original and pad != self._original[index]}

    @property
    def added_pads(self):
        """@brief Return the new pad geometries in creation order."""
        return tuple(pad for index, pad in self._current.items() if index not in self._original)

    @property
    def removed_pads(self):
        """@brief Return original identities selected for removal from the copy."""
        return tuple(pad for index, pad in self._original.items() if index not in self._current)

    def has_unsaved_changes(self) -> bool:
        """@return Whether the pad geometry differs from the loaded footprint."""
        return self._current != self._original

    @staticmethod
    def _tool(text, name, tip, callback, *, checkable=False):
        button = QToolButton()
        button.setText(text)
        button.setObjectName(name)
        button.setCheckable(checkable)
        button.setToolTip(tip)
        button.clicked.connect(callback)
        return button

    def _toolbar(self):
        tools = QHBoxLayout()
        tools.setSpacing(5)
        self.add_button = self._tool("Add pad", "modelKiCadPadAdd", "Add a plated through-hole pad", self._add_pad)
        self.duplicate_button = self._tool("Duplicate geometry", "modelKiCadPadDuplicate",
                                           "Create a standard pad with the selected geometry and default fabrication layers",
                                           self._duplicate_pad)
        self.remove_button = self._tool("Remove", "modelKiCadPadRemove", "Remove the selected pad from the copy",
                                        self._remove_pad)
        self.undo_button = self._tool("Undo", "modelKiCadPadUndo", "Undo (Ctrl+Z)", self._undo)
        self.redo_button = self._tool("Redo", "modelKiCadPadRedo", "Redo (Ctrl+Shift+Z)", self._redo)
        self.reset_button = self._tool("Reset", "modelKiCadPadReset", "Restore all original pad geometry", self._reset)
        for button, icon in ((self.add_button, "new"), (self.duplicate_button, "duplicate"),
                             (self.remove_button, "delete"), (self.undo_button, "undo"),
                             (self.redo_button, "redo"), (self.reset_button, "fit")):
            set_editor_icon(button, icon)
            tools.addWidget(button)
        tools.addStretch(1)
        self.original_button = self._tool("Original view", "modelKiCadPadOriginalView",
                                          "Show the original KiCad plot, including its outlines and marked pads",
                                          self._toggle_original, checkable=True)
        set_editor_icon(self.original_button, "grid")
        tools.addWidget(self.original_button)
        if self._external_edit_requested is not None:
            external = self._tool("KiCad Edit…", "editDrawingFootprintInKiCad",
                                  "Edit the complete footprint artwork in KiCad", self._external_edit_requested)
            set_editor_icon(external, "external-edit")
            tools.addWidget(external)
        return tools

    def _navigator(self):
        pane = QWidget()
        pane.setMinimumWidth(104)
        pane.setMaximumWidth(235)
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        caption = QLabel("Pads")
        self.pad_list = QListWidget()
        self.pad_list.setObjectName("modelKiCadPadSelection")
        self.pad_list.setAccessibleName("Footprint pads")
        self.pad_list.setAlternatingRowColors(True)
        self.pad_list.setUniformItemSizes(True)
        self.pad_list.currentItemChanged.connect(self._list_selection)
        remove = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.pad_list)
        remove.setContext(Qt.ShortcutContext.WidgetShortcut)
        remove.activated.connect(self._remove_pad)
        layout.addWidget(caption)
        layout.addWidget(self.pad_list, 1)
        return pane

    def _drawing_area(self, svg, outlines, colors):
        pane = QWidget()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        controls = QHBoxLayout()
        controls.setSpacing(4)
        self.snap = self._tool("Snap", "modelKiCadPadSnap", "Snap pad moves and resize handles to the current grid",
                               self._toggle_snap, checkable=True)
        self.zoom_out = self._tool("−", "modelKiCadPadZoomOut", "Zoom out",
                                   lambda: self.canvas.zoom(1 / 1.3))
        self.zoom_in = self._tool("+", "modelKiCadPadZoomIn", "Zoom in", lambda: self.canvas.zoom(1.3))
        self.fit_button = self._tool("Fit", "modelKiCadPadFit", "Fit all pads to the canvas", lambda: self.canvas.fit())
        self.zoom_out.setAccessibleName("Zoom out")
        self.zoom_in.setAccessibleName("Zoom in")
        set_editor_icon(self.snap, "snap")
        set_editor_icon(self.zoom_out, "zoom-out", label=False)
        set_editor_icon(self.zoom_in, "zoom-in", label=False)
        set_editor_icon(self.fit_button, "fit")
        controls.addWidget(self.snap)
        self.grid_controls = EditorGridControls(self._grid_settings, "kicadPad")
        controls.addWidget(self.grid_controls)
        controls.addStretch(1)
        for button in (self.zoom_out, self.zoom_in, self.fit_button):
            controls.addWidget(button)
        layout.addLayout(controls)
        self.views = QStackedWidget()
        self.canvas = KiCadPadCanvas(outlines=outlines, colors=colors, preferences=self._grid_settings.preferences)
        self.canvas.pad_selected.connect(self._select)
        self.canvas.geometry_changed.connect(self._edit_canvas_geometry)
        self.canvas.coordinate_changed.connect(self._update_coordinates)
        self.canvas.remove_requested.connect(self._remove_pad)
        self.views.addWidget(self.canvas)
        self.original_plot = QSvgWidget()
        self.original_plot.setObjectName("modelKiCadPadOriginalPlot")
        self.original_plot.setAccessibleName("Original KiCad footprint top view")
        self.original_plot.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        if svg:
            self.original_plot.load(QByteArray(svg))
            self.original_plot.renderer().setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        self.views.addWidget(self.original_plot)
        self.original_button.setVisible(self.original_plot.renderer().isValid())
        layout.addWidget(self.views, 1)
        self._coordinates = QLabel()
        self._coordinates.setObjectName("muted")
        self._coordinates.setAccessibleName("Mouse coordinates")
        self._update_coordinates(self._last_coordinate)
        hints = QLabel("Wheel zoom · Middle-drag pan")
        hints.setWordWrap(True)
        hints.setObjectName("muted")
        status = QHBoxLayout()
        status.addWidget(hints, 1)
        status.addWidget(self._coordinates)
        layout.addLayout(status)
        return pane

    def _inspector(self):
        pane = QWidget()
        pane.setMinimumWidth(268)
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        self._inspector_title = QLabel("Pad properties")
        layout.addWidget(self._inspector_title)
        self._tabs = QTabWidget()
        self._tabs.setDocumentMode(True)
        layout.addWidget(self._tabs, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        section = QWidget()
        self._properties = section
        fields = QFormLayout(section)
        fields.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
        fields.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.number = QLineEdit()
        self.number.setObjectName("modelKiCadPadNumber")
        self.number.setAccessibleName("Pad number")
        self.number.setMaxLength(32)
        self.number.editingFinished.connect(self._renumber)
        bind_enter_commit(self.number, self._renumber)
        fields.addRow("Number", self.number)
        self.kind = self._combo(_TYPES, "modelKiCadPadType", "Pad type", "kind")
        self.shape = self._combo(_SHAPES, "modelKiCadPadShape", "Shape", "shape")
        fields.addRow("Pad type", self.kind)
        fields.addRow("Shape", self.shape)
        self.fields, self._captions = {}, {}
        for field, label, minimum, maximum, suffix in _MEASUREMENTS:
            if suffix == " mm":
                control = LengthSpinBox(minimum, maximum)
                control.value_mm_changed.connect(lambda _value, name=field: self._remember(name))
            else:
                control = QDoubleSpinBox()
                control.setDecimals(6)
                control.setRange(minimum, maximum)
                control.setSingleStep(1 if suffix == "°" else 0.05)
                control.setSuffix(suffix)
                control.setKeyboardTracking(False)
                control.valueChanged.connect(lambda _value, name=field: self._remember(name))
            control.setAccessibleName(label)
            control.setObjectName(f"modelKiCadPad_{field}")
            bind_enter_commit(control)
            control.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            self.fields[field] = control
            self._captions[field] = QLabel(label)
            self._captions[field].setBuddy(control)
            fields.addRow(self._captions[field], control)
        scroll.setWidget(section)
        self._tabs.addTab(scroll, "Geometry")
        spacing_tab = QWidget()
        spacing_layout = QVBoxLayout(spacing_tab)
        self.spacing = PadSpacingControls("modelKiCadPad")
        self.spacing.move_requested.connect(self._move_axis)
        spacing_layout.addWidget(self.spacing)
        spacing_layout.addStretch(1)
        self._tabs.addTab(spacing_tab, "Spacing")
        return pane

    def _combo(self, options, name, label, field):
        combo = QComboBox()
        combo.setObjectName(name)
        combo.setAccessibleName(label)
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(10)
        for value, text in options.items():
            combo.addItem(text, value)
        combo.currentIndexChanged.connect(lambda _index: self._remember(field))
        return combo

    def _footer(self):
        footer = QHBoxLayout()
        self._draft_summary = QLabel()
        self._draft_summary.setObjectName("muted")
        footer.addWidget(self._draft_summary, 1)
        choices = QDialogButtonBox.StandardButton.Save
        if self._save_requested is None:
            choices |= QDialogButtonBox.StandardButton.Cancel
        buttons = QDialogButtonBox(choices)
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        self.save_button.setText("Save Copy")
        self.save_button.setToolTip("Keep the original footprint and save an edited local copy")
        for button in buttons.buttons():
            button.setAutoDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        footer.addWidget(buttons)
        return footer

    def _bind_shortcuts(self):
        for keys, callback in ((("Ctrl+Z",), self._undo), (("Ctrl+Y", "Ctrl+Shift+Z"), self._redo)):
            shortcut = QShortcut(self)
            shortcut.setKeys([QKeySequence(key) for key in keys])
            shortcut.activated.connect(callback)

    def _toggle_original(self, checked):
        self.views.setCurrentWidget(self.original_plot if checked else self.canvas)
        for widget in (self.snap, self.grid_controls, self.zoom_out, self.zoom_in, self.fit_button, self._coordinates):
            widget.setEnabled(not checked)

    def _toggle_snap(self, checked):
        self.canvas.snap_mm = self._grid_settings.snap_spacing_mm if checked else 0.0

    def _set_grid_spacing(self):
        self.canvas.grid_mm = self._grid_settings.snap_spacing_mm
        self._toggle_snap(self.snap.isChecked())
        self.canvas.update()

    def _set_unit(self, unit):
        for control in self.fields.values():
            if isinstance(control, LengthSpinBox):
                control.set_unit(unit)
        self.spacing.set_unit(unit)
        self._display_pads()
        self._update_coordinates(self._last_coordinate)

    def _update_coordinates(self, point):
        self._last_coordinate = point
        unit = self._grid_settings.unit
        x = format_length_mm(point.x(), unit, decimals=3)
        y = format_length_mm(point.y(), unit, decimals=3)
        self._coordinates.setText(f"X {x}  Y {y} {unit}")

    def _list_selection(self, current, _previous):
        self._select(current.data(Qt.ItemDataRole.UserRole) if current is not None else None)

    def _select(self, index):
        self._selection = index
        self._refresh(refresh_list=self.sender() is not self.pad_list)

    def _refresh(self, *, refresh_list=True):
        if self._selection is not None and self._selection not in self._current:
            self._selection = next(iter(self._current), None)
        pad = self._current.get(self._selection)
        if refresh_list:
            self._display_pads()
        self.canvas.set_pads(self._current, self._selection)
        self._properties.setEnabled(pad is not None)
        self._inspector_title.setText(f"Pad {pad.number} properties" if pad and pad.number
                                      else "Hole properties" if pad else "Pad properties")
        if pad is not None:
            self._display_values(pad)
        self.spacing.set_pads(self._current, self._selection)
        self.duplicate_button.setEnabled(pad is not None)
        self.remove_button.setEnabled(pad is not None)
        self.undo_button.setEnabled(self._history.can_undo)
        self.redo_button.setEnabled(self._history.can_redo)
        changed = self.has_unsaved_changes()
        self.reset_button.setEnabled(changed)
        self.save_button.setEnabled(changed)
        self._draft_summary.setText("Changes will be saved to a local copy." if changed else "No changes")
        self._issue.hide()
        self.draft_changed.emit()

    def _display_pads(self):
        counts = Counter(pad.number for pad in self._current.values())
        unit = self._grid_settings.unit
        with QSignalBlocker(self.pad_list):
            self.pad_list.clear()
            for pad in self._current.values():
                label = f"Pad {pad.number}" if pad.number else "Hole"
                if counts[pad.number] > 1:
                    label += f" · {pad.index + 1}"
                item = QListWidgetItem(label, self.pad_list)
                item.setData(Qt.ItemDataRole.UserRole, pad.index)
                x, y = (format_length_mm(value, unit) for value in (pad.x, pad.y))
                item.setToolTip(f"{_TYPES.get(pad.kind, 'SMD')} · {_SHAPES[pad.shape]}\n"
                                f"X {x} {unit}   Y {y} {unit}")
                if pad.index == self._selection:
                    self.pad_list.setCurrentItem(item)

    def _display_values(self, pad):
        kind = pad.kind or "smd_front"
        hole, round_pad = kind == "mounting_hole", pad.shape == "circle"
        with QSignalBlocker(self.kind), QSignalBlocker(self.shape), QSignalBlocker(self.number):
            self.kind.setCurrentIndex(self.kind.findData(kind))
            self.shape.setCurrentIndex(self.shape.findData(pad.shape))
            self.number.setText(pad.number)
            self.number.setReadOnly(hole or pad.index in self._original)
            self.number.setPlaceholderText("Unnumbered" if hole else "Pad number")
            self.number.setToolTip("Original electrical numbers retain their PCB mapping."
                                   if pad.index in self._original else "Set the electrical number of the new pad.")
            for row in range(self.shape.count()):
                self.shape.model().item(row).setEnabled(not hole or self.shape.itemData(row) in ("circle", "oval"))
        width_label = "Diameter" if round_pad else "Width"
        if hole:
            width_label = f"Hole {width_label.lower()}"
        self._show_field("width", width_label, True)
        self._show_field("height", "Hole height" if hole else "Height", not round_pad)
        for field in ("drill_width", "drill_height"):
            self._show_field(field, self._captions[field].text(), kind == "through_hole")
        self._show_field("corner_ratio", "Corner radius ratio", pad.shape == "roundrect")
        for name, control in self.fields.items():
            with QSignalBlocker(control):
                value = getattr(pad, name)
                if isinstance(control, LengthSpinBox):
                    control.set_value_mm(value)
                else:
                    control.setValue(value if value is not None else 0.25)

    def _show_field(self, name, label, visible):
        caption, control = self._captions[name], self.fields[name]
        caption.setText(label)
        caption.setVisible(visible)
        control.setAccessibleName(label)
        control.setVisible(visible)

    def _commit(self, draft):
        self._current = self._history.commit(draft)
        if self.original_button.isChecked():
            self.original_button.setChecked(False)
            self._toggle_original(False)
        self._refresh()

    def _undo(self):
        if (draft := self._history.undo()) is not None:
            self._current = draft
            self._refresh()

    def _redo(self):
        if (draft := self._history.redo()) is not None:
            self._current = draft
            self._refresh()

    def _reset(self):
        self._commit(self._original)
        self.canvas.fit()

    def _move(self, index, x, y):
        if index in self._current:
            pad = replace(self._current[index], x=x, y=y)
            self._commit({**self._current, index: pad})

    def _edit_canvas_geometry(self, changed):
        draft = dict(self._current)
        for index, box in changed.items():
            draft[index] = kicad_pad_with_bounds(draft[index], box)
        self._commit(draft)

    def _move_axis(self, axis, millimetres):
        if (pad := self._current.get(self._selection)) is not None:
            x, y = (millimetres, pad.y) if axis == "x" else (pad.x, millimetres)
            self._move(pad.index, x, y)

    def _next_number(self):
        used = self._reserved_numbers | {pad.number for pad in self._current.values()}
        return next(str(index) for index in range(1, len(used) + 2) if str(index) not in used)

    def _insert(self, pad):
        index = max(self._original.keys() | self._current.keys(), default=-1) + 1
        name = "" if pad.kind == "mounting_hole" else self._next_number()
        self._selection = index
        self._commit({**self._current, index: replace(pad, index=index, number=name, source_number=None)})
        self.canvas.fit()

    def _offset(self, pad, width, height):
        if pad is None:
            return 0.0, 0.0
        radius = hypot(width, height) / 2
        occupied = [(other.x, hypot(other.width, other.height) / 2) for other in self._current.values()
                    if abs(other.y - pad.y) < radius + hypot(other.width, other.height) / 2 + 0.25]
        if occupied:
            right = max(center + half for center, half in occupied)
            left = min(center - half for center, half in occupied)
            for x in (max(pad.x + 2.54, right + radius + 0.25), min(pad.x - 2.54, left - radius - 0.25)):
                if -1000 <= x <= 1000:
                    return round(x, 6), pad.y
        self._show_issue("No space remains on this pad row. Select a pad on another row or move a pad first.")
        return None

    def _add_pad(self):
        if (position := self._offset(self._current.get(self._selection), 1.6, 1.6)) is not None:
            x, y = position
            self._insert(KiCadPadGeometry(-1, "", "circle", x, y, 1.6, 1.6, 0, "through_hole", 0.8, 0.8))

    def _duplicate_pad(self):
        if (pad := self._current.get(self._selection)) is not None:
            if (position := self._offset(pad, pad.width, pad.height)) is not None:
                self._insert(replace(pad, x=position[0], y=position[1]))

    def _remove_pad(self):
        if self._selection in self._current:
            self._commit({index: pad for index, pad in self._current.items() if index != self._selection})

    def _remember(self, field):
        index = self._selection
        if (current := self._current.get(index)) is None:
            return
        control = {"kind": self.kind, "shape": self.shape, **self.fields}[field]
        if isinstance(control, QComboBox):
            value = control.currentData()
        elif isinstance(control, LengthSpinBox):
            value = control.value_mm()
        else:
            value = control.value()
        updated = replace(current, **{field: value})
        if field == "kind":
            updated = self._change_type(current, updated)
        if field == "shape" and value == "roundrect" and updated.corner_ratio is None:
            updated = replace(updated, corner_ratio=0.25)
        if updated.shape == "circle":
            updated = replace(updated, height=updated.width)
        if updated.kind == "mounting_hole":
            updated = replace(updated, drill_width=updated.width, drill_height=updated.height)
        self._commit({**self._current, index: updated})

    def _change_type(self, previous, pad):
        if pad.kind == "mounting_hole":
            return replace(pad, number="", shape=pad.shape if pad.shape in ("circle", "oval") else "circle")
        original = self._original.get(pad.index)
        number = (original.number if original is not None else "") or pad.number or self._next_number()
        if pad.kind == "through_hole":
            if previous.kind != "mounting_hole" and pad.drill_width and pad.drill_height:
                return replace(pad, number=number)
            drill = round(min(0.8, pad.width * 0.55, pad.height * 0.55), 6)
            return replace(pad, number=number, drill_width=drill, drill_height=drill)
        return replace(pad, number=number, drill_width=0, drill_height=0)

    def _renumber(self):
        pad = self._current.get(self._selection)
        if pad is None or self.number.isReadOnly():
            return True
        number = self.number.text().strip()
        used = self._reserved_numbers | {item.number for item in self._current.values() if item.index != pad.index}
        if not _PAD_NUMBER.fullmatch(number) or number in used:
            self._show_issue("Choose an unused pad number using letters, digits, or . _ + -.")
            return False
        elif number != pad.number:
            self._commit({**self._current, pad.index: replace(pad, number=number)})
        return True

    def _show_issue(self, message):
        self._issue.setText(message)
        self._issue.show()

    def accept(self):
        """@brief Route the Save button through geometry validation."""
        self.request_save()

    def request_save(self) -> bool:
        """@brief Validate the changed geometry and pass it to the outstanding save action.
        @return Whether the dialog accepted or the embedded host started saving.
        """
        if not self._renumber():
            self.number.setFocus()
            return False
        for pad in (*self.edits.values(), *self.added_pads):
            if pad.kind == "through_hole" and (not pad.drill_width or not pad.drill_height or
                                               pad.drill_width > pad.width or pad.drill_height > pad.height):
                self._select(pad.index)
                self._show_issue(f"Pad {pad.number} needs a nonzero drill no larger than the pad.")
                return False
        if self._save_requested is not None:
            return self._save_requested()
        super().accept()
        return True

    def reject(self):
        """@brief Let an embedded editor's window handle Escape and its unsaved draft."""
        if self._close_requested is not None:
            self._close_requested()
        else:
            super().reject()
