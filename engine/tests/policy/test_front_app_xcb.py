"""P-04: the X11 reader of `skydive run` (front_app.XcbApi) through the real
libxcb, against a small fake X server on loopback TCP that answers only
InternAtom and GetProperty. This checks the ctypes declarations and the
reply handling; it is not a real X server or window manager. Skipped where
libxcb cannot be loaded."""

import contextlib
import ctypes
import ctypes.util
import os
import socket
import struct
import threading

import pytest

from skydive.policy import front_app as fa

ROOT = 0x100
ACTIVE = 0x2A0000B
GONE = 0x2A0000F  # a window that no longer exists: BadWindow


def _libxcb() -> str | None:
    for name in (ctypes.util.find_library("xcb"), *fa.XcbApi.LIBS, "/opt/homebrew/lib/libxcb.1.dylib"):
        if not name:
            continue
        try:
            ctypes.CDLL(name)
            return name
        except OSError:
            continue
    return None


LIB = _libxcb()
pytestmark = pytest.mark.skipif(LIB is None, reason="libxcb is not installed here")


def tcp_display() -> socket.socket:
    """A loopback socket on an X display's port (6000 + N), free right now."""
    for port in range(6100, 6400):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", port))
            return s
        except OSError:
            s.close()
    pytest.skip("no free X display port on loopback")


def pad(b: bytes) -> bytes:
    return b + b"\0" * (-len(b) % 4)


