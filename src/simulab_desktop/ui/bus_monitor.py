"""@brief Read-only transaction monitor for AVR I²C and hardware SPI callbacks."""

from collections import deque

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton,
                               QTableView, QVBoxLayout)


_HEADERS = ("Time (µs)", "Controller", "Bus", "Operation", "Sent", "Received", "Result")
_PROTOCOLS = (("I²C", "i2c"), ("SPI", "spi"))


def _hex_byte(value):
    return f"{value:02X}"


def _format_event(protocol, controller, event):
    time = f"{event['timeUs']:.3f}".rstrip("0").rstrip(".")
    if protocol == "spi":
        return (time, controller, "SPI", "Transfer", _hex_byte(event["tx"]), _hex_byte(event["rx"]),
                "Complete" if event["accepted"] else "Unsupported SPI settings")
    direction = event["direction"]
    operation = f"{direction.title()} 0x{event['address']:02X}"
    data = " ".join(map(_hex_byte, event["bytes"]))
    if direction == "read":
        return time, controller, "I²C", operation, "", data, "Device data" if event["ack"] else "No device data"
    return time, controller, "I²C", operation, data, "", "ACK" if event["ack"] else "NACK"


class _TransactionTable(QAbstractTableModel):
    def __init__(self, parent):
        super().__init__(parent)
        self._rows = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(_HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return _HEADERS[section]
        return super().headerData(section, orientation, role)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return self._rows[index.row()][index.column()]
        return None

    def display(self, rows):
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()


class BusMonitor(QDialog):
    """@brief Modeless recent transaction view driven by host-supplied runtime projections.

    @param parent Optional owning native application window.
    @param capacity Maximum number of recent transactions retained in the view.
    @details Shows logical AVR TWI address and data callbacks and completed AVR hardware SPI transfers.
             It observes firmware traffic without disconnecting the circuit, injecting bytes or decoding CAN.
    """

    def __init__(self, parent=None, *, capacity=512):
        super().__init__(parent)
        self.setObjectName("busMonitor")
        self.setWindowTitle("I²C and SPI Bus Monitor")
        self.setModal(False)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        available = self.screen().availableGeometry()
        self.resize(min(800, available.width() - 32), min(420, available.height() - 48))
        self._transactions = deque(maxlen=capacity)
        self._legacy_history = {}
        self._support_by_controller = {}
        self._dropped = dict.fromkeys(("i2c", "spi"), 0)
        self._supported = True

        layout = QVBoxLayout(self)
        toolbar = QHBoxLayout()
        self.protocol = QComboBox()
        self.protocol.setObjectName("busMonitorProtocol")
        self.protocol.setAccessibleName("Filter by bus")
        self.protocol.addItem("All buses", "")
        for label, value in _PROTOCOLS:
            self.protocol.addItem(label, value)
        self.protocol.currentIndexChanged.connect(self._refresh)
        toolbar.addWidget(self.protocol)
        toolbar.addStretch(1)
        clear = QPushButton("Clear")
        clear.setObjectName("clearBusMonitor")
        clear.setAutoDefault(False)
        clear.clicked.connect(self.clear)
        toolbar.addWidget(clear)
        layout.addLayout(toolbar)

        self.table = QTableView()
        self.table.setObjectName("busMonitorTransactions")
        self.table.setAccessibleName("Bus transactions")
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self._model = _TransactionTable(self.table)
        self.table.setModel(self._model)
        for index, width in enumerate((96, 100, 52, 135, 95, 95)):
            self.table.setColumnWidth(index, width)
        layout.addWidget(self.table, 1)
        self.status = QLabel()
        self.status.setObjectName("muted")
        layout.addWidget(self.status)
        self._refresh()

    def ingest(self, projection, *, controller_id=None, controller_label=None):
        """@brief Append one drained runtime projection to the bounded recent history.
        @param projection Host projection dictionary carrying the optional busMonitor frame.
        @param controller_id Optional stable identifier of the controller producing the frame.
        @param controller_label Optional human-readable label for the Controller column.
        """
        frame = projection.get("busMonitor")
        if not isinstance(frame, dict):
            legacy = list(projection.get("i2c", ()))
            previous = self._legacy_history.get(controller_id, [])
            overlap = next((count for count in range(min(len(previous), len(legacy)), 0, -1)
                            if previous[-count:] == legacy[:count]), 0)
            self._legacy_history[controller_id] = legacy
            frame = {"i2c": legacy[overlap:]}
        events = [(protocol, event) for _, protocol in _PROTOCOLS for event in frame.get(protocol, ())]
        events.sort(key=lambda pair: pair[1]["timeUs"])
        caption = controller_label or controller_id or "—"
        self._transactions.extend((protocol, _format_event(protocol, caption, event))
                                  for protocol, event in events)
        dropped = frame.get("dropped", {})
        for _, protocol in _PROTOCOLS:
            self._dropped[protocol] += dropped.get(protocol, 0)
        self._support_by_controller[controller_id] = frame.get("supported", True)
        supported = any(self._support_by_controller.values())
        changed = events or any(dropped.values()) or supported != self._supported
        self._supported = supported
        if self.isVisible() and changed:
            self._refresh()

    def clear(self):
        """@brief Clear visible and retained transactions when starting a new capture."""
        self._transactions.clear()
        self._legacy_history.clear()
        self._support_by_controller.clear()
        for _, protocol in _PROTOCOLS:
            self._dropped[protocol] = 0
        self._supported = True
        self._refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh()

    def _refresh(self):
        protocol = self.protocol.currentData()
        rows = [row for kind, row in self._transactions if not protocol or protocol == kind]
        scrollbar = self.table.verticalScrollBar()
        follow = scrollbar.value() == scrollbar.maximum()
        scroll = scrollbar.value()
        self._model.display(rows)
        if follow:
            self.table.scrollToBottom()
        else:
            scrollbar.setValue(scroll)
        dropped = self._dropped[protocol] if protocol else sum(self._dropped.values())
        if rows:
            status = f"{len(rows)} recent transactions"
        elif self._supported:
            status = "Waiting for AVR bus traffic."
        else:
            status = "Bus capture is available for AVR controllers."
        if dropped:
            status += f" · {dropped} older transfers omitted while capturing"
        self.status.setText(status)
