"""@brief Test the simulated camera's real RTSP listener and JPEG delivery."""

import socket
from struct import unpack
from urllib.parse import urlsplit

import pytest
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage, QImageWriter

from simulab_desktop.simulation3d.rtsp_stream import RtspStream


def _camera_jpeg():
    image = QImage(160, 96, QImage.Format.Format_RGB888)
    image.fill(0xff23c946)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QImageWriter(buffer, b"jpeg")
    writer.setQuality(80)
    assert writer.write(image)
    return bytes(buffer.data())


def _request(sock, response, method, uri, seq, *headers):
    request = (f"{method} {uri} RTSP/1.0", f"CSeq: {seq}", *headers)
    sock.sendall(("\r\n".join(request) + "\r\n\r\n").encode("ascii"))
    status = int(response.readline().split()[1])
    metadata = {}
    while (line := response.readline()) != b"\r\n":
        assert line, "RTSP response ended before its headers were complete"
        key, _, value = line.decode("ascii").partition(":")
        metadata[key] = value.strip()
    return status, metadata, response.read(int(metadata.get("Content-Length", 0)))


def test_rtsp_advertises_track_delivers_a_real_rtp_jpeg_packet_and_releases_port():
    stream = RtspStream(host="127.0.0.1", port=0, path="camera")
    assert not stream.publish(b"not an image")
    stream.start()
    port = urlsplit(stream.url).port
    try:
        with pytest.raises(ValueError, match="JPEG"):
            stream.publish(b"not an image")
        assert stream.publish(_camera_jpeg())
        with socket.create_connection(("127.0.0.1", port), timeout=3.) as client, client.makefile("rb") as response:
            status, _, _ = _request(client, response, "DESCRIBE", f"rtsp://127.0.0.1:{port}/other", 1)
            assert status == 404
            status, headers, sdp = _request(client, response, "DESCRIBE", stream.url, 2)
            assert status == 200 and b"a=rtpmap:26 JPEG/90000" in sdp
            track = headers["Content-Base"] + "trackID=0"
            status, _, _ = _request(client, response, "SETUP", track, 3, "Transport: RTP/AVP;multicast")
            assert status == 461
            status, headers, _ = _request(client, response, "SETUP", track, 4,
                                          "Transport: RTP/AVP/TCP;unicast;interleaved=0-1")
            assert status == 200
            session = headers["Session"].split(";", 1)[0]
            status, _, _ = _request(client, response, "PLAY", stream.url, 5, f"Session: {session}")
            assert status == 200
            prefix, channel, packet_size = unpack("!BBH", response.read(4))
            packet = response.read(packet_size)
            assert prefix == 0x24 and channel == 0 and packet[1] & 0x7F == 26
            assert packet[12:20] == bytes((0, 0, 0, 0, 1, 255, 20, 12))
            assert packet[20:24] == b"\x00\x00\x00\x80"
    finally:
        stream.stop()
    assert not stream.is_running
    restarted = RtspStream(host="127.0.0.1", port=port)
    try:
        restarted.start()
        assert restarted.is_running
    finally:
        restarted.stop()


def test_rtsp_udp_uses_the_negotiated_client_ports_and_sends_rtcp():
    stream = RtspStream(host="127.0.0.1", port=0)
    stream.start()
    try:
        stream.publish(_camera_jpeg())
        port = urlsplit(stream.url).port
        with (socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as first,
              socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as second,
              socket.create_connection(("127.0.0.1", port), timeout=3.) as client,
              client.makefile("rb") as response):
            for receiver in (first, second):
                receiver.bind(("127.0.0.1", 0))
                receiver.settimeout(3.)
            rtp, rtcp = sorted((first, second), key=lambda receiver: receiver.getsockname()[1])
            client_ports = f"{rtp.getsockname()[1]}-{rtcp.getsockname()[1]}"
            status, headers, _ = _request(client, response, "SETUP", stream.url + "/trackID=0", 1,
                                          f"Transport: RTP/AVP;unicast;client_port={client_ports}")
            assert status == 200 and f"client_port={client_ports}" in headers["Transport"]
            session = headers["Session"].split(";", 1)[0]
            status, _, _ = _request(client, response, "PLAY", stream.url, 2, f"Session: {session}")
            assert status == 200
            assert rtp.recv(1500)[1] & 0x7F == 26
            assert rtcp.recv(1500)[1] == 200
    finally:
        stream.stop()
