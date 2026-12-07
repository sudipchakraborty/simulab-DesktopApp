"""@brief Parameter-initialized native oscilloscope for real simulator snapshots."""

import csv
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import QComboBox, QDialog, QFileDialog, QGridLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from ..core.oscilloscope import Probe, ScopeCapture, TraceView, measure_trace

_CH_COLORS = ("#2a9c80", "#d57a2e")
_HORIZONTAL_DIVISIONS = 10
_VERTICAL_DIVISIONS = 8


def _time_label(time_us: float) -> str:
    if abs(time_us) >= 1_000_000:
        return f"{time_us / 1_000_000:.4g} s"
    if abs(time_us) >= 1000:
        return f"{time_us / 1000:.4g} ms"
    return f"{time_us:.4g} µs"


class ScopePlot(QWidget):
    """@brief Draw timestamped samples with a timebase, voltage graticule and visible gaps."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(400, 220)
        self.setAccessibleName("Oscilloscope trace")
        self.trace = TraceView(0, None, ((), ()), 0)
        self.time_div = 100_000
        self.volts_div = 1
        self._zero_div = 1
        self.logic = False

    def display(self, trace: TraceView) -> None:
        """@brief Present one immutable trace window."""
        self.trace = trace
        self.update()

    def _channel_path(self, points, rect: QRectF, channel: int) -> QPainterPath:
        path = QPainterPath()
        width = self.time_div * _HORIZONTAL_DIVISIONS
        x = lambda time_us: rect.left() + (time_us - self.trace.start_us) * rect.width() / width
        y = lambda volts: rect.bottom() - (volts / self.volts_div + self._zero_div) * rect.height() / _VERTICAL_DIVISIONS
        previous_y = None
        for time_us, volts in points:
            at_x = max(rect.left(), x(time_us))
            if previous_y is not None:
                path.lineTo(at_x, previous_y)
            if volts is None:
                previous_y = None
                continue
            at_y = (rect.bottom() - rect.height() * (.17 + channel * .43 + .24 * (volts >= 2))
                    if self.logic else y(volts))
            if previous_y is None:
                path.moveTo(at_x, at_y)
            else:
                path.lineTo(at_x, at_y)
            previous_y = at_y
        if previous_y is not None and self.trace.now_us is not None:
            path.lineTo(x(self.trace.now_us), previous_y)
        return path

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        area = QRectF(self.rect()).adjusted(46, 9, -12, -32)
        text = palette.color(QPalette.ColorRole.Text)
        grid = QColor(text)
        grid.setAlpha(50)
        painter.fillRect(area, palette.color(QPalette.ColorRole.Base))
        for index in range(_VERTICAL_DIVISIONS + 1):
            y = area.bottom() - area.height() * index / _VERTICAL_DIVISIONS
            painter.setPen(text)
            if not self.logic:
                painter.drawText(QRectF(0, y - 9, 41, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                                 f"{(index - self._zero_div) * self.volts_div:g} V")
            painter.setPen(QPen(text if index == self._zero_div else grid, 0))
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
        for index in range(_HORIZONTAL_DIVISIONS + 1):
            x = area.left() + area.width() * index / _HORIZONTAL_DIVISIONS
            painter.setPen(grid)
            painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
        painter.setPen(text)
        painter.drawText(QRectF(area.left(), area.bottom() + 4, area.width(), 22),
                         Qt.AlignmentFlag.AlignLeft, _time_label(self.trace.start_us))
        painter.drawText(QRectF(area.left(), area.bottom() + 4, area.width(), 22),
                         Qt.AlignmentFlag.AlignRight,
                         _time_label(self.trace.start_us + self.time_div * _HORIZONTAL_DIVISIONS))
        painter.setClipRect(area)
        for channel, (points, color) in enumerate(zip(self.trace.channels, _CH_COLORS)):
            painter.setPen(QPen(QColor(color), 2))
            painter.drawPath(self._channel_path(points, area, channel))


class Oscilloscope(QDialog):
    """@brief Present two independent probes over a host-injected simulation transport.

    `configuration_requested` emits a revision and the probe descriptor slots. A host
    feeds matching runtime replies back through `ingest` while the tool is visible.
    """

    configuration_requested = Signal(int, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("oscilloscope")
        self.setWindowTitle("Oscilloscope")
        work_area = self.screen().availableGeometry()
        self.resize(min(790, work_area.width() - 24), min(470, work_area.height() - 40))
        self.capture = ScopeCapture()
        self._revision = 0
        self._active = False
        self._state = "unloaded"
        self._target = None
        self._error = ""

        scale = QGridLayout()
        self._probes = (None, None)
        self.wiring = [QLabel("Unwired"), QLabel("Unwired")]
        for row, wiring in enumerate(self.wiring):
            label = QLabel(f"CH {row + 1}", self)
            label.setStyleSheet(f"color: {_CH_COLORS[row]}; font-weight: bold")
            scale.addWidget(label, row, 0)
            scale.addWidget(wiring, row, 1)
        scale.setColumnStretch(1, 1)
        self.timebase = QComboBox(self)
        self.timebase.setAccessibleName("Time per division")
        for value in (100, 500, 1000, 5000, 10000, 50000, 100000, 250000, 500000, 1_000_000, 2_000_000):
            self.timebase.addItem(_time_label(value) + "/div", value)
        self.timebase.setCurrentIndex(self.timebase.findData(100_000))
        self.voltage = QComboBox(self)
        self.voltage.setAccessibleName("Voltage per division")
        for value in (.1, .2, .5, 1, 2, 5, 10):
            self.voltage.addItem(f"{value:g} V/div", value)
        self.voltage.setCurrentIndex(self.voltage.findData(1))
        self.display_mode = QComboBox(self)
        self.display_mode.setAccessibleName("Acquisition display mode")
        self.display_mode.addItems(["Voltage", "Logic (2 V threshold)"])
        self.display_mode.currentIndexChanged.connect(self._scale_changed)
        scale.addWidget(self.display_mode, 2, 2, 1, 2)
        scale.addWidget(self.timebase, 0, 2)
        scale.addWidget(self.voltage, 1, 2)
        self.hold = QPushButton("Hold", self)
        self.hold.setCheckable(True)
        self.hold.setMinimumWidth(self.hold.fontMetrics().horizontalAdvance("Resume") + 28)
        self.hold.toggled.connect(self._toggle_hold)
        clear = QPushButton("Clear", self)
        clear.clicked.connect(self._clear)
        export = QPushButton("Export CSV…", self)
        export.clicked.connect(self._export)
        scale.addWidget(self.hold, 0, 3)
        scale.addWidget(clear, 1, 3)
        scale.addWidget(export, 2, 1, Qt.AlignmentFlag.AlignLeft)

        self.plot = ScopePlot(self)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        self.help = QLabel(self)
        self.help.setWordWrap(True)
        self.help.setObjectName("muted")
        self.help.setText("Wire CH1 and CH2 on the schematic. Gaps indicate floating or unresolved voltages.")
        self.timebase.currentIndexChanged.connect(self._scale_changed)
        self.voltage.currentIndexChanged.connect(self._scale_changed)
        layout = QVBoxLayout(self)
        layout.addLayout(scale)
        layout.addWidget(self.plot, 1)
        layout.addWidget(self.status)
        layout.addWidget(self.help)

    def set_wiring(self, probes: tuple[Probe | None, Probe | None], *, label: str, bench: bool) -> None:
        """@brief Apply the actual schematic endpoint bindings for the selected scope."""
        self.setWindowTitle(label + " | Oscilloscope" if label != "Oscilloscope" else label)
        if bench and self._target != "bench":
            self.timebase.setCurrentIndex(self.timebase.findData(500))
        self._probes = probes
        for wiring, probe in zip(self.wiring, probes):
            wiring.setText("Wired" if probe else "Unwired")
        self._configure()

    def set_runtime(self, state: str, *, available: bool) -> None:
        """@brief Refresh lifecycle status and rearm once a new runtime session is ready."""
        self._state = state
        if available != self._active:
            self._active = available
            self._configure()
        self._update_status()

    def _configure(self) -> None:
        self._revision += 1
        self._error = ""
        self.capture.configure(self._revision, self._probes)
        self.hold.setChecked(False)
        self._refresh()
        if self._active:
            self.configuration_requested.emit(self._revision, [probe.command() if probe else None for probe in self._probes])

    def ingest(self, reply: dict) -> None:
        """@brief Add actual emulator samples while the plot is visible."""
        if self.capture.ingest(reply):
            if self._target != reply.get("target"):
                self._target = reply.get("target")
                self.help.setText("Floating or unresolved voltages appear as gaps." if self._target == "bench" else
                                  "Terminal samples follow the engine's time slices. Short pulses may be missed.")
            if not self.hold.isChecked():
                self._refresh()

    def show_request_error(self, reply: dict) -> None:
        """@brief Display the current probe rejection without affecting firmware execution."""
        if reply.get("revision") == self._revision:
            self._error = reply.get("message", "Probe unavailable.")
            self._update_status()

    def _clear(self) -> None:
        self.capture.clear()
        self._refresh()

    def _export(self) -> None:
        trace = self.plot.trace
        if not any(trace.channels):
            QMessageBox.information(self, "Export oscilloscope trace", "Acquire a trace before exporting.")
            return
        filename, _ = QFileDialog.getSaveFileName(self, "Export oscilloscope trace", "oscilloscope.csv", "CSV (*.csv)")
        if not filename:
            return
        try:
            with Path(filename).open("w", encoding="utf-8", newline="") as target:
                rows = csv.writer(target)
                rows.writerow(("channel", "time_us", "voltage_v"))
                rows.writerows((number, timestamp, voltage) for number, channel in enumerate(trace.channels, 1)
                               for timestamp, voltage in channel)
        except OSError as error:
            QMessageBox.warning(self, "Export oscilloscope trace", str(error))

    def _scale_changed(self) -> None:
        self.plot.time_div = self.timebase.currentData()
        self.plot.volts_div = self.voltage.currentData()
        self.plot.logic = self.display_mode.currentIndex() == 1
        self.voltage.setEnabled(not self.plot.logic)
        if self.hold.isChecked():
            self.plot.update()
        else:
            self._refresh()

    def _toggle_hold(self, held: bool) -> None:
        self.timebase.setEnabled(not held)
        self.hold.setText("Resume" if held else "Hold")
        if not held:
            self._refresh()
        else:
            self._update_status()

    def _refresh(self) -> None:
        self.plot.display(self.capture.view(self.plot.time_div * _HORIZONTAL_DIVISIONS))
        self._update_status()

    def _update_status(self) -> None:
        view = self.plot.trace
        if not self._active:
            if self._state == "independent controllers":
                message = "The oscilloscope uses one run clock. Run a single controller or a boardless bench."
            else:
                message = "Starting simulation…" if self._state == "loading" else "Press Run to acquire a trace."
        elif self._error:
            message = self._error
        elif not any(self._probes):
            message = "Wire a signal to CH1 or CH2 of the scope on the schematic."
        else:
            mode = "Held" if self.hold.isChecked() else self._state.capitalize()
            readouts = []
            for index, (samples, probe) in enumerate(zip(view.channels, self._probes), 1):
                if probe:
                    volts = samples[-1][1] if samples else None
                    vpp, frequency, edges = measure_trace(samples)
                    readout = f"CH {index} {volts:.4g} V, {vpp:.4g} Vpp" if volts is not None else f"CH {index} —"
                    if frequency is not None:
                        readout += f", {frequency:.4g} Hz"
                    if edges:
                        readout += f", {edges} rising edges"
                    readouts.append(readout)
            message = " · ".join([mode, *readouts])
            if view.dropped:
                message += f" · {view.dropped} terminal samples dropped"
        self.status.setText(message)

    def hideEvent(self, event):
        if self._active:
            self._active = False
            self._revision += 1
            self.configuration_requested.emit(self._revision, [])
        super().hideEvent(event)
