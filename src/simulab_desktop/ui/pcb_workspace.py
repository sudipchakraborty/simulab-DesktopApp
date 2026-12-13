"""@brief Native PCB editing, physical assignments, and local printing."""

from __future__ import annotations

from collections import deque
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import shutil
from uuid import uuid4

from PySide6.QtCore import QFileSystemWatcher, QSignalBlocker, QThreadPool, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QActionGroup, QKeySequence
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMenuBar, QMessageBox, QPlainTextEdit, QProgressBar, QScrollArea, QSplitter,
    QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)

from ..core.local_files import write_atomic_bytes, write_atomic_text
from ..pcb.commands import COMMAND_HELP, parse_pcb_command
from ..pcb.edit_history import record_board_edit
from ..pcb.kicad import KiCadToolchain, _digest
from ..pcb.native_board import NativeBoardService
from ..pcb.native_sync import standalone_footprint_info
from ..pcb.manual_route import route_segments
from ..footprints.catalog import export_footprint_library
from ..footprints.kicad_library import KiCadFootprintLibrary
from ..pcb.project import (
    PcbProject, board_path_for, build_board_plan, catalog_assignment_candidates, load_pcb_project_snapshot, pcb_parts,
    pcb_project_write, save_pcb_project,
)
from ..pcb.routing import RoutingDefaults, read_routing_defaults, save_routing_defaults
from ..pcb.sheets import add_pcb_sheet, create_empty_pcb, load_pcb_sheets
from ..pcb.simulation_links import find_existing_pcb
from ..pcb.title_block import PcbTitleBlock, read_pcb_title, title_block_request
from ..services.tasks import BackgroundTask
from .collapsible_sidebar import CollapsibleSidebar
from .editor_grid import LengthSpinBox, format_length_mm
from .editor_preferences import editor_preferences
from .pcb_3d import show_pcb_3d
from .pcb_drawing_tools import PcbDrawingTools
from .pcb_edit_dialogs import footprint_properties, rectangular_outline, standalone_footprint_properties, track_dimensions
from .pcb_edit_preview import preview_placement
from .pcb_library import ImportedFootprintDialog
from .pcb_object_selection import PcbObjectSelection
from .pcb_print import BoardPrintOptions, board_svg_size, export_board_pdf, print_board, show_board_print_preview
from .pcb_route_controls import ManualRouteControls
from .pcb_sheets import PcbSheetPanel, request_sheet_title
from .pcb_widgets import BoardPreview, FootprintAssignments, command_button
from .theme import PCB_THEME_LABELS, apply_widget_theme, saved_theme


_PROJECT_SUFFIX = ".simulab-pcb.json"
_FRONT = ("F.Cu", "F.SilkS", "Edge.Cuts")
_VISIBLE = (*_FRONT, "B.Cu", "B.SilkS", "Dwgs.User")
_EMPTY_PREVIEW = "Create a PCB from scratch or from the simulation in the Board menu, or open a saved board from File."
_LAYERS = (
    ("F.Cu", "Front copper"), ("B.Cu", "Back copper"), ("F.SilkS", "Front silkscreen"),
    ("B.SilkS", "Back silkscreen"), ("F.Mask", "Front solder mask"), ("B.Mask", "Back solder mask"),
    ("F.Paste", "Front paste"), ("B.Paste", "Back paste"), ("F.Fab", "Front fabrication"),
    ("B.Fab", "Back fabrication"), ("F.CrtYd", "Front courtyard"), ("B.CrtYd", "Back courtyard"),
    ("Edge.Cuts", "Board outline"), ("Dwgs.User", "Drawings"), ("Cmts.User", "Comments"),
    ("Eco1.User", "Eco 1"), ("Eco2.User", "Eco 2"), ("Margin", "Margin"),
)


def _board_files_exist(board: Path) -> bool:
    return any(board.with_suffix(suffix).exists() for suffix in (".kicad_pcb", ".kicad_pro", ".kicad_dru"))


