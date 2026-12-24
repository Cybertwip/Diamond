"""Exercise the packaged RAM64 worker on loopback without a device or LAN."""
from pathlib import Path
import queue
import struct
import subprocess
import threading

from websockets.exceptions import ConnectionClosedOK
from websockets.sync.server import serve

HERE = Path(__file__).resolve().parent
MAGIC = 0x314C3652


def test_lan(link, results):
    try:
        assert link.request.path == "/ram64/v1?cpus=3&mib=64&hyper=1"
        assert link.subprotocol == "power-ram64.v1"
        link.send("Power Intelligence RAM64/1")
        assert link.recv(timeout=4) == "RAM64/1"
        link.send(struct.pack("<6I2f", MAGIC, 1, 5, 1, 1, 0, 1.25, 2))
        assert link.recv(timeout=4) == struct.pack("<2If", MAGIC, 1, 3.25)
        link.send("ping")
        assert link.recv(timeout=4) == "pong"
        for op, k, result in ((4, 2, [19,22,43,50]),(5,0,[6,8,10,12]),(6,0,[5,12,21,32])):
            link.send(struct.pack("<6I8f", MAGIC, op, op, 2, 2, k, *range(1,9)))
            assert link.recv(timeout=4) == struct.pack("<2I4f", MAGIC, op, *result)
        # Five rows split into slices of 1, 2 and 2. Check the result order.
        link.send(struct.pack("<6I10f", MAGIC, 7, 5, 5, 1, 0, *range(10)))
        assert link.recv(timeout=4) == struct.pack("<2I5f", MAGIC, 7, 5, 7, 9, 11, 13)
        # R6L2 uses the previous result and right operand without resending them.
        magic = 0x324C3652
        link.send(struct.pack("<6I2f", magic, 8, 5, 1, 1, 0, 1, 2))
        assert link.recv(timeout=4) == struct.pack("<3If", magic, 8, 7, 3)
        link.send(struct.pack("<6I", magic, 9, 5, 1 + (3 << 16), 1 + (2 << 16), 0))
        assert link.recv(timeout=4) == struct.pack("<3If", magic, 9, 7, 5)
        # Mailbox requests and non-finite inputs must both close the socket.
        if results.empty():
            link.send(struct.pack("<6I2f", MAGIC, 8, 2, 1, 1, 0, 0, 0))
        else:
            link.send(struct.pack("<6I2f", MAGIC, 8, 5, 1, 1, 0, 0, float("nan")))
        try:
            link.recv(timeout=4)
            raise AssertionError("Invalid job accepted")
        except ConnectionClosedOK:
            pass
    except Exception as error:
        results.put(error)
        return
    results.put(True)


def main():
    subprocess.run(["node", HERE/"native_smoke.mjs"], check=True, timeout=15)
    results = queue.Queue()
    with serve(lambda conn: test_lan(conn, results), "127.0.0.1", 0,
               subprotocols=["power-ram64.v1"]) as lan:
        threading.Thread(target=lan.serve_forever,daemon=True).start()
        proc = subprocess.run(["node", HERE/"smoke.mjs", str(lan.socket.getsockname()[1])], timeout=25)
        for _ in range(2):
            result = results.get(timeout=4)
            if result is not True:
                raise result
        proc.check_returncode()


if __name__ == "__main__":
    main()
