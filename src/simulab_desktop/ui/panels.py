"""@brief Parameterized native library, properties, diagnostics and wired instruments."""

from __future__ import annotations

from copy import deepcopy
import json
import re

from PySide6.QtCore import QMimeData, QPoint, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QDrag, QFont
from PySide6.QtWidgets import QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QTabWidget, QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from ..components import SYMBOL_UNITS_PER_MM
from ..core.bench import GENERATOR_KIND, GENERATOR_KINDS, GENERATOR_PARAMETERS, PATTERN_KIND, SHAPES
from ..core.component_captions import caption_defaults
from .editor_grid import LengthSpinBox, format_length_mm
from .editor_preferences import editor_preferences

from ..core.ports import (MAX_PORT_NAME_LENGTH, NET_FLAG_WIDTH, PORT_KINDS, PORT_SCALE_MAX, PORT_SCALE_MIN,
                          PORT_SCALE_PROPERTIES, PORT_STROKE_SCALE, PORT_SYMBOL_SCALE, PORT_TEXT_SCALE,
                          port_default_percent, port_display_percent)
from ..core.physics_parameters import ILLUMINANCE_PROPERTY, LED_DEFAULTS, PHOTORESISTOR_KIND, parameter_bounds, parameter_presentation
from ..core.schematic_geometry import CAPTION_PROPERTIES, FLIP_PROPERTIES, LEAD_LENGTH_MAX, LEAD_LENGTH_MIN, lead_length
from ..core.simulation_exclusion import EXCLUDE_FROM_SIMULATION
from ..core.variants import MAGNETIC_SWITCH, MOMENTARY_SWITCH
from .component_shortcuts import component_categories
from .grouped_library import LibraryFolderState
from .value_entry import bind_enter_commit


_BICOLOR_SPELLINGS = re.compile(r"\bbi[- ]?colou?r\b")
_CAPTION_CHECKBOXES = {"showReference": "Show designator", "showValue": "Show value"}
_PORT_SCALE_LABELS = {PORT_SYMBOL_SCALE: "Port symbol scale", PORT_TEXT_SCALE: "Port text scale",
                      PORT_STROKE_SCALE: "Port stroke scale"}


def _search_text(value):
    return _BICOLOR_SPELLINGS.sub("bicolor", value.casefold())


class ComponentTree(QTreeWidget):
    """@brief Emit component kinds for drag placement and previews at a real click."""

    component_clicked = Signal(str, QPoint)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._click_position = None
        self.itemClicked.connect(self._publish_click)

    def mouseReleaseEvent(self, event):
        self._click_position = event.globalPosition().toPoint() if event.button() == Qt.MouseButton.LeftButton else None
        try:
            super().mouseReleaseEvent(event)
        finally:
            self._click_position = None

    def _publish_click(self, item, _column):
        if self._click_position is not None:
            self.component_clicked.emit(item.data(0, Qt.ItemDataRole.UserRole) or "", self._click_position)

    def startDrag(self, _actions):
        item = self.currentItem()
        kind = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        if kind:
            mime = QMimeData()
            mime.setData("application/x-simulab-component", kind.encode("utf-8"))
            drag = QDrag(self)
            drag.setMimeData(mime)
            drag.exec(Qt.DropAction.CopyAction)


