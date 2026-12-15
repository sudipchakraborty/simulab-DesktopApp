"""@brief Dedicated native 3D model and robot workbench."""

from dataclasses import replace
from math import cos, radians, sin
from pathlib import Path
import sys
from time import monotonic

from PySide6.QtCore import QMimeData, QTimer, Qt, QUrl
from PySide6.QtGui import QDrag, QKeySequence
from PySide6.QtWidgets import (
    QComboBox, QDockWidget, QDoubleSpinBox, QFileDialog, QFormLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMessageBox, QPushButton, QScrollArea, QSplitter, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from ..core.history import History
from ..paths import resource_path
from ..simulation3d.demos import DEMOS, DemoPlayback, create_demo_scene
from ..simulation3d.playback import ScenePlayback
from ..simulation3d.project import (
    MANIFEST, SceneProject, export_project, import_project, load_project, save_project,
)
from .foldable_panels import FoldablePanels
from .simulation3d_canvas import MODEL_MIME_TYPE, SceneCanvas, SceneVisual
from .simulation3d_connections import SceneConnections
from .simulation3d_demo_panel import DemoInputs
from .simulation3d_transport import SceneTransport


_ROLE = Qt.ItemDataRole.UserRole


class _ModelLibrary(QTreeWidget):
    def startDrag(self, _actions):
        current = self.currentItem()
        identifier = current.data(0, _ROLE) if current else None
        if identifier:
            mime = QMimeData()
            mime.setData(MODEL_MIME_TYPE, identifier.encode("ascii"))
            drag = QDrag(self)
            drag.setMimeData(mime)
            drag.exec(Qt.DropAction.CopyAction)


class Simulation3DWindow(QMainWindow):
    """@brief Edit, run and share a 3D scene with optional schematic and hardware input.
    @param library Available ModelAssets indexed by their IDs.
    @param project_directory Default home for user-created 3D projects.
    @param recovery_path ZIP checkpoint stored by the application's autosave timer.
    @param schematic_source Callable returning the currently active schematic components.
    @param send_serial Callable forwarding text to a wired schematic Serial Monitor.
    @param schematic_actions Existing MCU simulation QActions shared with the schematic window.
    @param instrument_actions Existing schematic instrument QActions.
    @param vision_models Optional directory containing the locally prepared vision models.
    @param parent Native application window.
    """

    def __init__(self, library, *, project_directory, recovery_path, schematic_source,
                 send_serial, schematic_actions=(), instrument_actions=(), vision_models=None, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.setObjectName("simulation3dWindow")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(1280, 800)
        self.setMinimumSize(820, 560)
        self.library = library
        self.project_directory = Path(project_directory)
        self.recovery_path = Path(recovery_path)
        self._schematic_source = schematic_source
        self._parts = {}
        self.project = SceneProject()
        self.folder = None
        self._revision = None
        self._saved = self.project
        self._history = History(self.project, limit=35)
        self.selected = ""
        self.playback = ScenePlayback()
        self._demo = None
        self._demo_values = {}
        self._bark_sound = None
        self._elapsed = 0.
        self._last_frame = monotonic()
        self._playing = False
        self._render_pending = True
        self._fit_pending = True
        self._external = {}
        self._linked = {}
        self._schematic_seconds = None
        self._editors = {}
        self._name_editor = None
        self._frame_timer = QTimer(self, interval=33)
        self._frame_timer.timeout.connect(self._frame)
        self.transport = SceneTransport(self)
        self.transport.received.connect(self._receive_values)
        self.connections = SceneConnections(self.transport, send_serial, parent=self)
        self.connections.sendRequested.connect(self._send_controls)
        vision_models = vision_models or self.recovery_path.parent.parent / "3d-input" / "models"
        self.demo_inputs = DemoInputs(vision_models, self)
        self.demo_inputs.cameraFrame.connect(self._observe_demo_camera)
        self.demo_inputs.voiceCommand.connect(self._observe_demo_voice)
        self.demo_inputs.cameraEnded.connect(self._demo_camera_ended)
        self.demo_inputs.voiceEnded.connect(self._demo_voice_ended)
        self.demo_inputs.playRequested.connect(self._start)
        self.demo_inputs.dogCue.connect(self._rehearse_dog)
        self._build_layout()
        self._build_menus(schematic_actions, instrument_actions)
        self.refresh_schematic()
        self._refresh_document()

    def _build_layout(self):
        self.canvas = SceneCanvas(self)
        self.canvas.selectionChanged.connect(self._select)
        self.canvas.objectMoveRequested.connect(self._move_object)
        self.canvas.modelDropped.connect(self.add_model)
        self.model_list = _ModelLibrary(self)
        self.model_list.setObjectName("simulation3dModelLibrary")
        self.model_list.setAccessibleName("3D model library")
        self.model_list.setHeaderHidden(True)
        self.model_list.setDragEnabled(True)
        self.model_list.itemDoubleClicked.connect(lambda *_: self._add_selected_model())
        self._populate_models()
        models = QWidget(self)
        layout = QVBoxLayout(models)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(self.model_list, 1)
        add = QPushButton("Add to scene", models)
        add.clicked.connect(self._add_selected_model)
        layout.addWidget(add)

        self.object_list = QListWidget(self)
        self.object_list.setObjectName("simulation3dObjects")
        self.object_list.setAccessibleName("Objects in 3D scene")
        self.object_list.currentItemChanged.connect(
            lambda current, _: self._select(current.data(_ROLE) if current else ""))

        group = QWidget(self)
        self.properties = QFormLayout(group)
        self.properties.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.properties.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.properties.setContentsMargins(6, 6, 6, 6)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(group)
        communication_scroll = QScrollArea(self)
        communication_scroll.setWidgetResizable(True)
        communication_scroll.setWidget(self.connections)
        self.sidebar = FoldablePanels(
            (("Models", models), ("Scene objects", self.object_list),
             ("Properties", scroll), ("Communication", communication_scroll)),
            heights=(250, 110, 235, 230), parent=self,
        )
        self.sidebar.setMinimumWidth(250)
        self.sidebar.set_expanded(3, False)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self.sidebar)
        splitter.addWidget(self.canvas)
        splitter.setSizes([320, 960])
        splitter.setStretchFactor(1, 1)
        self.setCentralWidget(splitter)
        self.demo_dock = QDockWidget("Example controls", self)
        self.demo_dock.setObjectName("simulation3dExampleDock")
        self.demo_dock.setWidget(self.demo_inputs)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.demo_dock)
        self.demo_dock.hide()
        self.demo_dock.visibilityChanged.connect(self._demo_visibility_changed)
        self.statusBar().showMessage("Drag a model onto the grid or select one and click Add to scene.")

    def _populate_models(self):
        self.model_list.clear()
        groups = {}
        available = self.library | self.project.model_assets()
        for asset in sorted(available.values(), key=lambda a: (a.definition.category, a.definition.name)):
            model = asset.definition
            group = groups.get(model.category)
            if group is None:
                group = QTreeWidgetItem(self.model_list, [model.category])
                group.setFlags(Qt.ItemFlag.ItemIsEnabled)
                group.setExpanded(True)
                groups[model.category] = group
            item = QTreeWidgetItem(group, [model.name])
            item.setData(0, _ROLE, model.id)
            item.setToolTip(0, model.description)
            if self.model_list.currentItem() is None:
                self.model_list.setCurrentItem(item)

    def _build_menus(self, schematic_actions, instrument_actions):
        file_menu = self.menuBar().addMenu("&File")
        for text, callback, shortcut in (
            ("New scene", self.new_scene, QKeySequence.StandardKey.New),
            ("Open scene…", self.open_scene, QKeySequence.StandardKey.Open),
            ("Save scene", self.save_scene, QKeySequence.StandardKey.Save),
            ("Save scene as…", self.save_as, QKeySequence.StandardKey.SaveAs),
            ("Import project ZIP…", self.import_zip, None),
            ("Export project ZIP…", self.export_zip, None),
            ("Export canvas image…", self.export_image, None),
            ("Open recovery", self.open_recovery, None),
        ):
            action = file_menu.addAction(text, callback)
            if shortcut is not None:
                action.setShortcut(shortcut)
        self.recovery_action = file_menu.actions()[-1]
        file_menu.aboutToShow.connect(lambda: self.recovery_action.setEnabled(self.recovery_path.is_file()))
        file_menu.addSeparator()
        examples = file_menu.addMenu("Example")
        examples.setObjectName("simulation3dExampleMenu")
        for identifier, spec in DEMOS.items():
            action = examples.addAction(spec.title)
            action.setObjectName(f"simulation3dExample-{identifier}")
            action.triggered.connect(lambda _checked=False, example=identifier: self.open_demo(example))
        edit = self.menuBar().addMenu("&Edit")
        self.undo_action = edit.addAction("Undo", self._undo)
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.redo_action = edit.addAction("Redo", self._redo)
        self.redo_action.setShortcut(QKeySequence.StandardKey.Redo)
        self.remove_action = edit.addAction("Remove selected object", self._remove)
        self.remove_action.setShortcut(QKeySequence.StandardKey.Delete)
        edit.addAction("Add models from schematic", self.add_schematic_models)
        view = self.menuBar().addMenu("&View")
        palette = view.addAction("Left sidebar", self.sidebar.setVisible)
        palette.setCheckable(True)
        palette.setChecked(True)
        self._demo_panel_action = self.demo_dock.toggleViewAction()
        self._demo_panel_action.setVisible(False)
        view.addAction(self._demo_panel_action)
        if schematic_actions:
            menu = self.menuBar().addMenu("Schematic &Simulation")
            menu.addActions(schematic_actions)
        if instrument_actions:
            menu = self.menuBar().addMenu("Schematic &Tools")
            menu.addActions(instrument_actions)
        tools = self.addToolBar("3D controls")
        tools.setObjectName("simulation3dControls")
        tools.setMovable(False)
        self.run_action = tools.addAction("▶ Run scene", self._start)
        self.pause_action = tools.addAction("Pause", self._pause)
        tools.addAction("Stop", self._stop)
        tools.addSeparator()
        for label, callback in (("Fit", self._fit), ("Isometric", self.canvas.isometric_view),
                                ("Top", self.canvas.top_view), ("Front", self.canvas.front_view)):
            action = tools.addAction(label, callback)
            view.addAction(action)
        tools.addSeparator()
        tools.addAction("Add from schematic", self.add_schematic_models)
        self._playback_actions()

    def _add_selected_model(self):
        item = self.model_list.currentItem()
        if item and item.data(0, _ROLE):
            self.add_model(item.data(0, _ROLE))

    def _available_asset(self, identifier):
        return self.project.model_assets().get(identifier) or self.library.get(identifier)

    def _placement(self, project):
        taken = {(round(item.position[0], 2), round(item.position[1], 2)) for item in project.items}
        for index in range(len(taken) + 1):
            x, y = round((index % 4) * 1.6, 2), round((index // 4) * 1.6, 2)
            if (x, y) not in taken:
                return x, y, 0.

    def add_model(self, identifier: str, x: float | None = None, y: float | None = None):
        """@brief Place a bundled or project model at a supplied ground point or a free slot."""
        asset = self._available_asset(identifier)
        if asset is None:
            self.statusBar().showMessage("This model is unavailable.", 4000)
            return
        position = (self._placement(self.project) if x is None or y is None else
                    (max(-1000, min(1000, x)), max(-1000, min(1000, y)), 0.))
        try:
            project, item = self.project.with_item(asset, position=position)
        except ValueError as error:
            self.statusBar().showMessage(str(error), 5000)
            return
        self._fit_pending |= not self.project.items
        self._commit(project, item.id)

    def refresh_schematic(self):
        """@brief Update available links and wired Serial Monitor choices after schematic edits."""
        self._parts = {part["id"]: part for part in self._schematic_source()}
        self.connections.set_monitors(part for part in self._parts.values() if part["kind"] == "serial-monitor")
        self._linked = {}
        self._schematic_seconds = None
        self._refresh_properties()
        self._render_pending = True

    def add_schematic_models(self):
        """@brief Add and bind every compatible 3D object in the active schematic."""
        project = self.project
        linked = {item.component_id for item in project.items}
        selected = self.selected
        try:
            for identity, part in self._parts.items():
                model = self._available_asset(part["kind"])
                if model is None or identity in linked:
                    continue
                project, item = project.with_item(model, name=self._part_label(part), position=self._placement(project),
                                                  component_id=identity)
                selected = item.id
        except ValueError as error:
            self.statusBar().showMessage(str(error), 5000)
        if project != self.project:
            self._fit_pending = True
            self._commit(project, selected)
        else:
            self.statusBar().showMessage("All supported schematic models are already in this scene.", 4000)

    @staticmethod
    def _part_label(part):
        return part.get("designator") or part.get("label") or part["id"]

    def _selected_item(self):
        return next((item for item in self.project.items if item.id == self.selected), None)

    def _select(self, identifier):
        if identifier == self.selected:
            return
        self.selected = identifier
        self._sync_selection()

    def _sync_selection(self):
        self.object_list.blockSignals(True)
        try:
            row = next((index for index in range(self.object_list.count())
                        if self.object_list.item(index).data(_ROLE) == self.selected), -1)
            self.object_list.setCurrentRow(row)
        finally:
            self.object_list.blockSignals(False)
        self.canvas.set_selection(self.selected)
        self.remove_action.setEnabled(bool(self.selected))
        self._refresh_properties()

    def _refresh_properties(self):
        for editor in self._editors.values():
            editor.blockSignals(True)
        if self._name_editor is not None:
            self._name_editor.blockSignals(True)
            self._name_editor = None
        while self.properties.rowCount():
            self.properties.removeRow(0)
        self._editors.clear()
        item = self._selected_item()
        if item is None:
            self.properties.addRow(QLabel("Select a model on the canvas."))
            return
        model = self.project.model_assets()[item.model].definition
        self.properties.addRow("Object ID", QLabel(item.id))
        name = QLineEdit(item.name, self)
        name.setMaxLength(120)
        name.setAccessibleName("Object name")
        name.editingFinished.connect(lambda: self._rename_object(item.id, name.text()))
        self.properties.addRow("Name", name)
        self._name_editor = name
        for axis, value in zip(("X", "Y", "Z"), item.position):
            self._number_field(f"{axis} (m)", axis, value, -1000, 1000, .05)
        self._number_field("Rotation (°)", "yaw", item.yaw, -360, 360, 5)
        choice = QComboBox(self)
        choice.addItem("Independent", "")
        for part in self._parts.values():
            if part["kind"] == item.model:
                choice.addItem(self._part_label(part), part["id"])
        if item.component_id and choice.findData(item.component_id) < 0:
            choice.addItem("Schematic part unavailable", item.component_id)
        choice.setCurrentIndex(max(0, choice.findData(item.component_id)))
        choice.currentIndexChanged.connect(lambda _index: self._change_binding(choice.currentData()))
        self.properties.addRow("Schematic link", choice)
        overrides = dict(item.values)
        for control in model.controls:
            self._number_field(control.label, control.id, overrides.get(control.id, control.default),
                               control.minimum, control.maximum, (control.maximum - control.minimum) / 50)

    def _number_field(self, label, key, value, minimum, maximum, step):
        editor = QDoubleSpinBox(self)
        editor.setAccessibleName(label)
        editor.setDecimals(3)
        editor.setRange(minimum, maximum)
        editor.setSingleStep(step)
        editor.setKeyboardTracking(False)
        editor.setValue(value)
        editor.editingFinished.connect(self._apply_properties)
        self._editors[key] = editor
        self.properties.addRow(label, editor)

    def _apply_properties(self):
        item = self._selected_item()
        if item is None:
            return
        editors = self._editors
        model = self.project.model_assets()[item.model].definition
        values = tuple(sorted((control.id, editors[control.id].value()) for control in model.controls
                              if abs(editors[control.id].value() - control.default) > .0005))
        self._replace_item(replace(item, position=tuple(editors[key].value() for key in ("X", "Y", "Z")),
                                   yaw=editors["yaw"].value(), values=values), refresh_properties=False)

    def _change_binding(self, identity):
        item = self._selected_item()
        if item is not None and identity is not None:
            self._replace_item(replace(item, component_id=identity), refresh_properties=False)

    def _rename_object(self, identifier, name):
        item = self._selected_item()
        name = name.strip()
        if item is not None and identifier == item.id and name and name != item.name:
            self._replace_item(replace(item, name=name), refresh_properties=False)
            current = self.object_list.currentItem()
            if current is not None:
                current.setText(name)

    def _move_object(self, identifier, dx, dy):
        item = next((item for item in self.project.items if item.id == identifier), None)
        if item is not None:
            x, y, z = item.position
            position = (max(-1000, min(1000, x + dx)), max(-1000, min(1000, y + dy)), z)
            self._replace_item(replace(item, position=position))

    def _replace_item(self, item, *, refresh_properties=True):
        contents = tuple(item if current.id == item.id else current for current in self.project.items)
        self._commit(replace(self.project, items=contents), item.id, refresh_properties=refresh_properties)

    def _remove(self):
        if self.selected:
            self._commit(replace(self.project, items=tuple(item for item in self.project.items if item.id != self.selected)), "")

    def _commit(self, project, selection, *, refresh_properties=True):
        if project != self.project:
            self._prune_external(project)
            self.project = self._history.commit(project)
            self.selected = selection
            if refresh_properties:
                self._refresh_document()
            else:
                self._refresh_actions()
            self._render_pending = True

    def _undo(self):
        self._apply_history(self._history.undo())

    def _redo(self):
        self._apply_history(self._history.redo())

    def _apply_history(self, project):
        if project is not None:
            self._prune_external(project)
            self.project = project
            if self._selected_item() is None:
                self.selected = ""
            self._refresh_document()

    def _prune_external(self, project):
        available = {item.id for item in project.items}
        self._external = {key: value for key, value in self._external.items() if key in available}

    def _refresh_document(self):
        self.object_list.blockSignals(True)
        try:
            self.object_list.clear()
            for item in self.project.items:
                entry = QListWidgetItem(item.name, self.object_list)
                entry.setData(_ROLE, item.id)
                entry.setToolTip(item.id)
        finally:
            self.object_list.blockSignals(False)
        self._sync_selection()
        self._refresh_actions()
        if self._demo is not None:
            has_model = self._demo_item() is not None
            if not has_model:
                self.demo_inputs.stop()
            self.demo_inputs.setEnabled(has_model)
        self._render_pending = True

    def _refresh_actions(self):
        self.setWindowTitle(f"{self.project.name}{' *' if self.project != self._saved else ''} — 3D Simulation")
        self.undo_action.setEnabled(self._history.can_undo)
        self.redo_action.setEnabled(self._history.can_redo)

    def _playback_actions(self):
        self.run_action.setEnabled(not self._playing)
        self.pause_action.setEnabled(self._playing)

    def _start(self):
        self._last_frame = monotonic()
        self._playing = True
        self._playback_actions()

    def _pause(self):
        self._playing = False
        self._playback_actions()

    def _stop(self):
        self._pause()
        self._elapsed = 0.
        self.playback.reset()
        self.demo_inputs.stop()
        if self._demo is not None:
            self._demo.reset()
            self._demo_values = {}
            self.demo_inputs.set_motion_status("")
        self._render_pending = True

    def _fit(self):
        self._fit_pending = True
        self._render_pending = True

    def _frame(self):
        now = monotonic()
        if self._playing:
            self._elapsed += min(now - self._last_frame, .2)
        self._last_frame = now
        if not self._playing and not self._render_pending:
            return
        self._render_pending = False
        linked = {item.id: self._linked[item.component_id] for item in self.project.items
                  if item.component_id in self._linked}
        external = self._demo_frame(now)
        self.playback.advance(self.project, self._elapsed, external, linked)
        assets = self.project.model_assets()
        visuals = []
        for item in self.project.items:
            model = assets[item.model].definition
            live = linked.get(item.id)
            values = dict(item.values) | external.get(item.id, {}) | (live or {})
            seconds = self._schematic_seconds if live is not None else None
            faces = self.playback.faces(item, model, values, linked=live, seconds=seconds)
            visuals.append(SceneVisual(item.id, item.name, faces))
        self.canvas.set_scene(visuals)
        if self._fit_pending:
            if self._demo is None:
                self.canvas.fit_view()
            else:
                self.canvas.fit_view(minimum_extent=self._demo.spec.view_extent)
            self._fit_pending = False
        if self._playing and self._demo is not None and self._demo.spec.identifier == "car":
            item = self._demo_item()
            if item is not None and any(self._demo_values.get(wheel, 0.) for wheel in ("leftMps", "rightMps")):
                self.canvas.keep_visible(self.playback.pose(item)[0])

    def _demo_item(self):
        return next((item for item in self.project.items if item.model == self._demo.spec.model), None)

    def _demo_frame(self, now):
        if self._demo is None or (item := self._demo_item()) is None:
            return self._external
        if self._playing:
            (x, y, _), _ = self.playback.pose(item)
            angle = radians(item.yaw)
            displacement = (x - item.position[0]) * cos(angle) + (y - item.position[1]) * sin(angle)
            result = self._demo.controls(now, self._elapsed, displacement)
            model = self.project.model_assets()[item.model].definition
            self._demo_values = {control.id: min(control.maximum, max(control.minimum, result.values[control.id]))
                                 for control in model.controls if control.id in result.values}
            self.demo_inputs.set_motion_status(result.status)
            if result.bark:
                self._play_bark()
        return self._external | {item.id: self._external.get(item.id, {}) | self._demo_values}

    def _observe_demo_camera(self, frame, timestamp):
        if self._demo is not None:
            self._demo.observe_camera(frame, timestamp)

    def _observe_demo_voice(self, command):
        if self._demo is not None:
            self._demo.observe_voice(command, monotonic())

    def _demo_camera_ended(self):
        if self._demo is not None:
            self._demo.vision_lost()

    def _demo_voice_ended(self):
        if self._demo is not None:
            self._demo.voice_lost()

    def _demo_visibility_changed(self, visible):
        if not visible:
            self.demo_inputs.stop()

    def _rehearse_dog(self, cue):
        if self._demo is not None:
            self._demo.rehearse_dog_cue(cue)
            if not self._playing:
                self._start()

    def _play_bark(self):
        path = resource_path("simulation3d", "audio", "puppy-bark.wav")
        if sys.platform == "win32":
            import winsound

            try:
                winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            except RuntimeError:
                pass
            return
        if self._bark_sound is None:
            try:
                from PySide6.QtMultimedia import QSoundEffect
            except ImportError:
                return
            self._bark_sound = QSoundEffect(self)
            self._bark_sound.setSource(QUrl.fromLocalFile(str(path)))
        self._bark_sound.play()

    def update_schematic_projection(self, projection: dict, *, seconds: float | None = None):
        """@brief Consume the existing runtime's component and wired instrument observations."""
        required = {item.component_id: item.model for item in self.project.items if item.component_id}
        self._linked = {key: state["values"] for key, state in projection.get("components", {}).items()
                        if key in required and self._parts.get(key, {}).get("kind") == required[key]
                        and isinstance(state.get("values"), dict)}
        self.connections.ingest(projection.get("instruments", {}))
        self._schematic_seconds = seconds
        self._render_pending = True

    def _receive_values(self, identifier, values):
        item = next((item for item in self.project.items if item.id == identifier), None)
        if item is None:
            return
        model = self.project.model_assets()[item.model].definition
        updates = {control.id: min(control.maximum, max(control.minimum, values[control.id]))
                   for control in model.controls if control.id in values}
        if updates:
            self._external.setdefault(identifier, {}).update(updates)
            self._render_pending = True

    def _send_controls(self):
        item = self._selected_item()
        if item is None:
            self.statusBar().showMessage("Select a 3D object before sending controls.", 4000)
            return
        model = self.project.model_assets()[item.model].definition
        values = {control.id: control.default for control in model.controls}
        values.update(item.values)
        try:
            self.transport.send(item.id, values)
        except (ValueError, ConnectionError, OSError) as error:
            self.statusBar().showMessage(str(error), 6000)
        else:
            self.statusBar().showMessage(f"Sent controls for {item.id}.", 4000)

    def _confirm_replace(self):
        if self.project == self._saved:
            return True
        choice = QMessageBox.question(self, "Save 3D scene?", "Save current 3D scene changes?",
                                      QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                                      QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Save)
        return choice == QMessageBox.StandardButton.Discard or (
            choice == QMessageBox.StandardButton.Save and self.save_scene())

    def _set_project(self, project, folder=None, revision=None):
        self.transport.close()
        self._stop()
        self._external.clear()
        self._linked.clear()
        self._schematic_seconds = None
        self.project, self.folder, self._revision = project, folder, revision
        self._saved = project
        self._history.reset(project)
        self.selected = ""
        self._fit_pending = True
        spec = DEMOS.get(project.demo)
        self._demo = DemoPlayback(spec) if spec is not None else None
        self._demo_values = {}
        self.demo_inputs.set_mode(spec.identifier if spec is not None else "")
        self._demo_panel_action.setVisible(spec is not None)
        self.demo_dock.setVisible(spec is not None)
        self._populate_models()
        self._refresh_document()

    def open_demo(self, identifier: str) -> None:
        """@brief Open an editable classroom example without opening capture devices."""
        spec = DEMOS[identifier]
        try:
            project = create_demo_scene(spec, self.library)
        except ValueError as error:
            self._show_error(error)
            return
        if self._confirm_replace():
            self._set_project(project)
            self._select(project.items[0].id)

    def new_scene(self):
        """@brief Open a fresh independent scene after resolving pending edits."""
        if self._confirm_replace():
            self._set_project(SceneProject())

    def open_scene(self):
        """@brief Load a project from its native scene manifest."""
        path, _ = QFileDialog.getOpenFileName(self, "Open 3D project", str(self.project_directory),
                                              f"SimuLab 3D scene (*{MANIFEST.removeprefix('scene')})")
        if path and self._confirm_replace():
            folder = Path(path).parent
            try:
                if Path(path).name != MANIFEST:
                    raise ValueError(f"Choose {MANIFEST} from a 3D project folder.")
                project, revision = load_project(folder)
            except (ValueError, OSError) as error:
                self._show_error(error)
            else:
                self._set_project(project, folder, revision)

    def _pick_folder(self, caption, name):
        self.project_directory.mkdir(parents=True, exist_ok=True)
        safe = "".join(character if character.isalnum() or character in " -_" else "-" for character in name)
        selected, _ = QFileDialog.getSaveFileName(self, caption, str(self.project_directory / safe), "3D project folder (*)")
        return Path(selected) if selected else None

    def save_as(self) -> bool:
        """@brief Save the active scene and model folders at a new project location."""
        try:
            folder = self._pick_folder("Save 3D project folder as", self.project.name)
        except OSError as error:
            self._show_error(error)
            return False
        if folder is None:
            return False
        title = folder.name[:120]
        renamed = replace(self.project, name=title)
        if self._save(folder, renamed, None):
            self.project = renamed
            self._history.replace_current(renamed)
            self._refresh_actions()
            return True
        return False

    def save_scene(self) -> bool:
        """@brief Save to the active project folder with its revision check."""
        return self._save(self.folder, self.project, self._revision) if self.folder else self.save_as()

    def _save(self, folder, project, revision):
        try:
            self._revision = save_project(folder, project, expected_revision=revision)
        except (ValueError, OSError) as error:
            self._show_error(error)
            return False
        self.folder = folder
        self._saved = project
        self._refresh_actions()
        self.statusBar().showMessage(f"Saved 3D project to {folder}", 5000)
        return True

    def export_zip(self):
        """@brief Export the current scene and its model folders in one ZIP."""
        path, _ = QFileDialog.getSaveFileName(self, "Export 3D project", f"{self.project.name}.zip", "ZIP archive (*.zip)")
        if path:
            try:
                export_project(Path(path), self.project)
            except (ValueError, OSError) as error:
                self._show_error(error)
            else:
                self.statusBar().showMessage(f"Exported {path}", 5000)

    def export_image(self):
        """@brief Save the current native 3D viewport as a PNG."""
        path, _ = QFileDialog.getSaveFileName(self, "Export 3D canvas", f"{self.project.name}.png", "PNG (*.png)")
        if path and not self.canvas.grab().save(path, "PNG"):
            self._show_error("The 3D canvas image could not be written.")

    def import_zip(self):
        """@brief Validate an archive and recreate its project folders at a user-selected destination."""
        path, _ = QFileDialog.getOpenFileName(self, "Import 3D project", str(self.project_directory), "ZIP archive (*.zip)")
        if not path or not self._confirm_replace():
            return
        try:
            project = import_project(Path(path))
            folder = self._pick_folder("Restore 3D project folder as", project.name)
            if folder is None:
                return
            revision = save_project(folder, project)
        except (ValueError, OSError) as error:
            self._show_error(error)
        else:
            self._set_project(project, folder, revision)
            self.statusBar().showMessage(f"Restored 3D project to {folder}", 5000)

    def open_recovery(self):
        """@brief Open the latest 3D autosave as a draft that can be saved to a chosen folder."""
        if self._confirm_replace():
            try:
                project = import_project(self.recovery_path)
            except (ValueError, OSError) as error:
                self._show_error(error)
            else:
                self._set_project(project)
                self._saved = SceneProject()
                self._refresh_actions()

    def autosave(self):
        """@brief Checkpoint unsaved 3D work without displaying dialogs."""
        if self.project == self._saved:
            return None
        if self.folder is None:
            export_project(self.recovery_path, self.project)
            return None
        try:
            self._revision = save_project(self.folder, self.project, expected_revision=self._revision)
        except (ValueError, OSError) as error:
            export_project(self.recovery_path, self.project)
            return str(error)
        self._saved = self.project
        self._refresh_actions()
        return None

    def _show_error(self, error):
        QMessageBox.warning(self, "3D Simulation", str(error))

    def showEvent(self, event):
        super().showEvent(event)
        self._last_frame = monotonic()
        self._frame_timer.start()

    def hideEvent(self, event):
        self._frame_timer.stop()
        self.demo_inputs.stop()
        super().hideEvent(event)

    def closeEvent(self, event):
        if not self._confirm_replace():
            event.ignore()
            return
        self.transport.close()
        self.demo_inputs.stop()
        self._frame_timer.stop()
        super().closeEvent(event)
