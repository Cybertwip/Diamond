"""Optional application peers sharing the existing RAM64 binary protocol."""
from contextlib import contextmanager
import itertools
import json
import secrets
import ssl
import threading

from ram64 import Node, HEADER, CHUNK


class WebLink:
    def __init__(self, connection, closed):
        self.ws = connection
        self.closed = closed
        self.buffer = b""

    def write(self, data):
        try:
            self.ws.send(bytes(data))
        except self.closed as exc:
            raise OSError("App disconnected") from exc
        return len(data)

    def read(self, size):
        if not self.buffer:
            try:
                frame = self.ws.recv(timeout=2)
            except self.closed as exc:
                raise OSError("App disconnected") from exc
            if not isinstance(frame, bytes) or len(frame) < HEADER.size:
                raise OSError("Expected a binary frame")
            count = HEADER.unpack_from(frame)[9]
            if count > CHUNK or len(frame) != HEADER.size+count*4:
                raise OSError("Invalid app frame length")
            self.buffer = frame
        data, self.buffer = self.buffer[:size], self.buffer[size:]
        return data

    def close(self):
        self.ws.close()


class CombinedFleet:
    """Keep app connections independent of serial discovery and its sweeper."""
    def __init__(self, fleet):
        self.local = fleet
        self.apps = {}
        self.lock = threading.Lock()
        self.serial = itertools.count(1)

    def __getattr__(self, name):
        return getattr(self.local, name)

    def snapshot(self):
        with self.lock:
            peers = [n for n in self.apps.values() if not n.error]
        return self.local.snapshot()+peers

    def public_stats(self, recipient):
        # No device paths, prompts, matrix values, or host history on the wire.
        return json.dumps([dict(board=n.board, ram=n.words*4, solved=n.solved,
                                self=n is recipient, active=bool(n.busy),
                                load=n.stats()["load"], rate=round(n.rate, 2),
                                flop=n.unit=="MFLOP/s") for n in self.snapshot()])


@contextmanager
def listen(fleet, host, port, cert=None, key=None, code=None):
    from websockets.sync.server import serve
    from websockets.exceptions import ConnectionClosed

    tls = None
    if cert and key:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert, key)
    elif host not in ("127.0.0.1", "::1", "localhost") or cert or key:
        raise ValueError("Outside loopback use --cert and --key for a trusted TLS certificate")
    code = code or secrets.token_urlsafe(18)
    shutdown = threading.Event()

    def accept(ws):
        try:
            supplied = ws.recv(timeout=5)
            if not isinstance(supplied, str) or not secrets.compare_digest(code.encode(), supplied.encode()):
                ws.close(1008, "Pairing failed")
                return
            link = WebLink(ws, ConnectionClosed)
            name = "app-"+str(next(fleet.serial))
            node = Node(name, link, "app")
            with fleet.lock:
                fleet.apps[name] = node
            try:
                while not shutdown.wait(1) and not node.error:
                    # Don't interrupt a sequence of command/reply pairs.
                    if node.lock.acquire(False):
                        try:
                            node.request("hello")
                        finally:
                            node.lock.release()
                    ws.send(fleet.public_stats(node))
            finally:
                with fleet.lock:
                    fleet.apps.pop(name, None)
                node.close()
        except (ConnectionClosed, OSError, ValueError):
            return

    with serve(accept, host, port, ssl=tls, max_size=HEADER.size+4*CHUNK,
               compression=None, close_timeout=1) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.socket.getsockname()[1], code
        finally:
            shutdown.set()
            server.shutdown()
            thread.join(timeout=3)
