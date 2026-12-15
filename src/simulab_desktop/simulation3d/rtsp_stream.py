"""@brief Send a simulated camera's JPEG frames over local RTSP and RTP."""

from dataclasses import dataclass
from email.utils import formatdate
from hashlib import sha256
from ipaddress import IPv4Address, ip_address
from re import fullmatch
from secrets import randbelow, token_hex
from select import select
import socket
from socketserver import BaseRequestHandler, ThreadingTCPServer
from struct import pack, unpack_from
from threading import Event, Lock, Thread
from time import monotonic, time
from urllib.parse import urlsplit


_MAX_JPEG = 2 * 1024 * 1024
_MAX_REQUEST = 16 * 1024
_MAX_BODY = 4 * 1024
_MAX_CLIENTS = 8
_RTP_PAYLOAD = 26
_RTP_CLOCK = 90_000
_RTP_FRAGMENT = 1_380
_TRACK = "trackID=0"
_PUBLIC = "OPTIONS, DESCRIBE, SETUP, PLAY, PAUSE, GET_PARAMETER, TEARDOWN"
_STATUS = {200: "OK", 400: "Bad Request", 404: "Not Found", 405: "Method Not Allowed",
           454: "Session Not Found", 455: "Method Not Valid in This State", 461: "Unsupported Transport"}

# RTP/JPEG carries the quantization tables and scan, and reconstructs the standard
# Huffman tables (RFC 2435). Reject optimized/custom Huffman JPEGs before publishing.
_HUFFMAN = {
    0x00: "9fb04cb1a8076318f33f273ffef967a9ea7291ecf3adeca79f643dfd300de425",
    0x10: "f27ce9b718f91cd426885e6ce4a37d0ba4900db219f719eef29ecc1f7f4fd5f0",
    0x01: "af48d4f608dfb682fd19ee479c66dad5342dfbed5b1d1807b95393162a8715d1",
    0x11: "8cf60aa835f8474bb590e73332bee9c246bec9ce1e368aa725674c096f3efd2c",
}


