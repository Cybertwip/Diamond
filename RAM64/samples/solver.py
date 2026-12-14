#!/usr/bin/env python3
"""Local RAM64 matrix solver and device monitor. Standard library only."""
import argparse
from contextlib import ExitStack
from collections import deque
import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import math
from pathlib import Path
import signal
import sys
import threading
import time
import webbrowser

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/"host"))
from ram64 import Fleet, MATH, DIM, solve
import inference

DEFAULT = dict(op="matmul",m=384,k=128,n=128)


def matrix(value):
    if not isinstance(value,list) or not 1 <= len(value) <= 4096:
        raise ValueError("Expected a non-empty matrix")
    if not isinstance(value[0],list) or not 1 <= len(value[0]) <= DIM:
        raise ValueError("Expected 1–512 columns")
    width = len(value[0])
    if any(not isinstance(row,list) or len(row) != width for row in value):
        raise ValueError("Rows must have equal lengths")
    if not all(type(x) in (float,int) and abs(x) <= 1e12 for row in value for x in row):
        raise ValueError("Use finite numbers up to 1e12")
    return len(value), width, [x for row in value for x in row]


def problem(body):
    if not isinstance(body,dict) or body.get("op") not in MATH:
        raise ValueError("Unknown operation")
    op = body["op"]
    if "left" in body:
        m, width, a = matrix(body["left"])
        b, k, n = [], 0, width
        if op in ("matmul","mul","add"):
            h, w, b = matrix(body.get("right"))
            if op == "matmul":
                if width != h:
                    raise ValueError("A columns must equal B rows")
                k, n = width,w
            elif (m,width) != (h,w):
                raise ValueError("Both shapes must match")
        return op,a,b,m,n,k
    m,n,k = body.get("m"),body.get("n"),body.get("k") if op=="matmul" else 0
    if (any(type(x) != int for x in (m,n,k)) or not 1 <= m <= 4096 or
            not 1 <= n <= DIM or not (int(op=="matmul") <= k <= DIM)):
        raise ValueError("Use 1–4096 rows and 1–512 columns or inner values")
    # Reproducible inputs. Repeats time the same problem.
    # A small bank of waves provides a structured matrix for the preview.
    def waves(rows, phase):
        return [math.sin((i+1)*freq/rows + bias) for i in range(rows)
                for freq,bias in phase]
    def basis(width, scale, seed):
        return [(scale*(1+i%7), (i*i*seed)%math.tau) for i in range(width)]
    a = waves(m,basis(k or n,2.3,1.7))
    b = []
    if k:
        b = [math.cos(j*freq/n + bias) for freq,bias in basis(k,4.8,0.8) for j in range(n)]
    elif op in ("mul","add"):
        b = waves(m,basis(n,4.5,1.3))
    return op,a,b,m,n,k


