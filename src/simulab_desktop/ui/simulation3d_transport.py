"""@brief Qt adapter for TCP, serial and in-app 3D control streams."""

from collections.abc import Callable, Mapping
from queue import Empty, Full, Queue
from threading import Event, Thread

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtNetwork import QAbstractSocket, QNetworkProxy, QTcpSocket
from serial import Serial

from ..simulation3d.protocol import FrameDecoder, MAX_FRAME_BYTES, encode_frame


_BUFFER_BYTES = MAX_FRAME_BYTES * 16
_SERIAL_READ_CHUNK = MAX_FRAME_BYTES
_CONNECT_TIMEOUT_MS = 8000


class _SerialWorker(Thread):
    """@brief Own one serial device and release it outside the Qt event loop."""

    def __init__(self, factory, port, baudrate, deliver):
        super().__init__(name="SimuLab 3D serial", daemon=True)
        self._factory = factory
        self._port = port
        self._baudrate = baudrate
        self._deliver = deliver
        self._stopping = Event()
        self._outgoing = Queue(maxsize=16)

    def close(self):
        self._stopping.set()

    def send(self, frame):
        try:
            self._outgoing.put_nowait(frame)
        except Full as error:
            raise OSError("The serial send queue is full.") from error

    def _notify(self, kind, value=None):
        try:
            self._deliver(self, kind, value)
        except RuntimeError:
            # The dialog can be destroyed before the worker finishes closing the port.
            self.close()

    def run(self):
        try:
            with self._factory(self._port, baudrate=self._baudrate, timeout=.05, write_timeout=.5) as port:
                if not self._stopping.is_set():
                    self._notify("connected")
                while not self._stopping.is_set():
                    try:
                        frame = self._outgoing.get_nowait()
                    except Empty:
                        frame = None
                    if frame is not None and port.write(frame) != len(frame):
                        raise OSError("The serial port accepted only part of the message.")
                    data = port.read(min(_SERIAL_READ_CHUNK, max(1, port.in_waiting)))
                    if data:
                        self._notify("data", data)
        except (OSError, ValueError) as error:
            if not self._stopping.is_set():
                self._notify("error", str(error))


