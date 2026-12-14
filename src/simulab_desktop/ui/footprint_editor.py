"""@brief Native footprint editor for an injected component catalog."""

from __future__ import annotations

from dataclasses import replace
from math import hypot
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSplitter,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..core.history import History
from ..footprints import Footprint, Pad, export_kicad_footprint, validate_footprint
from ..footprints.files import (FOOTPRINT_DRAFT_SUFFIX, footprint_revision, load_footprint_draft,
                                load_footprint_snapshot, save_footprint_draft, save_footprint_snapshot)
from ..paths import resource_path
from .editor_grid import EditorGridControls, EditorGridSettings, LengthSpinBox, format_length_mm
from .editor_icons import set_editor_icon
from .footprint_canvas_tools import BODY_OUTLINE
from .footprint_preview import FootprintPreview, footprint_pad_with_bounds
from .footprint_spacing import PadSpacingControls
from .grouped_library import GroupedLibraryComboBox


_PAD_TYPES = {"through_hole": "Through-hole", "smd": "SMD (front)", "mounting_hole": "Mounting hole"}
_PAD_SHAPES = {"circle": "Round", "rect": "Rectangle", "oval": "Oval", "roundrect": "Rounded rectangle"}


class _PrecisionSpinBox(QDoubleSpinBox):
    def textFromValue(self, value):
        """@brief Retain six decimals of precision while omitting trailing zeroes."""
        text = super().textFromValue(value)
        integer, separator, decimals = text.partition(self.locale().decimalPoint())
        decimals = decimals.rstrip(self.locale().zeroDigit())
        return integer + separator + decimals if decimals else integer


def _button(text, name, callback, icon=None):
    button = QPushButton(text)
    button.setObjectName(name)
    button.setAutoDefault(False)
    button.clicked.connect(callback)
    if icon is not None:
        set_editor_icon(button, icon)
    return button


def add_footprint_recovery_action(button, open_recovery):
    """@brief Add an Open Recovery command to the footprint Open button's context menu.
    @param button Existing footprint Open control.
    @param open_recovery Callable that opens the recovery file chooser.
    """
    button.setToolTip("Open a footprint. Right-click to open the recovery folder.")
    menu = QMenu(button)
    menu.addAction("Open Recovery…", open_recovery)
    button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    button.customContextMenuRequested.connect(lambda position: menu.popup(button.mapToGlobal(position)))


def _combo(name, entries=()):
    combo = QComboBox()
    combo.setObjectName(name)
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(5)
    for key, label in entries:
        combo.addItem(label, key)
    return combo


def _measure(name, minimum, maximum, suffix=None):
    if suffix is None:
        control = LengthSpinBox(minimum, maximum)
    else:
        control = _PrecisionSpinBox()
        control.setDecimals(6)
        control.setRange(minimum, maximum)
        control.setSuffix(suffix)
        control.setSingleStep(0.1)
    control.setObjectName(name)
    control.setKeyboardTracking(False)
    control.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    control.setMinimumWidth(80)
    return control


