"""Test the packaged worker over loopback without opening the USB fleet."""
import json
from pathlib import Path
import selectors
import socket
import subprocess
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


def main():
    pool = app_nodes.CombinedFleet(ram64.Fleet())
    with app_nodes.listen(pool, "127.0.0.1", 0) as (port, code):
        with subprocess.Popen(["node", HERE/"smoke.mjs"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as child:
            try:
                config = {"address": f"ws://127.0.0.1:{port}", "code": code}
                print(json.dumps(config), file=child.stdin, flush=True)
                with selectors.DefaultSelector() as ready:
                    ready.register(child.stdout, selectors.EVENT_READ)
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
