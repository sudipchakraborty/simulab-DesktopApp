"""@brief User-selected connection controls and the schematic Serial Monitor adapter."""

from collections.abc import Callable, Iterable

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox,
    QStackedWidget, QVBoxLayout, QWidget,
)

from .simulation3d_transport import SceneTransport


_MONITOR_LIMIT = 16_384  # The MCU InstrumentSession stores this many UTF-16 units.


def _retained_prefix(previous: str, current: str) -> int:
    """@brief Find the suffix of an old log retained at the start of a rolling buffer."""
    prefix = [0] * len(current)
    for index in range(1, len(current)):
        length = prefix[index - 1]
        while length and current[index] != current[length]:
            length = prefix[length - 1]
        prefix[index] = length + (current[index] == current[length])
    matched = 0
    for character in previous[-len(current):]:
        while matched and character != current[matched]:
            matched = prefix[matched - 1]
        if character == current[matched]:
            matched += 1
    return matched


class SceneConnections(QWidget):
    """@brief Select a real TCP, serial, or schematic Serial Monitor connection.

    @param transport Active 3D scene transport owned by the caller.
    @param send_serial Callback taking a monitor ID and frame text with the LF removed.
        The runtime supplies its UART or console terminator. Return True when queued.
    @param parent Optional owning widget.
    """

    sendRequested = Signal()

    def __init__(self, transport: SceneTransport, send_serial: Callable[[str, str], bool], parent=None):
        super().__init__(parent)
        self.setObjectName("simulation3dConnections")
        self.transport = transport
        self._send_serial = send_serial
        self._monitor_id = None
        self._states = {}
        self._monitor_log = None
        self._monitor_time = None

        self.route = QComboBox(self)
        self.route.setAccessibleName("Connection route")
        for label, mode in (("Wi-Fi / TCP", "tcp"), ("Serial port", "serial"),
                            ("Schematic Serial Monitor", "connector")):
            self.route.addItem(label, mode)
        self.route.currentIndexChanged.connect(self._refresh)

        self.host = QLineEdit(self)
        self.host.setPlaceholderText("Host name or IP address")
        self.host.setMaxLength(253)
        self.port = QSpinBox(self)
        self.port.setRange(1, 65535)
        self.port.setValue(5000)
        self.serial_port = QLineEdit(self)
        self.serial_port.setPlaceholderText("COM4 or /dev/ttyUSB0")
        self.serial_port.setMaxLength(260)
        self.baud = QSpinBox(self)
        self.baud.setRange(1, 4_000_000)
        self.baud.setValue(115_200)
        self.monitor = QComboBox(self)
        self.monitor.setAccessibleName("Schematic Serial Monitor")
        self.monitor.currentIndexChanged.connect(self._refresh)
        self.monitor_status = QLabel(self)
        self.monitor_status.setWordWrap(True)
        self.pages = QStackedWidget(self)
        for rows in (
            (("Host", self.host), ("Port", self.port)),
            (("Port", self.serial_port), ("Baud", self.baud)),
            (("Monitor", self.monitor), ("", self.monitor_status)),
        ):
            page = QWidget(self)
            form = QFormLayout(page)
            form.setContentsMargins(0, 0, 0, 0)
            for label, control in rows:
                if label:
                    form.addRow(label, control)
                else:
                    form.addRow(control)
            self.pages.addWidget(page)

        self.connect_button = QPushButton("Connect", self)
        self.connect_button.clicked.connect(self._connect)
        self.disconnect_button = QPushButton("Disconnect", self)
        self.disconnect_button.clicked.connect(self.transport.close)
        self.send_button = QPushButton("Send selected controls", self)
        self.send_button.clicked.connect(lambda _checked=False: self.sendRequested.emit())
        buttons = QHBoxLayout()
        buttons.addWidget(self.connect_button)
        buttons.addWidget(self.disconnect_button)
        self.status = QLabel("Disconnected", self)
        self.status.setObjectName("simulation3dConnectionStatus")
        self.status.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.route)
        layout.addWidget(self.pages)
        layout.addLayout(buttons)
        layout.addWidget(self.send_button)
        layout.addWidget(self.status)
        self.transport.statusChanged.connect(self._status_changed)
        self.transport.connectedChanged.connect(self._refresh)
        self._refresh()

    def set_monitors(self, components: Iterable[dict]) -> None:
        """@brief Update the listed schematic monitors, preserving the current selection.

        @param components Live Serial Monitor components with a stable ID and label.
        """
        selected = self.monitor.currentData()
        with QSignalBlocker(self.monitor):
            self.monitor.clear()
            for component in components:
                identifier = component["id"]
                label = component.get("label") or component.get("name") or identifier
                self.monitor.addItem(label, identifier)
            index = self.monitor.findData(selected)
            if index >= 0:
                self.monitor.setCurrentIndex(index)
        if self.transport.mode == "connector" and self.monitor.findData(self._monitor_id) < 0:
            self.transport.close()
            self.status.setText("The connected Serial Monitor was removed.")
        self._refresh()

    def ingest(self, instrument_states: dict) -> None:
        """@brief Forward new receive data from the selected monitor's runtime log.

        @param instrument_states The existing simulation projection's instruments map.
        """
        self._states = instrument_states
        if self.transport.mode == "connector":
            self._ingest_selected(instrument_states.get(self._monitor_id, {}))
        self._refresh()

    def _ingest_selected(self, state):
        previous, previous_time = self._monitor_log, self._monitor_time
        connection = state.get("connection", {})
        self._monitor_log = state.get("log", "") if connection.get("receive") else None
        self._monitor_time = state.get("timeMicros")
        current = self._monitor_log
        clock_reset = (previous_time is not None and self._monitor_time is not None
                       and self._monitor_time < previous_time)
        if previous is None or current is None or clock_reset:
            self.transport.reset_connector_input()
            return
        if current.startswith(previous):
            new_data = current[len(previous):]
        elif len(current.encode("utf-16-le", errors="surrogatepass")) == 2 * _MONITOR_LIMIT:
            kept = _retained_prefix(previous, current)
            if not kept:
                self.transport.reset_connector_input()
                return
            new_data = current[kept:]
        else:
            self.transport.reset_connector_input()
            return
        if new_data:
            self.transport.feed_connector(new_data.encode("utf-8", errors="replace"))

    def _connect(self):
        mode = self.route.currentData()
        try:
            if mode == "tcp":
                self.transport.connect_tcp(self.host.text(), self.port.value())
            elif mode == "serial":
                self.transport.connect_serial(self.serial_port.text(), self.baud.value())
            else:
                self._monitor_id = self.monitor.currentData()
                state = self._states.get(self._monitor_id, {})
                connection = state.get("connection", {})
                self._monitor_log = state.get("log", "") if connection.get("receive") else None
                self._monitor_time = state.get("timeMicros")
                self.transport.connect_connector(self._send_to_monitor)
        except (ValueError, OSError) as error:
            self.status.setText(str(error))
        self._refresh()

    def _send_to_monitor(self, frame: bytes) -> None:
        connection = self._states.get(self._monitor_id, {}).get("connection", {})
        if not connection.get("transmit"):
            raise ConnectionError("Wire the Serial Monitor transmit path before sending controls.")
        text = frame.decode("utf-8").removesuffix("\n")
        if not self._send_serial(self._monitor_id, text):
            raise ConnectionError("Run the wired controller before sending controls.")

    def _status_changed(self, text):
        self.status.setText(text)
        if self.transport.mode is None:
            self._monitor_id = self._monitor_log = self._monitor_time = None
        self._refresh()

    def _refresh(self, *_args):
        selected = self.route.currentData()
        active = self.transport.mode
        monitor_id = self._monitor_id if active == "connector" else self.monitor.currentData()
        connection = self._states.get(monitor_id, {}).get("connection", {})
        can_send = bool(connection.get("transmit"))
        self.pages.setCurrentIndex(self.route.currentIndex())
        self.pages.setEnabled(active is None)
        self.route.setEnabled(active is None)
        self.connect_button.setEnabled(active is None and (selected != "connector" or monitor_id is not None))
        self.disconnect_button.setEnabled(active is not None)
        self.send_button.setEnabled(self.transport.connected and (active != "connector" or can_send))
        if monitor_id is None:
            message = "Add a Serial Monitor on the schematic."
        elif connection.get("receive"):
            message = "Receive and transmit wired." if can_send else "Receive wired. Connect TX to send controls."
        else:
            message = "Transmit wired. Connect RX to receive controls." if can_send else "Connect the monitor to a controller."
        self.monitor_status.setText(message)