def preferred_lan_address() -> str:
    """@brief Return the preferred local IPv4 address without sending external traffic.

    @return The local IPv4 selected by the routing table, or loopback when offline.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
            # The TEST-NET destination is only used for the OS source-address lookup.
            route.connect(("192.0.2.1", 9))
            address = ip_address(route.getsockname()[0])
            if not address.is_unspecified and not address.is_loopback and not address.is_link_local:
                return str(address)
    except OSError:
        pass
    return "127.0.0.1"


@dataclass(frozen=True, slots=True)
class _JpegFrame:
    width: int
    height: int
    image_type: int
    tables: bytes
    scan: bytes


def _jpeg_frame(data: bytes) -> _JpegFrame:
    if not isinstance(data, bytes) or not 10 <= len(data) <= _MAX_JPEG or data[:2] != b"\xff\xd8":
        raise ValueError("The stream requires a bounded baseline JPEG frame.")
    tables, huffman = {}, set()
    width = height = 0
    image_type = None
    offset = 2
    while offset + 4 <= len(data):
        marker, size = data[offset + 1], int.from_bytes(data[offset + 2:offset + 4], "big")
        end = offset + 2 + size
        if data[offset] != 0xFF or size < 2 or end > len(data):
            break
        part = data[offset + 4:end]
        if marker == 0xDB:
            if not part or len(part) % 65:
                break
            for start in range(0, len(part), 65):
                tables[part[start]] = part[start + 1:start + 65]
        elif marker == 0xC4:
            while len(part) >= 17:
                count = 17 + sum(part[1:17])
                if count > len(part) or sha256(part[:count]).hexdigest() != _HUFFMAN.get(part[0]):
                    raise ValueError("Camera JPEGs must use standard Huffman tables.")
                huffman.add(part[0])
                part = part[count:]
            if part:
                break
        elif marker == 0xC0:
            if len(part) != 15 or part[0] != 8 or part[5:7] != b"\x03\x01" or part[8:] != b"\x00\x02\x11\x01\x03\x11\x01":
                break
            height, width = unpack_from("!HH", part, 1)
            image_type = {0x21: 0, 0x22: 1}.get(part[7])
        elif marker == 0xDA:
            if (image_type is not None and 8 <= width <= 2040 and 8 <= height <= 2040
                    and width % 8 == height % 8 == 0 and huffman == _HUFFMAN.keys() and tables.keys() == {0, 1}
                    and part == b"\x03\x01\x00\x02\x11\x03\x11\x00\x3f\x00"
                    and data.endswith(b"\xff\xd9") and end < len(data) - 2):
                return _JpegFrame(width, height, image_type, tables[0] + tables[1], data[end:-2])
            break
        elif marker in {0xC2, 0xDD}:
            break
        offset = end
    raise ValueError("Use baseline 4:2:2 or 4:2:0 JPEG with dimensions divisible by eight.")


class _RtspServer(ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")

    def __init__(self, address, path, fps):
        self.path, self.fps = path, fps
        self.latest = None
        self.stopping = Event()
        self._clients = set()
        self._client_lock = Lock()
        super().__init__(address, _RtspClient)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def verify_request(self, request, client_address):
        with self._client_lock:
            if self.stopping.is_set() or len(self._clients) >= _MAX_CLIENTS:
                return False
            self._clients.add(request)
            return True

    def close_request(self, request):
        with self._client_lock:
            self._clients.discard(request)
        super().close_request(request)

    def stop(self):
        self.stopping.set()
        self.shutdown()
        with self._client_lock:
            for request in self._clients:
                try:
                    request.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        self.server_close()


@dataclass(slots=True)
class _Transport:
    response: str
    control: socket.socket
    peer: str
    ports: tuple[int, int] | None = None
    udp: tuple[socket.socket, socket.socket] | None = None
    channels: tuple[int, int] = (0, 1)

    def send(self, data: bytes, *, rtcp: bool = False) -> None:
        index = int(rtcp)
        if self.udp is not None and self.ports is not None:
            self.udp[index].sendto(data, (self.peer, self.ports[index]))
        else:
            self.control.sendall(pack("!BBH", 0x24, self.channels[index], len(data)) + data)

    def close(self) -> None:
        if self.udp is not None:
            for channel in self.udp:
                channel.close()


def _transport(header: str, control: socket.socket, peer: str) -> _Transport | None:
    for candidate in header.lower().split(","):
        kind, *parameters = (value.strip() for value in candidate.split(";"))
        if "multicast" in parameters or any(value.startswith("destination=") for value in parameters):
            continue
        if kind == "rtp/avp/tcp":
            channels = next((part[12:] for part in parameters if part.startswith("interleaved=")), "0-1")
            match = fullmatch(r"([0-9]{1,3})-([0-9]{1,3})", channels)
            if match and 0 <= int(match[1]) < int(match[2]) <= 255:
                rtp, rtcp = int(match[1]), int(match[2])
                reply = f"RTP/AVP/TCP;unicast;interleaved={rtp}-{rtcp}"
                return _Transport(reply, control, peer, channels=(rtp, rtcp))
        if kind in {"rtp/avp", "rtp/avp/udp"}:
            ports = next((part[12:] for part in parameters if part.startswith("client_port=")), "")
            match = fullmatch(r"([0-9]{1,5})-([0-9]{1,5})", ports)
            if match and 1024 <= int(match[1]) < int(match[2]) <= 65535:
                client_rtp, client_rtcp = int(match[1]), int(match[2])
                local_host = control.getsockname()[0]
                for _ in range(16):
                    server_rtp = 20_000 + 2 * randbelow(20_000)
                    rtp, rtcp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    try:
                        rtp.bind((local_host, server_rtp))
                        rtcp.bind((local_host, server_rtp + 1))
                        rtp.settimeout(1.)
                        rtcp.settimeout(1.)
                    except OSError:
                        rtp.close()
                        rtcp.close()
                        continue
                    reply = (f"RTP/AVP;unicast;client_port={client_rtp}-{client_rtcp};"
                             f"server_port={server_rtp}-{server_rtp + 1};source={local_host}")
                    return _Transport(reply, control, peer, (client_rtp, client_rtcp), (rtp, rtcp))
    return None


class _RtspClient(BaseRequestHandler):
    def setup(self):
        self.request.settimeout(1.)
        self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._buffer = bytearray()
        self._delivery = None
        self._session = token_hex(8)
        self._sequence = randbelow(65536)
        self._timestamp = randbelow(1 << 32)
        self._ssrc = randbelow(1 << 32)
        self._sent_packets = self._sent_bytes = 0
        self._playing = self._done = False
        self._next_frame = self._next_report = 0.
        host, port = self.request.getsockname()
        self._base = f"rtsp://{host}:{port}/{self.server.path}/"

    def handle(self):
        last_activity = monotonic()
        try:
            while not self._done and not self.server.stopping.is_set():
                now = monotonic()
                wait = max(0., min(.10, self._next_frame - now)) if self._playing else .10
                if select([self.request], [], [], wait)[0]:
                    data = self.request.recv(4096)
                    if not data:
                        return
                    self._buffer.extend(data)
                    self._process_requests()
                    last_activity = monotonic()
                elif monotonic() - last_activity > (120. if self._playing else 20.):
                    return
                if self._playing and not self._done and monotonic() >= self._next_frame:
                    self._send_frame()
        except (OSError, ValueError):
            return

    def finish(self):
        if self._delivery is not None:
            self._delivery.close()

    def _process_requests(self):
        while self._buffer and not self._done:
            if self._buffer[0] == 0x24:
                if len(self._buffer) < 4:
                    return
                boundary = 4 + int.from_bytes(self._buffer[2:4], "big")
                if len(self._buffer) < boundary:
                    return
                del self._buffer[:boundary]
                continue
            boundary = self._buffer.find(b"\r\n\r\n")
            if boundary > _MAX_REQUEST or (boundary == -1 and len(self._buffer) > _MAX_REQUEST):
                raise ValueError("RTSP headers are too large.")
            if boundary == -1:
                return
            first, *lines = self._buffer[:boundary].decode("ascii").split("\r\n")
            method, uri, protocol = first.split()
            headers = {}
            for line in lines:
                key, value = line.split(":", 1)
                key = key.strip().lower()
                if not fullmatch(r"[a-z0-9-]+", key) or key in headers:
                    raise ValueError("Invalid RTSP header.")
                headers[key] = value.strip()
            length = headers.get("content-length", "0")
            if not fullmatch(r"[0-9]{1,5}", length) or int(length) > _MAX_BODY:
                raise ValueError("Invalid RTSP content length.")
            length = boundary + 4 + int(length)
            if len(self._buffer) < length:
                return
            del self._buffer[:length]
            sequence = headers.get("cseq", "")
            if not fullmatch(r"[0-9]{1,10}", sequence) or protocol != "RTSP/1.0":
                self._reply("0", 400)
                self._done = True
                return
            self._request(method, uri, sequence, headers)

    def _reply(self, sequence, status=200, headers=(), body=b""):
        lines = [f"RTSP/1.0 {status} {_STATUS[status]}", f"CSeq: {sequence}", f"Date: {formatdate(usegmt=True)}"]
        lines.extend(headers)
        if body:
            lines.append(f"Content-Length: {len(body)}")
        self.request.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii") + body)

    def _request(self, method, uri, sequence, headers):
        if method == "OPTIONS":
            self._reply(sequence, headers=(f"Public: {_PUBLIC}",))
            return
        base_path = f"/{self.server.path}"
        path = urlsplit(uri).path.rstrip("/")
        if path not in {base_path, f"{base_path}/{_TRACK}"}:
            self._reply(sequence, 404)
            return
        if method == "DESCRIBE":
            ip = self.request.getsockname()[0]
            sdp = (f"v=0\r\no=- 0 0 IN IP4 {ip}\r\ns=SimuLab gate surveillance\r\nc=IN IP4 0.0.0.0\r\n"
                   f"t=0 0\r\na=control:*\r\nm=video 0 RTP/AVP {_RTP_PAYLOAD}\r\n"
                   f"a=rtpmap:{_RTP_PAYLOAD} JPEG/{_RTP_CLOCK}\r\n"
                   f"a=framerate:{self.server.fps}\r\na=control:{_TRACK}\r\n")
            self._reply(sequence, headers=("Content-Type: application/sdp", f"Content-Base: {self._base}"),
                        body=sdp.encode("ascii"))
            return
        if method == "SETUP":
            if self._delivery is not None:
                self._reply(sequence, 455)
                return
            self._delivery = _transport(headers.get("transport", ""), self.request, self.client_address[0])
            if self._delivery is None:
                self._reply(sequence, 461)
            else:
                self._reply(sequence, headers=(f"Session: {self._session};timeout=60",
                                               f"Transport: {self._delivery.response};ssrc={self._ssrc:08X}"))
            return
        if method == "GET_PARAMETER" and "session" not in headers:
            self._reply(sequence)
            return
        if method not in {"PLAY", "PAUSE", "GET_PARAMETER", "TEARDOWN"}:
            self._reply(sequence, 405, (f"Allow: {_PUBLIC}",))
            return
        if self._delivery is None or headers.get("session", "").split(";", 1)[0].strip() != self._session:
            self._reply(sequence, 454)
            return
        session = f"Session: {self._session}"
        if method == "PLAY":
            self._reply(sequence, headers=(session, "Range: npt=0.000-",
                                           f"RTP-Info: url={self._base}{_TRACK};seq={self._sequence};rtptime={self._timestamp}"))
            self._playing = True
            self._next_frame = monotonic()
        else:
            self._reply(sequence, headers=(session,))
            if method == "PAUSE":
                self._playing = False
            elif method == "TEARDOWN":
                self._done = True

    def _send_frame(self):
        now = monotonic()
        self._next_frame = now + 1. / self.server.fps
        frame = self.server.latest
        if frame is None:
            return
        offset = 0
        while offset < len(frame.scan):
            quantizer = pack("!BBH", 0, 0, len(frame.tables)) + frame.tables if offset == 0 else b""
            block = frame.scan[offset:offset + _RTP_FRAGMENT - len(quantizer)]
            header = pack("!I4B", offset, frame.image_type, 255, frame.width // 8, frame.height // 8)
            offset += len(block)
            payload = header + quantizer + block
            marker = 0x80 if offset == len(frame.scan) else 0
            rtp = pack("!BBHII", 0x80, marker | _RTP_PAYLOAD, self._sequence, self._timestamp, self._ssrc)
            self._delivery.send(rtp + payload)
            self._sequence = (self._sequence + 1) & 0xFFFF
            self._sent_packets = (self._sent_packets + 1) & 0xFFFFFFFF
            self._sent_bytes = (self._sent_bytes + len(payload)) & 0xFFFFFFFF
        if now >= self._next_report:
            self._sender_report()
            self._next_report = now + 5.
        self._timestamp = (self._timestamp + round(_RTP_CLOCK / self.server.fps)) & 0xFFFFFFFF

    def _sender_report(self):
        ntp = time() + 2_208_988_800
        seconds = int(ntp)
        fraction = int((ntp - seconds) * (1 << 32))
        report = pack("!BBH6I", 0x80, 200, 6, self._ssrc, seconds & 0xFFFFFFFF, fraction,
                      self._timestamp, self._sent_packets, self._sent_bytes)
        name = b"simulab-camera"
        source = pack("!IBB", self._ssrc, 1, len(name)) + name + b"\x00"
        source += b"\x00" * (-len(source) % 4)
        self._delivery.send(report + pack("!BBH", 0x81, 202, len(source) // 4) + source, rtcp=True)


class RtspStream:
    """@brief Host one independently rendered camera feed for local RTSP clients.

    @param host Specific IPv4 to listen on. Defaults to the preferred local interface.
    @param port TCP port. Use zero to let the operating system pick an available port.
    @param path A single URL path segment naming the camera.
    @param fps Rate at which clients receive the most recently published frame.
    """

    def __init__(self, host: str | None = None, port: int = 8554, path: str = "gate", fps: int = 10):
        self.host = str(IPv4Address(host)) if host is not None else preferred_lan_address()
        if not fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}", path):
            raise ValueError("Use a single camera path containing letters, digits, underscores, or hyphens.")
        if type(port) is not int or not 0 <= port <= 65535 or type(fps) is not int or not 1 <= fps <= 60:
            raise ValueError("Use a valid TCP port and camera frame rate between 1 and 60.")
        self.port, self.path, self.fps = port, path, fps
        self._bound_port = port
        self._server = None
        self._thread = None
        self._lock = Lock()

    @property
    def url(self) -> str:
        """@brief Return the camera URI for VLC and other RTSP clients."""
        host = preferred_lan_address() if self.host == "0.0.0.0" else self.host
        return f"rtsp://{host}:{self._bound_port}/{self.path}"

    @property
    def local_url(self) -> str:
        """@brief Return the URI a client on this computer can use."""
        host = "127.0.0.1" if self.host == "0.0.0.0" else self.host
        return f"rtsp://{host}:{self._bound_port}/{self.path}"

    @property
    def is_running(self) -> bool:
        """@brief Report whether the server owns a listening socket."""
        return self._server is not None

    def start(self) -> None:
        """@brief Start the listener, raising OSError if the address is unavailable."""
        with self._lock:
            if self._server is None:
                server = _RtspServer((self.host, self.port), self.path, self.fps)
                thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .05},
                                name="SimuLab RTSP", daemon=True)
                try:
                    thread.start()
                except BaseException:
                    server.server_close()
                    raise
                self._bound_port = server.server_address[1]
                self._server, self._thread = server, thread

    def publish(self, jpeg: bytes) -> bool:
        """@brief Replace the current frame with a standard baseline color JPEG.

        @param jpeg Encoded camera image with standard Huffman tables and 8-pixel-aligned dimensions.
        @return Whether a server was running and accepted the frame.
        """
        server = self._server
        if server is None or server.stopping.is_set():
            return False
        server.latest = _jpeg_frame(jpeg)
        return not server.stopping.is_set()

    def stop(self) -> None:
        """@brief Stop accepting clients, disconnect players, and release the listening port."""
        with self._lock:
            if self._server is not None:
                self._server.stop()
                self._thread.join()
                self._server = self._thread = None
