"""@brief Verify that 3D control messages travel over real local streams."""

import pytest
from PySide6.QtNetwork import QHostAddress, QTcpServer
from serial import serial_for_url

from simulab_desktop.simulation3d.protocol import FrameDecoder, MAX_FRAME_BYTES, encode_frame
from simulab_desktop.ui.simulation3d_connections import SceneConnections
from simulab_desktop.ui.simulation3d_transport import SceneTransport


def test_stream_fragments_and_recovers_after_invalid_and_oversized_lines():
    decoder = FrameDecoder()
    frame = encode_frame("arm-1", {"joint1": 25})
    assert decoder.feed(frame[:7]) == []
    assert decoder.feed(frame[7:-1] + b"\r\n") == [("arm-1", {"joint1": 25})]
    assert decoder.feed(b"?" * MAX_FRAME_BYTES) == []
    assert decoder.feed(frame) == []
    assert decoder.feed(b'invalid utf-8 \xff\n' + frame + frame) == [("arm-1", {"joint1": 25})] * 2
    assert decoder.rejected == 2


@pytest.mark.parametrize("payload", [
    b'{"version":2,"object":"a","values":{"x":1}}\n',
    b'{"version":true,"object":"a","values":{"x":1}}\n',
    b'{"version":1,"object":"a","values":{"x":NaN}}\n',
    b'{"version":1,"object":"a","values":{"x":1e999}}\n',
    b'{"version":1,"object":"a","values":{"x":1,"x":2}}\n',
    b'{"version":1,"object":"a","values":{"x":true}}\n',
    b'{"version":1,"object":"a","values":{}}\n',
])
def test_version_and_value_validation(payload):
    decoder = FrameDecoder()
    assert decoder.feed(payload) == []
    assert decoder.rejected == 1


def test_caller_owned_connector_transmits_and_resets_partial_input(qtbot):
    transport = SceneTransport()
    sent, messages = [], []
    transport.received.connect(lambda object_id, controls: messages.append((object_id, controls)))
    transport.connect_connector(sent.append)
    transport.send("arm-1", {"joint1": 5})
    frame = encode_frame("arm-1", {"joint1": 5})
    assert sent == [frame]
    transport.feed_connector(frame[:-1])
    transport.close()
    transport.feed_connector(frame)
    transport.connect_connector(sent.append)
    try:
        transport.feed_connector(b"\n")
        assert messages == []
        transport.feed_connector(frame)
        assert messages == [("arm-1", {"joint1": 5})]
        with pytest.raises(ValueError, match="finite"):
            transport.send("arm-1", {"joint1": float("inf")})
    finally:
        transport.close()
    with pytest.raises(ConnectionError):
        transport.send("arm-1", {"joint1": 5})


def test_tcp_loopback_is_bidirectional(qtbot):
    server = QTcpServer()
    assert server.listen(QHostAddress(QHostAddress.SpecialAddress.LocalHost), 0)
    transport = SceneTransport()
    received = []
    transport.received.connect(lambda object_id, values: received.append((object_id, values)))
    try:
        transport.connect_tcp("127.0.0.1", server.serverPort())
        qtbot.waitUntil(lambda: transport.connected and server.hasPendingConnections(), timeout=3000)
        peer = server.nextPendingConnection()
        frame = encode_frame("robot-1", {"joint2": -18})
        transport.send("robot-1", {"joint2": -18})
        qtbot.waitUntil(lambda: peer.bytesAvailable() == len(frame), timeout=3000)
        assert bytes(peer.readAll()) == frame
        peer.write(frame[:10])
        peer.flush()
        peer.write(frame[10:])
        qtbot.waitUntil(lambda: received == [("robot-1", {"joint2": -18})], timeout=3000)
        peer.disconnectFromHost()
        qtbot.waitUntil(lambda: not transport.connected and transport.mode is None, timeout=3000)
    finally:
        transport.close()
        server.close()