class PcbWorkspace(QDialog):
    """@brief Convert a host-supplied simulation snapshot into a saved and printable PCB.

    @param registry Component catalog used by the active simulation.
    @param circuit_provider Callable returning the current simulation circuit.
    @param directory Default directory for saving and opening PCB projects.
    @param footprint_directory Default directory for browsing SimuLab footprint designs.
    @param recovery_directory Optional directory for drafts without a safe settings destination.
    @param default_bindings Optional callback supplying the saved defaults keyed by component kind.
    @param board_service Optional local implementation of board storage, drawing, and editing.
    @param simulation_source Optional callback returning a stable token for the active schematic.
    @param confirm_save_on_close Optional callback for whether to prompt before saving an existing manifest on close.
    @param parent Optional owning desktop window. The workspace is modeless.
    """

    simulation_synced = Signal(object, object)

    def __init__(self, registry, *, circuit_provider, directory, footprint_directory, recovery_directory=None, default_bindings=None,
                 board_service=None, simulation_source=None, confirm_save_on_close=None, parent=None):
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowType.CustomizeWindowHint)
        self.setWindowFlag(Qt.WindowType.WindowTitleHint)
        self.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint)
        self.setObjectName("pcbWorkspace")
        self.setWindowTitle("PCB Workspace")
        self.setWindowModality(Qt.WindowModality.NonModal)
        available = self.screen().availableGeometry()
        self.resize(min(1180, available.width() - 16), min(730, available.height() - 48))
        self.registry = registry
        self.circuit_provider = circuit_provider
        self.simulation_source = simulation_source or (lambda: None)
        self._confirm_save_on_close = confirm_save_on_close
        self.default_bindings = default_bindings or (lambda: {})
        self.directory = Path(directory)
        self._recovery_directory = Path(recovery_directory) if recovery_directory is not None else self.directory / "drafts"
        self._view_settings = self.directory / ".simulab-pcb-view.json"
        self._theme = self._load_view_theme()
        self.footprint_directory = Path(footprint_directory)
        self.imported_library = KiCadFootprintLibrary(self.footprint_directory / "kicad-libraries")
        self._manifest: Path | None = None
        self._manifest_revision: str | None = None
        self._board: Path | None = None
        self._sheets = None
        self._view_3d = None
        self._select_after_plot = None
        self._watched_board: Path | None = None
        self._watched_revision = None
        self._board_watcher = QFileSystemWatcher(self)
        self._board_save_timer = QTimer(self)
        self._board_save_timer.setSingleShot(True)
        self._board_save_timer.setInterval(400)
        self._board_save_timer.timeout.connect(self._refresh_external_board)
        self._board_watcher.directoryChanged.connect(lambda _directory: self._board_save_timer.start())
        self._loaded = PcbProject("Untitled PCB")
        self._task: BackgroundTask | None = None
        self._toolchain = board_service if board_service is not None else NativeBoardService()
        self._on_result = None
        self._loading = False
        self._details = ""
        self._board_actions = []
        self._layer_actions = {}
        self._busy_controls = []
        self._extra_layers: tuple[str, ...] = ()
        self._layout_bounds = None
        self._fit_next_plot = False
        self._sync_warnings: tuple[str, ...] = ()
        self._shown_revision: str | None = None
        self._design: dict = {}
        self._saved_placements = {}
        self._pending_placements = {}
        self._pending_routes = []
        self._edit_queue = deque()
        self._board_edit_active = False
        self._batch_changed = False
        self._edit_summary = ""
        self._edit_refresh_timer = QTimer(self)
        self._edit_refresh_timer.setSingleShot(True)
        self._edit_refresh_timer.setInterval(120)
        self._edit_refresh_timer.timeout.connect(self._finish_changed_board_edits)
        self._plot_origin = None
        self._undo = []
        self._redo = []
        self._route_defaults_loaded = False
        self._preferences = editor_preferences()
        self._plot_dimensions = None
        self._airwire_count = None
        self._airwire_error = ""
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(180)
        self._preview_timer.timeout.connect(self._refresh_visible_layers)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 3, 5, 4)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_preview_pane())
        self.inspector = self._build_project_pane()
        splitter.addWidget(self.inspector)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([690, 340])
        layout.addWidget(splitter, 1)
        layout.addLayout(self._build_command_line())
        layout.addLayout(self._build_status())
        layout.addWidget(self.progress)
        layout.setMenuBar(self._build_menus())
        self._preferences.unit_changed.connect(self._display_plot_size)
        self._preferences.unit_changed.connect(self.route_controls.width.set_unit)
        self._apply_view_theme(self._theme, save=False)
        self._apply_project(self._loaded)

    @property
    def board_path(self) -> Path | None:
        """@brief Return the current companion KiCad board path, if available."""
        return self._board

    @property
    def project(self) -> PcbProject:
        """@brief Snapshot the PCB name, draft dimensions and per-part bindings."""
        return PcbProject(self.name.text().strip(), self.width.value_mm(), self.height.value_mm(), self.assignments.bindings)

    def autosave(self) -> str | None:
        """@brief Store pending PCB settings without interrupting editing or showing a file chooser.
        @return An error message if the named project required recovery or saving failed.
        """
        if self._loading or self._task is not None or self._board_edit_active or self._edit_queue:
            return None
        project = self.project
        checkpoint = (project, self._shown_revision)
        if project == self._loaded or checkpoint == self._recovered_project:
            return None
        reason = ""
        if self._manifest is not None:
            try:
                with pcb_project_write(self._manifest, self._manifest_revision):
                    self._manifest_revision = save_pcb_project(self._manifest, project)
            except (OSError, ValueError) as error:
                reason = str(error)
            else:
                self._loaded = project
                self._recovered_project = None
                self._set_title()
                self._notify(f"Autosaved {self._manifest.name}.")
                return None
        try:
            self._recover_project(project)
        except (OSError, ValueError) as error:
            return str(error)
        self._recovered_project = checkpoint
        self._notify("PCB recovery saved.", str(self._recovery_manifest))
        return reason or None

    def _recover_project(self, project):
        manifest = self._recovery_manifest
        sources = {}
        if self._board is not None:
            for suffix in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
                source = self._board.with_suffix(suffix)
                if suffix == ".kicad_pcb" or source.is_file():
                    sources[suffix] = source
        revisions = {suffix: _digest(path) for suffix, path in sources.items()}
        board_changed = revisions != self._recovered_boards
        if board_changed:
            # Publish a new generation if its companion files differ from the previous recovery.
            manifest = self._recovery_directory / f"pcb-{uuid4().hex}{_PROJECT_SUFFIX}"
        created = []
        try:
            if board_changed:
                target = board_path_for(manifest)
                for suffix, source in sources.items():
                    raw = source.read_bytes()
                    if sha256(raw).hexdigest() != revisions[suffix]:
                        raise ValueError("The board changed while making a recovery copy. Autosave will retry.")
                    destination = target.with_suffix(suffix)
                    write_atomic_bytes(destination, raw)
                    created.append(destination)
            # The usual Open command can now find the entire recovery before the manifest is published.
            save_pcb_project(manifest, project if project.name else replace(project, name="Untitled PCB"))
        except (OSError, ValueError):
            for destination in created:
                destination.unlink(missing_ok=True)
            raise
        self._recovery_manifest, self._recovered_boards = manifest, revisions

    def _menu_action(self, menu, text, name, callback, *, board=False):
        action = menu.addAction(text, callback)
        action.setObjectName(name)
        self._busy_controls.append(action)
        if board:
            self._board_actions.append(action)
        return action

    @staticmethod
    def _print_choices(parent, title, name, choices):
        menu = parent.addMenu(title)
        group = QActionGroup(menu)
        group.setObjectName(name)
        for index, (label, value) in enumerate(choices):
            action = menu.addAction(label)
            action.setData(value)
            action.setCheckable(True)
            group.addAction(action)
            action.setChecked(index == 0)
        return group

    def _build_menus(self):
        bar = QMenuBar(self)
        bar.setObjectName("pcbMenuBar")
        file_menu = bar.addMenu("&File")
        for text, name, callback in (
            ("New", "pcbNew", self._new), ("Open…", "pcbOpen", self._open),
            ("Open Recovery…", "pcbOpenRecovery", self._open_recovery),
            ("Save", "pcbSave", self._save), ("Save As…", "pcbSaveAs", self._save_as),
        ):
            self._menu_action(file_menu, text, name, callback)
        file_menu.addSeparator()
        page_setup = file_menu.addMenu("Page Setup")
        self._busy_controls.append(page_setup.menuAction())
        self.paper = self._print_choices(page_setup, "Paper", "pcbPrintPaper",
                                        tuple((size, size) for size in ("A4", "A3", "Letter")))
        self.orientation = self._print_choices(page_setup, "Orientation", "pcbPrintOrientation",
                                               (("Landscape", True), ("Portrait", False)))
        self.scale = self._print_choices(page_setup, "Scale", "pcbPrintScale",
                                         (("Actual size (1:1)", True), ("Fit to page", False)))
        self._menu_action(file_menu, "Print Preview", "pcbPrintPreview", self._print_preview, board=True)
        self._menu_action(file_menu, "Print…", "pcbPrint", self._print, board=True)
        self._menu_action(file_menu, "Export PDF…", "pcbExportPdf", self._export_pdf, board=True)
        file_menu.addSeparator()
        self._menu_action(file_menu, "Exit", "pcbExit", self.close)

        board = bar.addMenu("&Board")
        self._menu_action(board, "Create PCB from Scratch…", "pcbCreateFromScratch", self._create_from_scratch)
        self._menu_action(board, "Create PCB from Simulation", "pcbCreateFromSimulation", self.create_from_simulation)
        self._menu_action(board, "Update PCB from Simulation", "pcbUpdateFromSimulation", self._update_from_simulation)
        board.addSeparator()
        self._outline_action = self._menu_action(board, "Resize Board Outline…", "pcbResizeOutline", self._resize_outline, board=True)
        self._menu_action(board, "Open Full Board Editor (KiCad)", "pcbEditInKiCad", self._open_editor, board=True)

        edit = bar.addMenu("&Edit")
        self._undo_action = self._menu_action(edit, "Undo", "pcbUndo", lambda: self._restore_edit(undo=True), board=True)
        self._undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self._redo_action = self._menu_action(edit, "Redo", "pcbRedo", lambda: self._restore_edit(undo=False), board=True)
        self._redo_action.setShortcuts((QKeySequence("Ctrl+Shift+Z"), QKeySequence("Ctrl+Y")))
        edit.addSeparator()
        self._selection_actions = {}
        for label, name, callback, shortcut in (
            ("Copy Selection", "Copy", self._objects.copy, QKeySequence.StandardKey.Copy),
            ("Paste Objects", "Paste", self._objects.paste, QKeySequence.StandardKey.Paste),
            ("Delete Selection", "Delete", self._objects.delete, None),
            ("Rotate Selection Clockwise", "RotateSelection", lambda: self._objects.rotate(clockwise=True), None),
        ):
            action = self._menu_action(edit, label, f"pcb{name}", callback, board=True)
            self._selection_actions[name] = action
            if shortcut is not None:
                action.setShortcut(shortcut)
                action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
                self.preview.addAction(action)
        edit.addSeparator()
        self._properties_action = self._menu_action(edit, "Footprint Properties…", "pcbFootprintProperties", self._move_footprint, board=True)
        self._rotate_action = self._menu_action(edit, "Rotate Footprint", "pcbRotateFootprint", lambda: self._rotate_footprint(90), board=True)
        self._rotate_back_action = self._menu_action(edit, "Rotate Footprint Clockwise", "pcbRotateFootprintBack", lambda: self._rotate_footprint(-90), board=True)
        self._flip_action = self._menu_action(edit, "Flip Footprint", "pcbFlipFootprint", lambda: self._flip_footprint(), board=True)
        self._lock_action = self._menu_action(edit, "Lock Footprint", "pcbLockFootprint", self._lock_footprint, board=True)
        for action, hint in ((self._rotate_action, "R on the canvas"),
                             (self._rotate_back_action, "Shift+R on the canvas"), (self._flip_action, "F on the canvas")):
            action.setToolTip(hint)

        route = bar.addMenu("R&oute")
        self._route_action = self._menu_action(route, "Route Between Pads", "pcbManualRoute", self._toggle_manual_route, board=True)
        self._route_action.setCheckable(True)
        self._route_action.setIconText("Draw Track")
        self._route_action.setShortcut(QKeySequence("X"))
        self._route_action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.preview.addAction(self._route_action)
        self.route_controls.route.setDefaultAction(self._route_action)
        self._route_settings_action = self._menu_action(
            route, "Manual Route Settings", "pcbManualRouteSettings", self._manual_route_settings, board=True)
        self._menu_action(route, "AI Route", "pcbAiRoute", self._route_board, board=True)
        route.addSeparator()
        self._track_properties_action = self._menu_action(route, "Selected Segment Properties…", "pcbTrackProperties", self._edit_track, board=True)
        self._track_delete_action = self._menu_action(route, "Unroute Selected Segment", "pcbDeleteTrack", self._delete_track, board=True)
        self._track_delete_action.setToolTip("Delete the selected copper segment (Delete on the canvas).")
        self._unroute_net_action = self._menu_action(route, "Unroute Selected Net…", "pcbUnrouteNet", self._unroute_net, board=True)
        routing = self._menu_action(route, "Routing Defaults…", "pcbRoutingDefaults", self._edit_routing_defaults, board=True)
        routing.setToolTip("Set KiCad's default trace width and copper clearance for this board.")

        library = bar.addMenu("Foot&prints")
        library.setObjectName("pcbFootprintLibrary")
        self._menu_action(library, "Place Footprint…", "pcbPlaceFootprint", self._place_footprint, board=True)
        library.addAction("Assign Unassigned…", self._assign_catalog).setObjectName("pcbAssignUnassigned")
        library.addAction("Assign Imported Footprint…", self._assign_imported_footprint)
        library.addSeparator()
        library.addAction("Import KiCad Library…", self._import_kicad_library)
        library.addAction("Import KiCad Footprint…", self._import_kicad_footprint)
        library.addAction("Export KiCad Library…", self._export_catalog)
        self._busy_controls.append(library.menuAction())

        view = bar.addMenu("&View")
        theme = view.addMenu("Theme")
        self._theme_actions = QActionGroup(theme)
        for name, label in PCB_THEME_LABELS.items():
            action = theme.addAction(label)
            action.setCheckable(True)
            action.setData(name)
            action.setChecked(name == self._theme)
            self._theme_actions.addAction(action)
        self._theme_actions.triggered.connect(lambda action: self._apply_view_theme(action.data()))
        self._menu_action(view, "3D View", "pcbView3d", self._show_3d, board=True)
        view.addSeparator()
        inspector = view.addAction("Show Inspector")
        inspector.setObjectName("pcbShowInspector")
        inspector.setCheckable(True)
        inspector.setChecked(True)
        inspector.toggled.connect(self.inspector.setVisible)
        self._layer_menu = page_setup.addMenu("Plot Layers")
        self._layer_menu.setObjectName("pcbPlotLayers")
        self._busy_controls.append(self._layer_menu.menuAction())
        self._print_layer_actions = {}
        self.mirror = view.addAction("Mirror")
        self.mirror.setObjectName("pcbMirrorPlot")
        self.monochrome = view.addAction("Monochrome")
        self.monochrome.setObjectName("pcbMonochromePlot")
        for option in (self.mirror, self.monochrome):
            option.setCheckable(True)
            option.toggled.connect(self._plot_options_changed)
            self._busy_controls.append(option)
        self.airwires_action = view.addAction("Show Unrouted Connections")
        self.airwires_action.setObjectName("pcbShowUnrouted")
        self.airwires_action.setCheckable(True)
        self.airwires_action.setChecked(True)
        self.airwires_action.toggled.connect(self.preview.set_airwires_visible)
        self.airwires_action.toggled.connect(self.airwires_check.setChecked)
        self.airwires_check.toggled.connect(self.airwires_action.setChecked)
        view.addSeparator()
        self._menu_action(view, "Refresh Preview", "pcbRefreshPreview", self._refresh_preview, board=True)
        self._menu_action(view, "Fit Board", "pcbFitPreview", self.preview.fit_plot, board=True)
        self._menu_action(view, "Fit Layout", "pcbFitLayout", self.preview.fit_layout, board=True)

        fabrication = bar.addMenu("Fab&rication")
        self._menu_action(fabrication, "Check Board Locally", "pcbRunDrc", self._run_drc, board=True)
        self._menu_action(fabrication, "Refill Copper Pours", "pcbRefillCopper", self._refill_copper, board=True)
        self._menu_action(fabrication, "Gerber + Drill…", "pcbExportFabrication", self._export_fabrication, board=True)
        return bar

    def _build_project_pane(self):
        tabs = QTabWidget()
        tabs.setObjectName("pcbInspector")
        tabs.setDocumentMode(True)
        self.assignments = FootprintAssignments(self.footprint_directory)
        self.assignments.changed.connect(self._set_title)
        self.assignments.refresh_requested.connect(self._refresh_parts)
        self.assignments.issue.connect(self._show_error)
        tabs.addTab(self.assignments, "Footprints")

        self.board_tab = QWidget()
        layout = QVBoxLayout(self.board_tab)
        self.setup = QGroupBox("PCB Project")
        form = QFormLayout(self.setup)
        self.name = QLineEdit()
        self.name.setObjectName("pcbBoardName")
        self.name.setMaxLength(200)
        self.name.textChanged.connect(self._set_title)
        form.addRow("Board name", self.name)
        self.width = LengthSpinBox(1, 2000)
        self.height = LengthSpinBox(1, 2000)
        dimensions = QHBoxLayout()
        for label, control, name in (("W", self.width, "pcbBoardWidth"), ("H", self.height, "pcbBoardHeight")):
            control.setObjectName(name)
            control.set_unit(self._preferences.unit)
            self._preferences.unit_changed.connect(control.set_unit)
            control.value_mm_changed.connect(self._set_title)
            dimensions.addWidget(QLabel(label))
            dimensions.addWidget(control, 1)
        form.addRow("Initial outline", dimensions)
        layout.addWidget(self.setup)
        placed = QGroupBox("Placed Footprints")
        placed_layout = QVBoxLayout(placed)
        self.placements = QListWidget()
        self.placements.setObjectName("pcbPlacedFootprints")
        self.placements.setToolTip("Select a part to highlight it. Double-click to zoom to it.")
        self.placements.currentItemChanged.connect(lambda item, _previous: self._locate_footprint(item))
        self.placements.itemActivated.connect(lambda item: self._locate_footprint(item, focus=True))
        placed_layout.addWidget(self.placements)
        self.move_button = command_button("Properties…", "pcbMoveFootprint", self._move_footprint)
        placed_layout.addWidget(self.move_button, alignment=Qt.AlignmentFlag.AlignRight)
        layout.addWidget(placed, 1)
        tabs.addTab(self.board_tab, "Board")

        layers = QWidget()
        layer_layout = QVBoxLayout(layers)
        self.airwires_check = QCheckBox("Unrouted connections")
        self.airwires_check.setObjectName("pcbAirwiresVisible")
        self.airwires_check.setChecked(True)
        layer_layout.addWidget(self.airwires_check)
        bulk_layers = QHBoxLayout()
        bulk_layers.addWidget(command_button("Select All", "pcbSelectAllLayers",
                                             lambda: self._set_all_visible_layers(True)))
        bulk_layers.addWidget(command_button("Deselect All", "pcbDeselectAllLayers",
                                             lambda: self._set_all_visible_layers(False)))
        layer_layout.addLayout(bulk_layers)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        layer_list = QWidget()
        self._layer_list = QVBoxLayout(layer_list)
        self._layer_list.setContentsMargins(3, 0, 0, 0)
        scroll.setWidget(layer_list)
        layer_layout.addWidget(scroll, 1)
        tabs.addTab(layers, "Layers")

        self.track_tab = QWidget()
        track_layout = QVBoxLayout(self.track_tab)
        self.tracks = QListWidget()
        self.tracks.setObjectName("pcbTracks")
        self.tracks.currentItemChanged.connect(lambda item, _previous: self._locate_track(item))
        self.tracks.itemActivated.connect(lambda _item: self._edit_track())
        track_layout.addWidget(self.tracks)
        tabs.addTab(self.track_tab, "Tracks")
        self._busy_controls.extend((self.setup, self.assignments, layers))
        return tabs

    @staticmethod
    def _placement_id(placement):
        return placement.get("uuid") or placement.get("reference")

    @staticmethod
    def _list_value(view):
        item = view.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else {}

    def _locate_footprint(self, item, *, focus=False):
        placement = item.data(Qt.ItemDataRole.UserRole) if item else {}
        if item is not None and self.tracks.currentItem() is not None:
            self.tracks.setCurrentRow(-1)
        self.preview.select_placement(self._placement_id(placement), focus=focus)
        self._update_edit_controls()

    def _select_placement(self, identity):
        for index in range(self.placements.count()):
            item = self.placements.item(index)
            if self._placement_id(item.data(Qt.ItemDataRole.UserRole)) == identity:
                self.placements.setCurrentItem(item)
                return
        self.placements.setCurrentRow(-1)

    def _update_edit_controls(self):
        if not hasattr(self, "_properties_action"):
            return
        placement = self._list_value(self.placements)
        ready = (self._board is not None and self._shown_revision is not None and self._task is None
                 and not self._board_edit_active)
        placement_ready = ready or (self._board_edit_active and bool(self._pending_placements))
        has_part = placement_ready and bool(placement) and not placement.get("group_locked")
        self.move_button.setEnabled(has_part)
        self.move_button.setToolTip("Unlock this footprint's group in KiCad before editing it."
                                    if placement.get("group_locked") else "")
        self._properties_action.setEnabled(has_part)
        self._lock_action.setEnabled(has_part)
        self._lock_action.setText("Unlock Footprint" if placement.get("locked") else "Lock Footprint")
        for action in (self._rotate_action, self._rotate_back_action, self._flip_action):
            action.setEnabled(has_part and not placement.get("locked"))
        self._outline_action.setEnabled(ready and bool(self._design.get("outline")) and not self._design.get("outline_locked"))
        route_available = ready or (self._board_edit_active and bool(self._pending_routes))
        route_ready = route_available and any(pad.get("net", True) for pad in self._design.get("pads", ()))
        self._route_action.setEnabled(route_ready)
        self._route_settings_action.setEnabled(route_ready)
        self.route_controls.setEnabled(ready or route_available)
        self.route_controls.select.setEnabled(ready)
        for control in (self.route_controls.layer, self.route_controls.width, self.route_controls.geometry):
            control.setEnabled(route_ready)
        if route_ready:
            self._load_route_defaults()
        self.route_controls.via.setEnabled(route_ready and self._route_action.isChecked()
                                           and self.route_controls.layer.count() > 1)
        self.preview.set_routing_enabled(route_ready)
        track = self._list_value(self.tracks)
        for action in (self._track_properties_action, self._track_delete_action):
            action.setEnabled(ready and bool(track) and not track.get("locked"))
        self._unroute_net_action.setEnabled(ready and bool(track.get("net")) and not track.get("locked"))
        for action, entries, label in ((self._undo_action, self._undo, "Undo"), (self._redo_action, self._redo, "Redo")):
            action.setEnabled(ready and bool(entries))
            action.setText(f"{label} {entries[-1].label}" if entries else label)
        self.preview.set_placement_enabled(placement_ready)
        self.preview.set_track_editing_enabled(ready)
        self.preview.set_editing_enabled(placement_ready or route_ready)
        self.drawing_tools.set_ready(ready)
        self._objects.set_ready(ready)
        self._update_selection_controls()
        self.sheet_panel.setEnabled(ready)

    def _update_selection_controls(self):
        if not hasattr(self, "_selection_actions"):
            return
        ready = self._shown_revision is not None and self._task is None and not self._board_edit_active
        for name, action in self._selection_actions.items():
            action.setEnabled(ready and (self._objects.can_paste() if name == "Paste" else self._objects.has_selection()))

    def _move_footprint(self) -> None:
        placement = self._list_value(self.placements)
        if not placement or not self._properties_action.isEnabled():
            return
        edits = footprint_properties(self, placement, self._preferences.unit)
        if edits:
            self._edit_footprint("Edit", placement, **edits)

    def _move_on_canvas(self, identity, x, y):
        self._select_placement(identity)
        if self._rotate_action.isEnabled():
            self._edit_footprint("Move", self._list_value(self.placements), x=x, y=y)

    def _transform_on_canvas(self, identity, x, y, angle):
        self._select_placement(identity)
        if not self._rotate_action.isEnabled():
            return
        placement = self._list_value(self.placements)
        edits = {key: value for key, value in (("x", x), ("y", y)) if abs(value - placement[key]) > 1e-6}
        self._edit_footprint("Move" if edits else "Rotate", placement, angle=angle, **edits)

    def _rotate_footprint(self, degrees, identity=None):
        if identity is not None:
            self._select_placement(identity)
        if self._rotate_action.isEnabled():
            placement = self._list_value(self.placements)
            self._edit_footprint("Rotate", placement, angle=(placement["angle"] + degrees) % 360)

    def _flip_footprint(self, identity=None):
        if identity is not None:
            self._select_placement(identity)
        if self._flip_action.isEnabled():
            placement = self._list_value(self.placements)
            self._edit_footprint("Flip", placement, side="back" if placement.get("side") == "front" else "front")

    def _lock_footprint(self):
        if self._lock_action.isEnabled():
            placement = self._list_value(self.placements)
            locked = placement.get("locked", False)
            self._edit_footprint("Unlock" if locked else "Lock", placement, locked=not locked)

    def _edit_footprint(self, command, placement, **edits):
        if self._route_action.isChecked():
            self._route_action.setChecked(False)
            self._toggle_manual_route()
        reference = placement["reference"]

        def operation(toolchain, board, revision):
            return toolchain.edit_footprint(board, self._placement_id(placement), expected_revision=revision,
                                            include_revision=True, **edits)

        def message(result):
            if not result["changed"]:
                return f"{reference} is already at the requested settings."
            completed = {"Edit": "Edited", "Move": "Moved", "Rotate": "Rotated", "Flip": "Flipped",
                         "Lock": "Locked", "Unlock": "Unlocked"}[command]
            message = f"{completed} {edits.get('reference', reference)}."
            if count := result.get("rerouted_nets"):
                return f"{message} Rerouted {count} {'net' if count == 1 else 'nets'}."
            if result.get("pending_routes"):
                return f"{message} Existing copper was retained. Follow the unrouted guides to reconnect."
            return message

        self._run_board_edit(f"{command} {reference}", operation, message,
                             pending=("placement", placement, edits))

    def _footprint_context(self, identity, point):
        self._select_placement(identity)
        menu = QMenu(self)
        for action in (self._properties_action, self._rotate_action, self._rotate_back_action, self._flip_action, self._lock_action):
            menu.addAction(action)
        menu.exec(point)

    def _show_placements(self, placements):
        self._saved_placements = {self._placement_id(part): part for part in placements}
        current_id = self._placement_id(self._list_value(self.placements))
        self.preview.set_footprints(placements)
        selected = None
        with QSignalBlocker(self.placements):
            self.placements.clear()
            for placement in placements:
                reference, value = placement["reference"], placement.get("value", "")
                item = QListWidgetItem(f"{reference}  ·  {value}" if value else reference)
                item.setData(Qt.ItemDataRole.UserRole, placement)
                self.placements.addItem(item)
                if self._placement_id(placement) == current_id:
                    selected = item
            self.placements.setCurrentItem(selected)
        self._locate_footprint(selected)

    def _show_tracks(self):
        selected_id = self._list_value(self.tracks).get("uuid")
        with QSignalBlocker(self.tracks):
            self.tracks.clear()
            for track in self._design.get("tracks", ()):
                item = QListWidgetItem(f"{track['layer']}  ·  {track['net'] or 'No net'}  ·  {track['width']:g} mm")
                item.setData(Qt.ItemDataRole.UserRole, track)
                start, end = track["start"], track["end"]
                item.setToolTip(f"({start[0]:.2f}, {start[1]:.2f}) → ({end[0]:.2f}, {end[1]:.2f}) mm")
                self.tracks.addItem(item)
                if track["uuid"] == selected_id:
                    self.tracks.setCurrentItem(item)
        self._locate_track(self.tracks.currentItem())

    def _locate_track(self, item):
        track = item.data(Qt.ItemDataRole.UserRole) if item else {}
        if item is not None and self.placements.currentItem() is not None:
            self.placements.setCurrentRow(-1)
        self.preview.select_track(track.get("uuid"))
        self._update_edit_controls()

    def _select_track(self, identity):
        for index in range(self.tracks.count()):
            item = self.tracks.item(index)
            if item.data(Qt.ItemDataRole.UserRole)["uuid"] == identity:
                self.tracks.setCurrentItem(item)
                self.inspector.setCurrentWidget(self.track_tab)
                return
        self.tracks.setCurrentRow(-1)

    def _run_board_edit(self, label, operation, summary, *, pending=None):
        kind = pending[0] if pending else None
        if self._board is None or self._shown_revision is None:
            return
        queueable = ((kind == "placement" and self._pending_placements)
                     or (kind == "route" and self._pending_routes))
        if (self._task is not None or self._board_edit_active) and not (self._board_edit_active and queueable):
            return
        if kind == "placement":
            self._preview_placement_edit(*pending[1:])
        elif kind == "route":
            self._pending_routes.extend(pending[1])
            self.preview.set_pending_artwork(copper=("route", self._pending_routes))
        elif pending:
            self.preview.set_pending_artwork(copper=pending)
        self._edit_queue.append((label, operation, summary))
        if not self._board_edit_active:
            self._board_edit_active = True
            self._batch_changed = False
        if self._task is None:
            self._commit_next_board_edit()

    def _preview_placement_edit(self, placement, edits):
        identity = self._placement_id(placement)
        current = preview_placement(placement, edits)
        self._pending_placements[identity] = current
        for index in range(self.placements.count()):
            item = self.placements.item(index)
            if self._placement_id(item.data(Qt.ItemDataRole.UserRole)) == identity:
                item.setData(Qt.ItemDataRole.UserRole, current)
                reference, value = current["reference"], current.get("value", "")
                item.setText(f"{reference}  ·  {value}" if value else reference)
                break
        self.preview.update_placement(identity, current)
        self.preview.set_pending_artwork(((self._saved_placements[key], row)
                                          for key, row in self._pending_placements.items()),
                                         self._design.get("pads", ()))

    def _clear_pending_board_edits(self):
        had_placements = bool(self._pending_placements)
        self._pending_placements.clear()
        self._pending_routes.clear()
        self.preview.set_pending_artwork()
        if had_placements:
            self._show_placements(tuple(self._saved_placements.values()))

    def _commit_next_board_edit(self):
        self._edit_refresh_timer.stop()
        label, operation, summary = self._edit_queue.popleft()
        board, revision = self._board, self._shown_revision

        def edit(toolchain):
            return record_board_edit(board, revision, label, lambda: operation(toolchain, board, revision))

        def edited(payload):
            result, change = payload
            if change:
                self._shown_revision = sha256(change.after).hexdigest()
                self._batch_changed = True
                self._redo.clear()
                self._undo.append(change)
                while len(self._undo) > 24 or sum(entry.size for entry in self._undo) > 48_000_000:
                    self._undo.pop(0)
            if self._edit_queue:
                self._commit_next_board_edit()
            elif self._batch_changed or not isinstance(result, dict) or result.get("changed", True):
                self._edit_summary = summary(result)
                self._finish_changed_board_edits()
            else:
                self._board_edit_active = False
                self._clear_pending_board_edits()
                self._update_controls()
                self._notify(summary(result))

        self._run(f"{label}… Saving PCB", edit, edited)

    def _finish_changed_board_edits(self):
        if self.preview.board_gesture_in_progress():
            self._edit_refresh_timer.start()
            return
        self._board_edit_active = False
        self._after_board_edit(self._edit_summary)

    def _after_board_edit(self, message):
        self._preview_timer.stop()
        self._shown_revision = None
        if self._watched_board == self._board:
            self._watched_revision = self._board_revision(self._board)
        self._refresh_preview(success=(message, "\n".join(self._sync_warnings)))

    def _restore_edit(self, *, undo):
        source, target = (self._undo, self._redo) if undo else (self._redo, self._undo)
        board = self._board
        if board is None or not source or self._task is not None:
            return
        entry = source[-1]

        def restored(_result):
            target.append(source.pop())
            action = "Undid" if undo else "Redid"
            self._after_board_edit(f"{action} {entry.label}.")

        self._run(("Undoing " if undo else "Redoing ") + entry.label + "…",
                  lambda _toolchain: entry.restore(board, undo=undo), restored)

    def _resize_outline(self):
        from ..pcb.design_edits import resize_outline

        outline = self._design.get("outline")
        if not outline:
            return
        size = rectangular_outline(self, outline, self._preferences.unit)
        if size:
            self._run_board_edit("Resize board outline",
                                 lambda toolchain, board, revision: resize_outline(
                                     toolchain, board, expected_revision=revision, **size),
                                 lambda result: f"Board outline {result['width']:g} × {result['height']:g} mm.",
                                 pending=("outline", {**outline, **size}))

    def _copper_layers(self):
        return self._design.get("copper_layers", ("F.Cu", "B.Cu"))

    def _load_route_defaults(self):
        self.route_controls.set_layers(self._copper_layers())
        if not self._route_defaults_loaded:
            try:
                settings, _ = read_routing_defaults(self._board)
            except (OSError, ValueError):
                settings = RoutingDefaults()
            self.route_controls.select_layer("F.Cu")
            self.route_controls.width.set_value_mm(settings.track_width)
            self._route_defaults_loaded = True
            self._route_options_changed()

    def _routing_options(self):
        return {"layer": self.route_controls.layer.currentText(), "width": self.route_controls.width.value_mm()}

    def _route_options_changed(self):
        options = self._routing_options()
        self.preview.set_route_options(**options, geometry=self.route_controls.geometry.currentData(),
                                       layers=self._copper_layers())
        if self._route_action.isChecked() and not self.preview.route_in_progress():
            self._reveal_route_layer(options["layer"])

    def _reveal_route_layer(self, layer, *, refresh=True):
        if control := self._layer_actions.get(layer):
            with QSignalBlocker(control):
                changed = not control.isChecked()
                control.setChecked(True)
            if refresh and changed:
                self._plot_options_changed()

    def _manual_route_settings(self):
        self.route_controls.layer.setFocus()
        self._notify("Choose the copper layer, track width, and bend style in the left sidebar.")

    def _toggle_manual_route(self):
        active = self._route_action.isChecked()
        if active:
            self.drawing_tools.cancel()
            self._objects.clear()
            self._route_options_changed()
        self.preview.set_route_mode(active)
        self.route_controls.set_routing_mode(active)
        self.route_controls.via.setEnabled(active and self._route_action.isEnabled() and len(self._copper_layers()) > 1)
        if active:
            self.preview.setFocus()
        else:
            self._notify("Manual routing ended.")

    def _end_manual_route(self):
        self._route_action.setChecked(False)
        self._toggle_manual_route()

    def _enter_selection_mode(self):
        self.drawing_tools.cancel()
        if self._route_action.isChecked():
            self._end_manual_route()
        self.preview.setFocus()

    def _start_board_drawing(self):
        self._objects.clear()
        if self._route_action.isChecked():
            self._end_manual_route()
        self.route_controls.select.setChecked(False)

    def _route_prompt(self, message):
        if self._task is None and self._route_action.isChecked():
            self._notify(message)

    def _route_between_pads(self, start, end, waypoints):
        self._save_manual_route(start, end, {**self._routing_options(), "waypoints": waypoints})

    def _save_manual_route(self, start, end, options):
        from ..pcb.design_edits import route_between_pads

        pad_positions = {pad["uuid"]: (pad["x"], pad["y"]) for pad in self._design.get("pads", ())
                         if all(key in pad for key in ("uuid", "x", "y"))}
        transitions = options.get("transitions", ())
        segments = route_segments(pad_positions[start], pad_positions[end], **options) if (
            start in pad_positions and end in pad_positions) else ()
        vias = tuple({"start": options["waypoints"][index], "end": options["waypoints"][index],
                      "layer": layer, "width": options["width"], "via": True} for index, layer in transitions)
        for layer in {options["layer"], *(layer for _, layer in transitions)}:
            self._reveal_route_layer(layer, refresh=False)

        def summary(result):
            count = result["tracks_added"]
            tracks = f"{count} copper segment{'s' if count != 1 else ''}"
            if vias := result.get("vias_added"):
                return f"Added {tracks} and {vias} via{'s' if vias != 1 else ''}."
            return f"Added {tracks} on {result['layer']}."

        self._run_board_edit("Route between pads",
                             lambda toolchain, board, revision: route_between_pads(
                                 toolchain, board, start=start, end=end, expected_revision=revision,
                                 include_revision=True, **options),
                             summary, pending=("route", (*segments, *vias)) if segments else None)

    def _track_context(self, identity, point):
        self._select_track(identity)
        menu = QMenu(self)
        for action in (self._track_properties_action, self._track_delete_action, self._unroute_net_action):
            menu.addAction(action)
        menu.exec(point)

    def _move_track_on_canvas(self, identity, dx, dy):
        from ..pcb.design_edits import move_track

        self._select_track(identity)
        track = self._list_value(self.tracks)
        if not track or not self._track_properties_action.isEnabled():
            return
        shifted = {**track, **{point: (track[point][0] + dx, track[point][1] + dy) for point in ("start", "end")}}
        self._run_board_edit("Move copper segment",
                             lambda service, board, revision: move_track(service, board, uuid=identity,
                                                                         dx=dx, dy=dy, expected_revision=revision),
                             lambda result: "Moved copper segment and kept its connections." if result["changed"]
                             else "Copper segment unchanged.", pending=("edit-copper", (shifted,)))

    def _edit_track(self):
        from ..pcb.design_edits import edit_track

        track = self._list_value(self.tracks)
        if not track or not self._track_properties_action.isEnabled():
            return
        snapshot = self._board, self._shown_revision
        settings = track_dimensions(self, "Copper Segment Properties",
                                    layers=self._copper_layers(),
                                    width=track["width"], layer=track["layer"], unit=self._preferences.unit)
        if settings:
            if snapshot != (self._board, self._shown_revision):
                self._show_error("The PCB changed while the dialog was open. Select a segment and try again.")
                return
            self._run_board_edit("Edit copper segment",
                                 lambda toolchain, board, revision: edit_track(
                                     toolchain, board, uuid=track["uuid"], expected_revision=revision, **settings),
                                 lambda result: "Updated copper segment." if result["changed"] else "Copper segment unchanged.",
                                 pending=("edit-copper", ({**track, **settings},)))

    def _delete_track(self):
        from ..pcb.design_edits import delete_track

        track = self._list_value(self.tracks)
        if not track or not self._track_delete_action.isEnabled():
            return
        self._run_board_edit("Delete copper segment",
                             lambda toolchain, board, revision: delete_track(
                                 toolchain, board, uuid=track["uuid"], expected_revision=revision),
                             lambda _result: "Unrouted copper segment.", pending=("remove-copper", (track,)))

    def _unroute_net(self):
        from ..pcb.design_edits import unroute_net

        track = self._list_value(self.tracks)
        if not self._unroute_net_action.isEnabled():
            return
        net = track["net"]
        snapshot = self._board, self._shown_revision
        choice = QMessageBox.question(self, "Unroute Net", f"Remove every track and via on {net}?",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Cancel)
        if choice != QMessageBox.StandardButton.Yes:
            return
        if snapshot != (self._board, self._shown_revision):
            self._show_error("The PCB changed while confirming. Select the net again.")
            return
        tracks = tuple(item for item in self._design.get("tracks", ()) if item["net"] == net)

        def summary(result):
            removed, vias = result["removed_tracks"], result["removed_vias"]
            return f"Unrouted {net}. Removed {removed} track{'s' if removed != 1 else ''} and {vias} via{'s' if vias != 1 else ''}."

        self._run_board_edit(f"Unroute {net}",
                             lambda toolchain, board, revision: unroute_net(
                                 toolchain, board, uuid=track["uuid"], expected_revision=revision),
                             summary, pending=("remove-copper", tracks))

    def _copper_pour_options(self):
        from .pcb_copper_pour import copper_pour_options

        snapshot = self._board, self._shown_revision
        result = copper_pour_options(self, self._design, self._board,
                                     preferred_layer=self.route_controls.layer.currentText())
        if result is not None and snapshot != (self._board, self._shown_revision):
            self._show_error("The PCB changed while choosing the pour options. Mark the polygon again.")
            return None
        return result

    def _commit_drawing(self, label, request):
        layer = request.get("layer")

        def operation(service, board, revision):
            return service.apply_canvas_edit(board, request, expected_revision=revision)

        def summary(result):
            if layer:
                self._reveal_route_layer(layer, refresh=True)
            if not result["changed"]:
                return "No copper pours needed refilling." if request["operation"] == "refill-copper" else "Board unchanged."
            if request["operation"] == "copper-pour":
                return f"Poured {request['net'] or 'isolated copper'} on {layer}."
            if request["operation"] == "refill-copper":
                count = result["zones"]
                return f"Refilled {count} copper {'pour' if count == 1 else 'pours'}."
            if request.get("action") == "paste":
                self._select_after_plot = result.get("selected_ids", ())
            return f"{label} added on {layer}." if layer else f"{label} complete."

        self._run_board_edit(label, operation, summary)

    def _refill_copper(self):
        self.drawing_tools.cancel()
        self._commit_drawing("Refill copper pours", {"operation": "refill-copper"})

    def _build_preview_pane(self):
        pane = QWidget()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 6, 0)
        self.preview = BoardPreview()
        self.preview.setMinimumWidth(240)
        self.route_controls = ManualRouteControls(pane)
        self.sheet_panel = PcbSheetPanel(pane)
        self.sheet_panel.add_requested.connect(self._add_sheet)
        self.sheet_panel.sheet_activated.connect(self._activate_sheet)
        self.sheet_panel.template_requested.connect(self._edit_sheet_title)
        self._objects = PcbObjectSelection(self.preview, self._commit_drawing, copy_objects=self._copy_objects, parent=self)
        self._objects.selection_changed.connect(self._update_selection_controls)
        self._objects.error.connect(self._show_error)
        self.drawing_tools = PcbDrawingTools(self.preview, self._commit_drawing, check_board=self._run_drc,
                                             zone_options=self._copper_pour_options)
        self.drawing_tools.tool_activated.connect(self._start_board_drawing)
        self.drawing_tools.tool_ended.connect(lambda: self.route_controls.select.setChecked(not self._route_action.isChecked()))
        self.route_controls.width.set_unit(self._preferences.unit)
        self.route_controls.select.clicked.connect(self._enter_selection_mode)
        self.route_controls.options_changed.connect(self._route_options_changed)
        self.route_controls.via_requested.connect(self.preview.toggle_route_via)
        self.preview.route_layer_changed.connect(self.route_controls.select_layer)
        self.preview.route_via_armed.connect(self.route_controls.via.setChecked)
        self.preview.footprint_selected.connect(self._select_placement)
        self.preview.track_selected.connect(self._select_track)
        self.preview.track_move_requested.connect(self._move_track_on_canvas)
        self.preview.track_context_requested.connect(self._track_context)
        self.preview.track_delete_requested.connect(self._delete_track)
        self.preview.footprint_move_requested.connect(self._move_on_canvas)
        self.preview.footprint_transform_requested.connect(self._transform_on_canvas)
        self.preview.footprint_rotate_requested.connect(lambda identity, degrees: self._rotate_footprint(degrees, identity))
        self.preview.footprint_flip_requested.connect(self._flip_footprint)
        self.preview.footprint_context_requested.connect(self._footprint_context)
        self.preview.route_requested.connect(self._route_between_pads)
        self.preview.layered_route_requested.connect(self._save_manual_route)
        self.preview.route_mode_ended.connect(self._end_manual_route)
        self.preview.routing_prompt.connect(self._route_prompt)

        self.preview_stack = QStackedWidget()
        self.preview_hint = QLabel(_EMPTY_PREVIEW)
        self.preview_hint.setWordWrap(True)
        self.preview_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_stack.addWidget(self.preview_hint)
        self.preview_stack.addWidget(self.preview)
        tools = QWidget(pane)
        tool_column = QVBoxLayout(tools)
        tool_column.setContentsMargins(0, 0, 3, 0)
        tool_column.setSpacing(3)
        tool_column.addWidget(self.sheet_panel)
        tool_column.addWidget(self.route_controls)
        tool_column.addWidget(self.drawing_tools)
        tool_column.addStretch(1)
        scroll = QScrollArea(pane)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setWidget(tools)
        self.route_sidebar = CollapsibleSidebar(scroll, self.preview_stack, title="PCB tools", width=205, parent=pane)
        self.route_sidebar.setObjectName("pcbRoutingSidebar")
        layout.addWidget(self.route_sidebar, 1)

        return pane

    def _build_command_line(self):
        row = QHBoxLayout()
        label = QLabel("Command")
        self.command_input = QLineEdit()
        self.command_input.setObjectName("pcbCommand")
        self.command_input.setPlaceholderText('Type help or enter a command, e.g. line 10 10 25 10')
        self.command_input.setToolTip(COMMAND_HELP)
        self.command_input.setClearButtonEnabled(True)
        self.command_input.returnPressed.connect(self._run_command)
        label.setBuddy(self.command_input)
        row.addWidget(label)
        row.addWidget(self.command_input, 1)
        return row

    def _run_command(self):
        try:
            command = parse_pcb_command(self.command_input.text(), self.drawing_tools.layer.currentText())
            if command.name == "help":
                self._notify(COMMAND_HELP)
            elif self._shown_revision is None or self._task is not None or self._board_edit_active:
                raise ValueError("Open a board and let the current operation finish before entering an edit command.")
            elif command.name == "draw":
                self._enter_selection_mode()
                request = command.arguments
                self._commit_drawing(f"Draw {request['kind']}", request)
            else:
                callback = {
                    "copy": self._objects.copy, "paste": self._objects.paste, "delete": self._objects.delete,
                    "move": self._objects.move, "rotate": lambda clockwise: self._objects.rotate(clockwise=clockwise),
                    "undo": lambda: self._restore_edit(undo=True), "redo": lambda: self._restore_edit(undo=False),
                    "fit": self.preview.fit_layout, "drc": self._run_drc,
                }[command.name]
                if command.name in ("copy", "delete", "move", "rotate") and not self._objects.has_selection():
                    raise ValueError("Select PCB objects before running that command.")
                if command.name == "paste" and not self._objects.can_paste():
                    raise ValueError("Copy PCB objects before pasting.")
                callback(*command.arguments)
        except (OSError, ValueError) as error:
            self._notify(str(error))
            self.command_input.selectAll()
        else:
            self.command_input.clear()

    def _copy_objects(self, identities):
        return self._toolchain.read_canvas_objects(self._board, identities, expected_revision=self._shown_revision)

    def _build_status(self):
        line = QHBoxLayout()
        self.status = QLabel()
        self.status.setObjectName("pcbStatus")
        self.status.setWordWrap(True)
        line.addWidget(self.status, 1)
        self.progress = QProgressBar()
        self.progress.setObjectName("pcbProgress")
        self.progress.setAccessibleName("PCB operation in progress")
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(2)
        progress_policy = self.progress.sizePolicy()
        progress_policy.setRetainSizeWhenHidden(True)
        self.progress.setSizePolicy(progress_policy)
        self.plot_size = QLabel()
        self.plot_size.setObjectName("pcbPlotSize")
        line.addWidget(self.plot_size)
        self.details_button = command_button("Details…", "pcbDetails", self._show_details)
        line.addWidget(self.details_button)
        return line

    def _fill_layers(self, visible, printed) -> None:
        self._layer_menu.clear()
        self._layer_actions.clear()
        self._print_layer_actions.clear()
        while self._layer_list.count():
            item = self._layer_list.takeAt(0)
            if widget := item.widget():
                widget.deleteLater()
        options = [*_LAYERS[:2], *((name, name) for name in self._extra_layers), *_LAYERS[2:]]
        for code, label in options:
            checkbox = QCheckBox(label)
            checkbox.setObjectName(f"pcbVisibleLayer_{code}")
            checkbox.setChecked(code in visible)
            checkbox.toggled.connect(self._plot_options_changed)
            self._layer_list.addWidget(checkbox)
            self._layer_actions[code] = checkbox
            action = self._layer_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(code in printed)
            self._print_layer_actions[code] = action
        self._layer_list.addStretch(1)

    def _selected_layers(self, *, interactive: bool = True) -> tuple[str, ...]:
        controls = self._layer_actions if interactive else self._print_layer_actions
        return tuple(code for code, control in controls.items() if control.isChecked())

    def _set_all_visible_layers(self, visible: bool) -> None:
        """@brief Apply visibility to the Layers tab in a single canvas refresh.
        @param visible Whether to check all layer controls.
        """
        changed = False
        for control in self._layer_actions.values():
            if control.isChecked() != visible:
                with QSignalBlocker(control):
                    control.setChecked(visible)
                changed = True
        if changed:
            self._plot_options_changed()

    def _plot_options_changed(self, *_args) -> None:
        if self._board is not None:
            self._preview_timer.start()

    def _refresh_visible_layers(self) -> None:
        if self._task is not None or self._board_edit_active:
            self._preview_timer.start()
        else:
            self._refresh_preview(inspect=self._shown_revision is None, success=(self.status.text(), self._details))

    def _set_title(self, *_args) -> None:
        if self._loading:
            return
        project = self.project
        mark = "*" if project != self._loaded else ""
        self.setWindowTitle(f"{project.name or 'Untitled PCB'}{mark} — PCB Workspace")

    def _notify(self, message: str, details: str = "") -> None:
        self.status.setText(message)
        self._details = details
        self.details_button.setVisible(bool(details))

    def _show_error(self, message: str) -> None:
        summary = message.splitlines()[0][:180] if message else "Unknown PCB operation error."
        self._notify(summary, message)

    def _show_details(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("PCB Operation Details")
        dialog.resize(660, 420)
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit(self._details)
        text.setReadOnly(True)
        layout.addWidget(text)
        layout.addWidget(command_button("Close", "pcbCloseDetails", dialog.close))
        dialog.exec()

    def _refresh_parts(self) -> None:
        try:
            parts = pcb_parts(self.circuit_provider(), self.registry, default_bindings=self.default_bindings())
            self.assignments.set_parts(parts, self.assignments.bindings)
        except (OSError, ValueError) as error:
            self._show_error(str(error))

    def _assign_catalog(self) -> None:
        try:
            parts = pcb_parts(self.circuit_provider(), self.registry, default_bindings=self.default_bindings())
            self.assignments.set_parts(parts, self.assignments.bindings)
        except (OSError, ValueError) as error:
            self._show_error(str(error))
            return
        candidates = self.assignments.unassigned_catalog_parts()
        if not candidates:
            self._notify("There are no unassigned parts with catalog choices.")
            return
        connectors = [part for part in candidates if part["catalog_mounting"] == "connector"]
        if connectors and not self._confirm_connector_assignments(connectors):
            return
        self.assignments.assign_unassigned_catalog(candidates)
        details = "\n".join(f"{part['label'] or part['name']} — {part['catalog_note']}" for part in candidates)
        self._notify(f"Assigned {len(candidates)} catalog footprints.", details)

    def _confirm_connector_assignments(self, connectors: list[dict]) -> bool:
        entries = [f"{part['label'] or part['name']} — {part['catalog_label']}" for part in connectors[:8]]
        if len(connectors) > len(entries):
            entries.append(f"…and {len(connectors) - len(entries)} more")
        message = "Use these PCB connectors for the off-board parts?\n\n" + "\n".join(entries)
        message += "\n\nReview the pin mappings against your hardware."
        choice = QMessageBox.question(
            self, "Assign Catalog Connectors", message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel,
        )
        return choice == QMessageBox.StandardButton.Yes

    def _export_catalog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder for the KiCad footprint library", str(self.directory))
        if not folder:
            return
        target = Path(folder) / "SimuLab PCB Footprint Library"

        def export(toolchain):
            if toolchain.footprint_root is None:
                raise ValueError("Install the KiCad footprint libraries to export the complete catalog.")
            return export_footprint_library(target, toolchain.footprint_root)

        self._run("Exporting catalog footprints…", export,
                  lambda result: self._notify(f"Exported {result.name}.", str(result)))

    def _import_kicad_library(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose a KiCad .pretty footprint library", str(self.footprint_directory))
        if path:
            self._import_kicad_path(Path(path))

    def _import_kicad_footprint(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose a KiCad footprint", str(self.footprint_directory), "KiCad footprint (*.kicad_mod)",
        )
        if path:
            self._import_kicad_path(Path(path))

    def _import_kicad_path(self, path: Path) -> None:
        def imported(entries):
            unit = "footprint" if len(entries) == 1 else "footprints"
            self._notify(f"Imported {len(entries)} KiCad {unit}. Select a part and choose Assign Imported Footprint.")

        self._run("Validating and importing KiCad footprints…",
                  lambda toolchain: self.imported_library.import_path(path, toolchain.inspect_footprints), imported)

    def _assign_imported_footprint(self) -> None:
        if not self.assignments.can_assign_footprint:
            self._notify("Select an included simulation component in Footprint Assignments first.")
            return
        try:
            entries = self.imported_library.entries()
        except (OSError, ValueError) as error:
            self._show_error(str(error))
            return
        if not entries:
            self._notify("Import a KiCad library or footprint first.")
            return
        dialog = ImportedFootprintDialog(entries, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        entry = dialog.selected_footprint
        if entry is not None:
            self.assignments.use_imported_footprint(entry.path)
            pads = ", ".join(entry.pads) or "None"
            self._notify(f"Assigned {entry.name}. Map the simulator pins to numbered pads in Footprint Assignments.",
                         f"{entry.library} / {entry.name}\nNumbered electrical pads · {pads}")

    def _apply_project(self, project: PcbProject, manifest: Path | None = None, board: Path | None = None,
                       revision: str | None = None) -> None:
        self._stop_watching_board()
        self._shown_revision = None
        self._select_after_plot = None
        self.drawing_tools.cancel()
        self._objects.clear()
        self._design = {}
        self._plot_origin = None
        self._undo.clear()
        self._redo.clear()
        self._route_defaults_loaded = False
        self._recovery_manifest = self._recovery_directory / f"pcb-{uuid4().hex}{_PROJECT_SUFFIX}"
        self._recovered_project = None
        self._recovered_boards = {}
        self._route_action.setChecked(False)
        self.preview.set_route_mode(False)
        self.route_controls.set_routing_mode(False)
        self.preview.set_route_pads(())
        self._show_tracks()
        circuit = self.circuit_provider()
        defaults_error = ""
        try:
            parts = pcb_parts(circuit, self.registry, default_bindings=self.default_bindings())
        except (OSError, ValueError) as error:
            defaults_error = str(error)
            parts = pcb_parts(circuit, self.registry)
        self._loading = True
        try:
            self._manifest, self._board = manifest, board
            self._manifest_revision = revision
            self.name.setText(project.name)
            self.width.set_value_mm(project.width)
            self.height.set_value_mm(project.height)
            self.assignments.set_parts(parts, project.bindings)
            self._loaded = self.project
        finally:
            self._loading = False
        self._preview_timer.stop()
        self.preview.clear_plot()
        self._show_placements(())
        self.preview_stack.setCurrentWidget(self.preview_hint)
        self.preview_hint.setText(_EMPTY_PREVIEW)
        self._plot_dimensions = None
        self._layout_bounds = None
        self._fit_next_plot = False
        self._sync_warnings = ()
        self.plot_size.clear()
        self._extra_layers = ()
        self._fill_layers(_VISIBLE, _FRONT)
        self._set_title()
        self._update_controls()
        if defaults_error:
            self._show_error(defaults_error)
        else:
            self._notify(f"Opened {manifest.name if manifest else board.name}." if manifest or board else "Ready to create or open a PCB.")
        self._refresh_sheets()

    def _update_controls(self) -> None:
        busy = self._task is not None or self._board_edit_active
        has_board = self._board is not None
        self.progress.setVisible(busy)
        for control in self._busy_controls:
            control.setEnabled(not busy)
        for action in self._board_actions:
            action.setEnabled(has_board and not busy)
        for field in (self.width, self.height):
            field.setEnabled(not has_board and not busy)
            field.setToolTip("Use Board → Resize Board Outline." if has_board else "Dimensions for the initial rectangular outline.")
        self._update_edit_controls()

    def _run(self, message, operation, on_result, *, external=False) -> None:
        if self._task is not None:
            return
        self._notify(message)
        self._on_result = on_result
        cached_toolchain = self._toolchain

        def run(_progress):
            toolchain = KiCadToolchain.discover() if external else cached_toolchain
            return operation(toolchain)

        task = BackgroundTask(run)
        self._task = task
        task.signals.result.connect(self._job_done, Qt.ConnectionType.QueuedConnection)
        task.signals.error.connect(self._job_failed, Qt.ConnectionType.QueuedConnection)
        self._update_controls()
        QThreadPool.globalInstance().start(task)

    @Slot(object)
    def _job_done(self, result) -> None:
        handler = self._on_result
        self._task = self._on_result = None
        self._update_controls()
        try:
            handler(result)
        except (OSError, ValueError) as error:
            self._job_failed(str(error))

    @Slot(str)
    def _job_failed(self, message) -> None:
        self._task = self._on_result = None
        self.preview.clear_drag_preview()
        if self._board_edit_active:
            self._edit_refresh_timer.stop()
            cancelled = len(self._edit_queue)
            self._edit_queue.clear()
            self._board_edit_active = False
            self._clear_pending_board_edits()
            if cancelled:
                message += f" {cancelled} queued PCB edit{'s were' if cancelled != 1 else ' was'} canceled."
            externally_changed = _digest(self._board) != self._shown_revision
            if externally_changed:
                self._undo.clear()
                self._redo.clear()
            if self._batch_changed or externally_changed:
                self._after_board_edit(message)
                return
        else:
            self._clear_pending_board_edits()
        self._update_controls()
        self._show_error(message)

    def _manifest_basename(self, name=None) -> str:
        return "".join(char if char.isalnum() or char in "- _" else "_"
                       for char in (self.name.text() if name is None else name)).strip()[:90] or "Board"

    def _automatic_manifest(self) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        name = self._manifest_basename()
        index = 1
        while True:
            stem = name if index == 1 else f"{name} {index}"
            manifest = self.directory / f"{stem}{_PROJECT_SUFFIX}"
            board = board_path_for(manifest)
            if not manifest.exists() and not _board_files_exist(board):
                return manifest
            index += 1

    def _manifest_destination(self, *, for_update: bool = False, name=None) -> Path | None:
        self.directory.mkdir(parents=True, exist_ok=True)
        options = QFileDialog.Option.DontConfirmOverwrite if for_update else QFileDialog.Option(0)
        selected, _ = QFileDialog.getSaveFileName(
            self, "Save PCB Project", str(self.directory / f"{self._manifest_basename(name)}{_PROJECT_SUFFIX}"),
            "SimuLab PCB project (*.simulab-pcb.json)", "", options,
        )
        if not selected:
            return None
        path = Path(selected)
        name = path.name.casefold()
        if name.endswith(_PROJECT_SUFFIX.removesuffix(".json")):
            path = path.with_name(path.name + ".json")
        elif not name.endswith(_PROJECT_SUFFIX):
            stem = path.stem if name.endswith(".json") else path.name
            path = path.with_name(stem + _PROJECT_SUFFIX)
        target = board_path_for(path)
        if for_update and path.exists():
            return path
        if not self._is_current_manifest(path) and path.exists():
            raise ValueError("This project already exists. Open it or choose a different project filename.")
        if target != self._board and _board_files_exist(target):
            raise ValueError("A KiCad board or rules file already uses that name. Open it or choose a different project filename.")
        return path

    def _is_current_manifest(self, path: Path) -> bool:
        return self._manifest is not None and path.resolve() == self._manifest.resolve()

    def _confirm_leave(self, *, closing=False) -> bool:
        if self.project == self._loaded:
            return True
        if (closing and self._manifest is not None and self._confirm_save_on_close is not None
                and not self._confirm_save_on_close()):
            return self._save()
        choice = QMessageBox.question(
            self, "Unsaved PCB Project", "Save changes to the PCB project?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return choice == QMessageBox.StandardButton.Discard or (choice == QMessageBox.StandardButton.Save and self._save())

    def _new(self) -> None:
        if self._confirm_leave():
            self._apply_project(PcbProject("Untitled PCB"))

    def _create_from_scratch(self):
        if not self._confirm_leave():
            return
        title = request_sheet_title(self, creating=True)
        if title is None:
            return
        size = rectangular_outline(self, {"width": self.width.value_mm(), "height": self.height.value_mm()},
                                   self._preferences.unit, title="New Board Outline")
        if size is None:
            return
        try:
            manifest = self._manifest_destination(name=title.title)
            if manifest is None:
                return
            board = board_path_for(manifest)
            if manifest.exists() or _board_files_exist(board):
                raise ValueError("Choose a new filename for the blank PCB.")
        except (OSError, ValueError) as error:
            self._show_error(str(error))
            return

        self._run("Creating blank PCB…", lambda _service: create_empty_pcb(board, title, **size),
                  lambda _result: self.open_board(manifest, confirm=False))

    def _place_footprint(self):
        if self._board is None or self._shown_revision is None:
            return
        source, _ = QFileDialog.getOpenFileName(self, "Choose a Footprint", str(self.footprint_directory),
                                               "Footprints (*.kicad_mod *.simulab-footprint.json)")
        if not source:
            return
        try:
            label, pads = standalone_footprint_info(source)
        except (OSError, ValueError) as error:
            self._show_error(str(error))
            return
        bounds = self._design.get("outline")
        center = (bounds["x"] + bounds["width"] / 2, bounds["y"] + bounds["height"] / 2) if bounds else (50., 50.)
        references = [placement["reference"] for placement in self._saved_placements.values()]
        nets = tuple(sorted({pad["net"] for pad in self._design.get("pads", ()) if pad.get("net")}))
        properties = standalone_footprint_properties(self, label, pads, references, nets, center, self._preferences.unit)
        if properties is not None:
            self._commit_drawing("Place footprint", {"operation": "place-footprint", "source": source, **properties})

    def _refresh_sheets(self):
        try:
            self._sheets = load_pcb_sheets(self._board) if self._board is not None else None
        except (OSError, ValueError) as error:
            self._sheets = None
            self._notify("The sheet list could not be opened.", str(error))
        self.sheet_panel.set_sheets(self._sheets, self._board)

    def _add_sheet(self):
        if self._sheets is None or self._task is not None or self._board_edit_active or not self._confirm_leave():
            return
        sheets = self._sheets
        title = request_sheet_title(self, PcbTitleBlock(title=f"Sheet {len(sheets.sheets) + 1}"), creating=True)
        if title is None:
            return
        outline = self._design.get("outline") or {"width": self.project.width, "height": self.project.height}
        width, height = outline["width"], outline["height"]
        self._run("Creating PCB sheet…", lambda _service: add_pcb_sheet(sheets, title, width=width, height=height),
                  lambda result: self.open_board(result.sheets[-1].path, confirm=False))

    def _activate_sheet(self, path):
        if Path(path).resolve() != self._board and not self.open_board(path):
            self.sheet_panel.set_sheets(self._sheets, self._board)

    def _edit_sheet_title(self):
        if self._board is None or self._shown_revision is None:
            return
        try:
            title = request_sheet_title(self, read_pcb_title(self._board))
        except (OSError, ValueError) as error:
            self._show_error(str(error))
            return
        if title is not None:
            self._commit_drawing("Edit sheet title block", title_block_request(title))

    def _load_view_theme(self):
        try:
            settings = json.loads(self._view_settings.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            settings = {}
        return saved_theme(settings if isinstance(settings, dict) else {}, choices=PCB_THEME_LABELS)

    def _apply_view_theme(self, name, *, save=True):
        self._theme = name
        apply_widget_theme(self, name)
        self.preview.set_canvas_theme(name)
        if save:
            try:
                write_atomic_text(self._view_settings, json.dumps({"theme": name}) + "\n")
            except OSError as error:
                self._notify("The PCB theme could not be saved.", str(error))

    def _show_3d(self):
        if self._board is None or self._task is not None:
            return
        try:
            viewer = show_pcb_3d(self._board, self)
        except (OSError, ValueError) as error:
            self._show_error(str(error))
            return
        if self._view_3d is not None:
            self._view_3d.close()
        self._view_3d = viewer
        viewer.finished.connect(lambda: self._forget_3d(viewer))

    def _forget_3d(self, viewer):
        if self._view_3d is viewer:
            self._view_3d = None

    def _open(self) -> None:
        if not self._confirm_leave():
            return
        chosen, _ = QFileDialog.getOpenFileName(
            self, "Open PCB Project or Board", str(self.directory),
            "PCB Projects and Boards (*.simulab-pcb.json *.kicad_pcb);;SimuLab PCB Projects (*.simulab-pcb.json);;KiCad PCB Boards (*.kicad_pcb)",
        )
        if chosen:
            self.open_board(chosen, confirm=False)

    def _open_recovery(self) -> None:
        if not self._confirm_leave():
            return
        chosen, _ = QFileDialog.getOpenFileName(self, "Open PCB Recovery", str(self._recovery_directory),
                                               "SimuLab PCB Recovery (*.simulab-pcb.json)")
        if chosen:
            self.open_board(chosen, confirm=False)

    def open_board(self, path: str | Path, *, confirm: bool = True, preview: bool = True) -> bool:
        """@brief Open a saved layout directly in the native SimuLab editor.
        @param path SimuLab PCB manifest or native board file to open.
        @param confirm Allow the current session to save pending project settings before switching.
        @param preview Schedule a fresh preview if an existing board was opened.
        @return Whether the file was loaded.
        """
        if self._task is not None or self._board_edit_active or (confirm and not self._confirm_leave()):
            return False
        try:
            path = Path(path).expanduser().resolve()
            if path.suffix.casefold() == ".kicad_pcb":
                if not path.is_file():
                    raise ValueError(f"PCB board file not found: {path.name}")
                manifest = path.with_suffix(_PROJECT_SUFFIX)
                if manifest.is_file():
                    project, revision = load_pcb_project_snapshot(manifest)
                    self._apply_project(project, manifest, path, revision)
                else:
                    self._apply_project(PcbProject(path.stem), board=path)
            else:
                board = board_path_for(path)
                project, revision = load_pcb_project_snapshot(path)
                self._apply_project(project, path, board if board.is_file() else None, revision)
        except (OSError, ValueError) as error:
            self._show_error(str(error))
            return False
        if self._board is not None and preview:
            self._fit_next_plot = True
            self._refresh_preview(inspect=True, success=(
                "Right-drag to pan. Left-drag a footprint or track to move it.", "",
            ))
        return True

    def _save(self) -> bool:
        return self._save_project(save_as=False)

    def _save_as(self) -> bool:
        return self._save_project(save_as=True)

    def _save_project(self, *, save_as: bool) -> bool:
        try:
            manifest = self._manifest
            if save_as or manifest is None:
                manifest = self._manifest_destination()
            if manifest is None:
                return False
            project = self.project
            target = board_path_for(manifest)
            expected = self._manifest_revision if self._is_current_manifest(manifest) else None
            copy_board = self._board is not None and target.resolve() != self._board.resolve()
            with pcb_project_write(manifest, expected):
                created = []
                try:
                    if copy_board:
                        for suffix in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
                            source = self._board.with_suffix(suffix)
                            if suffix == ".kicad_pcb" or source.is_file():
                                destination = target.with_suffix(suffix)
                                with source.open("rb") as input_file, destination.open("xb") as output_file:
                                    created.append(destination)
                                    shutil.copyfileobj(input_file, output_file)
                    revision = save_pcb_project(manifest, project)
                except (OSError, ValueError):
                    for path in reversed(created):
                        path.unlink(missing_ok=True)
                    raise
            if copy_board:
                self._stop_watching_board()
                self._board = target
                self._refresh_sheets()
                self._set_drag_preview_source(self._selected_layers())
            self._manifest = manifest
            self._manifest_revision = revision
            self._loaded = project
            self._set_title()
            self._notify(f"Saved {manifest.name}.")
            return True
        except (OSError, ValueError) as error:
            self._show_error(str(error))
            return False

    def create_from_simulation(self) -> None:
        """@brief Place and route the active simulation board in the local PCB editor."""
        self._sync_simulation(generate=True)

    def _update_from_simulation(self) -> None:
        self._sync_simulation(generate=False)

    def update_or_create_from_simulation(self, target: Path | None = None, *, discover_existing=True) -> None:
        """@brief Update the schematic's board or place and route a new one.
        @param target Known PCB manifest for the active schematic, if any.
        @param discover_existing Find a prior board by its linked component IDs when no target is supplied.
        """
        if not self._ready_to_sync():
            return
        source = self.simulation_source()

        def start(path):
            if not self._same_simulation(source):
                return
            if path is not None:
                path = path.resolve()
                switching = path not in (self._manifest, self._board)
            else:
                switching = self._manifest is not None or self._board is not None
            if switching:
                if not self._confirm_leave() or not self._same_simulation(source):
                    return
                if path is None:
                    self._apply_project(PcbProject("Untitled PCB"))
                elif not self.open_board(path, confirm=False, preview=False):
                    return
                if not self._same_simulation(source):
                    return
            self._sync_simulation(generate=self._board is None or not self._board.is_file())

        if target is not None or not discover_existing:
            start(target)
            return
        ids = {part["id"] for part in self.circuit_provider()["components"]}
        if not ids:
            start(None)
            return
        opened = self._board
        self._preview_timer.stop()
        self._run("Finding the PCB for this simulation…",
                  lambda toolchain: find_existing_pcb(self.directory, ids, toolchain.board_info, opened=opened), start)

    def _ready_to_sync(self) -> bool:
        if self._task is None and not self._board_edit_active:
            return True
        self._notify("Wait for the current PCB operation to finish before updating.")
        return False

    def _same_simulation(self, source) -> bool:
        if source == self.simulation_source():
            return True
        self._notify("The simulation project changed. Click Update PCB for the active schematic.")
        return False

    def _sync_simulation(self, *, generate: bool) -> None:
        if not self._ready_to_sync():
            return
        source = self.simulation_source()
        self._preview_timer.stop()
        try:
            project = self.project
            manifest, board = self._manifest, self._board
            expected = self._manifest_revision
            choosing_destination = manifest is None and board is None
            if manifest is None:
                if board is not None:
                    manifest = board.with_suffix(_PROJECT_SUFFIX)
                else:
                    manifest = self._automatic_manifest() if generate else self._manifest_destination(for_update=True)
            if manifest is None:
                return
            board = board or board_path_for(manifest)
            if choosing_destination and not generate:
                if manifest.is_symlink() or board.is_symlink():
                    raise ValueError("Choose a PCB project whose settings and board files are stored directly at that location.")
                if board.exists() and not board.is_file():
                    raise ValueError(f"Cannot update the existing board path {board.name}. Choose a PCB board file.")
                if manifest.exists():
                    confirmed = self._confirm_project_overwrite(manifest, project)
                    if confirmed is None:
                        self._notify("PCB update canceled.")
                        return
                    project, expected = confirmed

            if not self._same_simulation(source):
                return
            circuit = self.circuit_provider()
            defaults = self.default_bindings()
            parts = pcb_parts(circuit, self.registry, default_bindings=defaults)
            connectors = [part for part in catalog_assignment_candidates(parts, project.bindings)
                          if part["catalog_mounting"] == "connector"]
            connector_notes = []
            if connectors:
                if generate:
                    unresolved = [part for part in connectors
                                  if part["kind"] not in (part["catalog_profile"].kind,
                                                         getattr(part["single_pixel_profile"], "kind", None))
                                  or part["catalog_binding"].source != part["catalog_profile"].board_source
                                  or part["catalog_binding"].pins != part["catalog_profile"].pins]
                    if unresolved:
                        names = ", ".join(part["label"] or part["name"] for part in unresolved)
                        raise ValueError(f"Choose the physical connectors for {names} in Footprints before creating the PCB.")
                    connector_notes = [f"{part['label'] or part['name']} uses {part['catalog_label']} as its off-board connector. "
                                       f"{part['catalog_note']}" for part in connectors]
                elif not self._confirm_connector_assignments(connectors):
                    self._notify("PCB update canceled. Choose footprints in Footprint Assignments before updating again.")
                    return
                project = PcbProject(project.name, project.width, project.height, {
                    **project.bindings, **{part["id"]: part["catalog_binding"] for part in connectors},
                })
            plan = build_board_plan(circuit, self.registry, project, default_bindings=defaults)
            plan["replace_automatic_routes"] = True
            if not plan["parts"] and not board.is_file():
                raise ValueError("Add a placeable component to the simulation before creating a PCB.")
        except (OSError, ValueError) as error:
            self._show_error(str(error))
            return

        def saved(payload):
            result, routing, revision, save_error = payload
            if self._board != board:
                self._stop_watching_board()
            self._board, self._manifest = board, manifest
            self._refresh_sheets()
            if any(result.get(key, 0) for key in ("added", "updated", "removed")) or routing and routing.changed:
                self._undo.clear()
                self._redo.clear()
            self._shown_revision = None
            if self._watched_board == board:
                self._watched_revision = self._board_revision(board)
            self._manifest_revision = revision
            if not save_error:
                self._loaded = project
                self.simulation_synced.emit(source, manifest)
            self._loading = True
            try:
                self.name.setText(project.name)
                self.width.set_value_mm(project.width)
                self.height.set_value_mm(project.height)
                self.assignments.set_parts(parts, project.bindings)
            finally:
                self._loading = False
            self._set_title()
            count = f"PCB updated. {result.get('added', 0)} added, {result.get('updated', 0)} updated, {result.get('removed', 0)} removed."
            warnings = [*connector_notes, *plan.get("warnings", []), *result.get("warnings", [])]
            if routing is not None:
                count = f"Created {board.name}. {self._routing_summary(routing)}"
                warnings.append(f"Saved KiCad board: {board}")
            if save_error:
                count = "PCB updated. The project settings could not be saved."
                warnings.insert(0, save_error)
            self._sync_warnings = tuple(dict.fromkeys(warnings))
            self._fit_next_plot = True
            self._refresh_preview(inspect=True, success=(count, "\n".join(self._sync_warnings)))

        def start_sync(info, board_revision=None):
            if not self._same_simulation(source):
                return
            current = set(info.get("managed_ids", ()))
            incoming = {part["id"] for part in plan["parts"]}
            removed = current - incoming
            if removed:
                count = len(removed)
                message = f"This update will remove {count} footprint{'s' if count != 1 else ''} previously linked to the simulation."
                if current.isdisjoint(incoming):
                    message += " The active simulation has no components in common with the board's existing simulation links."
                choice = QMessageBox.question(
                    self, "Remove linked footprints?", message + " Continue with the PCB update?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
                )
                if choice != QMessageBox.StandardButton.Yes:
                    self._notify("PCB update canceled.")
                    return
                if not self._same_simulation(source):
                    return
            plan["remove_ids"] = sorted(removed)
            def synchronize(toolchain):
                with pcb_project_write(manifest, expected):
                    if choosing_destination and expected is None and _board_files_exist(board):
                        if generate:
                            raise ValueError("The automatic PCB filename was taken. Create the PCB again to use the next available name.")
                        raise ValueError("A PCB board or rules file already uses that name. Open the existing board to update it.")
                    if generate:
                        result, routing = toolchain.generate_board(board, plan, expected_revision=board_revision)
                    else:
                        result, routing = toolchain.sync_board(board, plan, expected_revision=board_revision), None
                    try:
                        revision = save_pcb_project(manifest, project)
                    except (OSError, ValueError) as error:
                        return result, routing, expected, str(error)
                return result, routing, revision, ""

            message = "Placing and routing the board locally…" if generate else "Updating the PCB from the simulation…"
            self._run(message, synchronize, saved)

        if board.is_file():
            def inspect_target(toolchain):
                revision = _digest(board)
                info = toolchain.board_info(board)
                if revision is None or revision != _digest(board):
                    raise ValueError("The PCB changed while reading its simulation links. Reopen it and retry.")
                return info, revision

            self._run("Checking existing simulation links…", inspect_target, lambda result: start_sync(*result))
        else:
            start_sync({})

    def _confirm_project_overwrite(self, manifest: Path, draft: PcbProject) -> tuple[PcbProject, str] | None:
        try:
            existing, revision = load_pcb_project_snapshot(manifest)
        except (OSError, ValueError) as error:
            raise ValueError(f"Cannot update the existing file {manifest.name}. It is not a valid SimuLab PCB project.\n{error}") from error
        choice = QMessageBox.question(
            self, "Overwrite PCB project?",
            f"{manifest.name} already exists. Overwrite its settings and update its KiCad board from the active simulation?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        )
        if choice != QMessageBox.StandardButton.Yes:
            return None
        return PcbProject(
            existing.name if draft.name == self._loaded.name else draft.name,
            existing.width if draft.width == self._loaded.width else draft.width,
            existing.height if draft.height == self._loaded.height else draft.height,
            existing.bindings | draft.bindings,
        ), revision

    @staticmethod
    def _routing_summary(result) -> str:
        return (f"{result.tracks_added} track segments and {result.vias_added} vias added. "
                f"{result.unrouted} unrouted connections.")

    def _route_board(self) -> None:
        self._run_board_edit("AI Route", lambda toolchain, board, revision: toolchain.route_board(board, expected_revision=revision),
                             self._routing_summary)

    def _open_editor(self) -> None:
        board = self._board
        if board is None:
            return

        def opened(_result):
            self._stop_watching_board()
            self._watched_revision = self._board_revision(board)
            # KiCad can replace the board atomically, so watch its directory rather than an old file handle.
            if self._board_watcher.addPath(str(board.parent.resolve())):
                self._watched_board = board
                self._notify("Save the board in KiCad to refresh the SimuLab preview.")
            else:
                self._notify("Save the board in KiCad, then choose Refresh Preview in SimuLab.")

        self._run("Opening KiCad PCB Editor…", lambda toolchain: toolchain.open_editor(board), opened, external=True)

    @staticmethod
    def _board_revision(board):
        try:
            info = board.stat()
        except OSError:
            return None
        return info.st_mtime_ns, info.st_size, info.st_ino

    def _stop_watching_board(self):
        self._board_save_timer.stop()
        directories = self._board_watcher.directories()
        if directories:
            self._board_watcher.removePaths(directories)
        self._watched_board = self._watched_revision = None

    def _refresh_external_board(self):
        board = self._watched_board
        if board is None or board != self._board:
            return
        revision = self._board_revision(board)
        if revision is None or revision == self._watched_revision:
            return
        if self._task is not None or self._board_edit_active:
            self._board_save_timer.start()
            return
        self._watched_revision = revision
        self._shown_revision = None
        self._undo.clear()
        self._redo.clear()
        self._refresh_preview(success=("Preview refreshed from the KiCad save.", ""))

    def _edit_routing_defaults(self) -> None:
        board = self._board
        try:
            current, revision = read_routing_defaults(board)
        except (OSError, ValueError) as error:
            self._show_error(str(error))
            return
        dialog = QDialog(self)
        dialog.setObjectName("pcbRoutingDefaultsDialog")
        dialog.setWindowTitle("PCB Routing Defaults")
        form = QFormLayout(dialog)
        fields = {}
        for field, label, minimum in (("track_width", "Default track width", 0.01), ("clearance", "Copper clearance", 0)):
            control = LengthSpinBox(minimum, 20, step_mm=0.05)
            control.setObjectName(f"pcbRouting_{field}")
            control.set_unit(self._preferences.unit)
            self._preferences.unit_changed.connect(control.set_unit)
            control.set_value_mm(getattr(current, field))
            form.addRow(label, control)
            fields[field] = control
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            saved = save_routing_defaults(
                board, RoutingDefaults(**{name: control.value_mm() for name, control in fields.items()}), revision,
            )
        except (OSError, ValueError) as error:
            self._show_error(str(error))
            return
        self._undo.clear()
        self._redo.clear()
        self._update_edit_controls()
        self._notify("Saved the Default net class for new routing.", str(saved))

    def _plot(self, message, on_plot, *, inspect=False, interactive=False) -> None:
        board = self._board
        if board is None:
            return
        layers = self._selected_layers(interactive=interactive)
        if not layers:
            if interactive:
                self._shown_revision = None
                self._clear_pending_board_edits()
                self._objects.set_layers(())
                self.preview.set_drag_preview_source(None, None, ())
                self.preview_hint.setText("No PCB layers are visible. Select a layer to show the board.")
                self.preview_stack.setCurrentWidget(self.preview_hint)
                self.plot_size.clear()
                self._update_controls()
            else:
                self._show_error("Select at least one plot layer.")
            return
        mirror, monochrome = self.mirror.isChecked(), self.monochrome.isChecked()

        def render(toolchain):
            revision = _digest(board) if interactive else None
            info, design, design_error = {}, {}, ""
            airwires, airwire_error = None, ""
            if inspect and interactive:
                info, design, airwires, design_error, airwire_error = toolchain.preview_snapshot(board)
            elif interactive:
                try:
                    airwires = toolchain.board_airwires(board)
                except (OSError, ValueError) as error:
                    airwire_error = str(error)
            svg = toolchain.render_svg(board, layers, mirror=mirror, monochrome=monochrome)
            if interactive and revision != _digest(board):
                raise ValueError("The saved board changed during plotting. Refresh the view before editing.")
            return svg, info, airwires, airwire_error, design, revision, design_error

        def plotted(payload):
            svg, info, airwires, airwire_error, design, revision, design_error = payload
            layers_available = tuple(info.get("layers", ()))
            standard = {layer for layer, _ in _LAYERS}
            extra = tuple(layer for layer in layers_available if layer not in standard and
                          (layer.endswith(".Cu") or layer.startswith("User.")))
            if inspect and extra != self._extra_layers:
                self._extra_layers = extra
                self._fill_layers(layers, self._selected_layers(interactive=False))
            if interactive:
                next_revision = revision if inspect or revision == self._shown_revision else None
                self._shown_revision = None
                bounds = info.get("layout_bounds") if inspect else self._layout_bounds
                origin = info.get("plot_origin") if inspect else self._plot_origin
                self.preview.set_plot(svg, airwires=airwires, mirror=mirror, layout_bounds=bounds,
                                      monochrome=monochrome, plot_origin=origin)
                self._pending_placements.clear()
                self._pending_routes.clear()
                if inspect:
                    self._layout_bounds = bounds
                    self._plot_origin = origin
                    self._design = {**design, "copper_layers": tuple(info.get("copper_layers") or ("F.Cu", "B.Cu"))}
                    self.drawing_tools.set_layers(layers_available or ("Dwgs.User", "F.SilkS", "B.SilkS", "Edge.Cuts"))
                self.preview.set_tracks(track for track in self._design.get("tracks", ()) if track["layer"] in layers)
                if inspect:
                    self._show_placements(info.get("footprint_locations", ()))
                    self.preview.set_route_pads(self._design.get("pads", ()))
                    self._show_tracks()
                    self._objects.set_design(info, self._design, layers)
                else:
                    self.preview.select_track(self._list_value(self.tracks).get("uuid"))
                    self._objects.set_layers(layers)
                self.preview_stack.setCurrentWidget(self.preview)
                if self._fit_next_plot:
                    self.preview.fit_layout()
                    self._fit_next_plot = False
                    self.inspector.setCurrentWidget(self.board_tab)
                self._plot_dimensions = board_svg_size(svg)
                self._airwire_count = len(airwires.connections) if airwires else None
                self._airwire_error = airwire_error
                self._display_plot_size(self._preferences.unit)
                self._shown_revision = next_revision
                self._set_drag_preview_source(layers)
                if self._select_after_plot is not None:
                    self._objects.select_ids(self._select_after_plot)
                    self._select_after_plot = None
                self._update_edit_controls()
            on_plot(svg)
            if design_error:
                detail = "\n".join(filter(None, (self._details, design_error)))
                self._notify("PCB displayed. Manual routing and outline tools are unavailable.", detail)

        self._run(message, render, plotted)

    def _set_drag_preview_source(self, layers):
        if self._shown_revision is not None:
            self.preview.set_drag_preview_source(self._board, self._shown_revision, layers,
                                                 mirror=self.mirror.isChecked(), monochrome=self.monochrome.isChecked())

    def _display_plot_size(self, unit):
        if self._plot_dimensions is not None:
            width, height = (format_length_mm(value, unit, decimals=2) for value in self._plot_dimensions)
            detail = ""
            if self._airwire_count is not None:
                plural = "" if self._airwire_count == 1 else "s"
                detail = f" · {self._airwire_count} unrouted connection{plural}"
            elif self._airwire_error:
                detail = " · Unrouted connections unavailable"
            self.plot_size.setText(f"Plot {width} × {height} {unit}{detail}")
            self.plot_size.setToolTip(self._airwire_error)

    def _refresh_preview(self, *, inspect=True, success=None) -> None:
        message = success or ("Preview refreshed from the saved board.", "")
        self._plot("Plotting the saved board…", lambda _svg: self._notify(*message), inspect=inspect, interactive=True)

    def _print_options(self) -> BoardPrintOptions:
        return BoardPrintOptions(actual_size=self.scale.checkedAction().data(),
                                 landscape=self.orientation.checkedAction().data(), paper=self.paper.checkedAction().data(),
                                 title_block=read_pcb_title(self._board) if self._board is not None else None)

    def _print_preview(self) -> None:
        options = self._print_options()

        def preview(svg):
            self._notify("Print preview uses the selected plot layers.")
            show_board_print_preview(svg, options, self)

        self._plot("Preparing print preview…", preview)

    def _print(self) -> None:
        options = self._print_options()

        def print_selected(svg):
            sent = print_board(svg, options, self)
            self._notify("Layout sent to the selected printer." if sent else "Print canceled.")

        self._plot("Preparing the layout for printing…", print_selected)

    def _export_pdf(self) -> None:
        chosen, _ = QFileDialog.getSaveFileName(
            self, "Export PCB Layout as PDF", str(self._board.with_suffix(".pdf")), "PDF (*.pdf)",
        )
        if not chosen:
            return
        path = Path(chosen)
        if path.suffix.casefold() != ".pdf":
            path = path.with_name(path.name + ".pdf")
            if path.exists() and QMessageBox.question(self, "Replace PDF?", f"Replace {path.name}?") != QMessageBox.StandardButton.Yes:
                return
        options = self._print_options()

        def write_pdf(svg):
            result = export_board_pdf(svg, path, options)
            self._notify(f"Exported {result.name}.", str(result))

        self._plot("Preparing the vector PDF…", write_pdf)

    def _run_drc(self) -> None:
        board = self._board

        def summarize(report):
            groups = (("Violations", report.get("violations", [])),
                      ("Unconnected items", report.get("unconnected_items", [])),
                      ("Footprint warnings", report.get("footprint_warnings", [])))
            lines = []
            for name, items in groups:
                lines.append(f"{name}: {len(items)}")
                for item in items:
                    lines.append(f"  {item.get('severity', 'info').capitalize()} — {item.get('description', item.get('type', ''))}")
                    for detail in item.get("items", ()):
                        if detail.get("description"):
                            lines.append(f"    {detail['description']}")
            limitations = report.get("scope")
            if limitations:
                lines.append(limitations)
            self._notify(f"Local board check found {len(groups[0][1])} violations and {len(groups[1][1])} unconnected items.",
                         "\n".join(lines))

        self._run("Checking the saved PCB locally…", lambda toolchain: toolchain.run_drc(board), summarize)

    def _export_fabrication(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose Export Folder", str(self._board.parent))
        if chosen:
            board = self._board
            self._run("Exporting Gerber and drill files…", lambda toolchain: toolchain.export_fabrication(board, Path(chosen)),
                      lambda result: self._notify(f"Exported fabrication files to {result.name}.", str(result)), external=True)

    def reject(self):
        """@brief Cancel the active tool or selection while leaving the board open."""
        if self.command_input.hasFocus() and self.command_input.text():
            self.command_input.clear()
            return
        self.drawing_tools.cancel()
        self._objects.clear()
        if self._route_action.isChecked():
            self._end_manual_route()

    def closeEvent(self, event):
        """@brief Keep the current PCB project open if a job is active or the user cancels."""
        if self._task is not None or self._board_edit_active:
            self._notify("Wait for the current PCB operation to finish before closing.")
            event.ignore()
        elif self.isVisible() and not self._confirm_leave(closing=True):
            event.ignore()
        else:
            event.accept()
            super().reject()