class LibraryPanel(QWidget):
    """@brief Search a host-injected registry and edit or place its components.
    @param edit_actions Optional callback returning the enabled authoring commands for a component kind.
    """

    place_requested = Signal(str)
    preview_requested = Signal(str, QPoint)
    preview_cleared = Signal()
    edit_requested = Signal(str, str)

    def __init__(self, registry, parent=None, *, edit_actions=None):
        super().__init__(parent)
        self.registry = registry
        self._edit_actions = edit_actions
        layout = QVBoxLayout(self)
        layout.setContentsMargins(9, 9, 9, 9)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search 33 components…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)
        self.tree = ComponentTree()
        self.tree.setHeaderHidden(True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.tree.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.tree.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.tree.setDragEnabled(True)
        self.tree.setIndentation(14)
        self._folders = LibraryFolderState(self.tree)
        self.tree.itemDoubleClicked.connect(self._place)
        self.tree.component_clicked.connect(self.preview_requested.emit)
        self.tree.currentItemChanged.connect(lambda *_: self.preview_cleared.emit())
        if edit_actions is not None:
            self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.tree.customContextMenuRequested.connect(self._show_edit_menu)
        layout.addWidget(self.tree)
        self.tree.setToolTip("Double-click or drag a component onto the schematic.")
        self._rows: dict[str, QTreeWidgetItem] = {}
        self.refresh()

    def _show_edit_menu(self, position):
        row = self.tree.itemAt(position)
        kind = row.data(0, Qt.ItemDataRole.UserRole) if row is not None else None
        if not kind:
            return
        self.preview_cleared.emit()
        commands = self._edit_actions(kind)
        menu = QMenu(self.tree)
        menu.setObjectName("componentLibraryEditMenu")
        menu.aboutToHide.connect(menu.deleteLater)
        for command, label in (("symbol", "Edit Symbol"), ("footprint", "Edit Footprint"), ("mapping", "Edit Mapping")):
            action = menu.addAction(label)
            action.setEnabled(command in commands)
            action.triggered.connect(lambda _checked=False, choice=command: self.edit_requested.emit(kind, choice))
        menu.popup(self.tree.viewport().mapToGlobal(position))

    def refresh(self):
        had_current_item = self.tree.currentItem() is not None
        with QSignalBlocker(self.tree):
            self.tree.clear()
        if had_current_item:
            self.preview_cleared.emit()
        self._rows.clear()
        for category, entries in component_categories(self.registry).items():
            group = QTreeWidgetItem([category.upper()])
            group.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.tree.addTopLevelItem(group)
            self._folders.identify(group, category)
            for kind, definition in entries:
                row = QTreeWidgetItem([definition["name"]])
                row.setData(0, Qt.ItemDataRole.UserRole, kind)
                row.setToolTip(0, definition.get("description", kind))
                group.addChild(row)
                self._rows[kind] = row
        self.search.setPlaceholderText(f"Search {len(self._rows)} components…")
        self._filter(self.search.text())

    def _filter(self, text):
        terms = _search_text(text).split()
        primary = set()
        for kind in self._rows:
            definition = self.registry.get(kind)
            name = _search_text(f"{kind} {definition['name']}")
            if all(term in name for term in terms):
                primary.add(kind)
        for kind, row in self._rows.items():
            definition = self.registry.get(kind)
            haystack = _search_text(f"{kind} {definition['name']} {definition.get('description', '')}")
            row.setHidden(kind not in primary if primary else not all(term in haystack for term in terms))
        for index in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(index)
            group.setHidden(all(group.child(j).isHidden() for j in range(group.childCount())))
        self._folders.apply(searching=bool(terms))

        current = self.tree.currentItem()
        if current is not None and current.isHidden():
            self.preview_cleared.emit()

    def visible_kinds(self):
        return [kind for kind, row in self._rows.items() if not row.isHidden()]

    def _place(self, item, _column):
        kind = item.data(0, Qt.ItemDataRole.UserRole)
        if kind:
            self.place_requested.emit(kind)


class InspectorPanel(QWidget):
    """@brief Edit detached component data and expose genuine runtime values."""

    component_edited = Signal(dict)

    def __init__(self, registry, parent=None):
        super().__init__(parent)
        self.registry = registry
        self.component = None
        self._is_photoresistor = False
        self.fields = {}
        self._caption_edit = None
        self._position_label = None
        self._preferences = editor_preferences()
        self._preferences.unit_changed.connect(self._display_unit)
        layout = QVBoxLayout(self)
        self.description = QLabel("Select a component to inspect its parameters.")
        self.description.setWordWrap(True)
        self.description.setObjectName("muted")
        layout.addWidget(self.description)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.form_host = QWidget()
        self.form = QFormLayout(self.form_host)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        scroll.setWidget(self.form_host)
        layout.addWidget(scroll, 1)
        self.apply_button = QPushButton("Apply parameters")
        self.apply_button.setToolTip("Press Enter in a field to apply the edited parameters.")
        self.apply_button.clicked.connect(self.apply)
        layout.addWidget(self.apply_button)
        self.live = QPlainTextEdit()
        self.live.setReadOnly(True)
        self.live.setMaximumHeight(170)
        self.live.setPlaceholderText("Live device values appear during firmware execution.")
        self.live.setFont(QFont("Consolas", 9))
        layout.addWidget(self.live)

    def set_component(self, component: dict | None, count=0):
        self.component = deepcopy(component)
        if component is not None and component == self._caption_edit:
            # The canvas refreshed after this checkbox click. Keep draft entries in the form.
            return
        self._is_photoresistor = False
        self.fields = {}
        self._position_label = None
        while self.form.rowCount():
            self.form.removeRow(0)
        self.live.clear()
        self.apply_button.setEnabled(component is not None)
        if not component:
            self.description.setText(f"{count} components selected. Drag any selected part to move the group." if count else "Select a component to inspect its parameters.")
            return
        definition = self.registry.get(component["kind"])
        self._is_photoresistor = definition.get("engineKind", component["kind"]) == PHOTORESISTOR_KIND
        self.description.setText(definition.get("description", component["kind"]))
        visibility = caption_defaults(component["kind"])
        values = {"label": component["label"], "rotation": component["rotation"], EXCLUDE_FROM_SIMULATION: False, **visibility,
                  **component.get("properties", {})}
        excluded = CAPTION_PROPERTIES | FLIP_PROPERTIES | PORT_SCALE_PROPERTIES | {NET_FLAG_WIDTH}
        values = {key: value for key, value in values.items() if key not in excluded}
        if component["kind"] in PORT_KINDS:
            values.update({name: port_display_percent(component, name) for name in _PORT_SCALE_LABELS})
        visibility_labels = {**_CAPTION_CHECKBOXES, "showPinLabels": "Show pin labels"}
        if definition.get("designatorPrefix"):
            values.setdefault("designator", "")
        if definition.get("engineKind", component["kind"]) == "led":
            for key, value in LED_DEFAULTS.items():
                values.setdefault(key, value)
        if any(not pin["electricalType"].startswith("virtual-") for pin in definition["pins"]):
            values.setdefault("leadLength", lead_length(component, definition))
        if component["kind"] == MOMENTARY_SWITCH:
            values.pop("pressed", None)
        for key, value in values.items():
            is_net_name = key == "netName" and component["kind"] in PORT_KINDS
            label, help_text = parameter_presentation(key)
            if key in visibility_labels:
                label = visibility_labels[key]
                help_text = "Controls this annotation on the simulation canvas."
            elif key == EXCLUDE_FROM_SIMULATION:
                label = "Exclude from simulation"
                help_text = "Skip this component and its connections in the simulator."
            elif is_net_name:
                label = "Net name"
            elif key == "pressed" and component["kind"] == MAGNETIC_SWITCH:
                label = "Magnet near switch"
                help_text = "Sets the initial magnet position. Double-click the switch to move the magnet live."
            elif key == "designator":
                label = "Designator"
                help_text = "Unique schematic and PCB reference, for example L1 or U2."
            if key == "rotation":
                field = QSpinBox()
                field.setRange(0, 359)
                field.setSuffix("°")
                field.setValue(value)
            elif key in _PORT_SCALE_LABELS:
                label = _PORT_SCALE_LABELS[key]
                field = QSpinBox()
                field.setObjectName(key)
                field.setRange(PORT_SCALE_MIN, PORT_SCALE_MAX)
                field.setSuffix("%")
                field.setValue(value)
                field.setKeyboardTracking(False)
            elif key == "waveform" and component["kind"] == GENERATOR_KIND:
                field = QComboBox()
                field.addItems(SHAPES)
                field.setCurrentText(value)
            elif key == "leadLength":
                label = "Lead length"
                field = LengthSpinBox(LEAD_LENGTH_MIN / SYMBOL_UNITS_PER_MM, LEAD_LENGTH_MAX / SYMBOL_UNITS_PER_MM,
                                      step_mm=1 / SYMBOL_UNITS_PER_MM)
                field.setObjectName("schematic-lead-length")
                field.set_unit(self._preferences.unit)
                field.set_value_mm(value / SYMBOL_UNITS_PER_MM)
                field.setToolTip("Length added to the visible terminal leads on the schematic.")
            elif isinstance(value, bool):
                field = QCheckBox()
                field.setChecked(value)
                if key == EXCLUDE_FROM_SIMULATION:
                    field.setText(label)
                    field.setObjectName("exclude-from-simulation")
                    field.toggled.connect(self._set_simulation_exclusion)
                elif key in _CAPTION_CHECKBOXES:
                    field.setText(label)
                    field.clicked.connect(lambda checked, name=key: self._set_caption_visibility(name, checked))
            elif isinstance(value, (int, float)):
                field = QDoubleSpinBox()
                model_bounds = parameter_bounds(key)
                minimum, maximum = model_bounds or (-1e12, 1e12)
                if component["kind"] in GENERATOR_KINDS and key in GENERATOR_PARAMETERS:
                    label, minimum, maximum = GENERATOR_PARAMETERS[key]
                    if component["kind"] == PATTERN_KIND and key == "frequencyHz":
                        label = "Byte step rate (Hz)"
                field.setRange(minimum, maximum)
                field.setDecimals(5 if isinstance(value, float) or model_bounds is not None else 0)
                field.setValue(value)
                field.setKeyboardTracking(False)
            else:
                field = QLineEdit(str(value))
                if is_net_name:
                    field.setMaxLength(MAX_PORT_NAME_LENGTH)
                    field.setToolTip("Ports with the same case-sensitive Net name share an electrical connection.")
                else:
                    field.setMaxLength(200 if key == "label" else 1000)
            if help_text:
                field.setToolTip(help_text)
            bind_enter_commit(field, self.apply)
            self.fields[key] = field
            if key == EXCLUDE_FROM_SIMULATION or key in _CAPTION_CHECKBOXES:
                self.form.addRow(field)
            else:
                self.form.addRow(label, field)
        self._position_label = QLabel()
        self.form.addRow("Position", self._position_label)
        self._display_unit(self._preferences.unit)

    def _set_caption_visibility(self, name: str, checked: bool) -> None:
        """@brief Commit one schematic caption checkbox while retaining draft edits in the form.
        @param name Visibility property for the designator or value.
        @param checked Whether the caption should be shown.
        """
        component = deepcopy(self.component)
        component["properties"][name] = checked
        self._caption_edit = component
        try:
            self.component_edited.emit(component)
        finally:
            self._caption_edit = None

    def _set_simulation_exclusion(self, checked: bool) -> None:
        """@brief Commit the checkbox independently of pending edits in other fields.
        @param checked Whether the selected component is excluded from simulation.
        """
        if self.component is not None:
            component = deepcopy(self.component)
            component["properties"][EXCLUDE_FROM_SIMULATION] = checked
            self.component_edited.emit(component)

    def _display_unit(self, unit):
        lead = self.fields.get("leadLength")
        if lead is not None:
            lead.set_unit(unit)
        if self._position_label is not None:
            position = self.component["position"]
            x, y = (format_length_mm(position[axis] / SYMBOL_UNITS_PER_MM, unit, decimals=3) for axis in ("x", "y"))
            self._position_label.setText(f"{x}, {y} {unit}")

    def apply(self):
        """@brief Emit a complete edited component; host validation remains authoritative."""
        if not self.component:
            return
        component = deepcopy(self.component)
        visibility = caption_defaults(component["kind"])
        for key, field in self.fields.items():
            if isinstance(field, QCheckBox):
                value = field.isChecked()
            elif isinstance(field, LengthSpinBox):
                value = round(field.value_mm() * SYMBOL_UNITS_PER_MM, 6)
            elif isinstance(field, (QSpinBox, QDoubleSpinBox)):
                value = field.value()
            elif isinstance(field, QComboBox):
                value = field.currentText()
            else:
                value = field.text()
            if key in {"label", "rotation"}:
                component[key] = value
            elif key == "leadLength":
                if value != lead_length(component, self.registry.get(component["kind"])) or key in component["properties"]:
                    component["properties"][key] = value
            elif key in PORT_SCALE_PROPERTIES and value == port_default_percent(component["kind"], key):
                component["properties"].pop(key, None)
            else:
                original = component["properties"].get(key)
                if key in visibility and original is None and value == visibility[key]:
                    continue
                if key == EXCLUDE_FROM_SIMULATION and original is None and not value:
                    continue
                if key == "designator" and not value and original is None:
                    continue
                if key in LED_DEFAULTS and original is None and value == LED_DEFAULTS[key]:
                    continue
                component["properties"][key] = int(value) if parameter_bounds(key) is None and type(original) is int else value
        self.component_edited.emit(component)

    def apply_state(self, projection):
        if self.component:
            state = projection.get("components", {}).get(self.component["id"], {})
            values = state.get("values", {})
            if self._is_photoresistor and ILLUMINANCE_PROPERTY in values:
                fields = (("Illuminance", ILLUMINANCE_PROPERTY, "lux"), ("Effective resistance", "resistanceOhms", "Ω"),
                          ("Voltage (1 to 2)", "voltageV", "V"), ("Current (1 to 2)", "currentA", "A"))
                lines = []
                for label, key, unit in fields:
                    value = values.get(key)
                    if value is None:
                        lines.append(f"{label}: —")
                        continue
                    text = f"{value:,.3f}".rstrip("0").rstrip(".") if key == "resistanceOhms" else f"{value:,.6g}"
                    lines.append(f"{label}: {text} {unit}")
                self.live.setPlainText("\n".join(lines))
                return
            self.live.setPlainText(json.dumps(state, indent=2) if state else "No behavioral values for this part.")


class OutputPanel(QTabWidget):
    """@brief Structural diagnostics, explicit nets, MCU GPIO and compiler logs."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.log.setFont(QFont("Consolas", 9))
        self.diagnostics = QPlainTextEdit()
        self.diagnostics.setReadOnly(True)
        self.nets = QPlainTextEdit()
        self.nets.setReadOnly(True)
        self.gpio = QTableWidget(0, 2)
        self.gpio.setHorizontalHeaderLabels(["MCU pin", "Level"])
        self.gpio.horizontalHeader().setStretchLastSection(True)
        self.gpio.verticalHeader().setVisible(False)
        for widget, title in [(self.log, "Build / events"), (self.diagnostics, "Circuit checks"), (self.nets, "Nets"), (self.gpio, "GPIO")]:
            self.addTab(widget, title)

    def append(self, message: str):
        self.log.appendPlainText(message)

    def set_analysis(self, issues, nets):
        self.diagnostics.setPlainText("\n".join(f"{issue.get('severity', 'info').upper()}: {issue.get('message', issue)}" for issue in issues) or "No structural connectivity issues. Full analog SPICE is unavailable.")
        self.nets.setPlainText("\n".join(f"{net['id']}: " + " / ".join(f"{e['componentId']}.{e['pinId']}" for e in net["endpoints"]) for net in nets))

    def set_gpio(self, gpio):
        rows = list(gpio.items())
        self.gpio.setRowCount(len(rows))
        for row, (pin, value) in enumerate(rows):
            self.gpio.setItem(row, 0, QTableWidgetItem(pin))
            self.gpio.setItem(row, 1, QTableWidgetItem("HIGH" if value == 1 else "LOW" if value == 0 else "Floating / unsupported"))


class InstrumentPanel(QWidget):
    """@brief Explicitly wired terminal/debugger view, parameterized by host state."""

    action_requested = Signal(str, str, str)

    def __init__(self, parent=None, *, registry=None):
        super().__init__(parent)
        self.registry = registry
        self._states = {}
        self._parts = {}
        self.select = QComboBox()
        self.select.currentIndexChanged.connect(self.refresh)
        self.connection = QLabel("Add a Serial Monitor or Debugger from the library and wire it to the controller.")
        self.connection.setWordWrap(True)
        self.connection.setObjectName("muted")
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setFont(QFont("Consolas", 10))
        self.input = QLineEdit()
        self.input.setPlaceholderText("Firmware UART / S3 guest console input")
        self.input.setMaxLength(4000)
        self.input.returnPressed.connect(self._send)
        self.line_ending = QComboBox()
        self.line_ending.setObjectName("serialLineEnding")
        self.line_ending.setAccessibleName("Serial line ending")
        self.line_ending.setToolTip("Append a newline (LF), carriage return (CR), or both when sending.")
        for label, ending in (("No line ending", ""), ("Newline (LF)", "\n"),
                              ("Carriage return (CR)", "\r"), ("Both (CRLF)", "\r\n")):
            self.line_ending.addItem(label, ending)
        send = QPushButton("Send")
        send.clicked.connect(self._send)
        row = QHBoxLayout()
        row.addWidget(self.input, 1)
        row.addWidget(self.line_ending)
        row.addWidget(send)
        controls = QHBoxLayout()
        self.buttons = {}
        for label, action in [("Pause", "pause"), ("Continue", "resume"), ("Step instruction", "step"), ("Reset", "reset"), ("Clear", "clear")]:
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, value=action: self._action(value))
            controls.addWidget(button)
            self.buttons[action] = button
        layout = QVBoxLayout(self)
        layout.addWidget(self.select)
        layout.addWidget(self.connection)
        layout.addWidget(self.console, 1)
        layout.addLayout(row)
        layout.addLayout(controls)

    def set_project(self, project):
        prior = self.select.currentData()
        self.select.blockSignals(True)
        self.select.clear()
        self._parts = {c["id"]: c for c in project["components"] if self._kind(c) in {"serial-monitor", "debugger"}}
        for identifier, component in self._parts.items():
            self.select.addItem(component["label"], identifier)
        index = self.select.findData(prior)
        if index >= 0:
            self.select.setCurrentIndex(index)
        self.select.blockSignals(False)
        self._states = {}
        self.console.clear()
        self.refresh()

    def set_states(self, states):
        self._states = states or {}
        self.refresh()

    def select_instrument(self, identifier):
        index = self.select.findData(identifier)
        if index >= 0:
            self.select.setCurrentIndex(index)

    def refresh(self, *_args):
        identifier = self.select.currentData()
        part = self._parts.get(identifier)
        state = self._states.get(identifier, {})
        connection = state.get("connection", {})
        issues = connection.get("issues", [])
        self.connection.setText(state.get("error") or "; ".join(issues) or ("Connected to real firmware" if connection.get("receive") or connection.get("debug") else "Wire RX→D1, TX→D0, GND for AVR; CONSOLE→CONSOLE for S3. Debugger uses DEBUG→DEBUG."))
        if part and self._kind(part) == "debugger":
            debug = state.get("debug")
            text = json.dumps(debug, indent=2) if debug else "AVR instruction registers need a wired DEBUG connection. Source stepping and ESP32 instruction debugging are unavailable."
        else:
            text = state.get("log", "")
        if self.console.toPlainText() != text:
            self.console.setPlainText(text)
            self.console.verticalScrollBar().setValue(self.console.verticalScrollBar().maximum())
        can_send = bool(connection.get("transmit"))
        self.input.setEnabled(can_send)
        self.line_ending.setEnabled(can_send)
        for action, button in self.buttons.items():
            button.setEnabled(bool(identifier) and (action == "clear" or bool(connection.get("debug"))) and not (action == "step" and connection.get("target") == "esp32s3"))

    def _send(self):
        self._action("send", self.input.text() + self.line_ending.currentData())
        self.input.clear()

    def _kind(self, component):
        return self.registry.get(component["kind"]).get("engineKind", component["kind"]) if self.registry else component["kind"]

    def _action(self, action, text=""):
        identifier = self.select.currentData()
        if identifier:
            self.action_requested.emit(identifier, action, text)
