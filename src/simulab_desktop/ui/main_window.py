"""@brief Native application composition; domain and services stay independently reusable."""

from __future__ import annotations

from copy import deepcopy
import base64
from datetime import date
import hashlib
import json
from pathlib import Path
import threading
from uuid import uuid4

from PySide6.QtCore import QByteArray, QMimeData, QPointF, QStandardPaths, Qt, QThreadPool, QTimer
from PySide6.QtGui import QAction, QActionGroup, QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDockWidget, QFileDialog, QFormLayout, QFrame, QInputDialog, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QScrollArea, QSpinBox, QStackedWidget, QToolBar, QVBoxLayout, QWidget

from .. import __version__
from ..components import ComponentLibrary, SYMBOL_UNITS_PER_MM
from ..core import editing
from ..core.component_captions import placement_caption_defaults
from ..core.controller_islands import ControllerIslands
from ..core.differential_pairs import DIFFERENTIAL_PAIR_COMMAND, place_differential_pair
from ..core.documents import (document_revision, load_document_snapshot, new_workspace, parse_project,
                              save_document, serialize_document)
from ..core.history import History
from ..core.local_files import write_atomic_text
from ..core.native_parts import PIEZO_PICKUP_KIND
from ..core.netlist import build_nets, validate_circuit
from ..core.bench import GENERATOR_KIND, PATTERN_KIND, SCOPE_KIND, WATTMETER_KIND, scope_lab
from ..core.oscilloscope import wired_scope_probes
from ..core.physics_parameters import ILLUMINANCE_PROPERTY, PHOTORESISTOR_KIND
from ..core.ports import NET_LABEL_KIND, PORT_PIN, implicit_rail_voltage
from ..core.recent_files import RecentFiles
from ..core.schematic_drawings import MAX_DRAWINGS, normalize_drawing_style, normalize_schematic_drawing
from ..core.schematic_geometry import DEFAULT_WIRE_ROUTING, WIRE_ROUTING_STYLES, strip_schematic_geometry
from ..core.schematic_images import MAX_SCHEMATIC_IMAGES
from ..core.sheet_revisions import initialize_sheet_revisions, revise_sheets
from ..core.sheets import DEFAULT_SHEET_HEIGHT, DEFAULT_SHEET_WIDTH, MAX_SHEETS, project_sheets
from ..core.simulation_exclusion import is_excluded_from_simulation, simulation_circuit
from ..core.sml_format import SML_EXTENSION
from ..core.variants import MOMENTARY_SWITCH
from ..examples import ExampleProject, available_examples
from ..paths import data_directory, resource_path
from ..pcb.footprint_assignments import ComponentFootprintAssignments
from ..pcb.project import footprint_component_catalog
from ..pcb.simulation_links import SimulationPcbLinks
from ..services.dc_preview import DcPreview
from ..services.data_sync import SyncConfig
from ..services.controller_runtime import ControllerImage, ControllerRuntimeGroup
from ..services.runtime import RuntimeProcess
from ..services.tasks import BackgroundTask
from .canvas import BOARDS, CircuitScene, CircuitView
from .center_guides import CENTER_GUIDE_SETTING, CenterGuideSettings
from .component_preview import ComponentPreviewWindow
from .component_shortcuts import component_categories
from .connection_tools import ConnectionTools, add_sheet_connector_menu
from .data_sync import SyncController, SyncFields
from .differential_pair_prompt import prompt_differential_pair
from .dock_edges import DockEdgeControls
from .editor import CodePanel
from .editor_grid import format_length_mm
from .editor_menu import EditorMenu
from .editor_preferences import (AUTOSAVE_MINUTES_SETTING, AUTOSAVE_SECONDS_SETTING, DEFAULT_GRID_RESOLUTION,
                                 DEFAULT_SCHEMATIC_ROTATION_STEP, GRID_RESOLUTIONS, GRID_RESOLUTION_SETTING,
                                 CanvasCrosshair, editor_preferences)
from .editor_workspace import CodeEditorWindow
from .foldable_panels import FoldablePanels
from .library_archive import LibraryArchiveMenu
from .oscilloscope import Oscilloscope
from .panels import InspectorPanel, InstrumentPanel, LibraryPanel, OutputPanel
from .port_symbols import port_layout
from .quick_parts import (DRAWING_ACTIONS, MEASURE_TOOL, QUICK_PART_GROUPS, RIGHT_PIN_PORT_TOOLS,
                          WIRING_ACTIONS, QuickPartsPalette)
from .schematic_colors import SchematicColorsDialog
from .schematic_drawing_properties import DRAWING_PROPERTIES_SETTING, SchematicDrawingProperties
from .schematic_grid import (GRID_SPACINGS, GRID_SPACING_SETTING, GRID_STYLES, GRID_STYLE_SETTING,
                             SchematicGridSettings)
from .schematic_images import (SCHEMATIC_IMAGE_TOOL, SchematicImageLibrary, read_schematic_image_file,
                               schematic_image_size)
from .schematic_measurement import MEASUREMENT_UNIT_SETTING, MEASUREMENT_UNITS
from .sheet_controls import SheetProperties, SheetSettings, SheetTabs
from .support_dialog import SupportDialog
from .theme import THEME_LABELS, apply_theme, saved_theme

TARGETS = {"uno": "uno", "nano": "nano", "mega2560": "mega2560", "yd-esp32-s3": "esp32s3"}
COMPILER_PROFILES = {
    "uno": "Arduino Uno",
    "nano": "Arduino Nano",
    "mega2560": "Arduino Mega 2560",
    "esp32s3": "ESP32-S3",
    "yd-n16r8": "YD N16R8 compile profile",
    "esp32": "ESP32 (classic, browser workspace)",
}
# A first ESP32 core build on a memory-constrained host can exceed ten minutes.
DESKTOP_COMPILE_TIMEOUT = 1200
_SCHEMATIC_COPY_TOKEN = "application/x-simulab-schematic-copy"
_SCHEMATIC_EXPORTS = {
    "pdf": ("PDF", (".pdf",)),
    "png": ("PNG", (".png",)),
    "jpeg": ("JPEG", (".jpg", ".jpeg")),
}