class FakeX:
    """Little-endian clients only (every host this runs on)."""

    def __init__(self, props, atoms=("_NET_ACTIVE_WINDOW", "_NET_WM_PID")):
        self.props = props  # (window, atom name or number) -> (type, format, bytes)
        self.atoms = {name: 300 + i for i, name in enumerate(atoms)}
        self.windows = {ROOT} | {w for w, _ in props}
        self.sock = tcp_display()
        self.sock.listen(4)
        self.requests: list[int] = []
        threading.Thread(target=self._serve, daemon=True).start()

    @property
    def port(self) -> int:
        return self.sock.getsockname()[1]

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    @staticmethod
    def _read(conn, n):
        buf = b""
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                raise EOFError
            buf += chunk
        return buf

    def _setup(self) -> bytes:
        vendor = pad(b"fake")
        fmt = struct.pack("<BBB5x", 24, 32, 32)
        screen = struct.pack(
            "<IIIIIHHHHHHIBBBB", ROOT, 0x20, 0xFFFFFF, 0, 0, 1280, 720, 340, 190, 1, 1, 0x21, 0, 0, 24, 0
        )
        body = struct.pack("<IIIIHHBBBBBBBB4x", 1, 0x200000, 0x1FFFFF, 256, 4, 0xFFFF, 1, 1, 0, 0, 32, 32, 8, 255)
        body += vendor + fmt + screen
        return struct.pack("<BBHHH", 1, 0, 11, 0, len(body) // 4) + body

    def _client(self, conn):
        with conn, contextlib.suppress(EOFError, OSError):
            head = self._read(conn, 12)
            assert head[0:1] == b"l"
            n_name, n_data = struct.unpack("<HH", head[6:10])
            self._read(conn, (n_name + 3) // 4 * 4 + (n_data + 3) // 4 * 4)
            conn.sendall(self._setup())
            seq = 0
            while True:
                req = self._read(conn, 4)
                op, length = req[0], struct.unpack("<H", req[2:4])[0]
                body = self._read(conn, length * 4 - 4)
                seq = (seq + 1) & 0xFFFF
                self.requests.append(op)
                if op == 16:  # InternAtom
                    n = struct.unpack("<H", body[0:2])[0]
                    atom = self.atoms.get(body[4 : 4 + n].decode(), 0)
                    conn.sendall(struct.pack("<BxHII20x", 1, seq, 0, atom))
                elif op == 20:  # GetProperty
                    window, prop, kind, _offset, words = struct.unpack("<IIIII", body[:20])
                    if window not in self.windows:
                        conn.sendall(struct.pack("<BBHIHB21x", 0, 3, seq, window, 0, 20))  # BadWindow
                        continue
                    names = {v: k for k, v in self.atoms.items()}
                    typ, fmt, value = self.props.get((window, names.get(prop, prop)), (0, 0, b""))
                    if typ != kind and typ:
                        conn.sendall(struct.pack("<BBHIIII12x", 1, fmt, seq, 0, typ, len(value), 0))
                        continue
                    value = value[: words * 4]
                    units = len(value) // (fmt // 8) if fmt else 0
                    data = pad(value)
                    conn.sendall(struct.pack("<BBHIIII12x", 1, fmt, seq, len(data) // 4, typ, 0, units) + data)
                else:
                    conn.sendall(struct.pack("<BBHIHB21x", 0, 1, seq, 0, 0, op))  # BadRequest

    def close(self):
        self.sock.close()


@pytest.fixture
def xserver(monkeypatch):
    monkeypatch.setenv("XAUTHORITY", os.devnull)  # no cookie to send
    servers = []

    def start(props, **kw):
        s = FakeX(props, **kw)
        servers.append(s)
        return s

    yield start
    for s in servers:
        s.close()


def api(server):
    # TCP display N is port 6000 + N.
    return fa.XcbApi(f"127.0.0.1:{server.port - 6000}", library=LIB)


def card32(v: int) -> bytes:
    return struct.pack("<I", v)


def test_reads_the_active_window_its_pid_and_wm_class(xserver, tmp_path):
    pid = 4242
    server = xserver(
        {
            (ROOT, "_NET_ACTIVE_WINDOW"): (fa.XcbApi.WINDOW, 32, card32(ACTIVE)),
            (ACTIVE, "_NET_WM_PID"): (fa.XcbApi.CARDINAL, 32, card32(pid)),
            (ACTIVE, fa.XcbApi.WM_CLASS): (fa.XcbApi.STRING, 8, b"gedit\0Gedit\0"),
        }
    )
    x = api(server)
    try:
        assert x.active_window() == ACTIVE
        assert x.wm_pid(ACTIVE) == pid
        assert x.wm_class(ACTIVE) == b"gedit\0Gedit\0"
    finally:
        x.close()
    assert server.requests.count(16) == 2 and server.requests.count(20) == 3, server.requests
    (tmp_path / str(pid)).mkdir()
    (tmp_path / str(pid) / "comm").write_text("gedit\n")
    front = fa.x11_front_app(api(server), str(tmp_path))
    assert front == fa.FrontApp("linux", ("gedit", "gedit", "Gedit"))


def test_no_active_window_no_window_manager_or_a_gone_window_is_empty(xserver):
    # No window manager: _NET_ACTIVE_WINDOW does not exist (only_if_exists gives atom 0).
    x = api(xserver({}, atoms=()))
    try:
        assert x.active_window() is None
    finally:
        x.close()
    # The window manager says none is active.
    x = api(xserver({(ROOT, "_NET_ACTIVE_WINDOW"): (fa.XcbApi.WINDOW, 32, card32(0))}))
    try:
        assert x.active_window() is None
    finally:
        x.close()
    # The active window went away between the two requests: BadWindow comes
    # back with the reply, not through a process-wide error handler.
    server = xserver({(ROOT, "_NET_ACTIVE_WINDOW"): (fa.XcbApi.WINDOW, 32, card32(GONE))})
    server.windows.discard(GONE)
    assert fa.x11_front_app(api(server)) is None


def test_a_property_of_another_type_is_not_read(xserver):
    server = xserver(
        {
            (ROOT, "_NET_ACTIVE_WINDOW"): (fa.XcbApi.WINDOW, 32, card32(ACTIVE)),
            (ACTIVE, "_NET_WM_PID"): (fa.XcbApi.STRING, 8, b"4242"),
            (ACTIVE, fa.XcbApi.WM_CLASS): (fa.XcbApi.CARDINAL, 32, card32(1)),
        }
    )
    x = api(server)
    try:
        assert x.wm_pid(ACTIVE) is None and x.wm_class(ACTIVE) == b""
    finally:
        x.close()


def test_no_x_server_is_an_error_the_gate_turns_into_no_app():
    with tcp_display() as s:
        free = s.getsockname()[1]
    with pytest.raises(OSError, match="cannot connect"):
        fa.XcbApi(f"127.0.0.1:{free - 6000}", library=LIB)
