"""Local FP32 jobs from Power Intelligence, sharing the dashboard's USB fleet."""
from contextlib import contextmanager
import math
import os
from pathlib import Path
import socket
import stat
import struct
import threading
import time

from ram64 import CHUNK, DIM, OPS, decode, encode, solve

REQUEST = struct.Struct("<4s4I")
RESPONSE = struct.Struct("<4s2I")
MAGIC = b"R6I1"


def read_exact(link, size):
    data = bytearray()
    while len(data) < size:
        part = link.recv(size-len(data))
        if not part:
            raise OSError("incomplete inference request")
        data.extend(part)
    return data


def handle(link, solver):
    link.settimeout(.3)
    magic, op, m, n, k = REQUEST.unpack(read_exact(link, REQUEST.size))
    if magic != MAGIC or op not in (4, 5, 6) or not (1 <= m <= DIM and 1 <= n <= DIM):
        raise ValueError("invalid inference request")
    if (op == 4 and not 1 <= k <= DIM) or (op != 4 and k):
        raise ValueError("invalid inner dimension")
    a, b = m*(k or n), (k or m)*n
    if max(a, b, m*n) > CHUNK or m*n*k > 131072:
        raise ValueError("oversize inference block")
    with solver.lock:
        nodes = [node for node in solver.fleet.snapshot() if not node.error]
        if not nodes or not solver.compute.acquire(blocking=False):
            link.sendall(RESPONSE.pack(MAGIC, 0, 0))
            return
        solver.inference_busy = True
    try:
        # Read operands only after admission. Never accept storage, raw USB
        # commands, paths or model metadata from this socket.
        link.sendall(RESPONSE.pack(MAGIC, len(nodes), 0))
        data = decode(read_exact(link, 4*(a+b)))
        if not all(map(math.isfinite, data)):
            raise ValueError("non-finite operand")
        answer, counts = solve(nodes, OPS[op], data[:a], data[a:], m, n, k)
        if not all(map(math.isfinite, answer)):
            raise ValueError("non-finite result")
        link.sendall(RESPONSE.pack(MAGIC, len(counts), len(answer)) + encode(answer))
        with solver.lock:
            solver.inference_jobs += 1
            solver.inference_last = dict(op=OPS[op], workers=len(counts), tiles=sum(counts.values()))
    finally:
        with solver.lock:
            solver.inference_busy = False
            solver.compute.release()


@contextmanager
def usb_owner(root=None):
    """Coordinate native standalone callers with a single long-lived USB owner."""
    import fcntl
    root = Path.home()/".ram64" if root is None else root
    root.mkdir(mode=0o700, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("RAM64 requires a private ~/.ram64 directory (mode 0700)")
    fd = os.open(root/"usb.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+b") as lock:
        # A standalone native transaction can already be underway at startup.
        deadline = time.monotonic() + .5
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.02)
        yield root/"compute.sock"


@contextmanager
def listen(path, solver):
    stopped = threading.Event()
    with socket.socket(socket.AF_UNIX) as server:
        if path.is_socket():
            path.unlink()  # stale socket, usb_owner holds the exclusive lock
        server.bind(str(path))
        server.listen(4)
        server.settimeout(.2)

        def serve():
            while not stopped.is_set():
                try:
                    link, _ = server.accept()
                    with link:
                        handle(link, solver)
                except (OSError, RuntimeError, ValueError):
                    # Closing an incomplete response tells the client to
                    # recompute locally. Never log activation data.
                    continue

        thread = threading.Thread(target=serve, name="ram64-inference", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stopped.set()
            thread.join()
            path.unlink(missing_ok=True)