class MainWindow(QMainWindow):
    """@brief Inject a catalogue, local data directory and optional compiler service.
    @param registry Reusable component registry, including caller-selected plugins.
    @param data_dir Local workspace and private compiler data directory.
    @param compiler Optional service implementing status/compile/fetch_artifact/close.
    @param restore Restore native recovery/settings if present.
    """

    def __init__(self, registry, *, data_dir=None, compiler=None, restore=True):
        super().__init__()
        self.registry = registry
        self.data_dir = data_directory(data_dir)
        self._settings = self._read_settings()
        if not restore:
            retain = ("dataSync", AUTOSAVE_SECONDS_SETTING, AUTOSAVE_MINUTES_SETTING)
            self._settings = {key: self._settings[key] for key in retain if key in self._settings}
        self.data_sync = SyncController(self.data_dir, SyncConfig.from_settings(self._settings), self)
        saved = self._settings.get("savedWorkspace")
        source = saved.get("path") if isinstance(saved, dict) else None
        # Load the library and workspaces only after applying incoming design revisions.
        self.data_sync.start(Path(source) if isinstance(source, str) else None)
        self._schematic_images = SchematicImageLibrary(self.data_dir)
        self._pending_image: QImage | None = None
        self._schematic_drawing_kind = ""
        self._schematic_drawing_text = ""
        self.recent_files = RecentFiles(self.data_dir / "recent-files.json")
        self._pcb_links = SimulationPcbLinks(self.data_dir / "pcb-links")
        self.component_library = ComponentLibrary(self.data_dir / "components", registry)
        self.footprint_assignments = ComponentFootprintAssignments(self.data_dir / "footprint-assignments")
        component_notices = self.component_library.load()
        self.document = new_workspace(registry)
        self.history = History(self.document["circuit"])
        self.file_path: Path | None = None
        self.dirty = False
        self.generation = 0
        self.runtime_owner: str | None = None
        self.runtime_state = "unloaded"
        self.runtime = RuntimeProcess(parent=self)
        self.runtime.message.connect(self._runtime_message)
        self.runtime.failed.connect(self._runtime_error)
        self.controller_runtime = ControllerRuntimeGroup(self)
        self.controller_runtime.changed.connect(self._controller_runtime_changed)
        self.controller_runtime.reported.connect(self._controller_runtime_reported)
        self.controller_runtime.bus_frame.connect(self._controller_bus_frame)
        self.dc_preview = DcPreview(parent=self)
        self.dc_preview.updated.connect(self._apply_dc_preview)
        self.dc_preview.failed.connect(self._dc_preview_error)
        self._held_buttons: set[str] = set()
        self._load_request = None
        self._start_session = None
        self._speed_mode = "maximum"
        self._loaded_key = None
        self._last_build = None
        self._clipboard = None
        self._clipboard_revision = 0
        self._selection_clipboard_revision = 0
        self._image_clipboard_token = None
        self._system_clipboard = QApplication.clipboard()
        self._system_clipboard.dataChanged.connect(self._clipboard_changed)
        self._tasks: set[BackgroundTask] = set()
        self._compiler = compiler
        self._compiler_lock = threading.Lock()
        self._compile_cancel = threading.Event()
        self._busy = False
        self._closing = False
        self._updating = False
        self._startup_canvas_fit = False
        self._component_workspace = None
        self._footprint_drawing = None
        self._pcb_workspace = None
        self._simulation_3d = None
        self._oscilloscope: Oscilloscope | None = None
        self._bus_monitor = None
        self.thread_pool = QThreadPool(self)
        self.thread_pool.setMaxThreadCount(3)
        try:
            self._drawing_defaults = normalize_drawing_style(self._settings.get(DRAWING_PROPERTIES_SETTING))
        except ValueError:
            self._drawing_defaults = normalize_drawing_style()
        self.editor_preferences = editor_preferences()
        self.editor_preferences.set_center_guides(CenterGuideSettings.from_profile(self._settings))
        self.editor_preferences.set_unit(self._settings.get("editorUnit", "mm"))
        self.editor_preferences.set_measurement_unit(self._settings.get(MEASUREMENT_UNIT_SETTING,
                                                                         self.editor_preferences.unit))
        self.editor_preferences.set_cursor_mode(self._settings.get("canvasCursor", "arrow"))
        self.editor_preferences.set_rotation_step(self._settings.get("schematicRotationStep", DEFAULT_SCHEMATIC_ROTATION_STEP))
        self.editor_preferences.load_autosave_interval(self._settings)
        self.editor_preferences.set_grid_resolution(self._settings.get(GRID_RESOLUTION_SETTING, DEFAULT_GRID_RESOLUTION))
        self.editor_preferences.set_schematic_colors(self._settings.get("schematicColors"))
        self._theme_name = saved_theme(self._settings)
        self.resize(1540, 960)
        self.setMinimumSize(1000, 650)
        self.setObjectName("SimuLabDesktopWindow")
        self._build_ui()
        if component_notices:
            for notice in component_notices:
                self.output.append(notice)
            self._notice(f"Component library reported {len(component_notices)} issue(s). See Output.")
        self._build_menus()
        if QApplication.instance().property("simulabTheme") != self._theme_name:
            self._set_theme(self._theme_name)
        self._build_simulation_controls()
        self.autosave_timer = QTimer(self)
        self.autosave_timer.setSingleShot(True)
        self.autosave_timer.setInterval(900)
        self.autosave_timer.timeout.connect(self._autosave)
        self.periodic_save_timer = QTimer(self)
        self.periodic_save_timer.timeout.connect(self._autosave_open_tasks)
        self._periodic_save_running = False
        self.editor_preferences.autosave_seconds_changed.connect(self._start_periodic_save)
        self._start_periodic_save(self.editor_preferences.autosave_seconds)
        self._set_document(self.document, dirty=False)
        if restore:
            self._restore_layout()
            self._restore_workspace()
        else:
            self.code_window.show()
        self._title()
        self.data_sync.reported.connect(self._sync_status)
        if self.data_sync.config.enabled:
            # Start the first interval after the editor's save timer is running.
            if self.data_sync.timer.isActive():
                self.data_sync.timer.start()
            self._sync_status(self.data_sync.status)

    @property
    def project(self):
        return self.document["circuit"]

    def _build_ui(self):
        self.scene = CircuitScene(self.registry, image_loader=self._schematic_images.pixmap)
        self.view = CircuitView(self.scene)
        self.view.set_measurement_unit(self.editor_preferences.measurement_unit)
        self.editor_preferences.measurement_unit_changed.connect(self.view.set_measurement_unit)
        self._canvas_crosshair = CanvasCrosshair(self.view.viewport(), self.editor_preferences)
        self.view.setObjectName("HardwareCanvas")
        self.component_preview = ComponentPreviewWindow(self)
        available_parts = self.registry.definitions
        tools = {SCHEMATIC_IMAGE_TOOL, MEASURE_TOOL, *WIRING_ACTIONS, *DRAWING_ACTIONS}
        tools.update(tool for tool, port_kind in RIGHT_PIN_PORT_TOOLS.items() if port_kind in available_parts)
        groups = tuple((heading, tuple(entry for entry in entries if entry[0] in available_parts or entry[0] in tools))
                       for heading, entries in QUICK_PART_GROUPS)
        quick_artwork = {kind: available_parts[kind].get("symbol", {}).get("artwork", ())
                         for _, entries in groups for kind, _, _ in entries if kind in available_parts}
        self.quick_parts = QuickPartsPalette(groups, self, artwork=quick_artwork)
        self.quick_parts.place_requested.connect(self._use_schematic_tool)
        self.quick_parts.cancel_requested.connect(self.view.cancel_pending_interaction)
        self._differential_pair_prefix = None
        self.view.component_picked.connect(self._preview_canvas_pick)
        canvas_panel = QWidget()
        canvas_layout = QVBoxLayout(canvas_panel)
        canvas_layout.setContentsMargins(0, 0, 0, 0)
        canvas_layout.setSpacing(0)
        canvas_layout.addWidget(self.view, 1)
        self.sheet_controls = SheetTabs(canvas_panel)
        self.sheet_controls.sheet_selected.connect(self._show_sheet)
        self.sheet_controls.add_requested.connect(self._add_sheet)
        self.sheet_controls.rename_requested.connect(self._rename_sheet)
        self.sheet_controls.delete_requested.connect(self._delete_sheet)
        self.sheet_controls.move_requested.connect(self._move_sheet)
        canvas_layout.addWidget(self.sheet_controls)
        self.simulation_toolbar = QToolBar("Simulation controls", canvas_panel)
        self.simulation_toolbar.setObjectName("simulation-toolbar")
        self.simulation_toolbar.setMovable(False)
        self.simulation_toolbar.setFloatable(False)
        canvas_layout.addWidget(self.simulation_toolbar)
        self.setCentralWidget(canvas_panel)

        self.code = CodePanel()
        self.code.changed.connect(self._source_changed)
        self.code.file_renamed.connect(self._rename_source_breakpoints)
        self.code.build_requested.connect(lambda: self.build_code(False))
        self.code.run_requested.connect(self.run_code)
        self.code.stop_requested.connect(self.stop_simulation)

        self.library = LibraryPanel(self.registry, edit_actions=self._component_library_edit_actions)
        self.library.place_requested.connect(self.place_component)
        self.library.edit_requested.connect(self._edit_library_component)
        self.library.preview_requested.connect(self._preview_library_component)
        self.library.preview_cleared.connect(lambda: self.component_preview.clear("library"))
        tool_scroll = QScrollArea()
        tool_scroll.setObjectName("schematic-tools-scroll")
        tool_scroll.setFrameShape(QFrame.Shape.NoFrame)
        tool_scroll.setWidgetResizable(True)
        tool_scroll.setWidget(self.quick_parts)
        self.schematic_sidebar = FoldablePanels(
            (("Components", self.library), ("Schematic Tools", tool_scroll)), heights=(490, 300),
        )
        self.schematic_sidebar.setObjectName("schematic-sidebar")
        self.schematic_sidebar.expansion_changed.connect(self._sidebar_expansion_changed)
        self.inspector = InspectorPanel(self.registry)
        self.inspector.component_edited.connect(self._edit_component)
        self.sheet_properties = SheetProperties()
        self.sheet_properties.sheet_edited.connect(self._apply_sheet_edit)
        self.sheet_properties.custom_size_requested.connect(self._edit_sheet)
        self.properties_stack = QStackedWidget()
        self.properties_stack.addWidget(self.sheet_properties)
        self.properties_stack.addWidget(self.inspector)
        self.drawing_properties = SchematicDrawingProperties()
        self.drawing_properties.property_edited.connect(self._edit_schematic_drawing_property)
        self.properties_stack.addWidget(self.drawing_properties)
        cancel_drawing = QShortcut(QKeySequence(Qt.Key.Key_Escape), self.drawing_properties)
        cancel_drawing.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        cancel_drawing.activated.connect(self.view.cancel_pending_interaction)
        self.code_window = CodeEditorWindow(self.code, self)
        self.output = OutputPanel()
        self.instruments = InstrumentPanel(registry=self.registry)
        self.instruments.action_requested.connect(self._instrument_action)
        self.docks = {}
        for key, title, widget, area in [("library", "Schematic Sidebar", self.schematic_sidebar, Qt.DockWidgetArea.LeftDockWidgetArea), ("inspector", "Properties", self.properties_stack, Qt.DockWidgetArea.RightDockWidgetArea), ("output", "Output", self.output, Qt.DockWidgetArea.BottomDockWidgetArea), ("instruments", "Wired instruments", self.instruments, Qt.DockWidgetArea.BottomDockWidgetArea)]:
            dock = QDockWidget(title, self)
            dock.setObjectName("dock-" + key)
            dock.setWidget(widget)
            self.addDockWidget(area, dock)
            self.docks[key] = dock
        self.tabifyDockWidget(self.docks["output"], self.docks["instruments"])
        self.docks["output"].raise_()
        self.resizeDocks([self.docks["library"], self.docks["inspector"]], [230, 265], Qt.Orientation.Horizontal)
        self.resizeDocks([self.docks["output"]], [200], Qt.Orientation.Vertical)
        # Output is opened by a build/check/instrument action, giving Hardware the initial height.
        self.docks["output"].hide()
        self.docks["instruments"].hide()
        self.dock_edges = DockEdgeControls(
            self, self.view, left=self.docks["library"], right=self.docks["inspector"],
        )
        self.scene.project_edited.connect(self.commit_project)
        self.scene.selection_changed.connect(self._selection_changed)
        self.view.drawingCreated.connect(self._insert_schematic_drawing)
        self.view.schematicDrawingToolChanged.connect(self._drawing_tool_changed)
        self.scene.request_place.connect(self._place_component_at_pointer)
        self.scene.matching_ports_requested.connect(self._show_matching_ports)
        self.scene.command_requested.connect(self._canvas_command)
        self.scene.caption_moved.connect(self._move_caption)
        self.scene.keypad_toggled.connect(self._toggle_keypad)
        self.scene.piezo_knocked.connect(self._tap_piezo)
        self.scene.firmware_requested.connect(self._load_controller_firmware, Qt.ConnectionType.QueuedConnection)
        self.scene.reference_firmware_requested.connect(self._load_controller_reference, Qt.ConnectionType.QueuedConnection)
        self.scene.device_toggled.connect(self._toggle_device)
        self.scene.instrument_requested.connect(self._open_instrument)
        self.scene.notice.connect(self._notice)
        self.state_label = QLabel("No firmware loaded")
        self.time_label = QLabel("0.000 s")
        self.selection_label = QLabel("0 parts · 0 wires")
        self.progress = QProgressBar()
        self.progress.setObjectName("compiler-progress-line")
        self.progress.setAccessibleName("Compiler progress")
        self.progress.setFixedHeight(3)
        self.progress.setTextVisible(False)
        self.progress.setMaximumWidth(240)
        self.progress.hide()
        self.firmware_label = QLabel("Source: no firmware")
        self.firmware_label.setObjectName("muted")
        self.statusBar().addPermanentWidget(self.progress)
        self.statusBar().addPermanentWidget(self.selection_label)
        self.statusBar().addPermanentWidget(self.firmware_label)
        self.statusBar().addPermanentWidget(self.state_label)
        self.statusBar().addPermanentWidget(self.time_label)
        self.statusBar().showMessage("Wheel zoom · right-drag pan · click a pin, then a pin or wire")

    def _action(self, text, callback, shortcut=None, *, in_editor=False):
        action = QAction(text, self)
        action.triggered.connect(callback)
        if shortcut:
            action.setShortcut(shortcut)
            if in_editor:
                self.code_window.addAction(action)
        return action

    def _build_file_menu(self):
        file_menu = self.menuBar().addMenu("&File")
        file_menu.setObjectName("file-menu")
        file_menu.addActions((
            self._action("&New", self.new_project, QKeySequence.StandardKey.New, in_editor=True),
            self._action("&Open", self.open_project, QKeySequence.StandardKey.Open, in_editor=True),
            self._action("&Import", self.import_project),
        ))
        self.recent_menu = file_menu.addMenu("&Recent")
        self.recent_menu.setObjectName("recent-files-menu")
        self.recent_menu.setToolTipsVisible(True)
        self.recent_menu.aboutToShow.connect(self._refresh_recent_menu)
        self._refresh_recent_menu()
        examples = file_menu.addMenu("&Example")
        examples.setObjectName("examples-menu")
        examples.setToolTipsVisible(True)
        projects, warnings = available_examples()
        groups = {"": examples}
        for project in projects:
            if project.category not in groups:
                group = examples.addMenu(project.category)
                group.setToolTipsVisible(True)
                groups[project.category] = group
            label = project.title
            if project.availability == "hardware-required":
                label += " (hardware required)"
            action = self._action(label, lambda _checked=False, item=project: self.open_example(item))
            action.setData(project.identifier)
            action.setToolTip(project.notes)
            groups[project.category].addAction(action)
        for warning in warnings:
            self.output.append(warning)
        file_menu.addActions((
            self._action("&Save", self.save_project, QKeySequence.StandardKey.Save, in_editor=True),
            self._action("Save &As", lambda: self.save_project(save_as=True), QKeySequence.StandardKey.SaveAs, in_editor=True),
        ))
        export_menu = file_menu.addMenu("Ex&port")
        export_menu.setObjectName("schematic-export-menu")
        for file_format, (label, _) in _SCHEMATIC_EXPORTS.items():
            action = self._action(f"{label}…", lambda _checked=False, value=file_format: self.export_schematic(value))
            export_menu.addAction(action)
        file_menu.addSeparator()
        preview = self._action("Print Pre&view…", self._print_schematic)
        preview.setObjectName("schematicPrintPreview")
        print_action = self._action("Prin&t…", self._print_schematic, QKeySequence.StandardKey.Print)
        print_action.setObjectName("schematicPrint")
        file_menu.addActions((preview, print_action))
        file_menu.addSeparator()
        file_menu.addAction(self._action("E&xit", self.close, QKeySequence.StandardKey.Quit))

    def _build_menus(self):
        self._build_file_menu()
        workspace_menu = self.menuBar().addMenu("&Workspace")
        workspace_menu.addAction(self._action("New sheet…", self._add_sheet))
        workspace_menu.addAction(self._action("Sheet settings…", self._edit_sheet))
        add_sheet_connector_menu(workspace_menu, self._begin_component_placement)
        self.wiring_menu = ConnectionTools(workspace_menu)
        self.wiring_menu.place_requested.connect(self._begin_component_placement)
        self._refresh_wiring_menu()
        workspace_menu.addMenu(self.wiring_menu)
        workspace_menu.addSeparator()
        for title, callback in (
            ("Export circuit JSON…", self.export_circuit),
            ("Export canvas PNG…", self.export_image),
        ):
            workspace_menu.addAction(self._action(title, callback))
        edit = self.menuBar().addMenu("&Edit")
        self.undo_action = self._action("Undo", self.undo, QKeySequence.StandardKey.Undo)
        self.redo_action = self._action("Redo", self.redo, QKeySequence.StandardKey.Redo)
        edit.addAction(self.undo_action)
        edit.addAction(self.redo_action)
        edit.addSeparator()
        for label, command in [("Copy selection", "copy"), ("Paste selection", "paste"), ("Duplicate", "duplicate"), ("Rotate 90°", "rotate"), ("Delete selection", "delete"), ("Select all", "select_all")]:
            edit.addAction(self._action(label, lambda _checked=False, value=command: self._canvas_command(value)))
        edit.addAction(self._action("Global parameters…", self._edit_global_parameters))
        edit.addAction(self._action("Schematic colors…", self._edit_schematic_colors))
        self.unit_group = self._display_preference_menu(
            edit, "Unit", (("mm", "Millimetres (mm)"), ("mil", "Mils (mil)")),
            self.editor_preferences.unit, self._set_editor_unit,
        )
        routing_menu = edit.addMenu("Wire routing")
        self.route_group = QActionGroup(self)
        route = self._settings.get("wireRouting")
        route = route if isinstance(route, str) and route in WIRE_ROUTING_STYLES else DEFAULT_WIRE_ROUTING
        self.scene.set_wire_routing(route)
        for style, label in WIRE_ROUTING_STYLES.items():
            action = self._action(label, lambda _checked=False, value=style: self._set_wire_routing(value))
            action.setCheckable(True)
            self.route_group.addAction(action)
            action.setChecked(style == route)
            routing_menu.addAction(action)
        view_menu = self.menuBar().addMenu("&View")
        view_menu.addAction(self._action("Fit Canvas", self.view.fit_sheet, "Ctrl+0"))
        view_menu.addAction(self._action("Fit circuit", self.view.fit_circuit))
        self._add_schematic_grid_menu(view_menu)
        self.cursor_group = self._display_preference_menu(
            view_menu, "Cursor", (("arrow", "Standard pointer"), ("small", "Small crosshair"),
                                  ("large", "Large crosshair")),
            self.editor_preferences.cursor_mode, self._set_canvas_cursor,
        )
        view_menu.addAction(self._action("Reannotate", self._reannotate))
        self.code_action = self._action("Code Editor", self._toggle_code_editor)
        self.code_action.setCheckable(True)
        self.code_window.visibilityChanged.connect(self.code_action.setChecked)
        view_menu.addAction(self.code_action)
        self.quick_parts_action = self._action("Schematic Tools", self._toggle_quick_parts)
        self.quick_parts_action.setObjectName("quick-parts-action")
        self.quick_parts_action.setCheckable(True)
        self.quick_parts.visibility_changed.connect(self.quick_parts_action.setChecked)
        view_menu.addAction(self.quick_parts_action)
        wiring_separator = self.wiring_menu.insertSeparator(self.wiring_menu.actions()[0])
        self.wiring_menu.insertAction(wiring_separator, self.quick_parts_action)
        for dock in self.docks.values():
            view_menu.addAction(dock.toggleViewAction())
        view_menu.addAction(self._action("Restore panels", self._restore_panels))
        theme_menu = view_menu.addMenu("Theme")
        theme_menu.setObjectName("theme-menu")
        self.theme_group = QActionGroup(self)
        self.theme_actions = {}
        for name, label in THEME_LABELS.items():
            action = self._action(label, lambda _checked=False, value=name: self._set_theme(value))
            action.setCheckable(True)
            self.theme_group.addAction(action)
            action.setChecked(name == self._theme_name)
            theme_menu.addAction(action)
            self.theme_actions[name] = action
        self.menuBar().addMenu(EditorMenu(
            self, show_internal=self.code_window.show_editor,
            current_source=lambda: (self.code.files(), self.document["board"]), notify=self._notice,
        ))
        tools = self.menuBar().addMenu("&Tools")
        tools.setObjectName("tools-menu")
        tools.addAction(self._action("Check circuit", self.check_circuit, "Ctrl+Shift+C"))
        tools.addAction(self._action("Oscilloscope", self._open_oscilloscope))
        tools.addAction(self._action("Signal Generator", lambda: self._begin_component_placement(GENERATOR_KIND)))
        for name, kind in (("Pattern Generator", PATTERN_KIND), ("DC Voltmeter", "voltmeter"),
                           ("DC Ammeter", "ammeter"), ("DC Wattmeter", WATTMETER_KIND),
                           ("Serial Monitor", "serial-monitor")):
            tools.addAction(self._action(name, lambda _checked=False, instrument=kind: self._begin_component_placement(instrument)))
        tools.addAction(self._action("1 kHz Oscilloscope Lab", self._open_scope_lab))
        tools.addAction(self._action("I²C / SPI Monitor", self._open_bus_monitor))
        self._schematic_instrument_actions = tuple(tools.actions())
        build_pcb = self._action("Create PCB from Simulation", self._create_pcb_from_simulation)
        build_pcb.setObjectName("createPcbFromSimulation")
        tools.addAction(build_pcb)
        tools.addAction(self._action("Compiler settings…", self._compiler_settings))
        tools.addAction(self._action("Check installed toolchain", self._check_compiler))
        tools.addAction(self._action("Install component library…", self._install_library))
        tools.addAction(self._action("Load component plugin…", self._load_plugin))
        tools.addAction(self._action("Sync designs now", self._sync_now))
        service = self.menuBar().addMenu("Se&rvice")
        service.setObjectName("service-menu")
        service.setToolTipsVisible(True)
        model_development = self._action("Model Development", self._open_component_workspace)
        model_development.setToolTip("Open the component and footprint editors")
        service.addAction(model_development)
        simulation_3d = self._action("3D simulation", self._open_simulation_3d)
        simulation_3d.setObjectName("simulation3dAction")
        simulation_3d.setToolTip("Open the 3D model and robot workspace")
        service.addAction(simulation_3d)
        service.addAction(self._action("PCB Design", self._open_pcb_workspace))
        linked_board = self._action("Open Linked PCB", self._open_linked_pcb)
        linked_board.setEnabled(False)
        linked_board.setToolTip("Open the current schematic's editable PCB project.")
        service.addAction(linked_board)
        service.aboutToShow.connect(lambda: linked_board.setEnabled(self._linked_pcb is not None))
        library_menu = LibraryArchiveMenu(self, self.component_library, self.data_dir,
                                          notify=self._notice, show_error=self._error)
        library_menu.imported.connect(self._on_library_archive_imported)
        self.menuBar().addMenu(library_menu)
        simulation = self.menuBar().addMenu("&Simulation")
        profiles = simulation.addMenu("Compiler target")
        self.profile_group = QActionGroup(self)
        self.profile_actions = {}
        for profile, label in COMPILER_PROFILES.items():
            action = self._action(label, lambda _checked=False, value=profile: self._board_changed(value))
            action.setCheckable(True)
            action.setEnabled(profile != "esp32")
            self.profile_group.addAction(action)
            self.profile_actions[profile] = action
            profiles.addAction(action)
        simulation.addAction(self._action("Build current source", lambda: self.build_code(False), "Ctrl+B", in_editor=True))
        simulation.addAction(self._action("Build and run current source", self.run_code, "F5", in_editor=True))
        simulation.addAction(self._action("Load successful build", self.load_build))
        simulation.addAction(self._action("Load firmware file…", self.load_firmware))
        simulation.addAction(self._action("Load reference firmware", self.load_reference))
        simulation.addAction(self._action("Start / resume loaded image", self.start_loaded))
        simulation.addAction(self._action("Pause", self.pause_simulation, "F6", in_editor=True))
        simulation.addAction(self._action("Stop", self.stop_simulation, "Shift+F5", in_editor=True))
        simulation.addAction(self._action("Reset loaded image", self.reset_simulation))
        speed_menu = simulation.addMenu("Execution speed")
        speed_group = QActionGroup(self)
        for label, mode in [("Maximum throughput", "maximum"), ("Pace to real time", "realtime")]:
            action = self._action(label, lambda _checked=False, value=mode: self.set_speed(value))
            action.setCheckable(True)
            action.setChecked(mode == self._speed_mode)
            speed_group.addAction(action)
            speed_menu.addAction(action)
        self._schematic_simulation_actions = tuple(simulation.actions())
        update_pcb = self._action("Update PCB", self._update_pcb_from_simulation)
        update_pcb.setObjectName("updatePcbFromSimulation")
        update_pcb.setStatusTip("Open the PCB and synchronize it with the current schematic.")
        self.menuBar().addAction(update_pcb)
        support_menu = self.menuBar().addMenu("Su&pport")
        support_menu.addAction(self._action("Submit support report…", self._show_support))
        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction(self._action("Controls and model limits", self._show_help))
        help_menu.addAction(self._action("About SimuLab Desktop", lambda: QMessageBox.about(self, "SimuLab Desktop", f"SimuLab Desktop {__version__}\nNative Python/Qt circuit studio.\nReal AVR8js and official Espressif WASM in an isolated Node process.\nLocal workspaces with optional Git sync.")))

    def _build_simulation_controls(self):
        self.build_action = self._action("Build", lambda: self.build_code(False))
        self.run_action = self._action("▶ Run code", self.run_code)
        self.start_image_action = self._action("▶ Start image", self.start_loaded)
        self.start_image_action.setVisible(False)
        self.simulation_toolbar.addActions((
            self.build_action,
            self.run_action,
            self.start_image_action,
            self._action("Ⅱ Pause", self.pause_simulation),
            self._action("■ Stop", self.stop_simulation),
            self._action("↻ Reset", self.reset_simulation),
        ))

    def _read_settings(self):
        try:
            value = json.loads((self.data_dir / "settings.json").read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (ValueError, OSError):
            return {}

    def _restore_workspace(self):
        recovery = self.data_dir / "recovery.simulab.json"
        if not recovery.is_file():
            return
        try:
            snapshot = load_document_snapshot(recovery, self.registry)
        except (ValueError, OSError) as error:
            self.output.append(f"Recovery could not be loaded: {error}")
            return
        saved = self._settings.get("savedWorkspace")
        if isinstance(saved, dict) and saved.get("recoveryRevision") == snapshot.revision:
            source, revision = saved.get("path"), saved.get("fileRevision")
            if isinstance(source, str) and isinstance(revision, str):
                path = Path(source)
                try:
                    received = self.data_sync.last
                    if received and any(self.data_sync.service.files.path(key) == path
                                        for key in received.downloaded if key.lower().endswith(".sml")):
                        # The last session closed cleanly and only its named project
                        # changed remotely. Reopen the received revision, not an old draft.
                        revision = document_revision(path)
                    saved_snapshot = (load_document_snapshot(path, self.registry)
                                      if path.is_absolute() and revision and document_revision(path) == revision else None)
                    if saved_snapshot is not None and saved_snapshot.assets is not None:
                        self._schematic_images.validate_embedded(saved_snapshot.assets)
                        self._schematic_images.stage_embedded(saved_snapshot.assets)
                except (ValueError, OSError, RuntimeError):
                    saved_snapshot = None
                if saved_snapshot is not None and saved_snapshot.revision == revision:
                    if saved_snapshot.assets is not None:
                        self._set_document(saved_snapshot.document, dirty=False, path=path, file_revision=revision)
                        self._notice(f"Reopened {path}")
                    else:
                        self._set_document(snapshot.document, dirty=True, image_directory=path.parent,
                                           modified_source=path)
                        self._restore_pcb_link(path)
                        self._notice("Recovered the legacy workspace. Use Save to create its SML file.")
                    return
        received = self.data_sync.last
        if received and received.downloaded:
            # Device paths never travel with the project. Reopen a received SML
            # as saved only if it contains this exact recovery document.
            for key in received.downloaded:
                if not key.lower().endswith(".sml"):
                    continue
                try:
                    path = self.data_sync.service.files.path(key)
                    candidate = self._validated_workspace(path)
                    if not self._matches_recovery(candidate.document, snapshot.document):
                        continue
                    self._schematic_images.stage_embedded(candidate.assets)
                except (ValueError, OSError, RuntimeError):
                    continue
                self._set_document(snapshot.document, dirty=False, path=path, file_revision=candidate.revision)
                self._record_recent_file(path)
                self._notice(f"Reopened synced workspace {path}")
                return
        self._set_document(snapshot.document, dirty=True, modified_source=recovery)
        self._restore_pcb_link(recovery, revision=snapshot.revision)
        self._notice("Recovered the last native workspace. Save it to a project file when ready.")

    @staticmethod
    def _matches_recovery(saved, recovered):
        """@brief Compare work including the automatic title fields added on first open."""
        if saved == recovered:
            return True
        day = None
        # A download has a new modification time. Reuse only the date that
        # the originating editor filled in on an undated sheet.
        for before, after in zip(project_sheets(saved["circuit"]), project_sheets(recovered["circuit"])):
            if not before.get("titleBlock", {}).get("date"):
                try:
                    day = date.fromisoformat(after.get("titleBlock", {}).get("date", ""))
                except (TypeError, ValueError):
                    return False
                break
        initialized = initialize_sheet_revisions(saved["circuit"], day=day)
        return {**saved, "circuit": initialized} == recovered

    def _restore_layout(self):
        try:
            if self._settings.get("geometry"):
                self.restoreGeometry(QByteArray.fromBase64(self._settings["geometry"].encode("ascii")))
            if self._settings.get("state"):
                self.restoreState(QByteArray.fromBase64(self._settings["state"].encode("ascii")))
            if self._settings.get("codeGeometry"):
                self.code_window.restoreGeometry(QByteArray.fromBase64(self._settings["codeGeometry"].encode("ascii")))
        except (ValueError, TypeError, AttributeError):
            pass
        self.code_window.setVisible(self._settings.get("codeVisible", True) is not False)
        self.schematic_sidebar.restore_layout(self._settings.get("schematicSidebar"))

    def _toggle_quick_parts(self, visible):
        if visible:
            self.docks["library"].show()
        self.schematic_sidebar.set_expanded(1, visible)

    def _sidebar_expansion_changed(self, index, expanded):
        if index == 0 and not expanded:
            self.component_preview.clear("library")

    def _use_schematic_tool(self, kind):
        if kind == MEASURE_TOOL:
            self._pending_image = None
            self.view.begin_measurement()
        elif kind in DRAWING_ACTIONS:
            self._activate_schematic_drawing_tool(kind)
        else:
            self._begin_component_placement(kind)

    def _toggle_code_editor(self, show):
        if show:
            self.code_window.show_editor()
        else:
            self.code_window.hide()

    def _title(self):
        self.setWindowTitle(f"{'● ' if self.dirty else ''}{self.project['name']} — SimuLab Desktop")
        self.undo_action.setEnabled(self.history.can_undo)
        self.redo_action.setEnabled(self.history.can_redo)

    def _notice(self, message):
        self.statusBar().showMessage(message, 15000)

    def _sync_status(self, message):
        self.output.append(message)
        self._notice(message)

    def _sync_now(self):
        if not self.data_sync.config.enabled:
            self._edit_global_parameters(sync_tab=True)
            return
        self._autosave_open_tasks()
        self._notice("Checking the design repository…")
        self.data_sync.request(force=True)

    def _refresh_sheets(self, *, reset_properties=False):
        sheets = project_sheets(self.project)
        self.sheet_controls.set_sheets(sheets, self.scene.sheet_id)
        self.sheet_properties.set_sheet(self._active_sheet(sheets), self.project["name"], reset=reset_properties)

    def _show_sheet(self, sheet_id):
        if self.scene.set_sheet(sheet_id):
            self.component_preview.clear()
            self.view.cancel_pending_interaction()
            self._refresh_sheets()
            self.view.fit_sheet()
            self.view.setFocus()

    def _add_sheet(self):
        sheets = project_sheets(self.project)
        if len(sheets) >= MAX_SHEETS:
            self._notice(f"A workspace can contain up to {MAX_SHEETS} sheets.")
            return
        used_ids = {sheet["id"] for sheet in sheets}
        used_names = {sheet["name"] for sheet in sheets}
        number = 2
        while f"sheet-{number}" in used_ids or f"Sheet {number}" in used_names:
            number += 1
        template = {"id": f"sheet-{number}", "name": f"Sheet {number}",
                    "width": DEFAULT_SHEET_WIDTH, "height": DEFAULT_SHEET_HEIGHT}
        dialog = SheetSettings(template, self, creating=True, project_name=self.project["name"])
        if dialog.exec() == QDialog.DialogCode.Accepted:
            sheet = dialog.metadata()
            project = {**self.project, "sheets": [*sheets, sheet]}
            self.commit_project(project)
            if any(entry["id"] == sheet["id"] for entry in project_sheets(self.project)):
                self._show_sheet(sheet["id"])

    def _edit_sheet(self):
        dialog = SheetSettings(self._active_sheet(), self, project_name=self.project["name"])
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._apply_sheet_edit(dialog.metadata())

    def _apply_sheet_edit(self, updated):
        sheets = project_sheets(self.project)
        for index, sheet in enumerate(sheets):
            if sheet["id"] == updated["id"] and updated != sheet:
                sheets[index] = updated
                self.commit_project({**self.project, "sheets": sheets})
                return

    def _rename_sheet(self, sheet_id):
        sheet = next((entry for entry in project_sheets(self.project) if entry["id"] == sheet_id), None)
        if sheet is None:
            return
        name, accepted = QInputDialog.getText(self, "Rename sheet", "Sheet name", text=sheet["name"])
        if accepted and (name := name.strip()):
            self._apply_sheet_edit({**sheet, "name": name})

    def _delete_sheet(self, sheet_id):
        project = self.project
        updated = editing.remove_sheet(project, sheet_id)
        if updated is project:
            return
        sheets = project_sheets(project)
        index = next(i for i, sheet in enumerate(sheets) if sheet["id"] == sheet_id)
        has_parts = len(updated["components"]) < len(project["components"])
        has_images = len(updated.get("images", ())) < len(project.get("images", ()))
        has_drawings = len(updated.get("drawings", ())) < len(project.get("drawings", ()))
        if has_parts or has_images or has_drawings:
            message = f"Delete “{sheets[index]['name']}” and its contents? You can undo this edit."
            response = QMessageBox.question(self, "Delete sheet", message,
                                            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                            QMessageBox.StandardButton.No)
            if response != QMessageBox.StandardButton.Yes:
                return
        active = self.scene.sheet_id
        self.commit_project(updated)
        if active == sheet_id:
            remaining = project_sheets(self.project)
            self._show_sheet(remaining[min(index, len(remaining) - 1)]["id"])

    def _move_sheet(self, sheet_id, offset):
        updated = editing.move_sheet(self.project, sheet_id, offset)
        if updated is not self.project:
            self.commit_project(updated)

    def _set_document(self, document, *, dirty, path=None, file_revision=None, discover_existing_pcb=True,
                      image_directory=None, modified_source=None):
        self.component_preview.clear()
        self.view.cancel_pending_interaction()
        self._pending_image = None
        self._schematic_images.set_source(image_directory)
        self.dc_preview.clear()
        self._held_buttons.clear()
        self._cancel_pending()
        self.runtime.invalidate()
        self.controller_runtime.invalidate()
        self.runtime_owner = None
        self.runtime_state = "unloaded"
        self._loaded_key = None
        self._last_build = None
        self._example_image = None
        self._structured_example = False
        self._start_session = None
        self.document = deepcopy(document)
        sheet_day = None
        if source := modified_source or path:
            try:
                sheet_day = date.fromtimestamp(Path(source).stat().st_mtime)
            except (OSError, OverflowError, ValueError):
                pass  # A missing file date falls back to today's local date.
        self.document["circuit"] = initialize_sheet_revisions(self.project, day=sheet_day)
        self._refresh_scope_sources()
        self.history.reset(self.project)
        self.file_path = Path(path) if path else None
        self._file_revision = file_revision
        self._pcb_document_id = object()
        self._linked_pcb = None
        self._discover_existing_pcb = discover_existing_pcb
        if self.file_path is not None and discover_existing_pcb:
            self._restore_pcb_link(self.file_path)
        self.dirty = dirty
        self._updating = True
        self.code.set_files(self.document["files"], self.document["activeFile"])
        self._set_compiler_profile(self.document["board"])
        self._updating = False
        self.scene.set_project(self.project)
        self.scene.set_sheet(project_sheets(self.project)[0]["id"])
        self._refresh_sheets(reset_properties=True)
        self.instruments.set_project(simulation_circuit(self.project, self.registry.pins))
        if self._simulation_3d is not None:
            if self._simulation_3d.transport.mode == "connector":
                self._simulation_3d.transport.close()
            self._simulation_3d.refresh_schematic()
        self.scene.clear_projection()
        self.firmware_label.setText("Source: no firmware")
        self.firmware_label.setToolTip("")
        self.time_label.setToolTip("")
        self.start_image_action.setVisible(False)
        self.state_label.setText("No firmware loaded")
        self.time_label.setText("0.000 s")
        self.output.set_gpio({})
        self.check_circuit(silent=True)
        self._refresh_dc_preview()
        self._title()
        if self.isVisible():
            self.view.fit_sheet()

    def _sync_sources(self):
        self.document["files"] = self.code.files()
        names = {source["name"] for source in self.document["files"]}
        self.document["breakpoints"] = {name: lines for name, lines in self.document.get("breakpoints", {}).items() if name in names}
        self.document["activeFile"] = self.code.active_file()

    def _source_changed(self):
        if self._updating:
            return
        self._sync_sources()
        self._cancel_pending()
        self._last_build = None
        if self.runtime_owner == "code":
            self._unload("Source changed — build and run to load current code.")
        self.dirty = True
        self._title()
        self.autosave_timer.start()

    def _rename_source_breakpoints(self, previous, current):
        annotations = self.document.get("breakpoints", {})
        if previous in annotations:
            annotations[current] = annotations.pop(previous)

    def _set_compiler_profile(self, profile):
        self.document["board"] = profile
        self.profile_actions[profile].setChecked(True)

    def _board_changed(self, profile):
        if profile == self.document["board"]:
            return
        self._set_compiler_profile(profile)
        self._cancel_pending()
        self._last_build = None
        if self.runtime_owner == "code":
            self._unload("Compiler target changed.")
        self.dirty = True
        self._title()
        self.autosave_timer.start()

    def _cancel_pending(self):
        self.generation += 1
        self._compile_cancel.set()
        self._start_session = None

    def _unload(self, reason):
        self.runtime.invalidate()
        targets = self._controller_targets()
        retain = targets if self.runtime_owner == "controllers" or len(targets) > 1 else None
        self.controller_runtime.invalidate(retain)
        self.runtime_owner = "controllers" if self.controller_runtime.labels() else None
        self.runtime_state = "unloaded"
        if self._bus_monitor is not None:
            self._bus_monitor.clear()
        self._refresh_scope_sources()
        self._loaded_key = None
        self.scene.clear_projection()
        self.instruments.set_project(simulation_circuit(self.project, self.registry.pins))
        if self._simulation_3d is not None:
            self._simulation_3d.update_schematic_projection({})
        self.state_label.setText("No firmware loaded")
        self.time_label.setText("0.000 s")
        self.firmware_label.setText("Source: no firmware")
        self.firmware_label.setToolTip("")
        self.start_image_action.setVisible(False)
        if self.runtime_owner == "controllers":
            self._controller_runtime_changed()
            self._notice("Circuit changed. Start controllers to reload their assigned firmware for the current wiring.")
        else:
            self._notice(reason)

    def commit_project(self, project):
        """@brief Validate and commit one undoable circuit edit, invalidating stale sessions."""
        try:
            project = parse_project(json.dumps(project, allow_nan=False), self.registry)
        except ValueError as error:
            self.scene.set_project(self.project)
            self._error(str(error))
            return
        project = revise_sheets(self.project, project)
        if project != self.project:
            self.history.commit(project)
            self._apply_circuit(project, "Circuit changed — load firmware for the updated circuit.")

    def _begin_component_placement(self, kind):
        self._pending_image = None
        if kind == SCHEMATIC_IMAGE_TOOL:
            self.view.cancel_pending_interaction()
            self._choose_schematic_image()
            return
        if kind == DIFFERENTIAL_PAIR_COMMAND:
            prefix = prompt_differential_pair(self)
            if prefix is not None:
                self._differential_pair_prefix = prefix
                self.view.begin_component_placement(kind)
                self._notice(f"Click the canvas to place {prefix}_P and {prefix}_N. Esc cancels.")
            return
        self._differential_pair_prefix = None
        if kind in WIRING_ACTIONS:
            self.view.begin_wiring_action(kind)
            return
        self.view.begin_component_placement(kind)
        port_kind = RIGHT_PIN_PORT_TOOLS.get(kind)
        name = self.registry.get(port_kind or kind)["name"]
        orientation = " with the connection pin on the right" if port_kind else ""
        self._notice(f"Click the canvas to place {name}{orientation}. Esc cancels.")

    def _show_matching_ports(self, sheet_id, identifiers):
        self._show_sheet(sheet_id)
        self.scene.select_components(identifiers)

    def _activate_schematic_drawing_tool(self, kind):
        self._pending_image = None
        self._schematic_drawing_text = ""
        self.docks["inspector"].show()
        self.view.start_schematic_drawing(kind, self._drawing_defaults)
        if kind == "text":
            self.drawing_properties.text.setFocus()

    def _drawing_tool_changed(self, kind):
        self._schematic_drawing_kind = kind
        self._selection_changed(self.scene.selected_components(), self.scene.selected_wires())

    def _insert_schematic_drawing(self, drawing):
        drawings = self.project.get("drawings", ())
        if len(drawings) >= MAX_DRAWINGS:
            self._notice(f"This workspace holds up to {MAX_DRAWINGS} schematic drawings.")
            return
        entry = {**drawing, "id": str(uuid4())}
        self._assign_to_active_sheet(entry)
        self.commit_project({**self.project, "drawings": [*drawings, entry]})
        if entry["id"] in self.scene.drawings:
            self.scene.select_schematic_drawings([entry["id"]])
            self._notice(f"Placed {entry['kind']}")

    def _edit_schematic_drawing_property(self, key, value):
        placing = bool(self._schematic_drawing_kind)
        drawing = self._selected_schematic_drawing()
        if not placing and drawing is None:
            return
        if key == "text" and placing:
            self._schematic_drawing_text = value
        elif not placing:
            if key == "text":
                entry = {**drawing, "text": value}
            else:
                entry = {**drawing, "style": {**drawing["style"], key: value}}
            try:
                entry = normalize_schematic_drawing(entry)
            except ValueError as error:
                self.drawing_properties.set_values(drawing["kind"], drawing["style"], drawing.get("text", ""))
                self._notice(str(error))
                return
            if entry == drawing:
                return
            drawings = [entry if item["id"] == entry["id"] else item for item in self.project["drawings"]]
            self.commit_project({**self.project, "drawings": drawings})
        if key != "text":
            self._drawing_defaults = normalize_drawing_style({**self._drawing_defaults, key: value})
            self._settings[DRAWING_PROPERTIES_SETTING] = self._drawing_defaults.copy()
            try:
                self._save_settings()
            except OSError as error:
                self._error(f"Could not save schematic drawing defaults: {error}")
        if placing:
            self.view.update_schematic_drawing_style(self._drawing_defaults, text=self._schematic_drawing_text)
            # Refresh dependent controls, including the fill swatch and preview style.
            if key != "text":
                self._selection_changed(self.scene.selected_components(), self.scene.selected_wires())

    def _choose_schematic_image(self):
        directory = self.file_path.parent if self.file_path else self.data_dir
        path, _ = QFileDialog.getOpenFileName(self, "Place component image", str(directory),
                                              "Images (*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tif *.tiff)")
        if path:
            try:
                self._pending_image = read_schematic_image_file(path)
                self.view.begin_component_placement(SCHEMATIC_IMAGE_TOOL)
                self._notice("Click the canvas to place the image. Escape cancels.")
            except (ValueError, OSError) as error:
                self._error(str(error))

    def _place_schematic_image(self, image: QImage, position: QPointF):
        """@brief Add one movable annotation to the active sheet and its undo history."""
        asset = self._schematic_images.add(image)
        width, height = schematic_image_size(image)
        self._insert_schematic_image(asset, width, height, position)

    def _insert_schematic_image(self, asset: str, width: float, height: float, position: QPointF):
        images = self.project.get("images", ())
        if len(images) >= MAX_SCHEMATIC_IMAGES:
            raise ValueError(f"This workspace holds up to {MAX_SCHEMATIC_IMAGES} schematic images.")
        entry = {"id": str(uuid4()), "asset": asset, "position": {"x": position.x(), "y": position.y()},
                 "width": width, "height": height}
        self._assign_to_active_sheet(entry)
        project = deepcopy(self.project)
        project.setdefault("images", []).append(entry)
        self.commit_project(project)
        item = self.scene.images.get(entry["id"])
        if item is not None:
            self.scene.clearSelection()
            item.setSelected(True)
            self._notice("Placed schematic image")

    def _clipboard_changed(self):
        self._clipboard_revision += 1

    def _copy_canvas_selection(self, parts, images, drawings):
        if not (parts or images or drawings):
            return
        token = None
        if len(images) == 1 and not (parts or drawings):
            asset = self.scene.images[images[0]].asset
            image = self._schematic_images.image(asset)
            if image.isNull():
                raise ValueError("The selected schematic image could not be decoded.")
            # A token distinguishes our native placement from an external copy of identical pixels.
            token = uuid4().bytes
            mime = QMimeData()
            mime.setImageData(image)
            mime.setData(_SCHEMATIC_COPY_TOKEN, token)
            self._system_clipboard.setMimeData(mime)
        self._clipboard = (deepcopy(self.project), parts, images, drawings)
        self._selection_clipboard_revision = self._clipboard_revision
        self._image_clipboard_token = token
        self._notice(f"Copied {len(parts) + len(images) + len(drawings)} items")

    def _has_native_clipboard(self):
        if self._image_clipboard_token is not None:
            mime = self._system_clipboard.mimeData()
            return mime is not None and bytes(mime.data(_SCHEMATIC_COPY_TOKEN)) == self._image_clipboard_token
        return self._clipboard is not None and self._selection_clipboard_revision == self._clipboard_revision

    def _paste_canvas_selection(self, original, parts, images, drawings):
        """@brief Clone selected objects and their internal wiring in one history edit."""
        if not (parts or images or drawings):
            return
        project = deepcopy(self.project)
        if len(project.get("images", ())) + len(images) > MAX_SCHEMATIC_IMAGES:
            raise ValueError(f"This workspace holds up to {MAX_SCHEMATIC_IMAGES} schematic images.")
        if len(project.get("drawings", ())) + len(drawings) > MAX_DRAWINGS:
            raise ValueError(f"This workspace holds up to {MAX_DRAWINGS} schematic drawings.")
        offset = self.scene.schematic_grid.spacing if drawings else (30 if parts else 24)
        new_parts = []
        if parts:
            cloned = editing.clone_components(original, parts, offset, offset)
            new_parts = cloned["components"][len(original["components"]):]
            for component in new_parts:
                self._assign_to_active_sheet(component)
                self._assign_designator(component, project)
                project["components"].append(component)
            project["wires"].extend(cloned["wires"][len(original["wires"]):])
        new_images = []
        for item in original.get("images", ()):
            if item["id"] in images:
                image = deepcopy(item)
                image["id"] = str(uuid4())
                image["position"] = {axis: value + offset for axis, value in item["position"].items()}
                self._assign_to_active_sheet(image)
                project.setdefault("images", []).append(image)
                new_images.append(image["id"])
        new_drawings = []
        for item in original.get("drawings", ()):
            if item["id"] in drawings:
                drawing = {**item, "id": str(uuid4()), "points": [[x + offset, y + offset] for x, y in item["points"]]}
                self._assign_to_active_sheet(drawing)
                project.setdefault("drawings", []).append(drawing)
                new_drawings.append(drawing["id"])
        self.commit_project(project)
        self.scene.select_components([part["id"] for part in new_parts])
        for identifier in new_images:
            if identifier in self.scene.images:
                self.scene.images[identifier].setSelected(True)
        for identifier in new_drawings:
            if identifier in self.scene.drawings:
                self.scene.drawings[identifier].setSelected(True)

    def _image_paste_position(self, selected, width, height):
        if selected:
            return self.scene.images[selected[0]].pos() + QPointF(24, 24)
        center = self.view.mapToScene(self.view.viewport().rect().center())
        return center - QPointF(width / 2, height / 2)

    def _paste_from_clipboard(self, selected):
        if self._has_native_clipboard():
            self.view.cancel_pending_interaction()
            original, parts, images, drawings = self._clipboard
            if self._image_clipboard_token is None:
                self._paste_canvas_selection(original, parts, images, drawings)
            else:
                image = next(item for item in original["images"] if item["id"] == images[0])
                width, height = image["width"], image["height"]
                position = self._image_paste_position(selected, width, height)
                self._insert_schematic_image(image["asset"], width, height, position)
            return
        image = self._system_clipboard.image()
        if not image.isNull():
            self.view.cancel_pending_interaction()
            position = self._image_paste_position(selected, *schematic_image_size(image))
            self._place_schematic_image(image, position)
        elif self._clipboard:
            original, parts, images, drawings = self._clipboard
            if (parts or drawings) and not images:
                # Native groups live inside the editor and survive unrelated text copies.
                self._paste_canvas_selection(original, parts, images, drawings)

    def _place_component_at_pointer(self, kind, x, y):
        self.place_component(kind, x, y, snap=True)

    def place_component(self, kind, x=None, y=None, *, snap: bool = False):
        """@brief Instantiate a registered part through parameters, including plugins.
        @param snap Whether to apply the configured fine grid to free canvas placement.
        """
        grid = self.scene.schematic_grid
        fine_placement = snap and grid.resolution > 1
        try:
            if kind == SCHEMATIC_IMAGE_TOOL:
                if self._pending_image is not None:
                    image, self._pending_image = self._pending_image, None
                    if fine_placement:
                        x, y = grid.snap_point((x, y))
                    self._place_schematic_image(image, QPointF(x, y))
                return
            if kind == DIFFERENTIAL_PAIR_COMMAND:
                prefix = self._differential_pair_prefix
                self._differential_pair_prefix = None
                if prefix is not None:
                    if fine_placement:
                        x, y = grid.snap_point((x, y))
                    project, identifiers = place_differential_pair(self.project, self.registry, prefix, x, y,
                                                                  sheet_id=self.scene.sheet_id)
                    self.commit_project(project)
                    self.scene.select_components(identifiers)
                return
            right_pin = kind in RIGHT_PIN_PORT_TOOLS
            kind = RIGHT_PIN_PORT_TOOLS.get(kind, kind)
            if x is None or isinstance(x, bool):
                center = self.view.mapToScene(self.view.viewport().rect().center())
                offset = len(self.scene.parts) % 6 * 30
                x, y = center.x() - 100 + offset, center.y() - 110 + offset
                attachment = None
            else:
                attachment = self.scene.attachment_at(QPointF(float(x), float(y))) if kind == NET_LABEL_KIND else None
            if attachment is not None:
                _, _, pin_x, pin_y = port_layout(kind)
                anchor = (QPointF(*attachment.position) if isinstance(attachment, editing.WirePoint)
                          else self.scene.pin_position(attachment))
                x, y = anchor.x() - pin_x, anchor.y() - pin_y
            elif fine_placement:
                x, y = grid.snap_point((x, y))
            component = self._new_schematic_component(kind, float(x), float(y))
            if right_pin:
                component["properties"]["flipHorizontal"] = True
            self._assign_to_active_sheet(component)
            effective_kind = self.registry.get(kind).get("engineKind", kind)
            had_board = any(self._effective_kind(c) in BOARDS for c in self.project["components"])
            project = editing.add_component(self.project, component, self.registry)
            if attachment is not None:
                endpoint = {"componentId": component["id"], "pinId": PORT_PIN}
                project = editing.connect_wire_points(project, endpoint, attachment, self.registry)
            self.commit_project(project)
            if effective_kind in BOARDS and not had_board:
                starters = json.loads(resource_path("starters.json").read_text(encoding="utf-8"))
                starter = starters.get(effective_kind)
                self._updating = True
                if starter:
                    self._set_compiler_profile(starter["board"])
                # Preserve nonblank user code; an explicit placement may initialize the blank sketch.
                if starter and all(not f["content"].strip() or f["content"].strip() == new_workspace(self.registry)["files"][0]["content"].strip() for f in self.code.files()):
                    self.code.set_files([{"name": "sketch.ino", "content": starter["content"]}])
                self._sync_sources()
                self._updating = False
            self.scene.select_components([component["id"]])
            if self.component_preview.isVisible() and (placed := self.scene.parts.get(component["id"])):
                self._display_library_symbol(placed.component)
            self.view.setFocus()
            self._notice(f"Placed {component['label']}")
        except (ValueError, OSError) as error:
            self._error(str(error))

    def _new_schematic_component(self, kind, x=0.0, y=0.0):
        """@brief Create a catalogue instance with its default values and next schematic reference."""
        component = self.registry.create(kind, x, y)
        component["properties"] = {**placement_caption_defaults(kind), **component["properties"]}
        self._assign_designator(component, self.project)
        return component

    def _assign_to_active_sheet(self, component):
        if "sheets" in self.project:
            component["sheetId"] = self.scene.sheet_id
        else:
            component.pop("sheetId", None)

    def _assign_designator(self, component, project):
        from ..core.designators import next_designator

        properties = component["properties"]
        mark = next_designator(project, component, self.registry)
        if mark:
            properties["designator"] = mark
        else:
            properties.pop("designator", None)

    def _reannotate(self):
        """@brief Revise schematic/PCB references across all sheets as one undoable edit."""
        from ..core.designators import reannotate_designators

        project = deepcopy(self.project)
        changed = reannotate_designators(project, self.registry)
        if changed:
            self.commit_project(project)
        self._notice(f"Reannotated {changed} component references." if changed else "Component references are already sequential.")

    def _edit_component(self, component):
        from ..core.designators import valid_designator

        properties = component["properties"]
        mark = properties.get("designator")
        previous = next((part["properties"].get("designator") for part in self.project["components"]
                         if part["id"] == component["id"]), None)
        if isinstance(mark, str) and mark != previous:
            mark = mark.strip().upper()
            if not mark:
                properties.pop("designator", None)
            elif not valid_designator(mark):
                self._error("Enter a designator such as L1 or U2.")
                return
            elif any(part["id"] != component["id"] and
                     str(part["properties"].get("designator", "")).upper() == mark
                     for part in self.project["components"]):
                self._error(f"Designator {mark} is already used in this circuit.")
                return
            else:
                properties["designator"] = mark
        project = deepcopy(self.project)
        project["components"] = [component if c["id"] == component["id"] else c for c in project["components"]]
        self.commit_project(project)

    def _move_caption(self, identifier, property_name, offset):
        if property_name not in {"legendOffset", "valueOffset"}:
            return
        project = deepcopy(self.project)
        for part in project["components"]:
            if part["id"] == identifier:
                part["properties"].update({property_name + "X": offset["x"], property_name + "Y": offset["y"]})
                self.commit_project(project)
                break

    def _selection_changed(self, parts, wires):
        images = self.scene.selected_images()
        drawings = self.scene.selected_schematic_drawings()
        counts = [f"{len(parts)} parts", f"{len(wires)} wires"]
        if images:
            counts.append(f"{len(images)} images")
        if drawings:
            counts.append(f"{len(drawings)} drawings")
        self.selection_label.setText(" · ".join(counts))
        if self._schematic_drawing_kind:
            self.drawing_properties.set_values(self._schematic_drawing_kind, self._drawing_defaults,
                                               self._schematic_drawing_text, placing=True)
            self.properties_stack.setCurrentWidget(self.drawing_properties)
            return
        if drawing := self._selected_schematic_drawing():
            self.drawing_properties.set_values(drawing["kind"], drawing["style"], drawing.get("text", ""))
            self.properties_stack.setCurrentWidget(self.drawing_properties)
            return
        selected = next((c for c in self.project["components"] if c["id"] == parts[0]), None) if len(parts) == 1 else None
        self.inspector.set_component(selected, len(parts))
        self.properties_stack.setCurrentWidget(self.inspector if parts or wires else self.sheet_properties)

    def _selected_schematic_drawing(self):
        drawings = self.scene.selected_schematic_drawings()
        if len(drawings) == 1 and len(self.scene.selectedItems()) == 1:
            return next((item for item in self.project.get("drawings", ()) if item["id"] == drawings[0]), None)
        return None

    def _preview_canvas_pick(self, _identifier, _pointer):
        self.component_preview.clear("library")

    def _preview_library_component(self, kind, pointer):
        if not kind:
            self.component_preview.clear("library")
            return
        self._display_library_symbol(self._new_schematic_component(kind), pointer)

    def _display_library_symbol(self, component, pointer=None):
        kind = component["kind"]
        self.component_preview.display({**component, "id": kind}, self.registry.get(kind),
                                       origin="library", pointer=pointer)

    def undo(self):
        if isinstance(QApplication.focusWidget(), QPlainTextEdit) and QApplication.focusWidget() in self.code.editors.values():
            QApplication.focusWidget().undo()
            return
        project = self.history.undo()
        if project is not None:
            self._apply_history(project)

    def redo(self):
        if isinstance(QApplication.focusWidget(), QPlainTextEdit) and QApplication.focusWidget() in self.code.editors.values():
            QApplication.focusWidget().redo()
            return
        project = self.history.redo()
        if project is not None:
            self._apply_history(project)

    def _apply_history(self, project):
        # Use the saved stamp for a sheet that history brings back after deletion.
        restored_sheets = {sheet["id"]: sheet for sheet in project_sheets(project)}
        project = revise_sheets(self.project, project, restored_sheets=restored_sheets)
        self.history.replace_current(project)
        self._apply_circuit(project, "History restored — reload firmware for this circuit.")

    def _apply_circuit(self, project, reason):
        prior_sheet = self._active_sheet_size()
        before = self._circuit_content(self.project)
        after = self._circuit_content(project)
        design_changed = after != before
        before = simulation_circuit(before, self.registry.pins)
        after = simulation_circuit(after, self.registry.pins)
        circuit_changed = after != before
        flags_changed = ({part["id"]: part["noConnectPins"] for part in self.project["components"] if part.get("noConnectPins")}
                         != {part["id"]: part["noConnectPins"] for part in project["components"] if part.get("noConnectPins")})
        live_stimulus = circuit_changed and self._apply_live_stimulus(before, after)
        self.document["circuit"] = project
        if self._held_buttons:
            self._held_buttons.intersection_update(part["id"] for part in after["components"])
        if live_stimulus and self.runtime_owner == "code" and self._loaded_key is not None:
            self._loaded_key = self._source_key()
        if circuit_changed and not live_stimulus:
            self._cancel_pending()
            self._last_build = None
            self._unload("Circuit changed." if self._has_standalone_supply() else reason)
        self.scene.set_project(project)
        if self._simulation_3d is not None and circuit_changed:
            self._simulation_3d.refresh_schematic()
        self._refresh_sheets()
        if prior_sheet != self._active_sheet_size():
            self.view.cancel_component_placement()
            self.view.fit_sheet()
        self.dirty = True
        if flags_changed or (design_changed and not live_stimulus):
            self.check_circuit(silent=True)
        if circuit_changed and not live_stimulus:
            self._refresh_dc_preview()
        self._title()
        self.autosave_timer.start()

    def _apply_live_stimulus(self, before, after):
        """@brief Forward changes to one educational input without restarting the MCU sketch."""
        old_parts, new_parts = before["components"], after["components"]
        if not self.runtime_owner or len(old_parts) != len(new_parts):
            return False
        inputs = {PHOTORESISTOR_KIND: (ILLUMINANCE_PROPERTY,)}
        if self.runtime_owner in {"code", "manual", "controllers"}:
            inputs.update(potentiometer=("wiperPercent",), tmp36=("temperatureC",))
            inputs["adxl335-breakout"] = ("accelerationXG", "accelerationYG", "accelerationZG")
            inputs["memsic-2125"] = ("accelerationXG", "accelerationYG")
            inputs["ping-ultrasonic"] = ("distanceCm",)
            inputs[PIEZO_PICKUP_KIND] = ("knockVoltage",)
        edits = []
        for old, new in zip(old_parts, new_parts):
            if old == new:
                continue
            keys = inputs.get(self._effective_kind(new), ())
            if old["id"] != new["id"] or not keys:
                return False
            previous = {key: old["properties"].pop(key, None) for key in keys}
            current = {key: new["properties"].pop(key, None) for key in keys}
            if any(value is None for value in current.values()) or previous == current or old != new:
                return False
            edits.append((new["id"], current))
        if len(edits) != 1 or before != after:
            return False
        identifier, properties = edits[0]
        return self._live_device(identifier, properties)

    def _active_sheet(self, sheets=None):
        sheets = project_sheets(self.project) if sheets is None else sheets
        return next(entry for entry in sheets if entry["id"] == self.scene.sheet_id)

    def _active_sheet_size(self):
        sheet = self._active_sheet()
        return sheet["id"], sheet["width"], sheet["height"]

    def _canvas_command(self, command):
        parts, wires = self.scene.selected_components(), self.scene.selected_wires()
        images = self.scene.selected_images()
        drawings = self.scene.selected_schematic_drawings()
        if command == "fit":
            self.view.fit_circuit()
        elif command == "fit_sheet":
            self.view.fit_sheet()
        elif command == "select_all":
            self.scene.select_components(self.scene.parts)
            for item in (*self.scene.images.values(), *self.scene.drawings.values()):
                item.setSelected(True)
        elif command in {"copy", "paste", "duplicate"}:
            try:
                if command == "copy":
                    self._copy_canvas_selection(parts, images, drawings)
                elif command == "duplicate":
                    if parts and not (images or drawings):
                        self._copy_canvas_selection(parts, images, drawings)
                    self._paste_canvas_selection(self.project, parts, images, drawings)
                else:
                    self._paste_from_clipboard(images)
            except (ValueError, OSError) as error:
                self._error(str(error))
        elif command == "delete":
            project = editing.delete_components(self.project, parts)
            project = editing.delete_wires(project, wires)
            if images:
                if project is self.project:
                    project = project.copy()
                project["images"] = [image for image in project.get("images", ()) if image["id"] not in images]
            if drawings:
                if project is self.project:
                    project = project.copy()
                project["drawings"] = [drawing for drawing in project.get("drawings", ()) if drawing["id"] not in drawings]
            self.commit_project(project)
        elif command in {"rotate", "rotate_ccw", "rotate_step", "flip_horizontal", "flip_vertical"}:
            turns = {"rotate": 90, "rotate_ccw": -90, "rotate_step": self.editor_preferences.rotation_step}
            project = deepcopy(self.project)
            for component in project["components"]:
                if component["id"] in parts and component["kind"] != "junction":
                    if command in turns:
                        component["rotation"] = (component["rotation"] + turns[command]) % 360
                    else:
                        horizontal = command == "flip_horizontal"
                        rotation = component["rotation"]
                        if rotation % 90:
                            # Reflect the angle and the local axis to mirror an oblique symbol on the canvas.
                            component["rotation"] = (-rotation) % 360
                        elif rotation % 180:
                            horizontal = not horizontal
                        property_name = "flipHorizontal" if horizontal else "flipVertical"
                        properties = component["properties"]
                        if properties.get(property_name):
                            properties.pop(property_name)
                        else:
                            properties[property_name] = True
            self.commit_project(project)
        elif command == "reference":
            self.load_reference()
        elif command == "firmware":
            self.load_firmware()

    def _toggle_keypad(self, identifier, key):
        """@brief Toggle a matrix contact without interrupting an active firmware session."""
        item = self.scene.parts.get(identifier)
        if not item or item.component["kind"] != "keypad-4x4" or is_excluded_from_simulation(item.component):
            return
        values = item.state.get("values", {})
        keys = values.get("keys", item.component["properties"].get("keys", ""))
        keys = keys.replace(key, "") if key in keys else keys + key
        if self._live_device(identifier, {"keys": keys}):
            item.state = {**item.state, "values": {**values, "keys": keys}}
            item.update()
        else:
            part = deepcopy(item.component)
            part["properties"]["keys"] = keys
            self._edit_component(part)

    def _toggle_device(self, identifier, pressed):
        component = next((c for c in self.project["components"] if c["id"] == identifier), None)
        if not component or is_excluded_from_simulation(component):
            return
        loaded = self._live_device(identifier, {"pressed": pressed})
        if not loaded and component["kind"] == MOMENTARY_SWITCH and self._has_standalone_supply():
            if pressed:
                self._held_buttons.add(identifier)
            else:
                self._held_buttons.discard(identifier)
            self._refresh_dc_preview()
        if loaded or component["kind"] == MOMENTARY_SWITCH:
            item = self.scene.parts.get(identifier)
            if item:
                item.component["properties"]["pressed"] = pressed
                values = item.state.get("values", {})
                if "pressed" in values:
                    item.state = {**item.state, "values": {**values, "pressed": pressed}}
                item.update()
        else:
            updated = deepcopy(component)
            updated["properties"]["pressed"] = pressed
            self._edit_component(updated)

    def _live_device(self, identifier, properties):
        if self.runtime_owner == "controllers":
            return self.controller_runtime.send_to_component("device", identifier, properties=properties)
        if self.runtime_owner and self.runtime_state in {"running", "paused", "ready"}:
            self.runtime.send("device", componentId=identifier, properties=properties)
            return True
        return False

    def _tap_piezo(self, identifier):
        """@brief Trigger the selected pickup without changing the diagram or MCU session."""
        if self._simulation_excludes(identifier):
            return
        if self.runtime_owner in {"code", "manual", "controllers"} and self._live_device(identifier, {"knock": True}):
            self._notice("Tapped piezo pickup.")
        else:
            self._notice("Run the controller before tapping the piezo pickup.")

    def _simulation_components(self):
        return [part for part in self.project["components"] if not is_excluded_from_simulation(part)]

    def _simulation_excludes(self, identifier):
        return any(part["id"] == identifier and is_excluded_from_simulation(part) for part in self.project["components"])

    def _has_standalone_supply(self):
        parts = self._simulation_components()
        return (any(part["kind"] == "dc-supply" or (implicit_rail_voltage(part) or 0) > 0 for part in parts)
                and not any(self._effective_kind(part) in BOARDS for part in parts))

    def _refresh_dc_preview(self):
        boardless = self._has_bench()
        self.run_action.setText("Run" if boardless else "▶ Run code")
        if boardless and self.runtime_state == "unloaded":
            self.state_label.setText("Ready to run circuit")
            self.firmware_label.setText("Source: circuit bench")
        if not self._has_standalone_supply():
            self.dc_preview.clear()
            self._held_buttons.clear()
            return
        try:
            project = self.registry.engine_project(self.project)
            for component in project["components"]:
                if component["kind"] == "switch" and component["id"] in self._held_buttons:
                    component["properties"]["pressed"] = True
        except ValueError as error:
            self.dc_preview.clear()
            self._dc_preview_error(str(error))
            return
        self.dc_preview.solve(project)

    def _apply_dc_preview(self, projection):
        self.scene.apply_projection(projection)
        if self._simulation_3d is not None:
            self._simulation_3d.update_schematic_projection(projection)
        self.inspector.apply_state(projection)
        self.state_label.setText("Live DC")
        self.firmware_label.setText("Source: DC supply")

    def _dc_preview_error(self, message):
        self.scene.clear_projection()
        self.state_label.setText("DC preview unavailable")
        self._error(message)

    def _open_instrument(self, identifier):
        if self._simulation_excludes(identifier):
            self._notice("This instrument is excluded from simulation.")
            return
        self.docks["instruments"].show()
        self.docks["instruments"].raise_()
        self.instruments.select_instrument(identifier)

    def _open_oscilloscope(self):
        if not self._scope_part():
            self._begin_component_placement(SCOPE_KIND)
            return
        if self._oscilloscope is None:
            self._oscilloscope = Oscilloscope(self)
            self._oscilloscope.configuration_requested.connect(self._scope_probes)
        scope = self._oscilloscope
        if not scope.isVisible():
            scope.show()
        self._refresh_scope_sources()
        scope.raise_()
        scope.activateWindow()

    def _scope_part(self):
        scopes = [part for part in self._simulation_components() if part["kind"] == SCOPE_KIND]
        selected = {item.component["id"] for item in self.scene.selectedItems() if hasattr(item, "component")}
        return next((part for part in scopes if part["id"] in selected), scopes[0] if scopes else None)

    def _open_scope_lab(self):
        if not self._confirm_replace():
            return
        document = new_workspace(self.registry)
        parts, wires = scope_lab(self.registry)
        document["circuit"].update(name="1 kHz Oscilloscope Lab", components=parts, wires=wires)
        self._set_document(document, dirty=True)
        self.view.fit_circuit()
        self._notice("Press Run to measure the 1 kHz source on CH1 and the resistor divider on CH2.")

    def _open_bus_monitor(self):
        if self._bus_monitor is None:
            from .bus_monitor import BusMonitor
            self._bus_monitor = BusMonitor(parent=self)
        self._bus_monitor.show()
        self._bus_monitor.raise_()
        self._bus_monitor.activateWindow()
        if self._scope_ready() and self.runtime_owner != "bench":
            self.runtime.send("snapshot")

    def _has_bench(self):
        return bool(self._simulation_components()) and not self._controller_targets()

    def _start_bench(self):
        if self.runtime_owner == "bench" and self.runtime_state not in {"error", "unloaded", "loading", "running"}:
            self.start_loaded()
            return
        if self.runtime_owner == "bench" and self.runtime_state in {"loading", "running"}:
            return
        try:
            expanded = self.registry.engine_project(self.project)
        except ValueError as error:
            self._error(str(error))
            return
        self._cancel_pending()
        self.dc_preview.clear()
        self.runtime_owner = "bench"
        self.runtime_state = "loading"
        self.state_label.setText("Preparing circuit bench…")
        self.firmware_label.setText("Source: circuit bench")
        self._refresh_scope_sources()
        self._load_request = self.runtime.load_bench(expanded)
        self._start_session = self.runtime.session if self.runtime_state != "error" else None

    def _scope_ready(self):
        return (self.runtime_owner in {"manual", "code", "bench"}
                and self.runtime_state in {"ready", "running", "paused", "stopped"})

    def _refresh_scope_sources(self):
        if self._oscilloscope is None or not self._oscilloscope.isVisible():
            return
        if self.runtime_owner == "controllers":
            self._oscilloscope.set_runtime("independent controllers", available=False)
            self._oscilloscope.set_wiring((None, None), label="Oscilloscope", bench=False)
            return
        ready = self._scope_ready()
        if not ready:
            self._oscilloscope.set_runtime(self.runtime_state, available=False)
        scope = self._scope_part()
        probes = (None, None)
        if scope:
            try:
                probes = wired_scope_probes(self.registry.engine_project(self.project), scope["id"])
            except ValueError:
                pass
        self._oscilloscope.set_wiring(probes, label=scope["label"] if scope else "Oscilloscope", bench=self._has_bench())
        if ready:
            self._oscilloscope.set_runtime(self.runtime_state, available=True)

    def _scope_probes(self, revision, probes):
        if not self._closing and self._scope_ready():
            self.runtime.send("scope-probes", revision=revision, probes=probes)

    def _instrument_action(self, identifier, action, text):
        if self._simulation_excludes(identifier):
            self._notice("This instrument is excluded from simulation.")
        elif self.runtime_owner == "controllers":
            if self.controller_runtime.send_to_component("instrument", identifier, action=action, text=text):
                return True
            self._notice("Connect the instrument to a controller with loaded firmware.")
        elif self.runtime_owner:
            self.runtime.send("instrument", componentId=identifier, action=action, text=text)
            return True
        else:
            self._notice("Load real firmware before using wired instruments.")
        return False

    def check_circuit(self, _checked=False, *, silent=False):
        issues = validate_circuit(self.project, self.registry)
        self.output.set_analysis(issues, build_nets(self.project, self.registry))
        if not silent:
            self.docks["output"].show()
            self.output.setCurrentWidget(self.output.diagnostics)
            self._notice(f"Circuit checked: {len(issues)} structural issue(s)")

    def _confirm_replace(self):
        return not self.dirty or self._ask_save_changes(
            "Save changes before replacing this workspace?", expected_revision=self._file_revision,
        )

    def _show_save_prompt_on_close(self):
        return self._settings.get("confirmSaveOnClose") is True

    def _confirm_close(self):
        if self._file_revision is not None and not self._show_save_prompt_on_close():
            return self.save_project(expected_revision=self._file_revision)
        return self._ask_save_changes("Save changes before closing this workspace?", expected_revision=self._file_revision)

    def _ask_save_changes(self, message, *, expected_revision=None):
        response = QMessageBox.question(
            self, "Save current workspace?", message,
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if response == QMessageBox.StandardButton.Cancel:
            return False
        return self.save_project(expected_revision=expected_revision) if response == QMessageBox.StandardButton.Save else True

    def new_project(self):
        if self._confirm_replace():
            self._set_document(new_workspace(self.registry), dirty=False)
            self._autosave()

    def open_project(self):
        path = self._choose_document("Open SimuLab workspace", "SimuLab workspace (*.sml);;All files (*)")
        if path:
            self.open_path(path, show_error=True)

    def import_project(self):
        path = self._choose_document("Import SimuLab workspace or circuit", "SimuLab documents (*.sml *.json)")
        if path:
            self.open_path(path, as_copy=True, show_error=True)

    def _choose_document(self, title, file_filter):
        directory = self.file_path.parent if self.file_path else self.data_dir
        path, _ = QFileDialog.getOpenFileName(self, title, str(directory), file_filter)
        return path

    def open_example(self, project: ExampleProject, *, confirm=True) -> bool:
        """@brief Open a teaching project with its schematic, code and optional editable PCB.
        @param project Validated example manifest or bundled legacy workspace.
        @param confirm Ask before replacing the current unsaved workspace.
        @return Whether the example opened successfully.
        """
        return self.open_path(project.workspace, example=True, confirm=confirm, show_error=True, package=project)

    def open_path(self, path, *, example=False, confirm=True, as_copy=False, show_error=False,
                  package: ExampleProject | None = None):
        """@brief Validate an SML workspace before replacing the current document.
        @param path Source workspace, or legacy JSON for deliberate imports and examples.
        @param example Open a bundled example as a copy.
        @param confirm Ask before replacing unsaved edits.
        @param as_copy Import a user document as a copy with its own save destination.
        @param show_error Report a rejected file in a visible dialog as well as the status log.
        @param package Example package containing source files and optional PCB and firmware.
        @return Whether a validated document was opened.
        """
        path = Path(path).expanduser().absolute()
        suffix = path.suffix.casefold()
        dirty = self.dirty
        image = None
        pcb_copy = None
        try:
            if suffix != SML_EXTENSION and not (suffix == ".json" and (example or as_copy)):
                raise ValueError("Open expects a .sml workspace. Use File → Import for older JSON projects.")
            snapshot = self._validated_workspace(path, package=package)
            if confirm and not self._confirm_replace():
                return False
            if confirm and dirty and document_revision(path) != snapshot.revision:
                # Saving from the replacement prompt can update the very file being opened.
                snapshot = self._validated_workspace(path, package=package)
            if snapshot.assets is not None:
                self._schematic_images.stage_embedded(snapshot.assets)
            if package is not None:
                pcb_copy = package.copy_pcb(self._example_pcb_directory())
                try:
                    image = package.compiled_image(snapshot.document)
                except (OSError, ValueError) as error:
                    self.output.append(f"Example firmware unavailable. Run will compile the current sketch. {error}")
        except (ValueError, OSError) as error:
            message = str(error)
            self._error(message)
            if show_error:
                QMessageBox.warning(self, "Cannot Open SimuLab Workspace", message)
            return False
        copy = example or as_copy
        revision = snapshot.revision if snapshot.native and not copy else None
        self._set_document(snapshot.document, dirty=copy, path=None if copy else path, file_revision=revision,
                           discover_existing_pcb=not copy,
                           image_directory=path.parent if snapshot.assets is None else None)
        self._structured_example = package is not None and bool(package.category)
        if pcb_copy is not None:
            self._linked_pcb = pcb_copy
        if image is not None:
            self._example_image = (*image, package.firmware)
        if example:
            if package is not None and package.notes:
                self.output.append(f"{package.title}: {package.notes}")
            if package is not None and package.availability == "hardware-required":
                self._notice("Example opened. This lesson requires hardware. See Build / events for details.")
            elif pcb_copy is not None:
                self._notice("Example circuit opened. Use Service → Open Linked PCB for its editable board.")
            else:
                self._notice("Example circuit opened. Use Save to create your copy.")
        elif as_copy:
            self._notice(f"Imported {path.name} as an unsaved copy.")
        else:
            self._record_recent_file(path)
            self._notice(f"Opened {path}")
        self._autosave()
        return True

    def _validated_workspace(self, path, *, package=None):
        snapshot = package.load_workspace(self.registry) if package is not None else load_document_snapshot(path, self.registry)
        if snapshot.assets is not None:
            self._schematic_images.validate_embedded(snapshot.assets)
        return snapshot

    def _refresh_recent_menu(self):
        self.recent_menu.clear()
        paths = tuple(path for path in self.recent_files.paths() if path.suffix.casefold() == SML_EXTENSION)
        if not paths:
            self.recent_menu.addAction("No recent files").setEnabled(False)
            return
        names = [path.name.casefold() for path in paths]
        for path in paths:
            label = str(path) if names.count(path.name.casefold()) > 1 else path.name
            action = self.recent_menu.addAction(label.replace("&", "&&"))
            action.setData(str(path))
            action.setToolTip(str(path))
            action.triggered.connect(lambda _checked=False, selected=path: self.open_path(selected, show_error=True))

    def _record_recent_file(self, path):
        self.data_sync.track(path)
        try:
            self.recent_files.record(path)
        except OSError as error:
            self.output.append(f"Could not update recent files. {error}")
        QTimer.singleShot(0, self._refresh_recent_menu)

    def save_to(self, path, *, expected_revision=None):
        """@brief Atomically save a binary SML workspace and remember the new file revision.
        @param path Workspace save destination.
        @param expected_revision Optional required on-disk revision for an automatic overwrite.
        @return True after writing the workspace.
        """
        path = Path(path).expanduser().absolute()
        if path.suffix.casefold() != SML_EXTENSION:
            raise ValueError("Save the SimuLab workspace with the .sml extension.")
        self._sync_sources()
        revision = save_document(path, self.document, self.registry, expected_revision=expected_revision,
                                 image_assets=lambda: self._schematic_images.read_referenced(self.project))
        if self.file_path is not None and self.file_path.resolve() != path.resolve():
            self._pcb_document_id = object()
            self._linked_pcb = None
            self._discover_existing_pcb = False
        self.file_path = path
        self._file_revision = revision
        self._schematic_images.set_source(None)
        if self._linked_pcb is not None or not self._discover_existing_pcb:
            self._remember_pcb_path(path, self._linked_pcb)
        self.dirty = False
        self._record_recent_file(self.file_path)
        self._title()
        self._autosave()
        self._notice(f"Saved {path}")
        return True

    def save_project(self, _checked=False, *, save_as=False, expected_revision=None):
        path = self.file_path
        if save_as or not path:
            chosen, _ = QFileDialog.getSaveFileName(self, "Save SimuLab Workspace",
                                                   str(path or self.data_dir / "project.sml"), "SimuLab workspace (*.sml)")
            if not chosen:
                return False
            path = Path(chosen)
            if path.suffix.casefold() != SML_EXTENSION:
                original = path
                if path.name.casefold().endswith(".simulab.json"):
                    path = path.with_name(path.name[:-len(".simulab.json")] + SML_EXTENSION)
                elif path.suffix.casefold() == ".json":
                    path = path.with_suffix(SML_EXTENSION)
                else:
                    path = path.with_name(path.name + SML_EXTENSION)
                if path.exists() and path != original and QMessageBox.question(
                    self, "Replace workspace?", f"Replace {path.name}?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel,
                ) != QMessageBox.StandardButton.Yes:
                    return False
        try:
            if expected_revision is None and self.file_path is not None and path.resolve() == self.file_path.resolve():
                expected_revision = self._file_revision
            return self.save_to(path, expected_revision=expected_revision)
        except (ValueError, OSError) as error:
            self._error(str(error))
            return False

    def export_circuit(self):
        try:
            portable = self.registry.browser_project(self.project)
            path, _ = QFileDialog.getSaveFileName(self, "Export circuit JSON", "circuit.json", "JSON (*.json)")
            if path:
                Path(path).write_text(json.dumps(portable, indent=2, ensure_ascii=False), encoding="utf-8")
                builtins = self.registry.builtin_definitions
                custom = any(c["kind"] not in builtins for c in portable["components"])
                self._notice("Circuit exported. Custom kinds require their component definitions in a compatible host." if custom else "Browser-compatible circuit exported.")
        except (ValueError, OSError) as error:
            self._error(str(error))

    def export_image(self):
        """@brief Save the schematic area visible in the viewport as a white PNG."""
        from .schematic_export import export_schematic

        path, _ = QFileDialog.getSaveFileName(self, "Export native canvas image", "circuit.png", "PNG (*.png)")
        if not path:
            return
        viewport = self.view.viewport()
        source = self.view.mapToScene(viewport.rect()).boundingRect()
        raster_size = viewport.size() * viewport.devicePixelRatioF()
        try:
            export_schematic(self.scene, path, "png", source=source, raster_size=raster_size)
        except (OSError, ValueError) as error:
            self._error(str(error))

    def export_schematic(self, file_format: str) -> bool:
        """@brief Save the active schematic sheet using a user-selected filename.
        @param file_format Schematic format selected in the File menu.
        @return True when the file was written successfully.
        """
        from ..core.export_names import EXPORT_NAME_PRESETS, export_file_stem, export_name_preferences
        from .schematic_export import export_schematic

        label, suffixes = _SCHEMATIC_EXPORTS[file_format]
        preset, custom = export_name_preferences(self._settings)
        pattern = EXPORT_NAME_PRESETS.get(preset, custom)
        stem = export_file_stem(self.project["name"], pattern)
        documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        folder = self.file_path.parent if self.file_path else Path(documents or self.data_dir)
        filters = " ".join(f"*{suffix}" for suffix in suffixes)
        chosen, _ = QFileDialog.getSaveFileName(self, f"Export schematic as {label}",
                                                str(folder / (stem + suffixes[0])), f"{label} ({filters})")
        if not chosen:
            return False
        destination = Path(chosen)
        if destination.suffix.casefold() not in suffixes:
            destination = destination.with_name(destination.name + suffixes[0])
            if destination.exists() and QMessageBox.question(
                self, "Replace export?", f"Replace {destination.name}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                return False
        try:
            export_schematic(self.scene, destination, file_format)
        except (OSError, ValueError) as error:
            self._error(str(error))
            return False
        self._notice(f"Exported {destination}")
        return True

    def _print_schematic(self) -> bool:
        """@brief Preview the active sheet and print it if the user confirms.
        @return True once the accepted print job is sent.
        """
        from .schematic_print import preview_schematic

        try:
            printed = preview_schematic(self.scene, self)
        except (OSError, ValueError) as error:
            self._error(str(error))
            return False
        if printed:
            self._notice("Schematic sent to printer.")
        return printed

    def _autosave(self):
        if self._closing:
            return
        try:
            self._sync_sources()
            recovery = self.data_dir / "recovery.simulab.json"
            data = serialize_document(self.document, self.registry)
            try:
                self._schematic_images.stage_referenced(self.project)
            except (ValueError, OSError) as error:
                self.output.append(f"Image recovery: {error}")
            write_atomic_text(recovery, data)
            revision = hashlib.sha256(data.encode("utf-8")).hexdigest()
            if self._linked_pcb is not None or not self._discover_existing_pcb:
                self._pcb_links.record(recovery, self._linked_pcb, revision=revision)
            else:
                self._pcb_links.forget(recovery)
            return revision
        except (ValueError, OSError) as error:
            self.output.append(f"Autosave: {error}")

    def _start_periodic_save(self, seconds: int) -> None:
        if not self._closing:
            self.periodic_save_timer.start(seconds * 1000)

    def _autosave_open_tasks(self) -> None:
        """@brief Checkpoint open work without opening save or filename dialogs."""
        if self._closing or self._periodic_save_running:
            return
        prompt = QApplication.activeModalWidget()
        if isinstance(prompt, QMessageBox) and prompt.standardButtons() & QMessageBox.StandardButton.Discard:
            # Let the user's save or discard decision use the revision captured by the prompt.
            return
        self._periodic_save_running = True
        try:
            for name, editor in (("Component and footprint", self._component_workspace), ("PCB", self._pcb_workspace),
                                 ("3D simulation", self._simulation_3d)):
                if editor is None:
                    continue
                try:
                    error = editor.autosave()
                except (ValueError, OSError) as failure:
                    error = str(failure)
                if error:
                    self.output.append(f"{name} autosave: {error}")
            if self.dirty:
                if self.file_path is not None and self._file_revision is not None:
                    try:
                        self.save_to(self.file_path, expected_revision=self._file_revision)
                    except (ValueError, OSError) as error:
                        self.output.append(f"Workspace autosave: {error}")
                        self._autosave()
                else:
                    self._autosave()
        finally:
            self._periodic_save_running = False

    def _target(self):
        targets = self._controller_targets()
        if len(targets) != 1:
            raise ValueError("Execution requires exactly one supported controller in the circuit.")
        return next(iter(targets.values()))

    def _controller_targets(self):
        targets = {}
        for component in self._simulation_components():
            target = TARGETS.get(self._effective_kind(component))
            if target:
                targets[component["id"]] = target
        return targets

    def _controller_label(self, identifier):
        return next((part["label"] for part in self.project["components"] if part["id"] == identifier), identifier)

    def _controller_projection(self, islands, identifier):
        island = islands.project_for(identifier)
        return self.registry.engine_project(island), frozenset(part["id"] for part in island["components"])

    def _effective_kind(self, component):
        return self.registry.get(component["kind"]).get("engineKind", component["kind"])

    def _source_key(self):
        self._sync_sources()
        data = {"board": self.document["board"], "files": self.document["files"],
                "circuit": simulation_circuit(self._circuit_content(self.project), self.registry.pins)}
        return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()

    @staticmethod
    def _circuit_content(project):
        content = deepcopy(project)
        content.pop("sheets", None)
        strip_schematic_geometry(content)
        for part in content["components"]:
            part["rotation"] = 0
            part.pop("sheetId", None)
        # Wire color is portable artwork and does not affect firmware identity.
        for wire in content["wires"]:
            wire.pop("color", None)
        return content

    def _load_image(self, image, image_format, owner, label, *, auto_start=False, key=None):
        target = self._target()
        if (target == "esp32s3") != (image_format == "bin"):
            raise ValueError("ESP32-S3 requires a merged flash BIN; AVR controllers require Intel HEX.")
        self._cancel_pending()
        project = self.registry.engine_project(self.project)
        self.controller_runtime.invalidate()
        if owner == "manual":
            identifier = next(iter(self._controller_targets()))
            self.controller_runtime.remember(identifier, ControllerImage(target, image_format, label, image))
        self.runtime_owner = owner
        if self._bus_monitor is not None:
            self._bus_monitor.clear()
        self._loaded_key = key
        self.runtime_state = "loading"
        if self._oscilloscope and self._oscilloscope.isVisible():
            self._oscilloscope.set_runtime("loading", available=False)
        self.firmware_label.setText(f"{owner.title()}: {label}")
        self.firmware_label.setToolTip("")
        self.time_label.setToolTip("")
        self.start_image_action.setText("▶ Start image")
        self.start_image_action.setVisible(owner == "manual")
        self.state_label.setText("Loading genuine firmware…")
        self._load_request = self.runtime.load_image(project, target, image, image_format=image_format)
        if self.runtime_state != "error":
            self.runtime.send("speed", mode=self._speed_mode)
        self._start_session = self.runtime.session if auto_start and self.runtime_state != "error" else None
        self.output.append(f"Loading {label} for {target} ({len(image):,} bytes), session {self.runtime.session}")

    def _firmware_destination(self, identifier=None):
        targets = self._controller_targets()
        if identifier is None:
            if len(targets) != 1:
                raise ValueError("Right-click each controller to assign its own firmware." if targets else
                                 "Include a supported controller in the simulation before loading firmware.")
            identifier = next(iter(targets))
        if identifier not in targets:
            if self._simulation_excludes(identifier):
                raise ValueError("This controller is excluded from simulation.")
            raise ValueError("Select a supported controller on the canvas.")
        return identifier, targets

    def _assign_controller_image(self, identifier, targets, image):
        if (image.target == "esp32s3") != (image.image_format == "bin") or targets[identifier] != image.target:
            raise ValueError("ESP32-S3 requires a merged flash BIN. AVR controllers require Intel HEX.")
        if not image.data:
            raise ValueError("The selected firmware file is empty.")
        if image.image_format == "hex":
            image.data.decode("ascii")
        if len(targets) == 1 and self.runtime_owner != "controllers":
            self._load_image(image.data, image.image_format, "manual", image.filename)
            return
        project, members = self._controller_projection(ControllerIslands(self.project, targets, self.registry.pins), identifier)
        self._cancel_pending()
        if self.runtime_owner != "controllers":
            self.runtime.invalidate()
            self.scene.clear_projection()
            self.instruments.set_project(simulation_circuit(self.project, self.registry.pins))
        self.runtime_owner = "controllers"
        self._loaded_key = None
        self.controller_runtime.remember(identifier, image)
        label = self._controller_label(identifier)
        self.controller_runtime.prepare(identifier, label, project, members, self._speed_mode, replace=True)
        self._refresh_scope_sources()
        self._controller_runtime_changed()
        count = len(self.controller_runtime.labels())
        self._notice(f"{label}: {image.filename} assigned. {count} of {len(targets)} controllers have firmware.")

    def load_reference(self, *, controller_id=None):
        try:
            identifier, targets = self._firmware_destination(controller_id)
            target = targets[identifier]
            name = "esp32s3-reference.bin" if target == "esp32s3" else "mega2560.hex" if target == "mega2560" else "blink-uart.hex"
            image = ControllerImage(target, "bin" if target == "esp32s3" else "hex", f"Reference {name}",
                                    resource_path("firmware", name).read_bytes())
            self._assign_controller_image(identifier, targets, image)
            if self.runtime_owner == "manual":
                self._notice("Reference image loaded explicitly. Use Start loaded image from Simulation to execute it.")
        except (ValueError, OSError) as error:
            self._error(str(error))

    def _load_controller_firmware(self, identifier):
        """@brief Load a compatible image through an explicitly clicked controller."""
        self.load_firmware(controller_id=identifier)

    def _load_controller_reference(self, identifier):
        self.load_reference(controller_id=identifier)

    def load_firmware(self, *, controller_id=None):
        """@brief Select and load firmware in the active controller architecture’s format."""
        try:
            identifier, targets = self._firmware_destination(controller_id)
            target = targets[identifier]
            image_format = "bin" if target == "esp32s3" else "hex"
            file_filter = "Merged S3 flash (*.bin)" if image_format == "bin" else "Intel HEX (*.hex)"
            path, _ = QFileDialog.getOpenFileName(self, "Load compiled firmware into simulator", "", file_filter)
            if not path:
                return
            file = Path(path)
            if file.suffix.lower() != f".{image_format}":
                raise ValueError(f"Choose a {file_filter} firmware file for this controller.")
            limit = 16 * 1024 * 1024 if image_format == "bin" else 1048576
            with file.open("rb") as stream:
                image = stream.read(limit + 1)
            if len(image) > limit:
                raise ValueError("Firmware image exceeds target bounds.")
            self._assign_controller_image(identifier, targets, ControllerImage(target, image_format, file.name, image))
        except (ValueError, OSError) as error:
            self._error(str(error))

    def start_loaded(self):
        if self.runtime_owner == "controllers":
            self._start_controllers()
        elif self.runtime_owner:
            self.runtime.send("resume" if self.runtime_state == "paused" else "start")
        elif self._has_bench():
            self._start_bench()
        else:
            self._notice("Load compiled/reference firmware first, or Run code to compile your source.")

    def _start_controllers(self):
        try:
            targets = self._controller_targets()
            missing = [self._controller_label(identity) for identity in targets if not self.controller_runtime.image(identity)]
            if missing:
                raise ValueError("Right-click and load firmware for each remaining controller: " + ", ".join(missing))
            failed = [self._controller_label(identity) for identity, state in self.controller_runtime.states().items()
                      if state == "error"]
            if failed:
                raise ValueError("Reload firmware for the controllers that reported errors: " + ", ".join(failed))
            islands = ControllerIslands(self.project, targets, self.registry.pins)
            prepared = self.controller_runtime.states()
            projects = {identity: self._controller_projection(islands, identity) for identity in targets
                        if identity not in prepared}
            for identity, (project, members) in projects.items():
                self.controller_runtime.prepare(identity, self._controller_label(identity), project, members, self._speed_mode)
            self.controller_runtime.start()
        except ValueError as error:
            self._error(str(error))

    def set_speed(self, mode):
        """@brief Select bounded maximum throughput or actual emulated-time pacing."""
        if mode not in {"maximum", "realtime"}:
            raise ValueError("Unsupported simulation speed mode.")
        self._speed_mode = mode
        if self.runtime_owner == "controllers":
            self.controller_runtime.command("speed", mode=mode)
        elif self.runtime_owner:
            self.runtime.send("speed", mode=mode)
        self._notice("Maximum MCU throughput selected." if mode == "maximum" else "MCU execution paced to real time when the host can keep up.")

    def pause_simulation(self):
        if self.runtime_owner == "controllers":
            self.controller_runtime.command("pause")
        elif self.runtime_owner:
            self.runtime.send("pause")

    def stop_simulation(self):
        self._cancel_pending()
        if self.runtime_owner == "controllers":
            self.controller_runtime.command("stop")
        elif self.runtime_owner:
            self.runtime.send("stop")
        self.scene.clear_projection()
        if self._busy:
            self.code.set_build_status("Cancelling build…")
            self._notice("Build cancellation requested. Any late result will be discarded.")

    def reset_simulation(self):
        self._cancel_pending()
        if self._bus_monitor is not None:
            self._bus_monitor.clear()
        if self.runtime_owner == "controllers":
            self.controller_runtime.command("reset")
        elif self.runtime_owner:
            self.runtime.send("reset")

    def _controller_runtime_changed(self):
        if self._closing or self.runtime_owner != "controllers":
            return
        labels = self.controller_runtime.labels()
        states = self.controller_runtime.states()
        names = {identity: self._controller_label(identity) for identity in labels}
        running = sum(state == "running" for state in states.values())
        failures = sum(state == "error" for state in states.values())
        self.runtime_state = next((state for state in ("running", "loading", "error", "paused", "ready", "stopped")
                                   if state in states.values()), "unloaded")
        name = "Resume controllers" if self.runtime_state == "paused" else "Start controllers"
        self.start_image_action.setText(f"▶ {name}")
        self.start_image_action.setVisible(bool(labels))
        self.firmware_label.setText(f"Firmware: {len(labels)} assigned")
        self.firmware_label.setToolTip("\n".join(
            f"{index}. {names[identity]}: {filename} ({states.get(identity, 'assigned')})"
            for index, (identity, filename) in enumerate(labels.items(), 1)
        ))
        status = f"{running}/{len(labels)} controllers running" if running else self.runtime_state.capitalize()
        self.state_label.setText(f"{status} · {failures} failed" if failures and running else status)
        self.time_label.setText(f"{self.controller_runtime.latest_time() / 1e6:.3f} s")
        self.time_label.setToolTip("Latest elapsed emulated time among independent controller clocks.")
        projection = self.controller_runtime.projection()
        self.scene.apply_projection(projection)
        if self._simulation_3d is not None:
            self._simulation_3d.update_schematic_projection(projection, seconds=self.controller_runtime.latest_time() / 1e6)
        self.instruments.set_states(projection["instruments"])
        if self.docks["inspector"].isVisible():
            self.inspector.apply_state(projection)
        if self.docks["output"].isVisible() and self.output.currentWidget() is self.output.gpio:
            gpio = self.controller_runtime.gpio_by_controller()
            self.output.set_gpio({f"{index}. {names[identity]} · {pin}": value
                                  for index, (identity, levels) in enumerate(gpio.items(), 1)
                                  for pin, value in levels.items()})

    def _controller_runtime_reported(self, message):
        self.output.append("ENGINE: " + message)
        self._notice(message)

    def _controller_bus_frame(self, identity, projection):
        if self._bus_monitor is not None and self.runtime_owner == "controllers" and not self._closing:
            self._bus_monitor.ingest(projection, controller_id=identity,
                                     controller_label=f"{self._controller_label(identity)} ({identity})")

    def _runtime_message(self, reply):
        if reply.get("type") == "scope-error":
            if self._oscilloscope and self._oscilloscope.isVisible():
                self._oscilloscope.show_request_error(reply)
            return
        if reply.get("type") == "instrument-error":
            self.output.append(reply.get("message", "Instrument request rejected."))
            return
        if reply.get("type") != "snapshot":
            return
        snapshot = reply.get("snapshot", {})
        projection = reply.get("projection", {})
        previous_state = self.runtime_state
        self.runtime_state = snapshot.get("state", "ready")
        if self._bus_monitor is not None:
            self._bus_monitor.ingest(projection)
        if previous_state in {"ready", "paused", "stopped"} and self.runtime_state == "running" and self._scope_part():
            self._open_oscilloscope()
        if self._oscilloscope and self._oscilloscope.isVisible():
            self._oscilloscope.set_runtime(self.runtime_state, available=self._scope_ready())
            self._oscilloscope.ingest(reply)
        if self.runtime_owner == "code" and previous_state != self.runtime_state:
            self.code.set_build_status(f"Firmware {self.runtime_state}")
        self.start_image_action.setText("▶ Resume image" if self.runtime_state == "paused" else "▶ Start image")
        self.state_label.setText(self.runtime_state.capitalize())
        self.time_label.setText(f"{snapshot.get('timeMicros', 0) / 1e6:.3f} s")
        self.scene.apply_projection(projection)
        if self.runtime_state == "stopped":
            self.scene.clear_projection()
        if self.docks["inspector"].isVisible():
            self.inspector.apply_state(projection)
        if self.docks["output"].isVisible() and self.output.currentWidget() is self.output.gpio:
            self.output.set_gpio(snapshot.get("gpio", {}))
        self.instruments.set_states(projection.get("instruments", {}))
        if self._simulation_3d is not None:
            self._simulation_3d.update_schematic_projection(
                {} if self.runtime_state == "stopped" else projection, seconds=snapshot.get("timeMicros", 0) / 1e6,
            )
        if reply.get("id") == self._load_request and self._start_session == self.runtime.session:
            self._start_session = None
            self.runtime.send("start")

    def _runtime_error(self, message):
        self._start_session = None
        if self.runtime_state == "loading":
            boardless = self.runtime_owner == "bench"
            if self.runtime_owner == "manual":
                self.controller_runtime.invalidate()
            self.runtime_owner = None
            self._loaded_key = None
            self.firmware_label.setText("Circuit load failed" if boardless else "Firmware load failed")
        self.runtime_state = "error"
        if self._oscilloscope and self._oscilloscope.isVisible():
            self._oscilloscope.set_runtime("error", available=False)
        self.state_label.setText("Execution error")
        self.output.append("ENGINE: " + message)
        self._notice(message)

    def _get_compiler(self):
        # Only worker threads wait on startup. Closing the window never waits on this lock.
        with self._compiler_lock:
            if self._closing:
                raise RuntimeError("Application closed before compiler startup.")
            if self._compiler is None:
                from ..services.compiler_host import LocalCompiler, default_esp_core_cache_dir
                options = self._settings.get("compiler", {})
                self._compiler = LocalCompiler(
                    cache_dir=self.data_dir / "compiler",
                    esp_core_cache_dir=default_esp_core_cache_dir(),
                    node_executable=options.get("node") or None,
                    cli_executable=options.get("cli") or None,
                    config_file=options.get("config") or None,
                    compile_timeout=DESKTOP_COMPILE_TIMEOUT,
                )
            if hasattr(self._compiler, "start"):
                self._compiler.start()
            if self._closing:
                self._compiler.close()
                raise RuntimeError("Application closed during compiler startup; owned compiler stopped.")
            return self._compiler

    def _task(self, operation, result, *, progress=None, error=None):
        task = BackgroundTask(operation)
        self._tasks.add(task)
        task.signals.result.connect(lambda value: result(value) if not self._closing else None)
        task.signals.error.connect(lambda message: (error or self._error)(message) if not self._closing else None)
        if progress:
            task.signals.progress.connect(progress)
        task.signals.finished.connect(lambda: self._tasks.discard(task))
        self.thread_pool.start(task)
        return task

    def build_code(self, run=False):
        """@brief Compile current source asynchronously and reject stale or mismatched results."""
        if self._busy:
            self._notice("A build is already active. Stop cancels its pending result.")
            return
        try:
            target = self._target()
            board = self.document["board"]
            if ("esp32s3" if board == "yd-n16r8" else board) != target:
                raise ValueError("Compiler profile must match the circuit's single controller.")
            key = self._source_key()
            files = deepcopy(self.document["files"])
        except ValueError as error:
            self._error(str(error))
            self.code.set_build_status(str(error))
            return
        self._cancel_pending()
        generation = self.generation
        self._compile_cancel = threading.Event()
        cancellation = self._compile_cancel
        self._busy = True
        self.code.set_build_busy(True)
        self.code.clear_build_output()
        self.build_action.setEnabled(False)
        self.run_action.setEnabled(False)
        self._build_progress({"stage": "Preparing compiler…"})
        self.progress.show()
        self.docks["output"].show()
        self.docks["output"].raise_()
        self.resizeDocks([self.docks["output"]], [160], Qt.Orientation.Vertical)
        self.output.setCurrentWidget(self.output.log)
        self.output.append(f"Building current {board} source; real compiler telemetry follows.")

        def compile_current(progress):
            compiler = self._get_compiler()
            result = compiler.compile(board, files, on_progress=progress, cancel_event=cancellation)
            image = None
            image_format = "bin" if target == "esp32s3" else "hex"
            if result.get("success"):
                names = result.get("artifacts", [])
                chosen = next((name for name in names if name.endswith(".merged.bin")), None) if target == "esp32s3" else next((name for name in names if name.endswith(".hex") and "with_bootloader" not in name), None)
                if not chosen:
                    raise ValueError("Compiler did not return target-compatible HEX / merged S3 BIN firmware.")
                image = compiler.fetch_artifact({"job": result["job"], "name": chosen})
            return {"result": result, "image": image, "format": image_format, "key": key, "generation": generation, "run": run}

        self._task(compile_current, self._compiled, progress=self._build_progress, error=lambda message: self._build_failed(message, generation))

    def run_code(self):
        if not self._simulation_components():
            self._notice("Include at least one component in the simulation before running the circuit."
                         if self.project["components"] else "Place components on the canvas before running a circuit.")
            return
        if self._has_bench():
            self._start_bench()
            return
        if self.runtime_owner == "code" and self._loaded_key == self._source_key():
            if self.runtime_state == "running":
                self._notice("Current code is already running.")
            else:
                self.start_loaded()
            return
        if self._example_image is not None and not self._busy:
            image, image_format, firmware = self._example_image
            key = self._source_key()
            if firmware.matches(self.document):
                try:
                    self._load_image(image, image_format, "code", "compiled example source", auto_start=True, key=key)
                except ValueError as error:
                    self._error(str(error))
                return
        self.build_code(True)

    def _build_progress(self, progress):
        if self._compile_cancel.is_set():
            return
        value = progress.get("percent", progress.get("percentage"))
        stage = str(progress.get("stage", progress.get("phase", "Compiling")))
        detail = stage
        if isinstance(value, (int, float)):
            percent = round(value)
            self.progress.setRange(0, 100)
            self.progress.setValue(percent)
            detail = f"{stage} · {percent}%"
        else:
            self.progress.setRange(0, 0)
        self.progress.setAccessibleDescription(detail)
        self.progress.setToolTip(detail)
        self.code.set_build_status(detail)
        elapsed = progress.get("elapsedMs")
        self._notice(detail + (f" · {elapsed / 1000:.1f} s" if isinstance(elapsed, (int, float)) else ""))

    def _finish_build(self):
        self._busy = False
        self.code.set_build_busy(False)
        self.build_action.setEnabled(True)
        self.run_action.setEnabled(True)
        self.progress.hide()

    def _compiled(self, build):
        self._finish_build()
        if build["generation"] != self.generation or self._compile_cancel.is_set() or build["key"] != self._source_key():
            self.output.append("Discarded a build whose source, circuit, target or session changed.")
            self.code.set_build_status("Build cancelled")
            return
        result = build["result"]
        self.output.append(result.get("log", ""))
        self.code.append_build_output(result.get("log", ""))
        if not result.get("success"):
            self.code.set_build_status("Build failed")
            self._notice("Compiler reported errors; see Build / events.")
            return
        self._last_build = build
        if result.get("cached"):
            build_method = "verified compiler cache"
        elif result.get("coreCacheRestored"):
            build_method = "compiled with verified ESP32 core"
        else:
            build_method = "compiled"
        summary = f"Build succeeded ({build_method}), {result.get('durationMs', 0) / 1000:.2f} s."
        self.output.append(summary)
        self.code.append_build_output(summary)
        self.code.set_build_status("Build succeeded")
        if build["run"]:
            self._load_build(build, auto_start=True)
        else:
            self._notice("Build succeeded. Load successful build or Run code to execute it.")

    def _build_failed(self, message, generation):
        self._finish_build()
        self.output.append("BUILD: " + message)
        if generation == self.generation:
            self.code.append_build_output(message)
            self.code.set_build_status("Build failed")
            self._notice(message)
        else:
            self.code.set_build_status("Build cancelled")

    def _load_build(self, build, *, auto_start=False):
        try:
            if build["key"] != self._source_key():
                raise ValueError("Source or circuit changed after this build; rebuild current code.")
            self._load_image(build["image"], build["format"], "code", "compiled current source", auto_start=auto_start, key=build["key"])
        except ValueError as error:
            self._error(str(error))

    def load_build(self):
        if self._last_build:
            self._load_build(self._last_build)
        else:
            self._notice("Build current source successfully before loading it.")

    def _check_compiler(self):
        self._task(lambda _progress: self._get_compiler().status(), lambda status: self._show_compiler_status(status))

    def _show_compiler_status(self, status):
        self.output.append("Toolchain: " + json.dumps(status, indent=2))
        self.docks["output"].show()
        self.output.setCurrentWidget(self.output.log)
        self._notice("Installed toolchain is available." if status.get("available") else status.get("message", "Arduino CLI is unavailable; configure its installed path."))

    def _compiler_settings(self):
        if self._busy or self._tasks:
            self._notice("Wait for or stop the current build before changing compiler settings.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Installed local compiler")
        layout = QVBoxLayout(dialog)
        text = QLabel("Use an existing Arduino CLI installation and its installed board cores. Blank paths use environment/PATH discovery.")
        text.setWordWrap(True)
        layout.addWidget(text)
        form = QFormLayout()
        fields = {}
        options = self._settings.get("compiler", {})
        for key, title in [("node", "Node executable"), ("cli", "Arduino CLI"), ("config", "Arduino YAML config")]:
            field = QLineEdit(options.get(key, ""))
            fields[key] = field
            form.addRow(title, field)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            if self._compiler and hasattr(self._compiler, "close"):
                self._compiler.close()
            self._compiler = None
            self._settings["compiler"] = {key: value.text().strip() for key, value in fields.items()}
            self._last_build = None
            self._notice("Compiler paths updated. Check installed toolchain from Tools.")

    def _install_library(self):
        if self._busy:
            self._notice("A compiler operation is already active.")
            return
        name, accepted = QInputDialog.getItem(self, "Install component library", "Choose an Arduino library", ["RTClib", "Adafruit NeoPixel", "FastLED"], 0, False)
        if accepted:
            self._task(lambda _progress: self._get_compiler().install_library(name), lambda result: self.output.append(json.dumps(result, indent=2)))

    def _load_plugin(self):
        path, _ = QFileDialog.getOpenFileName(self, "Load a trusted local component plugin", "", "Python component plugin (*.py)")
        if path:
            try:
                self.registry.load_plugins([path])
                self._refresh_component_catalog()
                self._notice(f"Component plugin loaded: {Path(path).name}")
            except (ValueError, OSError) as error:
                self._error(str(error))

    def _refresh_wiring_menu(self):
        self.wiring_menu.set_components(component_categories(self.registry).get("Connection", ()))

    def _selected_component_kind(self) -> str | None:
        selected = self.scene.selected_components()
        if len(selected) == 1:
            return self.scene.parts[selected[0]].component["kind"]
        return None

    def _open_pcb_workspace(self) -> None:
        """@brief Open PCB tools with the active circuit and user libraries injected."""
        from .pcb_workspace import PcbWorkspace

        if self._pcb_workspace is None:
            workspace = PcbWorkspace(
                self.registry, circuit_provider=lambda: self.project,
                directory=self.data_dir / "pcb", footprint_directory=self.data_dir / "footprints",
                default_bindings=self.footprint_assignments.bindings,
                confirm_save_on_close=self._show_save_prompt_on_close,
                simulation_source=lambda: (self._pcb_document_id, self.file_path), parent=self,
                recovery_directory=self.data_dir / "drafts",
            )
            workspace.simulation_synced.connect(self._record_pcb_sync)
            workspace.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            workspace.destroyed.connect(self._clear_pcb_workspace)
            self._pcb_workspace = workspace
        if self._pcb_workspace.isMinimized():
            self._pcb_workspace.setWindowState(self._pcb_workspace.windowState() & ~Qt.WindowState.WindowMinimized)
        self._pcb_workspace.show()
        self._pcb_workspace.raise_()
        self._pcb_workspace.activateWindow()

    def _open_simulation_3d(self) -> None:
        """@brief Open the independent 3D window with the active schematic and MCU controls injected."""
        from ..simulation3d.project import bundled_assets
        from .simulation3d_window import Simulation3DWindow

        if self._simulation_3d is None:
            try:
                library = bundled_assets()
            except (OSError, ValueError) as error:
                self._error(str(error))
                return
            workspace = Simulation3DWindow(
                library, project_directory=self.data_dir / "3d-projects",
                recovery_path=self.data_dir / "drafts" / "3d-scene.zip",
                schematic_source=self._simulation_3d_parts,
                send_serial=lambda identity, text: self._instrument_action(identity, "send", text),
                schematic_actions=self._schematic_simulation_actions,
                instrument_actions=self._schematic_instrument_actions,
                vision_models=self.data_dir / "3d-input" / "models", parent=self,
            )
            workspace.destroyed.connect(self._clear_simulation_3d)
            self._simulation_3d = workspace
        if self._simulation_3d.isMinimized():
            self._simulation_3d.setWindowState(self._simulation_3d.windowState() & ~Qt.WindowState.WindowMinimized)
        self._simulation_3d.show()
        self._simulation_3d.raise_()
        self._simulation_3d.activateWindow()

    def _simulation_3d_parts(self):
        return [{**part, "kind": self._effective_kind(part)} for part in self._simulation_components()]

    def _clear_simulation_3d(self):
        self._simulation_3d = None

    def _clear_pcb_workspace(self) -> None:
        self._pcb_workspace = None

    def _open_linked_pcb(self) -> None:
        """@brief Show the existing PCB linked to the current simulation for editing or export."""
        if self._linked_pcb is not None:
            self._open_pcb_workspace()
            self._pcb_workspace.open_board(self._linked_pcb)

    def _example_pcb_directory(self) -> Path:
        return self.data_dir / "pcb" / "examples"

    def _create_pcb_from_simulation(self) -> None:
        """@brief Open PCB Design and use the one-click local generation command."""
        self._open_pcb_workspace()
        linked = self._linked_pcb
        if self._structured_example or (linked is not None and Path(linked).is_relative_to(self._example_pcb_directory())):
            self._pcb_workspace.update_or_create_from_simulation(linked, discover_existing=False)
        else:
            self._pcb_workspace.create_from_simulation()

    def _update_pcb_from_simulation(self) -> None:
        """@brief Open the active schematic's PCB and synchronize the current schematic snapshot."""
        self._open_pcb_workspace()
        if self._linked_pcb is None and self.file_path is not None and self._discover_existing_pcb:
            self._restore_pcb_link(self.file_path)
        self._pcb_workspace.update_or_create_from_simulation(self._linked_pcb,
                                                             discover_existing=self._discover_existing_pcb)

    def _record_pcb_sync(self, source, manifest: Path) -> None:
        document_id, source_path = source
        current = document_id is self._pcb_document_id
        if current:
            self._linked_pcb = manifest
            source_path = self.file_path
        if source_path is not None:
            self._remember_pcb_path(source_path, manifest)
        if current:
            self._autosave()

    def _remember_pcb_path(self, source: Path, manifest: Path | None) -> None:
        try:
            self._pcb_links.record(source, manifest)
        except (OSError, ValueError) as error:
            self.output.append(f"Could not remember the PCB for {source.name}. {error}")

    def _restore_pcb_link(self, source: Path, *, revision: str | None = None) -> None:
        try:
            link = self._pcb_links.get(source, revision=revision)
        except (OSError, ValueError) as error:
            self.output.append(f"Could not read the PCB link for {source.name}. {error}")
            return
        if link is not None:
            self._linked_pcb = link.manifest
            self._discover_existing_pcb = link.manifest is not None

    def _open_component_workspace(self) -> None:
        """@brief Open or restore the model development workspace."""
        self._ensure_component_workspace(self._selected_component_kind()).show_editor()

    def _ensure_component_workspace(self, selected=None):
        if self._component_workspace is None:
            from .component_workspace import ComponentDesignWorkspace

            directory = self.data_dir / "footprints"
            try:
                directory.mkdir(exist_ok=True)
            except OSError as error:
                self._error(f"Could not create the default footprint directory: {error}")

            workspace = ComponentDesignWorkspace(
                self.component_library, footprint_component_catalog(self.component_library.catalog), directory=directory,
                assignments=self.footprint_assignments, initial_kind=selected, parent=self,
                recovery_directory=self.data_dir / "drafts",
            )
            workspace.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            workspace.component.saved.connect(self._on_component_design_saved)
            workspace.destroyed.connect(self._clear_component_workspace)
            self._component_workspace = workspace
        elif selected is not None:
            self._component_workspace.select_kind(selected)
        return self._component_workspace

    def _component_library_edit_actions(self, kind):
        commands = set()
        if kind in self.component_library.designs or kind in self.component_library.bundled_override_kinds:
            commands.add("symbol")
        definition = self.registry.get(kind)
        if footprint_component_catalog({kind: definition})[kind]["footprintEligible"]:
            commands.update(("footprint", "mapping"))
        return commands

    def _edit_library_component(self, kind, command):
        if command == "symbol":
            workspace = self._ensure_component_workspace(kind)
            if workspace.component.selected_kind == kind:
                workspace.component.edit_symbol_drawing(parent=self)
            return
        workspace = self._component_workspace or self._ensure_component_workspace(kind)
        if command == "footprint":
            drawing = workspace.open_footprint_drawing(kind, parent=self)
            if drawing is not None and drawing is not self._footprint_drawing:
                self._footprint_drawing = drawing
                drawing.finished.connect(self._clear_footprint_drawing)
        elif command == "mapping":
            definition = self.registry.get(kind)
            if workspace.edit_footprint_mapping(kind, self.registry.create(kind), definition, parent=self):
                self._notice(f"Saved the PCB footprint mapping for {definition['name']}.")

    def _clear_component_workspace(self) -> None:
        self._component_workspace = None

    def _clear_footprint_drawing(self) -> None:
        self._footprint_drawing = None

    def _on_component_design_saved(self, kind: str) -> None:
        self._refresh_component_catalog()
        if any(component["kind"] == kind for component in self.project["components"]):
            self.scene.set_project(self.project, refresh_kind=kind)
        self._notice(f"Saved {self.registry.get(kind)['name']} in Components.")

    def _on_library_archive_imported(self, component_kinds) -> None:
        self._refresh_component_catalog()
        placed_kinds = {component["kind"] for component in self.project["components"]}
        for kind in placed_kinds.intersection(component_kinds):
            self.scene.set_project(self.project, refresh_kind=kind)

    def _refresh_component_catalog(self) -> None:
        """@brief Apply a registry change to the canvas and any open authoring workspace."""
        self.library.refresh()
        self._refresh_wiring_menu()
        if self._component_workspace is not None:
            self._component_workspace.refresh_catalog(footprint_component_catalog(self.component_library.catalog))

    def _restore_panels(self):
        for dock in self.docks.values():
            dock.show()
        self.code_window.show_editor()

    def _set_wire_routing(self, style):
        self._settings["wireRouting"] = style
        self.scene.set_wire_routing(style)

    def _display_preference_menu(self, parent, name, choices, selected, callback):
        menu = parent.addMenu(name)
        group = QActionGroup(self)
        for value, title in choices:
            action = self._action(title, lambda _checked=False, setting=value: callback(setting))
            action.setCheckable(True)
            action.setData(value)
            group.addAction(action)
            action.setChecked(value == selected)
            menu.addAction(action)
        return group

    def _add_schematic_grid_menu(self, view_menu):
        """@brief Add persistent grid style and physical spacing choices to View."""
        settings = SchematicGridSettings.from_profile(self._settings)
        self.editor_preferences.set_schematic_grid(settings)
        menu = view_menu.addMenu("Schematic Grid")
        menu.setObjectName("schematic-grid-menu")
        self.grid_style_group = self._display_preference_menu(
            menu, "Style", GRID_STYLES.items(), settings.style,
            lambda style: self._set_schematic_grid(GRID_STYLE_SETTING, style),
        )
        self.grid_spacing_group = self._display_preference_menu(
            menu, "Spacing", ((spacing, "") for spacing in GRID_SPACINGS), settings.spacing,
            lambda spacing: self._set_schematic_grid(GRID_SPACING_SETTING, spacing),
        )
        self._apply_grid_resolution(self.editor_preferences.grid_resolution)
        self.editor_preferences.unit_changed.connect(self._refresh_schematic_grid_spacing_labels)
        self.editor_preferences.schematic_grid_changed.connect(self._apply_schematic_grid)
        self.editor_preferences.grid_resolution_changed.connect(self._apply_grid_resolution)

    def _refresh_schematic_grid_spacing_labels(self, unit):
        resolution = self.editor_preferences.grid_resolution
        decimals = 7 if unit == "mm" else 4
        if resolution == DEFAULT_GRID_RESOLUTION:
            decimals = 4 if unit == "mm" else 2
        for action in self.grid_spacing_group.actions():
            spacing = action.data() / (SYMBOL_UNITS_PER_MM * resolution)
            action.setText(f"{format_length_mm(spacing, unit, decimals=decimals)} {unit}")

    def _set_schematic_grid(self, key, value):
        settings = SchematicGridSettings.from_profile({**self._settings, key: value})
        self.editor_preferences.set_schematic_grid(settings)

    def _apply_schematic_grid(self, grid):
        self._apply_grid_resolution(self.editor_preferences.grid_resolution)
        for group, selected in ((self.grid_style_group, grid.style), (self.grid_spacing_group, grid.spacing)):
            for action in group.actions():
                action.setChecked(action.data() == selected)
        self._settings[GRID_STYLE_SETTING] = grid.style
        self._settings[GRID_SPACING_SETTING] = grid.spacing
        try:
            self._save_settings()
        except OSError as error:
            self._error(f"Could not save schematic grid settings: {error}")

    def _apply_grid_resolution(self, resolution: int) -> None:
        self.scene.set_schematic_grid(self.editor_preferences.schematic_grid.with_resolution(resolution))
        self._refresh_schematic_grid_spacing_labels(self.editor_preferences.unit)

    def _set_editor_unit(self, unit):
        self._settings["editorUnit"] = unit
        self.editor_preferences.set_unit(unit)

    def _edit_global_parameters(self, *, sync_tab=False):
        """@brief Edit and persist application-wide schematic and file preferences."""
        from PySide6.QtWidgets import QTabWidget
        from ..core.export_names import export_name_preferences
        from .center_guide_preferences import CenterGuideFields
        from .export_preferences import ExportFilenameFields
        from .interval_picker import IntervalPicker

        dialog = QDialog(self)
        dialog.setWindowTitle("Global parameters")
        outer = QVBoxLayout(dialog)
        tabs = QTabWidget(dialog)
        outer.addWidget(tabs)
        editor = QWidget()
        layout = QFormLayout(editor)
        tabs.addTab(editor, "Editor")
        rotation_step = QSpinBox()
        rotation_step.setRange(1, 359)
        rotation_step.setValue(self.editor_preferences.rotation_step)
        layout.addRow("Schematic rotation step (degrees)", rotation_step)
        measurement_unit = QComboBox()
        measurement_unit.setObjectName("schematic-measurement-unit")
        for unit, name in MEASUREMENT_UNITS.items():
            measurement_unit.addItem(name, unit)
        measurement_unit.setCurrentIndex(measurement_unit.findData(self.view.measurement.unit))
        layout.addRow("Schematic measurement unit", measurement_unit)
        grid_resolution = QComboBox()
        grid_resolution.setObjectName("globalGridResolution")
        grid_resolution.setToolTip("Subdivide the snap spacing in schematic, symbol, footprint, and PCB canvases.")
        for resolution in GRID_RESOLUTIONS:
            label = "Standard (1×)" if resolution == DEFAULT_GRID_RESOLUTION else f"{resolution}× finer"
            grid_resolution.addItem(label, resolution)
        grid_resolution.setCurrentIndex(grid_resolution.findData(self.editor_preferences.grid_resolution))
        layout.addRow("Grid resolution", grid_resolution)
        center_guides = CenterGuideFields(self.editor_preferences.center_guides, dialog)
        layout.addRow(center_guides)
        prompt = QCheckBox("Show save prompt when closing saved projects")
        prompt.setObjectName("confirmSaveOnClose")
        prompt.setChecked(self._show_save_prompt_on_close())
        layout.addRow(prompt)
        autosave_interval = IntervalPicker(self.editor_preferences.autosave_seconds)
        autosave_interval.setObjectName("autosaveIntervalSeconds")
        autosave_interval.setToolTip("Save changes in all open editors. Untitled work is saved as a recovery draft.")
        layout.addRow("Autosave interval", autosave_interval)
        preset, pattern = export_name_preferences(self._settings)
        filenames = ExportFilenameFields(self.project["name"], preset, pattern, dialog)
        layout.addRow(filenames)
        sync = SyncFields(self.data_sync)
        tabs.addTab(sync, "Git sync")
        if sync_tab:
            tabs.setCurrentWidget(sync)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        accept = buttons.button(QDialogButtonBox.StandardButton.Ok)
        def validate():
            accept.setEnabled(filenames.is_valid() and sync.is_valid())
        validate()
        filenames.validity_changed.connect(validate)
        sync.validity_changed.connect(validate)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        outer.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted and filenames.is_valid() and sync.is_valid():
            degrees = rotation_step.value()
            preset, pattern = filenames.preferences()
            guide_settings = center_guides.preferences()
            previous_settings = self._settings.copy()
            connection = sync.preferences()
            self._settings["dataSync"] = connection.profile()
            self._settings.update(schematicRotationStep=degrees, confirmSaveOnClose=prompt.isChecked(),
                                  exportNamePreset=preset, exportNamePattern=pattern)
            self._settings[MEASUREMENT_UNIT_SETTING] = measurement_unit.currentData()
            self._settings[CENTER_GUIDE_SETTING] = guide_settings.to_profile()
            seconds = autosave_interval.currentData()
            self._settings[AUTOSAVE_SECONDS_SETTING] = seconds
            self._settings[AUTOSAVE_MINUTES_SETTING] = max(1, seconds // 60)
            self._settings[GRID_RESOLUTION_SETTING] = grid_resolution.currentData()
            try:
                self._save_settings()
            except OSError as error:
                self._settings = previous_settings
                self._error(f"Could not save global parameters: {error}")
            else:
                self.editor_preferences.set_rotation_step(degrees)
                self.editor_preferences.set_measurement_unit(measurement_unit.currentData())
                self.editor_preferences.set_center_guides(guide_settings)
                self.editor_preferences.set_autosave_seconds(seconds)
                self.editor_preferences.set_grid_resolution(grid_resolution.currentData())
                self.data_sync.configure(connection, self.file_path)
        dialog.deleteLater()

    def _save_settings(self):
        """@brief Write the active local application settings atomically."""
        write_atomic_text(self.data_dir / "settings.json", json.dumps(self._settings, indent=2))

    def _edit_schematic_colors(self):
        dialog = SchematicColorsDialog(self.editor_preferences.schematic_colors, self)
        if dialog.exec():
            colors = dialog.profile.settings()
            self._settings["schematicColors"] = colors
            self.editor_preferences.set_schematic_colors(colors)
            self.scene.refresh_theme()
            self.component_preview.image.refresh_theme()
            try:
                self._save_settings()
            except OSError as error:
                self._error(f"Could not save schematic colors: {error}")

    def _set_canvas_cursor(self, mode):
        self._settings["canvasCursor"] = mode
        self.editor_preferences.set_cursor_mode(mode)

    def _set_theme(self, name):
        self._theme_name = name
        self._settings["theme"] = name
        self._settings.pop("lightTheme", None)
        self.theme_actions[name].setChecked(True)
        apply_theme(QApplication.instance(), theme=name)
        self.scene.refresh_theme()
        self.component_preview.image.refresh_theme()

    def _show_support(self):
        SupportDialog(self.data_dir / "support-reports", __version__, self).exec()

    def _show_help(self):
        QMessageBox.information(
            self, "Controls and model limits",
            "Place parts from Components. Click a pin, then another pin or a wire to connect them. "
            "Drag a wire segment to reshape it. Drop on a pin or another wire to branch. "
            "Right-click a wire for Add junction here and Start branch "
            "here. Double-click a wire to add a junction. Drag a rectangle for group selection. Wheel zooms, and "
            "right-button, Space or middle-button drag pans. Right-click opens the canvas menu.\n\n"
            "Use the tabs below Hardware to switch sheets. Click empty canvas to edit paper and title block settings in Properties. "
            "Use Workspace → Add Sheet Connector. Wire each connector to a local pin and enter the same "
            "case-sensitive Net name in Properties on matching connectors. Right-click a connector and choose "
            "Go to Matching Sheet to find its counterpart.\n\n"
            "Build/Run code compiles your current source. Reference and manual images load explicitly from Simulation "
            "or the controller context menu. Wire Serial Monitor RX to D1, TX to D0, and GND for AVR. Use virtual "
            "CONSOLE on S3. Debugger uses virtual DEBUG.\n\n"
            "Real AVR and official S3 instruction engines run in a local Node process. Device models retain browser "
            "limits, including bounded DC, no full SPICE, and limited peripheral and debugger support. "
            "See README and docs/ARCHITECTURE.md.",
        )

    def _error(self, message):
        if not self._closing:
            self.output.append("ERROR: " + message)
            self._notice(message)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._startup_canvas_fit:
            self._startup_canvas_fit = True
            # Use the viewport size after the restored main window and docks lay out.
            QTimer.singleShot(0, self.view.fit_sheet)

    def closeEvent(self, event):
        if self._closing:
            event.accept()
            return
        if self._busy:
            self._cancel_pending()
        if self.dirty and self.isVisible() and not self._confirm_close():
            self._autosave()
            event.ignore()
            return
        # Retain recovery even if the user declined to save to a project file.
        recovery_revision = self._autosave()
        if self._footprint_drawing is not None and not self._footprint_drawing.close():
            event.ignore()
            return
        for editor in (self._pcb_workspace, self._component_workspace, self._simulation_3d):
            if editor is not None and editor.isVisible() and not editor.close():
                event.ignore()
                return
        self._closing = True
        self.component_preview.clear()
        if self._oscilloscope is not None:
            self._oscilloscope.close()
        if self._bus_monitor is not None:
            self._bus_monitor.close()
        self.autosave_timer.stop()
        self.periodic_save_timer.stop()
        self._cancel_pending()
        self.runtime.close()
        self.controller_runtime.invalidate()
        self.dc_preview.close()
        if self._compiler_lock.acquire(blocking=False):
            try:
                if self._compiler and hasattr(self._compiler, "close"):
                    self._compiler.close()
            finally:
                self._compiler_lock.release()
        # An in-progress startup observes _closing under the lock and closes itself.
        for obsolete in ("splitter", "connectionToolsGeometry", "connectionToolsVisible"):
            self._settings.pop(obsolete, None)
        if not self.dirty and self.file_path is not None and self._file_revision and recovery_revision:
            self._settings["savedWorkspace"] = {
                "path": str(self.file_path.absolute()), "fileRevision": self._file_revision,
                "recoveryRevision": recovery_revision,
            }
        else:
            self._settings.pop("savedWorkspace", None)
        self._settings.update(
            geometry=bytes(self.saveGeometry().toBase64()).decode("ascii"),
            state=bytes(self.saveState().toBase64()).decode("ascii"),
            codeGeometry=bytes(self.code_window.saveGeometry().toBase64()).decode("ascii"),
            codeVisible=not self.code_window.isHidden(),
            schematicSidebar=self.schematic_sidebar.layout_settings(),
        )
        self._settings.pop("quickPartsGeometry", None)
        self._settings.pop("quickPartsVisible", None)
        self.code_window.hide()
        try:
            self._save_settings()
        except OSError:
            pass
        self.data_sync.finish()
        event.accept()
