"""@brief Main-menu placement commands for schematic connections."""

from collections.abc import Callable

from PySide6.QtCore import QEvent, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QMenu

from .port_symbols import port_icon


_SHEET_CONNECTOR_TOOLS = (
    ("input-port", "&Input port (IN)", "Place an input port"),
    ("output-port", "&Output port (OUT)", "Place an output port"),
    ("bidirectional-port", "&Bidirectional port (BI)", "Place a bidirectional port"),
)
_PORT_MENU_LABELS = {"input-port": "IN(&I)", "output-port": "OUT(&O)", "bidirectional-port": "BI(&B)"}
_TOOL_GROUPS = (
    _SHEET_CONNECTOR_TOOLS,
    (
        ("power-3v3", "3.3V", "Place a 3.3V named rail"),
        ("power-5v", "5V", "Place a 5V named rail"),
        ("power-12v", "12V", "Place a 12V named rail"),
        ("power-ground", "GND", "Place a ground symbol"),
        ("power-vcc", "VCC", "Place a VCC named rail"),
    ),
)


def add_sheet_connector_menu(workspace_menu: QMenu, place: Callable[[str], None]) -> None:
    """@brief Expose named sheet connector placement in a host Workspace menu.

    @param workspace_menu Host menu to receive the connector commands.
    @param place Callable that starts placement for a registered connector kind.
    """
    menu = workspace_menu.addMenu("Add Sheet Connector")
    menu.setObjectName("add-sheet-connector")
    for kind, label, _ in _SHEET_CONNECTOR_TOOLS:
        action = menu.addAction(label)
        action.setData(kind)
        action.setStatusTip("Place a connector and set its Net name in Properties.")
        action.triggered.connect(lambda _checked=False, selected=kind: place(selected))


class ConnectionTools(QMenu):
    """@brief Group the common wiring symbols and catalog connections under one heading.
    @param parent Menu bar or widget that owns the popup.
    """

    place_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__("Wiring", parent)
        self.setObjectName("connection-tools")
        self._symbol_actions = {}
        self._component_actions = []
        for group in _TOOL_GROUPS:
            if self._symbol_actions:
                self.addSeparator()
            for kind, label, description in group:
                self._symbol_actions[kind] = self._add_placement(kind, _PORT_MENU_LABELS.get(kind, label), description)
        self._component_separator = self.addSeparator()
        self._component_separator.setVisible(False)
        self._refresh_icons()

    def _add_placement(self, kind, label, description):
        action = self.addAction(label)
        action.setData(kind)
        action.setStatusTip(description)
        action.triggered.connect(lambda _checked=False, selected=kind: self.place_requested.emit(selected))
        return action

    def set_components(self, entries):
        """@brief Refresh catalog connections without repeating the standard port commands.
        @param entries Pairs of kind identifiers and their catalog definitions.
        """
        for action in self._component_actions:
            self.removeAction(action)
            action.deleteLater()
        self._component_actions = [
            self._add_placement(kind, definition["name"], definition.get("description", ""))
            for kind, definition in entries if kind not in self._symbol_actions
        ]
        self._component_separator.setVisible(bool(self._component_actions))

    def _refresh_icons(self):
        color = self.palette().color(QPalette.ColorRole.WindowText)
        for kind, action in self._symbol_actions.items():
            action.setIcon(port_icon(kind, color))

    def changeEvent(self, event):
        """@brief Recolor symbol icons when the host palette changes."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and hasattr(self, "_symbol_actions"):
            self._refresh_icons()
