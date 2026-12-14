"""@brief Native design workspace for reusable components backed by built-in simulation models."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
import re

from PySide6.QtCore import QLocale, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QDoubleValidator
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDialog, QDoubleSpinBox, QFormLayout,
    QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog,
    QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSplitter,
    QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..components import (PIN_SIDES, SYMBOL_ARTWORK_MAX, SYMBOL_DIMENSION_MAX, SYMBOL_DIMENSION_MIN, SYMBOL_UNITS_PER_MM,
                          ComponentDesign, PinDesign,
                          component_definition, editable_model_properties, make_component_design)
from ..components.artwork import SYMBOL_STROKE_MAX
from ..components.design import DEFAULT_SYMBOL_OUTLINE, component_kind_from_name
from ..components.kicad_import import bind_kicad_model, kicad_symbol_design
from ..core.capacitors import CERAMIC_104_KIND
from ..core.designators import designator_prefix
from ..core.physics_parameters import LED_DEFAULTS, parameter_bounds, parameter_presentation
from ..core.schematic_geometry import LEAD_LENGTH_MAX, LEAD_LENGTH_MIN, symbol_body_height
from ..core.schematic_style import SCHEMATIC_STROKE_WIDTH
from ..core.variants import catalog_category
from .component_symbol_view import ComponentSymbolView
from .component_symbols import STOCK_RESISTOR_KINDS, compact_resistor_artwork, enlarge_inline_artwork, schematic_layout
from .editor_grid import EditorGridControls, EditorGridSettings, LengthSpinBox
from .editor_icons import set_editor_icon
from .grouped_library import GroupedLibraryComboBox
from .led_symbol_artwork import (COMPACT_LED_HEIGHT, COMPACT_LED_WIDTH, COMPACT_LED_WIRE_Y, SINGLE_LED_KINDS,
                                 compact_led_artwork)


_KICAD_DRAFT_ENTRY = "__kicad_symbol_draft__"


def _named(widget, name):
    widget.setObjectName(name)
    return widget


def _button(text, name, callback, *, icon=None, icon_only=False):
    button = _named(QPushButton(text), name)
    button.setAutoDefault(False)
    button.clicked.connect(callback)
    if icon:
        set_editor_icon(button, icon)
    if icon_only:
        button.setAccessibleName(text)
        button.setToolTip(text)
        button.setText("")
    return button


class _ComponentPreview(ComponentSymbolView):
    """@brief Adapt component editor drafts to the shared symbol view."""

    def __init__(self, grid_settings):
        super().__init__(preferences=grid_settings.preferences)
        self.setObjectName("componentDesignPreview")
        self.setMinimumSize(260, 180)

    def display(self, design, definition):
        self.set_component(_preview_component(design), definition)

    def display_catalog(self, kind, definition):
        """@brief Render the registered symbol and pin metadata without translating them to a draft."""
        self.set_component({"id": "preview", "kind": kind, "label": definition["name"],
                            "properties": definition["defaultProperties"], "rotation": 0}, definition)

def _preview_component(design):
    return {
        "id": "preview", "kind": design.kind, "label": design.name,
        "properties": design.properties, "rotation": 0,
    }


def _schematic_length(field):
    return round(field.value_mm() * SYMBOL_UNITS_PER_MM, 8)


def _symbol_drawing_fields(draft, drawing, original_height, editable_lens):
    """@brief Resolve the component fields owned by the detached symbol editor.
    @param draft Component draft captured when the drawing was opened.
    @param drawing Current artwork, frame and terminal presentation.
    @param original_height Effective height of the unedited frame.
    @param editable_lens Temporary LED geometry used to make the native lens editable.
    @return Drawing fields ready to compare with the latest saved state.
    """
    artwork, body = drawing.artwork, drawing.body_style
    replace_model_glyph = draft.replace_model_glyph or bool(editable_lens)
    if body["shape"] != "none" and editable_lens and artwork[:len(editable_lens)] == editable_lens:
        artwork = artwork[len(editable_lens):]
        replace_model_glyph = False
    width, height = draft.width, draft.height
    if drawing.frame_size is not None:
        width, frame_height = drawing.frame_size
        if frame_height != original_height:
            height = frame_height
    lengths, positions = drawing.pin_lengths, drawing.pin_positions
    labels, appearances = drawing.pin_labels, drawing.pin_appearance
    pins = tuple(replace(pin, lead_length=lengths.get(pin.pin_id), drawn_position=positions.get(pin.pin_id),
                         label=labels.get(pin.pin_id, pin.label), appearance=appearances.get(pin.pin_id))
                 for pin in (*draft.pins, *drawing.added_pins))
    return {"artwork": artwork, "width": width, "height": height, "pins": pins, "shape": body["shape"],
            "body_bounds": drawing.body_bounds, "body_pin_layout": body["bodyPinLayout"],
            "drawing_origin": drawing.drawing_origin, "replace_model_glyph": replace_model_glyph,
            "body_color": body["bodyColor"], "body_outline_color": body["bodyOutlineColor"],
            "outline_width": body["outlineWidth"]}


class ComponentEditorPanel(QWidget):
    """@brief Author and save local component designs inside a host window.

    @param library Host-owned component library with built-in model definitions.
    @param initial_kind Local design to edit or built-in model to use as a starting point.
    @param compact Stack the preview and controls for side-by-side editor layouts.
    @param close_action Optional callback for a standalone editor's Close button.
    @param confirm_selection Optional callback that may decline leaving the selected component kind.
    @param parent Optional Qt parent that hosts the panel.
    @param preferences Optional application authoring preferences to share with the drawing editor.
    """

    saved = Signal(str)
    selection_changed = Signal(str)

    def __init__(self, library, *, initial_kind=None, compact=False, close_action=None,
                 confirm_selection: Callable[[str], bool] | None = None, parent=None, preferences=None):
        super().__init__(parent)
        self.setObjectName("componentEditorPanel")
        self.library = library
        self._confirm_selection = confirm_selection
        base_models = library.models
        self._model_defs = library.authoring_models
        stock_presets = library.stock_presets
        self._editable_stock = library.bundled_override_kinds
        self._stock_defs = {}
        if not self._model_defs:
            raise ValueError("The component library has no simulation models.")
        self._loading = False
        self._import_draft = False
        self._entry_kind = ""
        self._stock_kind = ""
        self._read_only_stock = False
        self._model_kind = ""
        self._auto_kind = True
        self._pins: list[PinDesign] = []
        self._property_fields = {}
        self._baseline: ComponentDesign | None = None
        self._drawing_dialog = None
        self.grid_settings = EditorGridSettings(self, preferences=preferences, schematic=True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.addLayout(self._build_identity(compact))

        self.guidance = _named(QLabel(), "muted")
        self.guidance.setWordWrap(True)
        layout.addWidget(self.guidance)
        panels = QSplitter(Qt.Orientation.Vertical if compact else Qt.Orientation.Horizontal)
        panels.setChildrenCollapsible(False)
        symbol = self._build_symbol(compact)
        if compact:
            self.preview.setMinimumHeight(128)
        self.appearance = self._build_appearance(compact)
        self.tabs = self._build_tabs(self.appearance if compact else None)
        if not compact:
            symbol.layout().addWidget(self.appearance)
        panels.addWidget(symbol)
        panels.addWidget(self.tabs)
        panels.setSizes([235, 205] if compact else [430, 530])
        layout.addWidget(panels, 1)

        commands = QHBoxLayout()
        self.status = _named(QLabel(), "componentDesignStatus")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        commands.addWidget(self.status, 1)
        self.assign_model_button = _button("Assign Model…", "assignKiCadSimulationModel", self._assign_kicad_model)
        commands.addWidget(self.assign_model_button)
        self.save_button = _button("Save", "saveComponentDesign", self._save)
        self.save_button.setToolTip("Save changes to this component in the library")
        commands.addWidget(self.save_button)
        self.save_variant_button = _button("Save as Variant", "saveComponentDesignVariant", self._save_variant)
        self.save_variant_button.setToolTip("Save a separate library component based on this design")
        commands.addWidget(self.save_variant_button)
        self.save_as_button = _button("Save As…", "saveComponentDesignAs", self._save_as, icon="save")
        commands.addWidget(self.save_as_button)
        if close_action is not None:
            commands.addWidget(_button("Close", "closeComponentEditor", close_action))
        layout.addLayout(commands)

        local = library.designs.get(initial_kind)
        self._default_model = initial_kind if initial_kind in base_models else (
            "led" if "led" in base_models else next(iter(base_models))
        )
        self.refresh_library_entries()
        stock_kind = initial_kind if local is None and initial_kind in self._stock_defs and (
            initial_kind in stock_presets or initial_kind not in base_models
        ) else ""
        self._load(local, stock_kind=stock_kind)

    def focus_editor(self) -> None:
        """@brief Give keyboard focus to the component library selector."""
        self.entry.setFocus()

    @property
    def selected_kind(self) -> str:
        """@brief Return the selected library component or the registered model of a draft."""
        return self._entry_kind or self._stock_kind or ("" if self._import_draft else self._model_kind)

    def select_kind(self, kind: str) -> bool:
        """@brief Select a catalog component using the normal unsaved-draft safeguards.
        @param kind Registered component kind to inspect.
        @return Whether the requested catalog row was selected.
        """
        if not kind:
            return False
        index = self.entry.findData(kind)
        if index >= 0:
            self.entry.setCurrentIndex(index)
        return self._current_entry() == kind

    def _build_identity(self, compact):
        form = QGridLayout()
        form.setHorizontalSpacing(6)
        form.setColumnStretch(1, 1)
        form.setColumnStretch(3, 1)
        self.entry = _named(GroupedLibraryComboBox(), "componentDesignEntry")
        self.entry.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.entry.setMinimumContentsLength(10 if compact else 16)
        search = _button("Search…", "searchComponentLibrary", self.entry.showPopup)
        search.setToolTip("Search the component library by name, ID, or category.")
        library_row = QHBoxLayout()
        library_row.addWidget(self.entry, 1)
        library_row.addWidget(search)
        self.models = _named(GroupedLibraryComboBox(), "componentDesignModel")
        self.models.setToolTip("A saved component ID keeps its simulation model.")
        for kind, model in sorted(self._model_defs.items(), key=lambda pair: pair[1]["name"].casefold()):
            self.models.add_grouped_item(model["name"], kind, catalog_category(model["category"]))
        self.models.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.models.setMinimumContentsLength(12 if compact else 18)
        if compact:
            for selector in (self.entry, self.models):
                selector.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                selector.setMinimumWidth(95)

        self.name = _named(QLineEdit(), "componentDesignName")
        self.name.setMaxLength(80)
        self.name.setPlaceholderText("Front panel indicator")
        self.kind = _named(QLineEdit(), "componentDesignKind")
        self.kind.setMaxLength(64)
        self.kind.setPlaceholderText("front-panel-indicator")
        self.kind.setToolTip("Stable library ID. Use lowercase letters, digits, hyphens or underscores.")
        self.category = _named(QLineEdit(), "componentDesignCategory")
        self.category.setMaxLength(40)
        self.description = _named(QLineEdit(), "componentDesignDescription")
        self.description.setMaxLength(500)
        self.description.setPlaceholderText("Optional")
        for row, column, label, short_label, control in (
            (0, 0, "Library", "Library", self.entry), (0, 2, "Simulation model", "Model", self.models),
            (1, 0, "Component name", "Name", self.name), (1, 2, "Component ID", "ID", self.kind),
            (2, 0, "Category", "Category", self.category), (2, 2, "Description", "Description", self.description),
        ):
            caption = QLabel(short_label if compact else label)
            caption.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            caption.setBuddy(control)
            control.setAccessibleName(label)
            form.addWidget(caption, row, column)
            if control is self.entry:
                form.addLayout(library_row, row, column + 1)
            else:
                form.addWidget(control, row, column + 1)

        self.entry.currentIndexChanged.connect(self._choose_entry)
        self.models.currentIndexChanged.connect(self._choose_model)
        self.name.textChanged.connect(self._name_changed)
        self.kind.textEdited.connect(self._stop_auto_kind)
        for field in (self.kind, self.category, self.description):
            field.textChanged.connect(self._refresh)
        return form

    def _build_symbol(self, compact):
        pane = QWidget()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 6, 0)
        self.preview = _ComponentPreview(self.grid_settings)
        import_symbol = _button("Import KiCad…", "importKiCadSymbol", self._import_kicad_symbol,
                                icon="import", icon_only=compact)
        self.external_edit_button = _button("KiCad Edit…", "editComponentInKiCad", self._edit_in_kicad, icon="external-edit")
        self.external_edit_button.setToolTip("Edit the current symbol in a separate KiCad project and import the saved result.")
        grid_bar = QHBoxLayout()
        if compact:
            grid_bar.addWidget(import_symbol)
            grid_bar.addWidget(self.external_edit_button)
        else:
            grid_bar.addWidget(QLabel("Circuit symbol"))
        grid_bar.addStretch(1)
        grid_bar.addWidget(EditorGridControls(self.grid_settings, "component"))
        layout.addLayout(grid_bar)
        header = QHBoxLayout()
        if not compact:
            header.addWidget(import_symbol)
        self.edit_drawing_button = _button("Edit Drawing…", "editComponentDrawing", self._edit_drawing, icon="edit")
        header.addWidget(self.edit_drawing_button)
        self.recover_button = _button("Recover Symbol…", "recoverComponentDraft", self._recover_draft)
        self.recover_button.setVisible(self.library.recovery_path.is_file())
        header.addWidget(self.recover_button)
        if not compact:
            header.addWidget(self.external_edit_button)
        header.addWidget(_button("Pins", "editComponentPins", self._open_pins, icon="pins"))
        header.addStretch(1)
        scale = _named(QLabel(), "muted")
        scale.setToolTip("Ctrl+wheel zooms the preview.")
        self.preview.zoom_changed.connect(lambda zoom: scale.setText(f"{zoom:.0%}"))
        header.addWidget(scale)
        fit = _button("Fit", "fitComponentDesignPreview", self.preview.fit_symbol, icon="fit", icon_only=compact)
        fit.setToolTip("Show the complete symbol. Ctrl+wheel zooms.")
        header.addWidget(fit)
        layout.addLayout(header)
        layout.addWidget(self.preview, 1)
        return pane

    def _build_appearance(self, compact):
        appearance = QWidget() if compact else QGroupBox("Appearance")
        form = QFormLayout(appearance)
        self.designator = _named(QLineEdit(), "componentDesignDesignator")
        self.designator.setMaxLength(9)
        self.designator.setToolTip("Part reference prefix, such as L? or U?. Instances receive numbered references on the schematic.")
        self.designator.textChanged.connect(self._refresh)
        form.addRow("Designator", self.designator)
        self.symbol_width = self._length_field("Width", SYMBOL_DIMENSION_MIN, SYMBOL_DIMENSION_MAX, 4)
        self.symbol_height = self._length_field("Height", SYMBOL_DIMENSION_MIN, SYMBOL_DIMENSION_MAX, 4)
        self.symbol_width.setToolTip("Width of the schematic symbol on the simulation canvas.")
        self.symbol_height.setToolTip("Height of the schematic symbol on the simulation canvas.")
        self.auto_height = _named(QCheckBox("Auto"), "componentDesignAutoHeight")
        self.auto_height.setToolTip("Size the symbol height from its pin layout.")
        self.auto_height.toggled.connect(self._height_mode_changed)
        height_controls = QHBoxLayout()
        height_controls.addWidget(self.symbol_height, 1)
        height_controls.addWidget(self.auto_height)
        self.shape = _named(QComboBox(), "componentDesignShape")
        self.shape.addItem("Rounded rectangle", "rounded")
        self.shape.addItem("Rectangle", "rectangle")
        self.shape.addItem("No body", "none")
        self.shape.setToolTip("No body removes the default enclosure, title, and glyph. Use Edit Drawing to create your own symbol.")
        form.addRow("Symbol width", self.symbol_width)
        form.addRow("Body shape", self.shape)
        form.addRow("Symbol height", height_controls)
        for attribute, key, label, default in (
            ("body_color", "BodyColor", "Body color", "#1d2c3a"),
            ("outline_color", "OutlineColor", "Default outline color", DEFAULT_SYMBOL_OUTLINE),
            ("body_outline_color", "BodyOutlineColor", "Body line color", DEFAULT_SYMBOL_OUTLINE),
            ("lead_color", "LeadColor", "Terminal color", "#8ca4b6"),
            ("text_color", "TextColor", "Label color", "#f0f7fb"),
        ):
            field = _named(QLineEdit(), f"componentDesign{key}")
            setattr(self, attribute, field)
            field.setMaxLength(7)
            field.setAccessibleName(label)
            field.setToolTip("Enter a six-digit hexadecimal color, such as #425a6b.")
            if attribute != "body_color":
                field.setPlaceholderText("Default")
            color_controls = QHBoxLayout()
            color_controls.addWidget(field, 1)
            button_name = "pickComponentDesignColor" if attribute == "body_color" else f"pickComponentDesign{key}"
            pick = _button("Pick…", button_name,
                           lambda f=field, name=label, fallback=default: self._pick_color(f, name, fallback))
            pick.setAccessibleName(f"Choose {label.lower()}")
            color_controls.addWidget(pick)
            form.addRow(label, color_controls)
            field.textChanged.connect(self._refresh)
        self.body_outline_color.setToolTip("Sets only the body border. Clear the value to use the default outline color.")
        self.outline_width = self._appearance_size(form, "OutlineWidth", "Outline width", 0.5, 8)
        self.lead_width = self._appearance_size(form, "LeadWidth", "Terminal width", 0.5, 8)
        self.lead_length = self._appearance_size(form, "LeadLength", "Lead length", LEAD_LENGTH_MIN, LEAD_LENGTH_MAX)
        self.lead_length.setToolTip("Default extension from the symbol body. Override it for a placed part in Properties.")

        self.shape.currentIndexChanged.connect(self._refresh)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(appearance)
        return scroll

    def _height_mode_changed(self, automatic):
        if not automatic and not self._loading and self.preview._symbol is not None:
            with QSignalBlocker(self.symbol_height):
                self.symbol_height.set_value_mm(self.preview._symbol.height / SYMBOL_UNITS_PER_MM)
        self.symbol_height.setEnabled(not automatic)
        self._refresh()

    def _set_symbol_geometry(self, design):
        self._artwork = design.artwork
        self._body_bounds = design.body_bounds
        self._body_pin_layout = design.body_pin_layout
        self._drawing_origin = design.drawing_origin
        self._replace_model_glyph = design.replace_model_glyph
        self.symbol_width.set_value_mm(design.width / SYMBOL_UNITS_PER_MM)
        self.symbol_height.set_value_mm((design.height or 128) / SYMBOL_UNITS_PER_MM)
        self.auto_height.setChecked(not design.height)
        self.symbol_height.setEnabled(bool(design.height))
        self.shape.setCurrentIndex(self.shape.findData(design.shape))

    def _appearance_size(self, form, key, label, minimum, maximum):
        field = self._length_field(key, minimum, maximum, .5)
        form.addRow(label, field)
        return field

    def _length_field(self, key, minimum, maximum, step):
        field = _named(LengthSpinBox(minimum / SYMBOL_UNITS_PER_MM, maximum / SYMBOL_UNITS_PER_MM,
                                     step_mm=step / SYMBOL_UNITS_PER_MM), f"componentDesign{key}")
        field.setKeyboardTracking(True)
        field.set_unit(self.grid_settings.unit)
        self.grid_settings.unit_changed.connect(field.set_unit)
        field.value_mm_changed.connect(self._refresh)
        return field

    def _build_tabs(self, appearance=None):
        tabs = _named(QTabWidget(), "componentDesignTabs")
        if appearance is not None:
            tabs.addTab(appearance, "Appearance")
        pane = QWidget()
        layout = QVBoxLayout(pane)
        self.pin_table = _named(QTableWidget(0, 3), "componentDesignPins")
        self.pin_table.setHorizontalHeaderLabels(["Pin ID", "Display label", "Side"])
        self.pin_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.pin_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.pin_table.verticalHeader().hide()
        header = self.pin_table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.pin_table.setColumnWidth(0, 84)
        self.pin_table.setColumnWidth(2, 96)
        self.pin_table.cellChanged.connect(self._pin_label_changed)
        self.pin_table.currentCellChanged.connect(self._pin_selection_changed)
        layout.addWidget(self.pin_table, 1)
        pin_commands = QHBoxLayout()
        position_label = QLabel("Edge position")
        self.pin_position = _named(QDoubleSpinBox(), "componentDesignPinPosition")
        self.pin_position.setRange(0, 99.99)
        self.pin_position.setDecimals(2)
        self.pin_position.setSuffix(" %")
        self.pin_position.setSpecialValueText("Auto")
        self.pin_position.setKeyboardTracking(False)
        self.pin_position.setAccessibleName(position_label.text())
        self.pin_position.setToolTip("Percent from the top or left of the selected edge. Use Auto to space pins by order.")
        position_label.setBuddy(self.pin_position)
        self.pin_position.valueChanged.connect(self._set_pin_position)
        pin_commands.addWidget(position_label)
        pin_commands.addWidget(self.pin_position)
        pin_commands.addStretch(1)
        self.pin_up = _button("Move Up", "componentDesignPinUp", lambda: self._move_pin(-1))
        self.pin_down = _button("Move Down", "componentDesignPinDown", lambda: self._move_pin(1))
        for button in (self.pin_up, self.pin_down):
            button.setToolTip("Change the selected pin's order for automatic placement.")
        pin_commands.addWidget(self.pin_up)
        pin_commands.addWidget(self.pin_down)
        layout.addLayout(pin_commands)
        self.pins_tab = pane
        tabs.addTab(self.pins_tab, "Pins")

        defaults = QScrollArea()
        defaults.setWidgetResizable(True)
        property_host = QWidget()
        self.property_form = QFormLayout(property_host)
        self.property_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        defaults.setWidget(property_host)
        tabs.addTab(defaults, "Simulation Parameters")
        return tabs

    def _seed(self, model):
        return make_component_design("component-draft", model, self._model_defs[model])

    def _stock_draft(self, kind):
        definition = self._stock_defs[kind]
        if not self._read_only_stock:
            try:
                draft = self._editable_stock_draft(kind, definition)
                component_definition(draft, self._model_defs[draft.model])
                return draft
            except ValueError:
                self._read_only_stock = True
        # The catalog renderer can inspect native geometry outside the draft format.
        geometry = {key: value for key, value in (definition.get("symbol") or {}).items() if key != "artwork"}
        inspection = make_component_design(kind, "", {**definition, "symbol": geometry})
        return replace(inspection, category=definition["category"], description=definition["description"])

    def _editable_stock_draft(self, kind, definition):
        model = kind if kind in self._model_defs else definition.get("engineKind", kind)
        draft = make_component_design("component-draft", model, definition)
        if kind in SINGLE_LED_KINDS:
            edge_position = 100 * COMPACT_LED_WIRE_Y / COMPACT_LED_HEIGHT
            pins = tuple(replace(pin, edge_position=edge_position) for pin in draft.pins)
            artwork = compact_led_artwork(draft.properties.get("color", "#ef6461"))
            draft = replace(draft, shape="none", width=COMPACT_LED_WIDTH, height=COMPACT_LED_HEIGHT,
                            pins=pins, artwork=artwork, replace_model_glyph=True)
        elif kind in STOCK_RESISTOR_KINDS:
            layout = schematic_layout(kind, {pin.pin_id for pin in draft.pins})
            if layout is not None:
                pins = tuple(replace(pin, edge_position=100 * layout.pins[pin.pin_id][1] / layout.height)
                             for pin in draft.pins)
                width = min(SYMBOL_STROKE_MAX, SCHEMATIC_STROKE_WIDTH)
                artwork = tuple(replace(shape, width=width) for shape in compact_resistor_artwork(kind, enlarged=True))
                draft = replace(draft, shape="none", width=layout.width, height=layout.height, pins=pins,
                                artwork=artwork)
        elif kind == CERAMIC_104_KIND:
            scaled = enlarge_inline_artwork(kind, definition["symbol"]["artwork"])
            width = min(SYMBOL_STROKE_MAX, SCHEMATIC_STROKE_WIDTH)
            artwork = tuple(replace(shape, points=moved["points"], width=width)
                            for shape, moved in zip(draft.artwork, scaled, strict=True))
            draft = replace(draft, artwork=artwork)
        return replace(draft, kind=kind, category=definition["category"], description=definition["description"])

    def _load(self, design, *, stock_kind="", importing=False, recovering=False):
        self._loading = True
        try:
            self._import_draft = importing
            self._entry_kind = design.kind if design and not (importing or recovering) else ""
            self._stock_kind = stock_kind
            self._read_only_stock = bool(stock_kind and stock_kind not in self._editable_stock)
            if design is None:
                design = self._stock_draft(stock_kind) if stock_kind else replace(self._seed(self._default_model), kind="", name="")
            self._model_kind = design.model
            self._kicad_footprint, self._kicad_reference = design.kicad_footprint, design.kicad_reference
            self._kicad_on_board = design.kicad_on_board
            self._kicad_origin = design.kicad_origin
            self.designator.setText(f"{design.designator_prefix}?" if design.designator_prefix else "")
            self._show_designator_default()
            self._auto_kind = bool(design.model and not (self._entry_kind or stock_kind or importing))
            self.refresh_library_entries()
            no_model = self.models.findData("")
            model_label = ("Catalog symbol" if self._read_only_stock else
                           "KiCad · Schematic and PCB" if design.kicad_on_board else "KiCad · Schematic")
            if not design.model and no_model < 0:
                self.models.addItem(model_label, "")
            elif not design.model:
                self.models.setItemText(no_model, model_label)
            elif design.model and no_model >= 0:
                self.models.removeItem(no_model)
            self.models.setCurrentIndex(self.models.findData(design.model))
            self.models.setEnabled(bool(design.model and not (self._entry_kind or self._stock_kind or importing)))
            self.assign_model_button.setVisible(not self._read_only_stock and not design.model and bool(design.pins))
            self.kind.setReadOnly(bool(self._entry_kind or stock_kind))
            for field in (self.name, self.category, self.description):
                field.setReadOnly(self._read_only_stock)
            for widget in (self.appearance, self.save_button, self.save_as_button, self.edit_drawing_button,
                           self.external_edit_button):
                widget.setEnabled(not self._read_only_stock)
            self.save_variant_button.setVisible(not self._read_only_stock
                                                and (stock_kind or self._entry_kind) in self._editable_stock)
            self.kind.setText(design.kind)
            self.name.setText(design.name)
            self.category.setText(design.category)
            self.description.setText(design.description)
            self._set_symbol_geometry(design)
            self.body_color.setText(design.body_color)
            self.outline_color.setText(design.outline_color)
            self.body_outline_color.setText(design.body_outline_color)
            self.lead_color.setText(design.lead_color)
            self.text_color.setText(design.text_color)
            self.outline_width.set_value_mm(design.outline_width / SYMBOL_UNITS_PER_MM)
            self.lead_width.set_value_mm(design.lead_width / SYMBOL_UNITS_PER_MM)
            self.lead_length.set_value_mm(design.lead_length / SYMBOL_UNITS_PER_MM)
            self._pins = list(design.pins)
            self._show_pins()
            self._show_properties(design.properties)
            self._baseline = None if importing or recovering else self.design()
            if self._read_only_stock:
                guidance = "Read-only catalog symbol. Inspect its drawing, pins, and parameters."
            elif not design.model:
                usage = "schematic and PCB design" if design.kicad_on_board else "schematic design"
                guidance = f"KiCad symbol for {usage}. Save to add it to Components."
            elif self._stock_kind:
                guidance = "Save updates this component in your local library."
            else:
                guidance = "The selected model supplies simulation behavior and electrical pin IDs."
            self.guidance.setText(guidance)
            self.status.clear()
        finally:
            self._loading = False
        self._refresh()

    def _current_entry(self):
        return self._entry_kind or self._stock_kind or (_KICAD_DRAFT_ENTRY if self._import_draft else "")

    def _recover_draft(self):
        try:
            draft = self.library.load_recovery()
            if draft.model and draft.model not in self._model_defs:
                raise ValueError("The recovered component's simulation model is unavailable.")
        except (ValueError, OSError) as error:
            self.status.setText(f"Could not recover the symbol draft. {error}")
            return
        if not self.confirm_close() or not self._can_select_kind(draft.model):
            return
        kind = self.library.available_kind(component_kind_from_name(draft.name)) if draft.name else ""
        self._load(replace(draft, kind=kind, kicad_origin=""), importing=not draft.model, recovering=True)
        self.selection_changed.emit(self.selected_kind)
        self.status.setText("Recovered the drawing as a component draft. Save to add it to the library.")

    def _checkpoint_draft(self, draft, error=None):
        try:
            self.library.save_recovery(draft)
        except (ValueError, OSError) as failure:
            return f"{error} Recovery also failed. {failure}" if error else str(failure)
        self.recover_button.show()
        return f"{error} A symbol recovery draft was saved." if error else None

    def autosave(self) -> str | None:
        """@brief Checkpoint completed drawing edits or the visible component draft."""
        if self._loading or self._read_only_stock:
            return None
        if self._drawing_dialog is not None:
            return self._drawing_dialog.autosave()
        draft = self.design()
        if draft == self._baseline:
            return None
        source = self._entry_kind or self._stock_kind
        if source and self._save_design(replace(draft, kind=source), creating=False,
                                        update_stock=bool(self._stock_kind), background=True):
            return None
        return self._checkpoint_draft(draft, self.status.text() if source else None)

    def refresh_library_entries(self):
        """@brief Refresh available library parts without replacing the current draft."""
        catalog = self.library.catalog
        local = self.library.designs
        self._stock_defs = {kind: definition for kind, definition in catalog.items() if kind not in local}
        with QSignalBlocker(self.entry):
            self.entry.clear()
            self.entry.addItem("New component", "")
            if self._import_draft:
                self.entry.addItem("Imported KiCad draft", _KICAD_DRAFT_ENTRY)
            for kind, definition in sorted(catalog.items(), key=lambda pair: (pair[1]["name"].casefold(), pair[0])):
                self.entry.add_grouped_item(definition["name"], kind, catalog_category(definition["category"]))
            self.entry.setCurrentIndex(self.entry.findData(self._current_entry()))

    def _assign_kicad_model(self):
        from .kicad_model_binding import KiCadModelBindingDialog

        design = self.design()
        dialog = KiCadModelBindingDialog(design.pins, self._model_defs, self)
        result = dialog.exec()
        model, mapping = dialog.model, dialog.mapping
        dialog.deleteLater()
        if result != QDialog.DialogCode.Accepted or not self._can_select_kind(""):
            return
        try:
            draft = bind_kicad_model(design, model, self._model_defs[model], mapping)
            kind = self.library.available_kind(f"{draft.kind[:53]}-sim")
            draft = replace(draft, kind=kind, kicad_origin="")
        except ValueError as error:
            self.status.setText(str(error))
            return
        self._load(draft, importing=True)
        self.selection_changed.emit(self.selected_kind)
        self.status.setText("Click Save to create a separate modeled component.")

    def _import_kicad_symbol(self):
        from .kicad_symbol_library import KiCadSymbolLibraryDialog

        dialog = KiCadSymbolLibraryDialog(self)
        result = dialog.exec()
        symbol = dialog.selected_symbol
        dialog.deleteLater()
        if result != QDialog.DialogCode.Accepted or symbol is None:
            return
        try:
            draft = kicad_symbol_design(symbol)
            component_definition(draft, None)
        except ValueError as error:
            self.status.setText(str(error))
            return
        if self.confirm_close() and self._can_select_kind(""):
            slug = re.sub(r"[^a-z0-9]+", "-", symbol.name.casefold()).strip("-") or "symbol"
            kind = self.library.available_kind(f"kicad-{slug[:49].rstrip('-')}")
            draft = replace(draft, kind=kind)
            self._load(draft, importing=True)
            self.selection_changed.emit(self.selected_kind)
            self.status.setText("Click Save to make this symbol available on the schematic.")

    def _choose_entry(self):
        if self._loading:
            return
        selected = self.entry.currentData() or ""
        if selected == self._current_entry():
            return
        if self.confirm_close() and self._can_select_kind(selected or self._default_model):
            previous = self.selected_kind
            self._load(self.library.designs.get(selected), stock_kind=selected if selected in self._stock_defs else "")
            if self.selected_kind != previous:
                self.selection_changed.emit(self.selected_kind)
        else:
            with QSignalBlocker(self.entry):
                self.entry.setCurrentIndex(self.entry.findData(self._current_entry()))

    def _can_select_kind(self, kind):
        return kind == self.selected_kind or self._confirm_selection is None or self._confirm_selection(kind)

    def _choose_model(self):
        selected = self.models.currentData()
        if self._loading or not (selected and self._model_kind) or selected == self._model_kind:
            return
        old = self._seed(self._model_kind)
        draft = self.design()
        if self._entry_kind or self._stock_kind or (
            (draft.pins != old.pins or draft.properties != old.properties)
            and QMessageBox.question(
                self, "Change simulation model", "Switching models replaces the pin layout and default parameters.",
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel,
            ) != QMessageBox.StandardButton.Ok
        ) or not self._can_select_kind(selected):
            with QSignalBlocker(self.models):
                self.models.setCurrentIndex(self.models.findData(self._model_kind))
            return
        self._model_kind = selected
        self._show_designator_default()
        seed = self._seed(self._model_kind)
        self._loading = True
        try:
            self._pins = list(seed.pins)
            self._show_pins()
            self._show_properties(seed.properties)
            defaults = {name: getattr(seed, name) for name in ("width", "height", "shape", "artwork", "body_bounds",
                                                                "body_pin_layout", "drawing_origin", "replace_model_glyph")
                        if getattr(draft, name) == getattr(old, name)}
            self._set_symbol_geometry(replace(draft, **defaults))
            if draft.lead_length == old.lead_length:
                self.lead_length.set_value_mm(seed.lead_length / SYMBOL_UNITS_PER_MM)
        finally:
            self._loading = False
        if draft == self._baseline:
            self._baseline = self.design()
        self._refresh()
        self.selection_changed.emit(self.selected_kind)

    def _name_changed(self, name):
        if self._loading:
            return
        if self._auto_kind:
            with QSignalBlocker(self.kind):
                self.kind.setText(component_kind_from_name(name) if name.strip() else "")
        self._refresh()

    def _show_designator_default(self):
        default = self._kicad_reference or designator_prefix(self._model_defs.get(self._model_kind, {}))
        if default:
            self.designator.setPlaceholderText(f"{default}?")

    def _stop_auto_kind(self):
        self._auto_kind = False

    def _pick_color(self, field, label, fallback):
        current = QColor(field.text())
        if field is self.body_outline_color and not current.isValid():
            current = QColor(self.outline_color.text())
        color = QColorDialog.getColor(current if current.isValid() else QColor(fallback), self, label)
        if color.isValid():
            field.setText(color.name())

    def _show_pins(self, selected=0):
        with QSignalBlocker(self.pin_table):
            self.pin_table.setRowCount(0)
            self.pin_table.setRowCount(len(self._pins))
            for row, pin in enumerate(self._pins):
                number = ", ".join(pin.kicad.numbers) if pin.kicad else pin.schematic_number or pin.pin_id
                identifier = QTableWidgetItem(number)
                identifier.setToolTip(f"Schematic-only pin {number}" if pin.schematic_only else number)
                identifier.setFlags(identifier.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.pin_table.setItem(row, 0, identifier)
                label = QTableWidgetItem(pin.label)
                if self._read_only_stock:
                    label.setFlags(label.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.pin_table.setItem(row, 1, label)
                if pin.schematic_only:
                    position = QTableWidgetItem("Drawn")
                    position.setFlags(position.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    position.setToolTip("Position and orient this pin in Edit Symbol Drawing.")
                    self.pin_table.setItem(row, 2, position)
                    continue
                side = QComboBox()
                side.setAccessibleName(f"Side for pin {pin.pin_id}")
                for edge in PIN_SIDES:
                    side.addItem(edge.title(), edge)
                side.setCurrentIndex(side.findData(pin.side))
                side.setEnabled(not self._read_only_stock)
                side.currentIndexChanged.connect(lambda _index, row=row, side=side: self._set_pin_side(row, side))
                self.pin_table.setCellWidget(row, 2, side)
            self.pin_table.setCurrentCell(selected if self._pins else -1, 1)
        self._pin_selection_changed()

    def _pin_selection_changed(self):
        row = self.pin_table.currentRow()
        pin = self._pins[row] if 0 <= row < len(self._pins) else None
        self.pin_position.setEnabled(bool(pin and not pin.schematic_only and not self._read_only_stock))
        imported = pin.kicad if pin else None
        with QSignalBlocker(self.pin_position):
            mode = "Drawn" if pin and pin.drawn_position is not None else (
                "Imported" if imported and imported.point is not None else "Auto"
            )
            self.pin_position.setSpecialValueText(mode)
            self.pin_position.setValue((pin.edge_position or 0) if pin and pin.drawn_position is None else 0)
        self.pin_up.setEnabled(row > 0 and not self._read_only_stock)
        self.pin_down.setEnabled(0 <= row < len(self._pins) - 1 and not self._read_only_stock)

    def _open_pins(self):
        self.tabs.setCurrentWidget(self.pins_tab)
        self.pin_table.setFocus()

    def _set_pin_position(self, value):
        row = self.pin_table.currentRow()
        if 0 <= row < len(self._pins) and not self._pins[row].schematic_only:
            pin = self._pins[row]
            imported = replace(pin.kicad, point=None, inner_point=None) if pin.kicad else None
            self._pins[row] = replace(pin, edge_position=value or None, kicad=imported, drawn_position=None)
            self._pin_selection_changed()
            self._refresh()

    def _pin_label_changed(self, row, column):
        if column == 1:
            self._pins[row] = replace(self._pins[row], label=self.pin_table.item(row, column).text())
            self._refresh()

    def _set_pin_side(self, row, combo):
        pin = self._pins[row]
        imported = replace(pin.kicad, point=None, inner_point=None) if pin.kicad else None
        self._pins[row] = replace(pin, side=combo.currentData(), kicad=imported, drawn_position=None)
        self._pin_selection_changed()
        self._refresh()

    def _move_pin(self, offset):
        row = self.pin_table.currentRow()
        destination = row + offset
        if row >= 0 and 0 <= destination < len(self._pins):
            self._pins.insert(destination, self._pins.pop(row))
            self._show_pins(destination)
            self._refresh()

    def _show_properties(self, properties):
        self._property_fields.clear()
        while self.property_form.rowCount():
            self.property_form.removeRow(0)
        if self._model_kind == "led":
            properties = {**properties, **{key: value for key, value in LED_DEFAULTS.items() if key not in properties}}
        if not properties:
            message = ("This catalog entry has no configurable parameters." if self._read_only_stock else
                       "This model has no default parameters." if self._model_kind else "KiCad symbols have no simulation parameters.")
            self.property_form.addRow(QLabel(message))
            return
        editable = set() if self._read_only_stock else editable_model_properties(
            self._model_kind, self._model_defs[self._model_kind])
        for key, value in properties.items():
            label, help_text = parameter_presentation(key)
            if isinstance(value, bool):
                field = QCheckBox()
                field.setChecked(value)
                field.setEnabled(key in editable)
                field.toggled.connect(self._refresh)
            else:
                field = QLineEdit(str(value))
                field.setMaxLength(1000)
                field.setReadOnly(key not in editable)
                if isinstance(value, (int, float)):
                    minimum, maximum = parameter_bounds(key) or (-1e12, 1e12)
                    validator = QDoubleValidator(minimum, maximum, -1, field)
                    locale = QLocale.c()
                    locale.setNumberOptions(QLocale.NumberOption.RejectGroupSeparator)
                    validator.setLocale(locale)
                    validator.setNotation(QDoubleValidator.Notation.ScientificNotation)
                    field.setValidator(validator)
                field.textChanged.connect(self._refresh)
            if key not in editable and not self._read_only_stock:
                help_text = " ".join(filter(None, (help_text, "Fixed by the bundled simulation model.")))
            field.setToolTip(help_text)
            field.setObjectName(f"componentDesignProperty_{key}")
            self._property_fields[key] = (field, type(value))
            self.property_form.addRow(label, field)

    def _property_values(self):
        properties = {}
        for key, (field, value_type) in self._property_fields.items():
            if value_type is bool:
                properties[key] = field.isChecked()
                continue
            text = field.text() if value_type is str else field.text().strip()
            try:
                value = text if value_type is str else float(text)
                properties[key] = int(value) if value_type is int and value.is_integer() else value
            except ValueError:
                properties[key] = text
        return properties

    def design(self) -> ComponentDesign:
        """@brief Return a detached snapshot of the current component draft."""
        return ComponentDesign(
            kind=self.kind.text().strip(), model=self._model_kind, name=self.name.text().strip(),
            pins=tuple(self._pins), properties=self._property_values(), category=self.category.text().strip(),
            description=self.description.text().strip(), width=round(_schematic_length(self.symbol_width)),
            body_color=self.body_color.text().strip(), shape=self.shape.currentData(),
            outline_color=self.outline_color.text().strip(), lead_color=self.lead_color.text().strip(),
            body_outline_color=self.body_outline_color.text().strip(),
            text_color=self.text_color.text().strip(), outline_width=_schematic_length(self.outline_width),
            lead_width=_schematic_length(self.lead_width), lead_length=_schematic_length(self.lead_length),
            height=0 if self.auto_height.isChecked() else round(_schematic_length(self.symbol_height)), artwork=self._artwork,
            body_bounds=self._body_bounds, replace_model_glyph=self._replace_model_glyph,
            body_pin_layout=self._body_pin_layout,
            drawing_origin=self._drawing_origin,
            designator_prefix=self.designator.text().strip().upper().removesuffix("?"),
            kicad_footprint=self._kicad_footprint, kicad_reference=self._kicad_reference, kicad_on_board=self._kicad_on_board,
            kicad_origin=self._kicad_origin,
        )

    def _preview_definition(self):
        draft = self.design()
        preview = replace(
            draft, kind="component-preview", name=draft.name or "Component preview", category=draft.category or "Custom",
        )
        return preview, component_definition(preview, self._model_defs.get(preview.model))

    def _edit_drawing(self):
        self.edit_symbol_drawing()

    def edit_symbol_drawing(self, *, parent=None):
        """@brief Open the drawing for the selected editable catalog component or draft.
        @param parent Optional visible window owning the dialog when invoked from a shortcut.
        """
        if self._read_only_stock:
            return
        from .led_symbol_artwork import editable_led_lens
        from .symbol_drawing import SymbolDrawingDialog

        draft = self.design()
        try:
            preview, definition = self._preview_definition()
        except ValueError as error:
            self.status.setText(str(error))
            return
        artwork = self._artwork
        initial_object = None
        editable_lens = ()
        rows = max(sum(pin.side == side and not pin.schematic_only for pin in preview.pins) for side in ("left", "right"))
        original_height = symbol_body_height(preview.height, rows)
        if preview.model == "led" and preview.shape != "none" and not preview.replace_model_glyph:
            lens = editable_led_lens(preview.properties, preview.width, original_height, body_bounds=preview.body_bounds)
            if lens and len(artwork) + len(lens) <= SYMBOL_ARTWORK_MAX:
                editable_lens = lens
                artwork = (*lens, *artwork)
                initial_object = len(lens) if self._artwork else len(artwork)
                definition["symbol"]["replaceModelGlyph"] = True
        component = {**_preview_component(preview), "label": draft.name}
        checkpoint = draft

        def save_drawing(drawing, closing, automatic):
            nonlocal checkpoint
            fields = _symbol_drawing_fields(draft, drawing, original_height, editable_lens)
            changes = {name: value for name, value in fields.items() if getattr(checkpoint, name) != value}
            error = self._save_drawing(drawing, changes, closing=closing, automatic=automatic)
            if error is None and (not automatic or self._entry_kind or self._stock_kind):
                checkpoint = replace(checkpoint, **changes)
            return error

        dialog = SymbolDrawingDialog(component, definition, artwork, self if parent is None else parent,
                                     grid_settings=self.grid_settings, initial_object=initial_object,
                                     save_drawing=save_drawing)
        self._drawing_dialog = dialog
        try:
            dialog.exec()
        finally:
            self._drawing_dialog = None
            dialog.deleteLater()

    def _save_drawing(self, drawing, changes, *, closing, automatic=False):
        """@brief Save the drawing, or retain a new component draft on automatic close.
        @return Error to show in the drawing window, or None on success.
        """
        source = self._entry_kind or self._stock_kind
        draft = self.design()
        if not changes and (closing or (automatic and draft == self._baseline) or (source and not automatic)):
            return None
        edited = replace(draft, **changes)
        if source:
            updated = replace(edited, kind=source)
            saved = updated if automatic else replace(self._baseline, kind=source, **changes)
            if not self._save_design(saved, creating=False, update_stock=bool(self._stock_kind), editor_draft=updated):
                error = self.status.text()
                return self._checkpoint_draft(edited, error) if automatic else error
            return None
        if automatic:
            return self._checkpoint_draft(edited)
        if not closing:
            name = edited.name
            if not name:
                name, accepted = QInputDialog.getText(drawing, "Save Component", "Component name")
                name = name.strip()
                if not accepted or not name:
                    return "Enter a component name to save it to the library."
            kind = edited.kind or self.library.available_kind(component_kind_from_name(name))
            if not self._save_design(replace(edited, kind=kind, name=name), creating=True):
                return self.status.text()
            return None

        self._loading = True
        try:
            self._set_symbol_geometry(edited)
            self._pins = list(edited.pins)
            self._show_pins(max(0, self.pin_table.currentRow()))
            self.body_color.setText(edited.body_color)
            self.body_outline_color.setText(edited.body_outline_color)
            self.outline_width.set_value_mm(edited.outline_width / SYMBOL_UNITS_PER_MM)
        finally:
            self._loading = False
        self._refresh()
        self.status.setText("Drawing kept in the draft. Click Save to add the component to the library.")
        return None

    def _edit_in_kicad(self):
        from ..footprints.geometry import installed_kicad_toolchain
        from ..services.kicad_roundtrip import apply_symbol_edit, stage_symbol_edit
        from .kicad_edit_dialog import KiCadEditDialog

        original = self.design()
        model_definition = self._model_defs.get(original.model)
        try:
            preview, definition = self._preview_definition()
            toolchain = installed_kicad_toolchain()
            edit = stage_symbol_edit(self.library.directory / ".kicad-edits", preview, definition)
        except (OSError, RuntimeError, ValueError) as error:
            self.status.setText(str(error))
            return

        def read_changes():
            if self.design() != original:
                raise ValueError("The component draft changed. Open a fresh edit copy for this draft.")
            edited = apply_symbol_edit(edit, original)
            component_definition(replace(edited, kind=preview.kind, name=preview.name,
                                         category=preview.category), model_definition)
            return edited

        dialog = KiCadEditDialog(edit, toolchain, read_changes, self)
        dialog.open_editor()
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        updated = dialog.value
        dialog.deleteLater()
        if not accepted:
            return
        self._loading = True
        try:
            self._set_symbol_geometry(updated)
            self._pins = list(updated.pins)
            self._show_pins()
            self.body_color.setText(updated.body_color)
            self.outline_color.setText(updated.outline_color)
            self.body_outline_color.setText(updated.body_outline_color)
            self.outline_width.set_value_mm(updated.outline_width / SYMBOL_UNITS_PER_MM)
            self.lead_length.set_value_mm(updated.lead_length / SYMBOL_UNITS_PER_MM)
        finally:
            self._loading = False
        self._refresh()
        self.status.setText("Imported the saved KiCad symbol into this draft. Click Save to keep the appearance.")

    def _refresh(self):
        if self._loading:
            return
        if self._read_only_stock or (
                self._stock_kind == self._model_kind and self._stock_kind
                and self._stock_defs[self._stock_kind].get("engineKind") and self.design() == self._baseline):
            self.preview.display_catalog(self._stock_kind, self._stock_defs[self._stock_kind])
            return
        try:
            preview, definition = self._preview_definition()
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.preview.display(preview, definition)
        if self.auto_height.isChecked():
            with QSignalBlocker(self.symbol_height):
                self.symbol_height.set_value_mm(self.preview._symbol.height / SYMBOL_UNITS_PER_MM)
        self.status.clear()

    def _save(self):
        if self._read_only_stock:
            return False
        draft = self.design()
        existing = self._entry_kind or self._stock_kind
        if existing and draft == self._baseline:
            self.status.setText("Component is up to date.")
            return True
        kind = existing or draft.kind or self.library.available_kind(component_kind_from_name(draft.name))
        return self._save_design(replace(draft, kind=kind), creating=not existing, update_stock=bool(self._stock_kind))

    def _save_variant(self):
        source = self._stock_kind or self._entry_kind
        if self._read_only_stock or source not in self._editable_stock:
            return
        draft = self.design()
        renamed = draft.name != self._baseline.name
        if draft.kind and draft.kind != source:
            kind = draft.kind
        elif renamed:
            kind = component_kind_from_name(draft.name)
        else:
            kind = self.library.available_kind(f"{source[:56]}-variant")
        name = draft.name if renamed else f"{draft.name[:72]} variant"
        self._save_design(replace(draft, kind=kind, name=name, kicad_origin=""), creating=True)

    def _save_as(self):
        if self._read_only_stock:
            return
        draft = self.design()
        name, accepted = QInputDialog.getText(self, "Save Component As", "New component name",
                                             text=f"{draft.name[:75]} Copy" if draft.name else "")
        if not accepted:
            return
        name = name.strip()
        kind = self.library.available_kind(component_kind_from_name(name))
        self._save_design(replace(draft, kind=kind, name=name, kicad_origin=""), creating=True)

    def _save_design(self, draft, *, creating, update_stock=False, editor_draft=None, background=False):
        previous = self.selected_kind
        try:
            if creating and draft.kind in self.library.designs:
                raise ValueError("This component ID is already saved. Choose it from Library to edit it or enter another ID.")
            self.library.save(draft, update_stock=update_stock)
        except (OSError, ValueError) as error:
            self.status.setText(str(error))
            return False
        stored = self.library.designs[draft.kind]
        if background:
            self._entry_kind, self._stock_kind = draft.kind, ""
            self._baseline = stored
            self.refresh_library_entries()
        elif editor_draft is None or editor_draft == draft:
            self._load(stored)
        else:
            self._load(editor_draft)
            self._baseline = stored
        self.status.setText(f"Saved {draft.name} to the Components library.")
        self.saved.emit(draft.kind)
        if self.selected_kind != previous:
            self.selection_changed.emit(self.selected_kind)
        return True

    def confirm_close(self) -> bool:
        """@brief Ask whether an unsaved draft can be left or the editor can close.
        @return True when the draft is clean, saved successfully or explicitly discarded.
        """
        if self._read_only_stock or self.design() == self._baseline:
            return True
        answer = QMessageBox.question(
            self, "Unsaved component", "Save changes to this component?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Discard or (
            answer == QMessageBox.StandardButton.Save and self._save()
        )


class ComponentEditor(QDialog):
    """@brief Show the component editor panel as a standalone modeless window.

    @param library Host-owned component library with built-in model definitions.
    @param initial_kind Local design to edit or built-in model to use as a starting point.
    @param parent Optional owning Qt window.
    """

    saved = Signal(str)

    def __init__(self, library, *, initial_kind=None, parent=None):
        super().__init__(parent)
        self.setObjectName("componentEditor")
        self.setWindowTitle("Component Editor")
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(990, 690)
        self.library = library
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.panel = ComponentEditorPanel(library, initial_kind=initial_kind, close_action=self.close, parent=self)
        self.panel.saved.connect(self.saved)
        layout.addWidget(self.panel)

    def design(self) -> ComponentDesign:
        """@brief Return a detached snapshot of the current component draft."""
        return self.panel.design()

    def reject(self):
        """@brief Route Escape through the unsaved design check."""
        self.close()

    def closeEvent(self, event):
        """@brief Let a cancelled save or discard keep the design and owning app open."""
        if self.isVisible() and not self.panel.confirm_close():
            event.ignore()
            return
        event.accept()
        super().reject()
