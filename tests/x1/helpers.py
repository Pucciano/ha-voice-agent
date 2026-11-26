"""Shared helpers for the X1 OMNI tooling tests."""

import pathlib
import socket
import sys
import threading
import time

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


class FakeStream:
    """A scripted serial stream for the login handshake tests.

    ``reads`` is a list of byte chunks returned one per read() call (empty
    bytes once exhausted); ``writes`` records everything written back.
    """

    def __init__(self, reads):
        self._reads = list(reads)
        self.writes = []

    def read(self):
        if self._reads:
            return self._reads.pop(0)
        return b""

    def write(self, data):
        self.writes.append(data)
        return len(data)


class FakePort:
    """A fake pyserial ListPortInfo with the attributes we read."""

    def __init__(self, device, vid, pid):
        self.device = device
        self.vid = vid
        self.pid = pid


def serve_once(payload):
    """Serve payload to one client on 127.0.0.1, then close; return the port."""

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]

    def handle():
        conn, _ = server.accept()
        with conn:
            conn.sendall(payload)
        server.close()

    thread = threading.Thread(target=handle, daemon=True)
    thread.start()
    return port, thread


def serve_silent(hold=0.5):
    """Accept one client and send nothing for hold seconds; return the port."""

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]

    def handle():
        conn, _ = server.accept()
        time.sleep(hold)
        conn.close()
        server.close()

    thread = threading.Thread(target=handle, daemon=True)
    thread.start()
    return port, thread