class SceneTransport(QObject):
    """@brief Connect one 3D scene to an explicitly selected bidirectional stream.

    @param parent Optional Qt object that owns this adapter.
    @param serial_factory Serial device opener with the same interface as serial.Serial.
    """

    received = Signal(str, object)
    statusChanged = Signal(str)
    connectedChanged = Signal(bool)
    _serial_event = Signal(object, str, object)

    def __init__(self, parent=None, *, serial_factory=Serial):
        super().__init__(parent)
        self._serial_factory = serial_factory
        self._mode = None
        self._device = None
        self._connected = False
        self._decoder = FrameDecoder()
        self._serial_event.connect(self._on_serial_event, Qt.ConnectionType.QueuedConnection)
        self._connect_timer = QTimer(self)
        self._connect_timer.setSingleShot(True)
        self._connect_timer.timeout.connect(self._on_timeout)

    @property
    def mode(self) -> str | None:
        """@brief Return the active or pending route name."""
        return self._mode

    @property
    def connected(self) -> bool:
        """@brief Return whether the selected route can currently send data."""
        return self._connected

    def _set_connected(self, connected):
        if connected != self._connected:
            self._connected = connected
            self.connectedChanged.emit(connected)

    def connect_tcp(self, host: str, port: int) -> None:
        """@brief Connect asynchronously to an existing TCP endpoint over Wi-Fi or Ethernet.

        @param host Hostname or IP address entered by the user.
        @param port Remote TCP port from 1 to 65535.
        """
        host = host.strip()
        if not host or len(host) > 253 or any(char.isspace() or ord(char) < 32 for char in host):
            raise ValueError("Enter a host name or IP address.")
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Enter a TCP port from 1 to 65535.")
        self.close()
        socket = QTcpSocket(self)
        socket.setReadBufferSize(_BUFFER_BYTES)
        socket.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        socket.connected.connect(lambda: self._on_tcp_connected(socket))
        socket.readyRead.connect(lambda: self._on_tcp_read(socket))
        socket.disconnected.connect(lambda: self._on_tcp_closed(socket))
        socket.errorOccurred.connect(lambda _error: self._on_tcp_error(socket))
        self._mode, self._device = "tcp", socket
        self.statusChanged.emit(f"Connecting to {host}:{port}")
        self._connect_timer.start(_CONNECT_TIMEOUT_MS)
        socket.connectToHost(host, port)

    def connect_serial(self, port: str, baudrate: int) -> None:
        """@brief Open a local serial device asynchronously using 8 data bits, no parity and one stop bit.

        @param port Operating system port name, for example COM4 or /dev/ttyUSB0.
        @param baudrate Positive serial baud rate supported by the device.
        """
        port = port.strip()
        if not port or len(port) > 260 or any(ord(char) < 32 for char in port):
            raise ValueError("Enter a local serial port name.")
        if type(baudrate) is not int or not 1 <= baudrate <= 4_000_000:
            raise ValueError("Enter a serial baud rate from 1 to 4000000.")
        self.close()
        worker = _SerialWorker(self._serial_factory, port, baudrate, self._serial_event.emit)
        self._mode, self._device = "serial", worker
        self.destroyed.connect(worker.close)
        self.statusChanged.emit(f"Opening {port} at {baudrate} baud")
        worker.start()

    def connect_connector(self, send_bytes: Callable[[bytes], None]) -> None:
        """@brief Attach a caller-owned in-app byte connector.

        @param send_bytes Callback that delivers a complete frame to the other endpoint.
        """
        if not callable(send_bytes):
            raise ValueError("Select an in-app connector.")
        self.close()
        self._mode, self._device = "connector", send_bytes
        self._set_connected(True)
        self.statusChanged.emit("In-app connector connected")

    def feed_connector(self, data: bytes) -> None:
        """@brief Feed bytes from the in-app endpoint on the Qt event thread.

        @param data A partial or complete UTF-8 message from the connector.
        """
        if self._mode == "connector":
            self._receive(self._device, data)

    def reset_connector_input(self) -> None:
        """@brief Discard an unfinished frame after an in-app stream reset."""
        if self._mode == "connector":
            self._decoder = FrameDecoder()

    def send(self, object_id: str, values: Mapping[str, float]) -> None:
        """@brief Queue a control message on the active route.

        @param object_id Destination object's scene ID.
        @param values Numeric controls to transmit.
        @throws ConnectionError When the route is disconnected.
        @throws OSError When the active send buffer is full or writing fails.
        @throws ValueError When the frame does not match the version 1 protocol.
        """
        if not self.connected:
            raise ConnectionError("Connect a route before sending values.")
        frame = encode_frame(object_id, values)
        if self._mode == "connector":
            self._device(frame)
        elif self._mode == "serial":
            self._device.send(frame)
        elif self._device.bytesToWrite() + len(frame) > _BUFFER_BYTES:
            raise OSError("The TCP send queue is full.")
        elif self._device.write(frame) != len(frame):
            raise OSError("Could not queue the TCP message.")

    def close(self) -> None:
        """@brief Close the route and discard any partial control frame."""
        self._close("Disconnected")

    def _close(self, status):
        self._connect_timer.stop()
        mode, device = self._mode, self._device
        self._mode = self._device = None
        self._decoder = FrameDecoder()
        if mode == "tcp":
            device.abort()
            device.deleteLater()
        elif mode == "serial":
            self.destroyed.disconnect(device.close)
            device.close()
        self._set_connected(False)
        if mode is not None:
            self.statusChanged.emit(status)

    def _receive(self, device, data):
        for object_id, values in self._decoder.feed(data):
            if device is not self._device:
                break
            self.received.emit(object_id, values)

    def _on_tcp_connected(self, socket):
        if socket is self._device:
            self._connect_timer.stop()
            self._set_connected(True)
            self.statusChanged.emit(f"TCP connected to {socket.peerName()}:{socket.peerPort()}")

    def _on_tcp_read(self, socket):
        if socket is self._device:
            self._receive(socket, bytes(socket.readAll()))

    def _on_tcp_closed(self, socket):
        if socket is self._device:
            self._close("TCP connection closed")

    def _on_tcp_error(self, socket):
        if socket is self._device and socket.error() != QAbstractSocket.SocketError.RemoteHostClosedError:
            self._close(f"TCP connection failed: {socket.errorString()}")

    def _on_timeout(self):
        if self._mode == "tcp" and not self.connected:
            self._close("TCP connection timed out")

    def _on_serial_event(self, worker, kind, value):
        if worker is not self._device:
            return
        if kind == "connected":
            self._set_connected(True)
            self.statusChanged.emit("Serial port connected")
        elif kind == "data":
            self._receive(worker, bytes(value))
        elif kind == "error":
            self._close(f"Serial error: {value}")
