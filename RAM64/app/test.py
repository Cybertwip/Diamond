"""Test the packaged worker over loopback without opening the USB fleet."""
import json
from pathlib import Path
import selectors
import socket
import subprocess
import struct
import queue
import sys
import threading

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "samples"))
import solver
import app_nodes
import inference
import ram64


def check_worker(pool):
    nodes = pool.snapshot()
    assert len(nodes) == 1 and nodes[0].transport == "app"
    assert nodes[0].get(0, 4) == bytes(16)
    memory = ram64.Memory(nodes)
    data = b"word" * (ram64.CHUNK + 2)
    memory.write(4, data)
    assert memory.read(4, len(data)//4) == data
    values, counts = ram64.solve(nodes, "matmul", [1, 2, 3, 4], [5, 6, 7, 8], 2, 2, 2)
    assert list(values) == [19, 22, 43, 50] and sum(counts.values()) == 1
    center = solver.Solver(pool)
    assert center.state()["nodes"][0]["ram"] == 64*1024*1024
    client, server = socket.socketpair()
    with client, server:
        client.settimeout(5)
        task = threading.Thread(target=inference.handle, args=(server, center))
        task.start()
        client.sendall(inference.REQUEST.pack(inference.MAGIC, ram64.OPS.index("add"), 1, 2, 0))
        def header(size):
            raw = inference.read_exact(client, inference.RESPONSE.size)
            assert inference.RESPONSE.unpack(raw) == (inference.MAGIC, 1, size)
        header(0)
        client.sendall(ram64.encode([1, 2, 3, 4]))
        header(2)
        assert list(ram64.decode(inference.read_exact(client, 8))) == [4, 6]
        task.join(3)
        assert center.inference_jobs == 1


def test_lan(link, completed, ready):
    try:
        assert link.subprotocol == "power-ram64.v1"
        link.send("Power Intelligence RAM64/1")
        assert link.recv(timeout=4) == "RAM64/1"
        assert ready.wait(5)
        for op, k, result in ((4, 2, [19,22,43,50]),(5,0,[6,8,10,12]),(6,0,[5,12,21,32])):
            link.send(struct.pack("<6I8f",0x314c3652,op,op,2,2,k,*range(1,9)))
            assert link.recv(timeout=4)==struct.pack("<2I4f",0x314c3652,op,*result)
        # No GET, storage or access to the manual pairing mailbox.
        link.send(ram64.pack(9,"get",(0,0,0,0,1,0),b""))
        from websockets.exceptions import ConnectionClosedOK
        try:
            link.recv(timeout=4)
            raise AssertionError("LAN worker accepted a mailbox command")
        except ConnectionClosedOK:
            pass
    except Exception as error:
        completed.put(error)
        return
    completed.put(True)


def main():
    from websockets.sync.server import serve
    checks = queue.Queue()
    joined = threading.Event()
    pool = app_nodes.CombinedFleet(ram64.Fleet())
    with app_nodes.listen(pool, "127.0.0.1", 0) as (port, code), serve(
            lambda conn: test_lan(conn,checks,joined), "127.0.0.1", 0, subprotocols=["power-ram64.v1"]) as lan:
        threading.Thread(target=lan.serve_forever,daemon=True).start()
        with subprocess.Popen(["node", HERE/"smoke.mjs"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as child:
            try:
                config = {"address": f"ws://127.0.0.1:{port}", "code": code, "lan": lan.socket.getsockname()[1]}
                print(json.dumps(config), file=child.stdin, flush=True)
                with selectors.DefaultSelector() as ready:
                    ready.register(child.stdout, selectors.EVENT_READ)
                    assert ready.select(25) and child.stdout.readline().strip() == "lan"
                    joined.set()
                    result=checks.get(timeout=8)
                    if result is not True:
                        raise result
                    assert ready.select(25) and child.stdout.readline().strip() == "joined"
                check_worker(pool)
                output, _ = child.communicate("done\n", timeout=20)
                assert child.returncode == 0
                print(output.strip())
            finally:
                if child.poll() is None:
                    child.kill()


if __name__ == "__main__":
    main()