class FootprintEditorPanel(QWidget):
    """@brief Edit physical pads and optional body geometry for a catalog component.
    @param components Component catalog with physical pin definitions and optional footprintEligible flags.
    @param directory Default local directory for native footprint and KiCad file dialogs.
    @param recovery_directory Optional directory for editing snapshots awaiting a first save or repair.
    @param initial_kind Optional kind to select when opening a fresh editor.
    @param compact Stack the top view and scrollable pad controls in a narrow pane.
    @param managed Let the host own source commands and disable a selector left inside the panel.
    @param component_requested Optional host callback for component changes. When supplied, the host lays out the selector.
    @param appearance_requested Optional host callback for the preview appearance controls.
    @param edit_in_kicad_requested Optional host callback for editing the draft in KiCad.
    @param close_requested Optional owning window callback for a Close button.
    @param parent Optional owning Qt widget.
    """

    draft_changed = Signal()

    def __init__(self, components, *, directory, recovery_directory=None, initial_kind=None, compact=False, managed=False,
                 component_requested=None, appearance_requested=None, edit_in_kicad_requested=None,
                 close_requested=None, parent=None):
        super().__init__(parent)
        self.setObjectName("footprintEditorPanel")
        self._components = dict(components)
        self._component_requested = component_requested
        self._pads: list[Pad] = []
        self._path: Path | None = None
        self._revision: str | None = None
        self._updating = False
        self._kind = ""
        self._pin_labels = {}
        self._pad_scroll = None
        self._drawing_save = None
        self.directory = Path(directory)
        self._recovery_directory = Path(recovery_directory) if recovery_directory is not None else self.directory / "drafts"
        self.grid_settings = EditorGridSettings(self, spacing_mm=0.5)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 0 if component_requested is not None else 12, 14, 12)
        layout.addLayout(self._build_identity(compact, managed))

        preview = self._build_preview(compact, appearance_requested, edit_in_kicad_requested)
        pads = self._build_pad_panel(compact)
        self.grid_settings.unit_changed.connect(self._set_display_unit)
        self.grid_settings.spacing_changed.connect(self._apply_grid_spacing)
        self.grid_settings.bind_default_snap(self.snap)
        self.grid_settings.preferences.grid_resolution_changed.connect(self._apply_grid_spacing)
        self._set_display_unit(self.grid_settings.unit)
        self._apply_grid_spacing()
        split = QSplitter(Qt.Orientation.Vertical if compact else Qt.Orientation.Horizontal)
        self._canvas_splitter = split
        self._compact = compact
        self._expanded = not compact
        self._pane_sizes = {}
        split.setChildrenCollapsible(False)
        split.addWidget(preview)
        split.addWidget(pads)
        if compact:
            self.preview.setMinimumHeight(116 if managed else 140)
            split.setSizes([190, 370])
        else:
            split.setSizes([530, 415])
        layout.addWidget(split, 1)

        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setObjectName("muted")
        layout.addWidget(self.message)
        commands = QHBoxLayout()
        if not managed:
            commands.addWidget(_button("New", "newFootprint", self._new, None if compact else "new"))
            open_button = _button("Open…", "openFootprint", self._open, None if compact else "open")
            add_footprint_recovery_action(open_button, lambda: self._open(recovery=True))
            commands.addWidget(open_button)
        self._undo_button = _button("Undo", "undoFootprintEdit", self._undo, None if compact else "undo")
        self._redo_button = _button("Redo", "redoFootprintEdit", self._redo, None if compact else "redo")
        for button, shortcut in ((self._undo_button, QKeySequence.StandardKey.Undo),
                                 (self._redo_button, QKeySequence.StandardKey.Redo)):
            commands.addWidget(button)
            QShortcut(shortcut, self.preview, button.click, context=Qt.ShortcutContext.WidgetShortcut)
            button.setToolTip(f"{button.text()} change ({QKeySequence(shortcut).toString()} on the canvas)")
        if compact and not managed:
            commands.addStretch(1)
            layout.addLayout(commands)
            commands = QHBoxLayout()
        commands.addStretch(1)
        self._write_buttons = (
            _button("Save", "saveFootprint", self._save, None if compact else "save"),
            _button("Save As…", "saveFootprintAs", lambda: self._save(save_as=True), None if compact else "save"),
            _button("Export KiCad…", "exportFootprint", self._export, None if compact else "export"),
        )
        for button in self._write_buttons:
            commands.addWidget(button)
        if close_requested is not None:
            commands.addWidget(_button("Close", "closeFootprint", close_requested, None if compact else "close"))
        layout.addLayout(commands)

        index = self.component.findData(initial_kind)
        kind = self.component.itemData(max(0, index)) or ""
        self._show_document(Footprint("", kind))

    def set_canvas_expanded(self, expanded: bool, *, save=None) -> None:
        """@brief Reflow the same footprint draft and inspector for a wider editor window.
        @param expanded Show the canvas next to its pad controls.
        @param save Optional command for saving the edited geometry to a component assignment.
        """
        self._drawing_save = save
        self._write_buttons[0].setToolTip("Save this footprint and its mapping to the selected component" if save else "")
        if not self._compact or expanded == self._expanded:
            return
        splitter = self._canvas_splitter
        sizes = splitter.sizes()
        if all(sizes):
            self._pane_sizes[self._expanded] = sizes
        self._expanded = expanded
        splitter.setOrientation(Qt.Orientation.Horizontal if expanded else Qt.Orientation.Vertical)
        splitter.setStretchFactor(0, 1 if expanded else 0)
        splitter.setStretchFactor(1, 0 if expanded else 1)
        splitter.setSizes(self._pane_sizes.get(expanded, [680, 350] if expanded else [190, 370]))

    def mark_assignment_saved(self) -> None:
        """@brief Mark the current geometry as saved in the managed library and keep its undo history."""
        self._path = self._revision = None
        self._clean = self.footprint()
        self._autosaved_draft = None
        self._notify("Saved the footprint and its mapping for PCB Design.")
        self.draft_changed.emit()

    def set_components(self, components) -> None:
        """@brief Refresh available component and pin choices while preserving the open draft.
        @param components Latest component definitions supplied by the host.
        """
        self._components = dict(components)
        self._populate_components()
        self._set_pin_choices()
        for row in range(len(self._pads)):
            self._show_row(row)
        self._selected_pad_changed()

    def select_component(self, kind: str) -> bool:
        """@brief Select a catalog component through the normal pin assignment safeguards.
        @param kind Component kind to select.
        @return Whether the component was found and accepted.
        """
        if kind not in self._components:
            return False
        self.component.setCurrentIndex(self.component.findData(kind))
        return self._kind == kind

    def is_footprint_eligible(self, kind: str) -> bool:
        """@brief Determine whether a catalog entry can own physical PCB geometry.
        @param kind Registered component identifier.
        @return True for a PCB-capable entry, including legacy catalogs without an eligibility flag.
        """
        component = self._components.get(kind)
        return component is not None and component.get("footprintEligible", True) is not False

    def physical_pins(self, kind: str) -> tuple[dict, ...]:
        """@brief Read the pin catalog used for physical pad mapping.
        @param kind Registered component identifier.
        @return Pin records for an eligible component with simulation-only virtual pins excluded.
        """
        if not self.is_footprint_eligible(kind):
            return ()
        return tuple(pin for pin in self._components[kind].get("pins", ())
                     if not str(pin.get("electricalType", "")).startswith("virtual-"))

    def show_document(self, document: Footprint, path: Path | None = None, *, notice: str = "", revision=None,
                      recovered=False) -> None:
        """@brief Display a source resolved by the host after it checks the current draft.
        @param document Footprint and logical pin mapping to show.
        @param path Optional writable destination for the ordinary Save command.
        @param notice Optional status line describing the newly loaded document.
        @param revision Expected file digest from a verified source snapshot.
        @param recovered Whether the document needs a first normal Save after recovery.
        """
        if path is not None and revision is None:
            try:
                stored, stored_revision = load_footprint_snapshot(path)
                if stored == document:
                    revision = stored_revision
            except (OSError, ValueError):
                pass
        self._show_document(document, path, revision=revision, recovered=recovered)
        self._notify(notice)

    def has_unsaved_changes(self) -> bool:
        """@brief Report whether the current native geometry or mapping has changed."""
        return self.footprint() != self._clean

    def autosave(self) -> str | None:
        """@brief Save current geometry without opening dialogs or confirming a PCB assignment.
        @return An error message when the regular file required recovery or the draft could not be stored.
        """
        document = self.footprint()
        if document == self._clean or document == self._autosaved_draft or not self.is_footprint_eligible(self._kind):
            return None
        reason = ""
        if self._can_autosave_in_place():
            try:
                self._store_document(self._path, document, self._revision)
            except (OSError, ValueError) as error:
                reason = str(error)
            else:
                self._notify(f"Autosaved {self._path.name}.")
                return None
        try:
            save_footprint_draft(self._recovery_path, document)
        except (OSError, ValueError) as error:
            return str(error)
        self._autosaved_draft = document
        self._notify(f"Footprint recovery saved to {self._recovery_path}.")
        return reason or None

    def _can_autosave_in_place(self):
        if self._path is None:
            return False
        source = self._path.resolve()
        managed = (resource_path("pcb-footprints"), self.directory / "model-footprints", self.directory / "kicad-libraries")
        return not any(source.is_relative_to(folder.resolve()) for folder in managed)

    def focus_editor(self) -> None:
        """@brief Focus the component selector when the host opens this pane."""
        self.component.setFocus()

    def _build_identity(self, compact, managed):
        form = QGridLayout()
        form.setColumnStretch(1, 3)
        form.setColumnStretch(3, 2)
        self.component = GroupedLibraryComboBox(self)
        self.component.setObjectName("footprintComponent")
        self.component.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.component.setMinimumContentsLength(5)
        self._populate_components()
        self.name = QLineEdit()
        self.name.setObjectName("footprintName")
        self.name.setAccessibleName("Footprint name")
        self.name.setPlaceholderText("Package or part name")
        self.name.setMaxLength(80)
        self.description = QLineEdit()
        self.description.setObjectName("footprintDescription")
        self.description.setPlaceholderText("Optional")
        self.description.setMaxLength(500)
        fields = () if self._component_requested is not None else (
            (0, 0, "Part" if compact else "Component", self.component, 3 if managed else 2),
        )
        for row, column, label, control, span in (*fields,
            (1, 0, "Name" if compact else "Footprint name", self.name, 1),
            (1, 2, "Description", self.description, 1),
        ):
            caption = QLabel(label)
            caption.setBuddy(control)
            form.addWidget(caption, row, column)
            form.addWidget(control, row, column + 1, 1, span)
        if managed and self._component_requested is None:
            self.component.setEnabled(False)
            self.component.setToolTip("Choose a component in the left editor.")
        elif self._component_requested is None:
            search = _button("Search", "searchFootprintComponents", self.component.showPopup)
            search.setToolTip("Search components by name, category, or ID.")
            form.addWidget(search, 0, 3)
        self.component.currentIndexChanged.connect(self._on_component_change)
        self.name.textChanged.connect(self._document_edited)
        self.description.textChanged.connect(self._document_edited)
        return form

    def _populate_components(self):
        ordered = sorted(self._components.items(), key=lambda pair: (
            pair[1]["category"].casefold(), pair[1]["name"].casefold(), pair[0],
        ))
        with QSignalBlocker(self.component):
            self.component.clear()
            for kind, component in ordered:
                self.component.add_grouped_item(component["name"], kind, component["category"])
            if self._kind and self._kind not in self._components:
                self.component.addItem(f"{self._kind} (unavailable)", self._kind)
            self.component.setCurrentIndex(self.component.findData(self._kind))

    def _build_preview(self, compact, appearance_requested, edit_in_kicad_requested):
        pane = QWidget()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 6, 0)
        title = QHBoxLayout()
        title.addWidget(QLabel("Top view"))
        title.addStretch(1)
        self.preview = FootprintPreview(preferences=self.grid_settings.preferences)
        self.preview.pad_selected.connect(self._select_pad)
        self.preview.geometry_changed.connect(self._edit_canvas_geometry)
        fit = _button("Fit", "fitFootprintView", self.preview.fit_view, "fit")
        fit.setToolTip("Fit the footprint to the view. Wheel zooms. Middle-drag pans.")
        title.addWidget(fit)
        if appearance_requested is not None:
            title.addWidget(_button("Appearance…", "footprintPreviewAppearance", appearance_requested, "appearance"))
        if edit_in_kicad_requested is not None:
            self.kicad_edit_button = _button("KiCad Edit…", "editNativeFootprintInKiCad", edit_in_kicad_requested, "external-edit")
            self.kicad_edit_button.setToolTip("Edit a KiCad copy of this footprint draft and import the saved result.")
            title.addWidget(self.kicad_edit_button)
        layout.addLayout(title)
        grid = QHBoxLayout()
        self.grid_controls = EditorGridControls(self.grid_settings, "footprint", pane)
        grid.addWidget(self.grid_controls)
        self.snap = QCheckBox("Snap")
        self.snap.setObjectName("footprintSnap")
        self.snap.setToolTip("Snap pad moves and resize handles to the current grid.")
        self.snap.toggled.connect(self._apply_grid_spacing)
        grid.addWidget(self.snap)
        grid.addStretch(1)
        layout.addLayout(grid)
        layout.addWidget(self.preview, 1)
        if not compact:
            layout.addWidget(self._build_body_outline(compact))
        return pane

    def _apply_grid_spacing(self):
        spacing = self.grid_settings.snap_spacing_mm
        self.preview.set_grid_spacing(spacing)
        self.preview.set_snap_spacing(spacing if self.snap.isChecked() else 0.0)

    def _set_display_unit(self, unit):
        for control in (*self._geometry.values(), self.body_width, self.body_height, self.body_line_width):
            control.set_unit(unit)
        self.spacing.set_unit(unit)
        self.preview.set_display_unit(unit)
        if self.pad_selector is not None:
            for row, pad in enumerate(self._pads):
                if pad.kind == "mounting_hole":
                    self._show_row(row)

    def _build_body_outline(self, compact):
        body = QGroupBox("Body outline")
        body.setToolTip("The optional rectangle is centered on the origin. Set both dimensions to zero to omit it.")
        dimensions = QGridLayout(body)
        self.body_width = _measure("footprintBodyWidth", 0, 1000)
        self.body_height = _measure("footprintBodyHeight", 0, 1000)
        self.body_line_width = _measure("footprintBodyLineWidth", 0.01, 5)
        self.body_line_width.setToolTip("Fabrication outline stroke width exported to KiCad.")
        for index, (label, widget) in enumerate((
            ("Width", self.body_width), ("Height", self.body_height), ("Stroke", self.body_line_width),
        )):
            caption = QLabel(label)
            caption.setBuddy(widget)
            widget.setAccessibleName(f"Body outline {label.lower()}")
            if compact:
                widget.setMinimumWidth(56)
                dimensions.addWidget(caption, 0, index)
                dimensions.addWidget(widget, 1, index)
                dimensions.setColumnStretch(index, 1)
            else:
                dimensions.addWidget(caption, 0, index * 2)
                dimensions.addWidget(widget, 0, index * 2 + 1)
                dimensions.setColumnStretch(index * 2 + 1, 1)
            widget.value_mm_changed.connect(self._document_edited)
        return body

    def _build_pad_panel(self, compact):
        pane = QWidget()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(6, 0, 0, 0)
        buttons = QHBoxLayout()
        self.pad_selector = None
        self.table = None
        if compact:
            self.pad_selector = _combo("footprintPadSelection")
            self.pad_selector.setMinimumContentsLength(4)
            self.pad_selector.setAccessibleName("Selected pad")
            self.pad_selector.setPlaceholderText("No pads")
            self.pad_selector.currentIndexChanged.connect(self._selected_pad_changed)
            caption = QLabel("Pad")
            caption.setBuddy(self.pad_selector)
            buttons.addWidget(caption)
            buttons.addWidget(self.pad_selector, 1)
            self.edit_pad = _button("Settings", "editFootprintPad", self._focus_pad_properties)
            buttons.addWidget(self.edit_pad)
            outline = _button("Outline", "editFootprintOutline", self._focus_body_outline)
            outline.setToolTip("Show the body outline dimensions and fabrication stroke width.")
            buttons.addWidget(outline)
            layout.addLayout(buttons)
            buttons = QHBoxLayout()
        else:
            buttons.addWidget(QLabel("Pads"))
            buttons.addStretch(1)
            self.edit_pad = _button("Pad Settings", "editFootprintPad", self._focus_pad_properties)
            buttons.addWidget(self.edit_pad)
        self.add_pad = _button("Add Pad", "addFootprintPad", self._add_pad)
        self.add_pad.setToolTip("Add a pad with example dimensions. Use the part datasheet for final dimensions.")
        self.edit_pad.setToolTip("Show the selected pad's type, dimensions, and spacing controls.")
        self.duplicate_pad = _button("Duplicate", "duplicateFootprintPad", self._duplicate_pad)
        self.duplicate_pad.setToolTip("Copy the selected pad's geometry with a new number and no pin assignment.")
        self.remove_pad = _button("Remove", "removeFootprintPad", self._remove_pad)
        buttons.addWidget(self.add_pad)
        buttons.addWidget(self.duplicate_pad)
        buttons.addWidget(self.remove_pad)
        if compact:
            buttons.addStretch(1)
        layout.addLayout(buttons)

        if not compact:
            self.table = QTableWidget(0, 3)
            self.table.setObjectName("footprintPadTable")
            self.table.setHorizontalHeaderLabels(["Pad", "Type", "Simulator pin"])
            self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
            self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
            self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            self.table.verticalHeader().hide()
            self.table.horizontalHeader().setStretchLastSection(True)
            self.table.setColumnWidth(0, 54)
            self.table.setColumnWidth(1, 106)
            self.table.setMinimumHeight(95)
            self.table.currentCellChanged.connect(self._selected_pad_changed)
            self.table.cellDoubleClicked.connect(self._focus_pad_properties)
            layout.addWidget(self.table, 1)
        inspector = layout
        if compact:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setMinimumHeight(100)
            contents = QWidget()
            inspector = QVBoxLayout(contents)
            inspector.setContentsMargins(0, 0, 0, 0)
            scroll.setWidget(contents)
            self._pad_scroll = scroll
            layout.addWidget(scroll, 1)
        inspector.addWidget(self._build_pad_properties())
        self.spacing = PadSpacingControls("footprintPad")
        self.spacing.move_requested.connect(self._edit_pad)
        inspector.addWidget(self.spacing)
        self.mapping_status = QLabel()
        self.mapping_status.setObjectName("footprintMappingStatus")
        self.mapping_status.setWordWrap(True)
        inspector.addWidget(self.mapping_status)
        if compact:
            self._outline = self._build_body_outline(compact)
            inspector.addWidget(self._outline)
            inspector.addStretch(1)
        return pane

    def _focus_pad_properties(self, *_args):
        if self._current_pad_row() < 0:
            return
        self._focus_control(self.pad_kind)

    def _focus_body_outline(self):
        self._focus_control(self.body_width)

    def _focus_control(self, control):
        control.setFocus()
        if self._pad_scroll is not None:
            first_row = control.mapTo(self._pad_scroll.widget(), control.rect().topLeft())
            self._pad_scroll.verticalScrollBar().setValue(first_row.y())

    def _build_pad_properties(self):
        self.properties = QGroupBox("Selected pad")
        grid = QGridLayout(self.properties)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        self.pad_number = QLineEdit()
        self.pad_number.setObjectName("footprintPadNumber")
        self.pad_number.setMaxLength(32)
        self.pad_kind = _combo("footprintPadType", _PAD_TYPES.items())
        self.pad_shape = _combo("footprintPadShape", _PAD_SHAPES.items())
        self.pad_pin = _combo("footprintPadPin")
        self.pad_x = _measure("footprintPadX", -1000, 1000)
        self.pad_y = _measure("footprintPadY", -1000, 1000)
        self.pad_width = _measure("footprintPadWidth", 0.000001, 1000)
        self.pad_height = _measure("footprintPadHeight", 0.000001, 1000)
        self.pad_drill = _measure("footprintPadDrill", 0, 1000)
        self.pad_width.setToolTip("Outer copper dimension in the selected shape.")
        self.pad_drill.setToolTip("Diameter of the drilled hole.")
        self.pad_rotation = _measure("footprintPadRotation", -360, 360, "°")
        self.pad_corner_ratio = _measure("footprintPadCornerRatio", 0.001, 0.5, "")
        self.pad_corner_ratio.setSingleStep(0.01)
        self.pad_corner_ratio.setToolTip("Corner radius as a fraction of the smaller pad dimension.")
        self._geometry = {
            "x": self.pad_x, "y": self.pad_y, "width": self.pad_width,
            "height": self.pad_height, "drill": self.pad_drill,
        }
        self._pad_captions = {}
        for row, column, label, widget, span in (
            (0, 0, "Type", self.pad_kind, 1), (0, 2, "Shape", self.pad_shape, 1),
            (1, 0, "Width", self.pad_width, 1), (1, 2, "Height", self.pad_height, 1),
            (2, 0, "Drill diameter", self.pad_drill, 1), (2, 2, "Angle", self.pad_rotation, 1),
            (3, 0, "X", self.pad_x, 1), (3, 2, "Y", self.pad_y, 1),
            (4, 0, "Number", self.pad_number, 1), (5, 0, "Pin", self.pad_pin, 3),
            (6, 0, "Corner ratio", self.pad_corner_ratio, 1),
        ):
            caption = QLabel(label)
            caption.setBuddy(widget)
            self._pad_captions[widget] = caption
            widget.setAccessibleName(label)
            grid.addWidget(caption, row, column)
            grid.addWidget(widget, row, column + 1, 1, span)
        self.pad_number.textChanged.connect(lambda value: self._edit_pad("number", value))
        for field, combo in (("kind", self.pad_kind), ("shape", self.pad_shape), ("pin_id", self.pad_pin)):
            combo.currentIndexChanged.connect(lambda _index, key=field, control=combo: self._edit_pad(key, control.currentData()))
        for field, control in self._geometry.items():
            control.value_mm_changed.connect(lambda value, key=field: self._edit_pad(key, value))
        self.pad_rotation.valueChanged.connect(lambda value: self._edit_pad("rotation", value))
        self.pad_corner_ratio.valueChanged.connect(lambda value: self._edit_pad("corner_ratio", value))
        return self.properties

    def footprint(self) -> Footprint:
        """@brief Read a detached snapshot of the draft including current pin assignments."""
        return Footprint(
            self.name.text().strip(), self._kind, tuple(self._pads), self.description.text().strip(),
            self.body_width.value_mm(), self.body_height.value_mm(), body_line_width=self.body_line_width.value_mm(),
        )

    def _show_document(self, footprint: Footprint, path: Path | None = None, *, revision=None, recovered=False):
        self._path = path
        self._revision = revision
        self._recovery_path = self._recovery_directory / f"footprint-{uuid4().hex}{FOOTPRINT_DRAFT_SUFFIX}"
        self._autosaved_draft = footprint if recovered else None
        self.preview.clear_selection()
        self.preview.fit_view()
        self._load_draft(footprint, 0)
        current = self.footprint()
        self._clean = None if recovered else current
        self._history = History(current)
        self._refresh_history()
        if self._pad_scroll is not None:
            self._pad_scroll.verticalScrollBar().setValue(0)
        self._notify()

    def _load_draft(self, footprint: Footprint, row: int):
        self._updating = True
        try:
            self._kind = footprint.component_kind
            self.component.setCurrentIndex(self.component.findData(self._kind))
            self.name.setText(footprint.name)
            self.description.setText(footprint.description)
            self.body_width.set_value_mm(footprint.body_width)
            self.body_height.set_value_mm(footprint.body_height)
            self.body_line_width.set_value_mm(footprint.body_line_width)
            self._pads = list(footprint.pads)
            self._set_pin_choices()
            if self.pad_selector is not None:
                self.pad_selector.clear()
            else:
                self.table.setRowCount(len(self._pads))
            for index in range(len(self._pads)):
                self._show_row(index)
            self._select_pad(min(row, len(self._pads) - 1))
        finally:
            self._updating = False
        self._selected_pad_changed()

    def _set_pin_choices(self):
        eligible = self.is_footprint_eligible(self._kind)
        self._pin_labels = {}
        for pin in self.physical_pins(self._kind):
            pin_id = pin["id"]
            label = pin.get("displayLabel") or pin.get("label") or pin_id
            self._pin_labels[pin_id] = f"{label} ({pin_id})" if label != pin_id else pin_id
        with QSignalBlocker(self.pad_pin):
            self.pad_pin.clear()
            self.pad_pin.addItem("Unassigned", "")
            for pin_id, text in self._pin_labels.items():
                self.pad_pin.addItem(text, pin_id)
            for pin_id in self._unavailable_pins():
                self.pad_pin.addItem(f"{pin_id} (unavailable)", pin_id)
                self.pad_pin.model().item(self.pad_pin.count() - 1).setEnabled(False)
        self.add_pad.setEnabled(eligible)
        for button in self._write_buttons:
            button.setEnabled(eligible)

    def _unavailable_pins(self):
        return sorted({pad.pin_id for pad in self._pads if pad.pin_id and pad.pin_id not in self._pin_labels})

    def _on_component_change(self):
        if self._updating:
            return
        kind = self.component.currentData() or ""
        if kind == self._kind:
            return
        if self._component_requested is not None:
            with QSignalBlocker(self.component):
                self.component.setCurrentIndex(self.component.findData(self._kind))
            self._component_requested(kind)
            return
        if any(pad.pin_id for pad in self._pads):
            action = QMessageBox.question(
                self, "Change footprint component",
                "Switching components clears the current pin assignments. Keep the pad geometry and switch?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if action != QMessageBox.StandardButton.Yes:
                with QSignalBlocker(self.component):
                    self.component.setCurrentIndex(self.component.findData(self._kind))
                return
            self._pads = [replace(pad, pin_id="") for pad in self._pads]
        self._kind = kind
        self._set_pin_choices()
        for row in range(len(self._pads)):
            self._show_row(row)
        self._selected_pad_changed()
        self._document_edited()

    def _show_row(self, row):
        pad = self._pads[row]
        if self.pad_selector is not None:
            label = pad.number or "Unnumbered pad"
            if pad.kind == "mounting_hole":
                unit = self.grid_settings.unit
                x, y = (format_length_mm(value, unit, decimals=3) for value in (pad.x, pad.y))
                label = f"Hole ({x}, {y} {unit})"
            if row == self.pad_selector.count():
                self.pad_selector.addItem(label)
            else:
                self.pad_selector.setItemText(row, label)
            return
        pin_label = self._pin_labels.get(pad.pin_id, f"{pad.pin_id} (unavailable)" if pad.pin_id else "—")
        cells = (pad.number or "—", _PAD_TYPES[pad.kind], pin_label)
        for column, text in enumerate(cells):
            item = self.table.item(row, column)
            if item is None:
                self.table.setItem(row, column, QTableWidgetItem(text))
            else:
                item.setText(text)

    def _current_pad_row(self):
        return self.pad_selector.currentIndex() if self.pad_selector is not None else self.table.currentRow()

    def _select_pad(self, row):
        if self.pad_selector is not None:
            self.pad_selector.setCurrentIndex(row)
        else:
            self.table.setCurrentCell(row, 0 if row >= 0 else -1)
            if row >= 0:
                self.table.scrollToItem(self.table.item(row, 0))

    def _selected_pad_changed(self):
        if not self._updating:
            self._show_pad_properties()
            self._refresh()

    def _show_pad_properties(self):
        row = self._current_pad_row()
        selected = 0 <= row < len(self._pads)
        self.properties.setEnabled(selected)
        self.edit_pad.setEnabled(selected)
        self.duplicate_pad.setEnabled(selected)
        self.remove_pad.setEnabled(selected)
        pad = self._pads[row] if selected else Pad()
        self._updating = True
        try:
            self.pad_number.setText(pad.number)
            self.pad_kind.setCurrentIndex(self.pad_kind.findData(pad.kind))
            self.pad_shape.setCurrentIndex(self.pad_shape.findData(pad.shape))
            self.pad_pin.setCurrentIndex(self.pad_pin.findData(pad.pin_id))
            for field, control in self._geometry.items():
                control.set_value_mm(getattr(pad, field))
            self.pad_rotation.setValue(pad.rotation)
            self.pad_corner_ratio.setValue(pad.corner_ratio)
            self._enable_pad_properties(pad)
        finally:
            self._updating = False

    def _enable_pad_properties(self, pad: Pad):
        has_copper = pad.kind != "mounting_hole"
        round_pad = pad.shape == "circle"
        for control in (self.pad_number, self.pad_pin, self.pad_shape, self.pad_width):
            control.setEnabled(has_copper)
        self.pad_height.setEnabled(has_copper and not round_pad)
        self.pad_rotation.setEnabled(has_copper and not round_pad)
        self.pad_drill.setEnabled(pad.kind != "smd")
        for control, label, visible in (
            (self.pad_width, "Diameter" if round_pad else "Width", has_copper),
            (self.pad_height, "Height", has_copper and not round_pad),
            (self.pad_drill, "Hole diameter" if not has_copper else "Drill diameter", pad.kind != "smd"),
            (self.pad_corner_ratio, "Corner ratio", has_copper and pad.shape == "roundrect"),
        ):
            caption = self._pad_captions[control]
            caption.setText(label)
            caption.setVisible(visible)
            control.setAccessibleName(label)
            control.setVisible(visible)

    def _next_pad_number(self):
        used = {pad.number for pad in self._pads}
        return next(str(index) for index in range(1, len(used) + 2) if str(index) not in used)

    def _next_pad_position(self, pad: Pad):
        if not self._pads:
            return 0, 0
        extents = [
            (pad, pad.width / 2 if pad.shape == "circle" else hypot(pad.width, pad.height) / 2)
            for pad in self._pads
        ]
        margin = (pad.width / 2 if pad.shape == "circle" else hypot(pad.width, pad.height) / 2) + 0.5
        options = (
            (max(pad.x + radius for pad, radius in extents) + margin, 0),
            (min(pad.x - radius for pad, radius in extents) - margin, 0),
            (0, max(pad.y + radius for pad, radius in extents) + margin),
            (0, min(pad.y - radius for pad, radius in extents) - margin),
        )
        return next(((round(x, 6), round(y, 6)) for x, y in options if abs(x) <= 1000 and abs(y) <= 1000), None)

    def _add_pad(self):
        self._append_pad(Pad(number=self._next_pad_number()))

    def _duplicate_pad(self):
        row = self._current_pad_row()
        if row >= 0:
            pad = self._pads[row]
            number = "" if pad.kind == "mounting_hole" else self._next_pad_number()
            self._append_pad(replace(pad, number=number, pin_id=""))

    def _append_pad(self, pad: Pad):
        if not self.is_footprint_eligible(self._kind):
            return
        position = self._next_pad_position(pad)
        if position is None:
            self._notify("Move the existing pads closer to the origin before adding a new pad.")
            return
        x, y = position
        row = len(self._pads)
        self._pads.append(replace(pad, x=x, y=y))
        if self.table is not None:
            self.table.insertRow(row)
        self._show_row(row)
        self._select_pad(row)
        self.preview.fit_view()
        self._document_edited()

    def _remove_pad(self):
        row = self._current_pad_row()
        if row < 0:
            return
        self.preview.clear_selection()
        self._pads.pop(row)
        if self.pad_selector is not None:
            self.pad_selector.removeItem(row)
        else:
            self.table.removeRow(row)
        self._selected_pad_changed()
        self._document_edited()

    def _edit_canvas_geometry(self, changed):
        for row, box in changed.items():
            if row == BODY_OUTLINE:
                self.body_width.set_value_mm(box.width)
                self.body_height.set_value_mm(box.height)
            else:
                self._pads[row] = footprint_pad_with_bounds(self._pads[row], box)
                self._show_row(row)
        self._show_pad_properties()
        self._document_edited()

    def _edit_pad(self, field, value):
        row = self._current_pad_row()
        if self._updating or row < 0:
            return
        pad = self._pads[row]
        updated = replace(pad, **{field: value})
        if field == "kind":
            updated = self._change_pad_type(updated)
        elif pad.kind == "mounting_hole" and field == "drill":
            updated = replace(updated, width=value, height=value)
        elif updated.shape == "circle" and field in ("shape", "width"):
            updated = replace(updated, height=updated.width)
        self._pads[row] = updated
        if field in ("kind", "shape"):
            self._show_pad_properties()
        else:
            self._update_mirrored_dimensions(updated)
        self._show_row(row)
        self._document_edited()

    def _change_pad_type(self, pad: Pad):
        if pad.kind == "mounting_hole":
            size = pad.drill or min(pad.width, pad.height)
            return replace(pad, number="", pin_id="", shape="circle", width=size, height=size, drill=size, rotation=0)
        number = pad.number or self._next_pad_number()
        drill = 0 if pad.kind == "smd" else min(0.9, pad.width / 2, pad.height / 2)
        return replace(pad, number=number, drill=round(drill, 6))

    def _update_mirrored_dimensions(self, pad: Pad):
        if pad.shape == "circle":
            with QSignalBlocker(self.pad_height):
                self.pad_height.set_value_mm(pad.height)
        if pad.kind == "mounting_hole":
            with QSignalBlocker(self.pad_width):
                self.pad_width.set_value_mm(pad.width)

    def _document_edited(self):
        if not self._updating:
            self._history.commit(self.footprint())
            self._refresh_history()
            self._refresh()
            self._notify()
            self.draft_changed.emit()

    def _undo(self):
        self._restore_history(self._history.undo())

    def _redo(self):
        self._restore_history(self._history.redo())

    def _restore_history(self, document):
        if document is not None:
            self._load_draft(document, self._current_pad_row())
            self._refresh_history()
            self._notify()
            self.draft_changed.emit()

    def _refresh_history(self):
        self._undo_button.setEnabled(self._history.can_undo)
        self._redo_button.setEnabled(self._history.can_redo)

    def _refresh(self):
        row = self._current_pad_row()
        self.preview.set_footprint(self.footprint(), row)
        self.spacing.set_pads(dict(enumerate(self._pads)), row)
        assigned = {pad.pin_id for pad in self._pads if pad.pin_id in self._pin_labels}
        missing = [label for pin, label in self._pin_labels.items() if pin not in assigned]
        unavailable = self._unavailable_pins()
        summary = f"{len(assigned)} of {len(self._pin_labels)} simulator pins mapped"
        details = []
        for label, pins in (("Unmapped", missing), ("Unavailable", unavailable)):
            if pins:
                remainder = f" +{len(pins) - 3} more" if len(pins) > 3 else ""
                summary += f" · {label}: {', '.join(pins[:3])}{remainder}"
                details.append(f"{label}: {', '.join(pins)}")
        self.mapping_status.setText(summary)
        self.mapping_status.setToolTip("\n".join(details))

    def _notify(self, message=""):
        self.message.setText(message)
        self.message.setVisible(bool(message))

    def confirm_leave(self, *, discard: bool = False) -> bool:
        """@brief Prompt to save or discard any edits before replacing or closing the draft.
        @param discard Restore the last clean geometry when the host keeps this editor alive.
        @return Whether the host can continue closing or replacing the draft.
        """
        if not self.has_unsaved_changes():
            return True
        choice = QMessageBox.question(
            self, "Unsaved footprint", "Save changes to the current footprint?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if choice == QMessageBox.StandardButton.Discard:
            if discard:
                clean = self._clean if self._clean is not None else Footprint("", self._kind)
                self._show_document(clean, self._path, revision=self._revision)
            return True
        return choice == QMessageBox.StandardButton.Save and self._save()

    def _new(self):
        if self.confirm_leave():
            self._show_document(Footprint("", self._kind))

    def _open(self, *, recovery=False):
        if not self.confirm_leave():
            return
        directory = self._recovery_directory if recovery else self.directory
        path, _ = QFileDialog.getOpenFileName(self, "Open Footprint", str(directory), "SimuLab footprint (*.json)")
        if not path:
            return
        try:
            recovered = path.casefold().endswith(FOOTPRINT_DRAFT_SUFFIX)
            document, revision = (load_footprint_draft(path), None) if recovered else load_footprint_snapshot(path)
            if document.component_kind not in self._components:
                raise ValueError(f"Component '{document.component_kind}' is unavailable in the current catalog.")
            if not self.is_footprint_eligible(document.component_kind):
                raise ValueError(f"Component '{document.component_kind}' has no physical PCB footprint.")
            pins = [pin["id"] for pin in self.physical_pins(document.component_kind)]
            if not recovered:
                self._require_valid(document, pins)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Footprint could not be opened", str(error))
            return
        self._show_document(document, None if recovered else Path(path), revision=revision, recovered=recovered)
        self._notify("Recovered footprint draft. Use Save to give it a destination." if recovered else f"Opened {Path(path).name}")

    def _require_valid(self, document, pins):
        errors = validate_footprint(document, pins)
        if errors:
            raise ValueError("\n".join(errors[:8]))

    def _store_document(self, path, document, revision):
        self._revision = save_footprint_snapshot(path, document, self._pin_labels, expected_revision=revision)
        self._path, self._clean, self._autosaved_draft = path, document, None

    def _write(self, *, export: bool, save_as: bool = False) -> bool:
        if not self.is_footprint_eligible(self._kind):
            self._notify("This component has no physical PCB footprint.")
            return False
        document = self.footprint()
        extension = ".kicad_mod" if export else ".simulab-footprint.json"
        path = self._path
        format_name = "KiCad footprint (*.kicad_mod)" if export else "SimuLab footprint (*.json)"
        title = "Export KiCad Footprint" if export else "Save Footprint"
        try:
            self._require_valid(document, self._pin_labels)
            if export or save_as or path is None:
                filename, _ = QFileDialog.getSaveFileName(
                    self, title, str(self.directory / (document.name + extension)), format_name,
                )
                if not filename:
                    return False
                path = Path(filename)
                if not filename.casefold().endswith(".kicad_mod" if export else ".json"):
                    # QFileDialog normally adds the selected suffix; recheck overwrite if a backend does not.
                    path = path.with_name(path.name + extension)
                    if path.exists() and QMessageBox.question(
                        self, title, f"Replace {path.name}?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                        QMessageBox.StandardButton.Cancel,
                    ) != QMessageBox.StandardButton.Yes:
                        return False
            if export:
                export_kicad_footprint(path, document, self._pin_labels)
            else:
                revision = (self._revision if self._path is not None and path.resolve() == self._path.resolve()
                            else footprint_revision(path))
                self._store_document(path, document, revision)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, f"{title} failed", str(error))
            return False
        self._notify(f"{'Exported' if export else 'Saved'} {path.name}")
        return True

    def _save(self, save_as=False):
        if not save_as and self._drawing_save is not None:
            return self._drawing_save()
        return self._write(export=False, save_as=save_as)

    def _export(self):
        self._write(export=True)


class FootprintEditor(QDialog):
    """@brief Host the footprint editor as a standalone modeless window.
    @param components Mapping of component kinds to their physical pin definitions.
    @param directory Default directory for file dialogs.
    @param initial_kind Optional initial catalog selection.
    @param parent Optional owning window.
    """

    def __init__(self, components, *, directory, recovery_directory=None, initial_kind=None, parent=None):
        super().__init__(parent)
        self.setObjectName("footprintEditor")
        self.setWindowTitle("Footprint Editor")
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.resize(1000, 690)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.panel = FootprintEditorPanel(components, directory=directory, recovery_directory=recovery_directory,
                                          initial_kind=initial_kind,
                                          close_requested=self.close, parent=self)
        layout.addWidget(self.panel)

    def footprint(self) -> Footprint:
        """@brief Return the standalone editor's current footprint draft."""
        return self.panel.footprint()

    def autosave(self) -> str | None:
        """@brief Save the current standalone document using the shared editor policy."""
        return self.panel.autosave()

    def reject(self):
        """@brief Route Escape and external reject through the unsaved-draft check."""
        self.close()

    def closeEvent(self, event):
        """@brief Allow the owning window to cancel closing while the draft has unsaved edits."""
        if self.isVisible() and not self.panel.confirm_leave():
            event.ignore()
            return
        event.accept()
        super().reject()