class Solver:
    def __init__(self,fleet):
        self.fleet = fleet
        self.lock = threading.Lock()
        self.compute = threading.Lock()
        self.cancel = threading.Event()
        self.history = deque(maxlen=12)
        self.running = False
        self.error = ""
        self.progress = [0,0]
        self.answer = None
        self.thread = None
        self.counter = 0
        self.ports = {}
        self.inference_busy = False
        self.inference_jobs = 0
        self.inference_last = None

    def state(self):
        nodes = self.fleet.snapshot()
        with self.lock:
            records = [node.stats() for node in nodes]
            for record in records:
                if record["transport"] in ("serial","app"):
                    # Keep numbers stable across unplug/replug on the same port.
                    ports = self.ports.setdefault(record["board"], {})
                    slot = ports.setdefault(record["key"], len(ports)+1)
                    record["slot"] = slot
                    if record["board"] == 1 or slot > 1:
                        record["name"] += f" · {slot}"
            records.sort(key=lambda r: (r["board"], r.get("slot",0)))
            return dict(nodes=records, mode=self.fleet.mode, running=self.running,
                        progress=self.progress, history=list(self.history), error=self.error,
                        unavailable=len(self.fleet.notes), operations=MATH, recent=self.fleet.recent,
                        inference=dict(jobs=self.inference_jobs, active=self.inference_busy, last=self.inference_last))

    def start(self,body):
        if not isinstance(body,dict) or type(body.get("repeat",False)) is not bool:
            raise ValueError("Expected a calculation with a boolean repeat option")
        with self.lock:
            if self.running or self.inference_busy:
                raise ValueError("A job is already running")
            if not self.fleet.snapshot():
                raise ValueError("No workers online")
            self.progress = [0,0]
            self.error = ""
            self.running = True
            self.cancel.clear()
            self.thread = threading.Thread(target=self._run,args=(body,),daemon=True)
            self.thread.start()

    def _run(self, body):
        try:
            args = problem(body)
            op,_,_,m,n,k = args
            def update(done,total,key):
                with self.lock:
                    self.progress = [done,total]
            while not self.cancel.is_set():
                # Release the fleet between repeats so inference can use the gap.
                with self.compute:
                    nodes = self.fleet.snapshot()
                    begin = time.monotonic()
                    answer,counts = solve(nodes,*args,progress=update,cancelled=self.cancel.is_set)
                    elapsed = time.monotonic()-begin
                if not all(map(math.isfinite,answer)):
                    raise ValueError("Non-finite output. Try smaller values.")
                shape = f"{m} × {k} × {n}" if k else f"{m} × {n}"
                rate = m*n*(2*k if k else 1)/elapsed/1e6
                with self.lock:
                    self.counter += 1
                    self.answer = (answer,m,n)
                    self.history.appendleft(dict(id=self.counter,op=op,shape=shape,rows=m,cols=n,
                        duration=round(elapsed*1000,2),rate=round(rate,2),
                        unit="MFLOP/s" if k else "M elem/s",tiles=sum(counts.values()),
                        counts=counts, first=answer[0], timestamp=time.strftime("%H:%M:%S")))
                if not body.get("repeat") or self.cancel.wait(.18):
                    break
        except InterruptedError:
            pass
        except (ValueError,RuntimeError,OSError,OverflowError) as e:
            with self.lock:
                self.error = str(e)
        finally:
            with self.lock:
                self.running = False

    def result(self,download):
        with self.lock:
            if not self.answer:
                raise ValueError("No result yet")
            data,m,n = self.answer
            idx = self.counter
        if download:
            out = io.StringIO()
            csv.writer(out).writerows(data[i*n:(i+1)*n] for i in range(m))
            return out.getvalue().encode()
        h,w = min(40,m),min(90,n)
        return dict(id=idx,rows=m,cols=n,minimum=min(data),maximum=max(data),
                    values=[[data[(i*m//h)*n+j*n//w] for j in range(w)] for i in range(h)])


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def respond(self,data,mime="application/json",code=200):
        if not isinstance(data,bytes):
            data = json.dumps(data,allow_nan=False).encode()
        self.send_response(code)
        self.send_header("Content-Type",mime)
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        try:
            if self.path in ("/","/ui.css","/ui.js"):
                name,kind = {"/":("index.html","text/html"),"/ui.js":("ui.js","text/javascript"),
                             "/ui.css":("ui.css","text/css")}[self.path]
                return self.respond((HERE/name).read_bytes(),kind+"; charset=utf-8")
            if self.path == "/state":
                return self.respond(self.server.solver.state())
            if self.path == "/result":
                return self.respond(self.server.solver.result(False))
            if self.path == "/matrix.csv":
                return self.respond(self.server.solver.result(True),"text/csv")
            self.send_error(404)
        except ValueError as e:
            self.respond(dict(error=str(e)),code=404)
        except (BrokenPipeError,ConnectionResetError):
            pass

    def do_POST(self):
        base = f"127.0.0.1:{self.server.server_port}"
        if (self.headers.get("Host") != base or self.headers.get("Origin", "http://"+base) != "http://"+base
                or self.headers.get_content_type() != "application/json"):
            return self.send_error(403)
        try:
            length = int(self.headers.get("Content-Length","0"))
            if not 0 < length <= 2**20:
                raise ValueError("Expected a JSON request up to 1 MiB")
            body = json.loads(self.rfile.read(length))
            if self.path == "/run":
                self.server.solver.start(body)
            elif self.path == "/stop":
                self.server.solver.cancel.set()
            else:
                return self.send_error(404)
            self.respond({"ok":True})
        except (ValueError,RecursionError) as e:
            self.respond({"error":str(e)},code=400)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo",action="store_true",help="launch the three real ARM images in QEMU")
    mode.add_argument("--native",action="store_true",help="run three native workers")
    parser.add_argument("--port",action="append",default=[],help="dedicated RAM64 serial port or glob")
    parser.add_argument("--http",type=int,default=8764)
    parser.add_argument("--apps",metavar="BIND_ADDRESS",help="Allow paired RAM64 app workers")
    parser.add_argument("--app-port",type=int,default=8766)
    parser.add_argument("--cert",help="Certificate chain for app connections")
    parser.add_argument("--key",help="Private key for app connections")
    parser.add_argument("--open",action="store_true")
    opts = parser.parse_args()
    kind = "qemu" if opts.demo else "native" if opts.native else "usb"
    with ExitStack() as stack:
        path = None
        if kind == "usb" and sys.platform in ("darwin","linux"):
            try:
                path = stack.enter_context(inference.usb_owner())
            except BlockingIOError:
                parser.error("RAM64 USB is busy. Use the running compute center or retry shortly.")
        fleet = stack.enter_context(Fleet(kind,opts.port))
        if kind != "usb" and not fleet.snapshot():
            parser.error(f"Start failed. Build RAM64 first. {fleet.notes}")
        if opts.apps:
            import app_nodes
            fleet = app_nodes.CombinedFleet(fleet)
            try:
                port, code = stack.enter_context(app_nodes.listen(
                    fleet,opts.apps,opts.app_port,opts.cert,opts.key))
            except ImportError:
                parser.error("App workers require the websockets Python package (15 or newer)")
            except (ValueError,OSError) as e:
                parser.error(str(e))
            print(f"RAM64 apps · {'wss' if opts.cert else 'ws'}://{opts.apps}:{port} · Pairing code {code}",flush=True)
        with ThreadingHTTPServer(("127.0.0.1",opts.http),Handler) as server:
            solver = server.solver = Solver(fleet)
            if path:
                stack.enter_context(inference.listen(path, solver))
            if kind != "usb":
                solver.start(DEFAULT)
            url = f"http://127.0.0.1:{server.server_port}/"
            print(f"RAM64 · {kind} · {url}",flush=True)
            if opts.open:
                webbrowser.open(url)
            signal.signal(signal.SIGTERM,lambda *_:sys.exit())
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                solver.cancel.set()
                if solver.thread:
                    solver.thread.join()

if __name__ == "__main__":
    main()