def test_serial_uses_worker_and_delivers_loopback_values(qtbot):
    opened = []

    def serial_loopback(port, **options):
        assert port == "test-loop"
        device = serial_for_url("loop://", **options)
        opened.append(device)
        return device

    transport = SceneTransport(serial_factory=serial_loopback)
    received = []
    transport.received.connect(lambda object_id, values: received.append((object_id, values)))
    try:
        transport.connect_serial("test-loop", 115200)
        qtbot.waitUntil(lambda: transport.connected, timeout=3000)
        transport.send("car-2", {"left": 0.25})
        qtbot.waitUntil(lambda: received == [("car-2", {"left": 0.25})], timeout=3000)
    finally:
        transport.close()
    qtbot.waitUntil(lambda: opened and not opened[0].is_open, timeout=3000)


def _monitor_state(log, *, time=100, transmit=True):
    return {"log": log, "timeMicros": time, "connection": {"receive": True, "transmit": transmit}}


def test_connections_panel_baselines_the_active_monitor_and_checks_transmit(qtbot):
    transport = SceneTransport()
    sent, received = [], []
    transport.received.connect(lambda identifier, controls: received.append((identifier, controls)))
    panel = SceneConnections(transport, lambda monitor, text: sent.append((monitor, text)) is None)
    qtbot.addWidget(panel)
    panel.route.setCurrentIndex(panel.route.findData("connector"))
    assert not panel.connect_button.isEnabled()
    panel.set_monitors([{"id": "m1", "label": "Monitor 1"}, {"id": "m2", "label": "Monitor 2"}])
    old = encode_frame("arm", {"joint1": -40}).decode()
    frame = encode_frame("arm", {"joint1": 10}).decode()
    panel.ingest({"m1": _monitor_state(old, transmit=False), "m2": _monitor_state(old)})
    panel.connect_button.click()
    try:
        assert transport.connected and not panel.send_button.isEnabled()
        with pytest.raises(ConnectionError, match="transmit"):
            transport.send("arm", {"joint2": 30})
        panel.ingest({"m1": _monitor_state(old + frame[:12]), "m2": _monitor_state(old + frame)})
        assert received == []
        panel.ingest({"m1": _monitor_state(old + frame), "m2": _monitor_state(old + frame)})
        assert received == [("arm", {"joint1": 10})]
        with qtbot.waitSignal(panel.sendRequested):
            panel.send_button.click()
        transport.send("arm", {"joint1": 10})
        assert sent == [("m1", frame.removesuffix("\n"))]
        panel.set_monitors([{"id": "m2", "label": "Monitor 2"}])
        assert not transport.connected
        panel.ingest({"m2": _monitor_state(old + frame + frame)})
        assert received == [("arm", {"joint1": 10})]
    finally:
        transport.close()


def test_monitor_rollover_does_not_replay_history_or_join_across_a_reset(qtbot):
    transport = SceneTransport()
    panel = SceneConnections(transport, lambda _monitor, _text: True)
    qtbot.addWidget(panel)
    received = []
    transport.received.connect(lambda identifier, controls: received.append((identifier, controls)))
    panel.route.setCurrentIndex(panel.route.findData("connector"))
    panel.set_monitors([{"id": "m1", "label": "Monitor 1"}])
    full = "x" * 16_383 + "\n"
    frame = encode_frame("arm", {"joint1": 10}).decode()
    panel.ingest({"m1": _monitor_state(full)})
    panel.connect_button.click()
    try:
        full = (full + frame)[-16_384:]
        panel.ingest({"m1": _monitor_state(full, time=120)})
        assert received == [("arm", {"joint1": 10})]
        full = (full + frame[:20])[-16_384:]
        panel.ingest({"m1": _monitor_state(full, time=130)})
        panel.ingest({"m1": _monitor_state("", time=0)})
        panel.ingest({"m1": _monitor_state(frame[20:], time=20)})
        assert received == [("arm", {"joint1": 10})]
        panel.ingest({"m1": _monitor_state(frame[20:] + frame, time=30)})
        assert received == [("arm", {"joint1": 10})] * 2
    finally:
        transport.close()
