"""Transport, resident FP32 buffers and a row-parallel inference executor."""
import array
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import glob
import importlib.util
import math
import os
from pathlib import Path
import plistlib
import re
import select
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "build/stage/ram64"
BOARDS = ("j36-ultra", "alcatel-pixi7", "joinet-j13")
NAMES = ("J36 Ultra", "Alcatel Pixi 7", "Joinet J13", "RAM64 app")
SOC = ("MT6592", "MSM8916", "ATM702x", "WebAssembly")
OPS = ("hello", "put", "get", "zero", "matmul", "add", "mul", "relu",
       "softmax", "rmsnorm", "silu", "layernorm", "gelu", "save", "load", "hyper_info", "hyper_trim")
MATH = OPS[4:13]
OPS += ("hyper_stats",) + tuple("hyper_" + op for op in MATH)
MAGIC, HEADER, CHUNK, DIM = 0x314d3652, struct.Struct("<11I"), 4096, 512
CPU1, CPU2 = 0x31555043, 0x32555043
PWR1 = 0x31525750
SMP_ERRORS = {
    0: "", 1: "unexpected boot memory layout", 2: "MMU or data cache enabled",
    3: "MP0 release slot busy", 4: "MP1 release slot busy",
    5: "MP0 coherency timeout", 6: "secondary vector readback failed",
    7: "MP1 power or coherency timeout", 8: "SCM boot address rejected",
    9: "legacy SCM boot address rejected", 10: "interrupt distributor unavailable",
    11: "secondary startup timed out",
}


def cpu_report(board, payload):
    _, cores, _, _, _, _, error, released, signalled, online, detail, last = struct.unpack(
        "<Q5I4B2I", payload)
    maximum = {1: 8, 2: 4}.get(board, 0)
    if (not maximum or not online & 1 or online.bit_count() != cores
            or (released | signalled | online | last) >= 1 << maximum
            or released & 1 or signalled & ~released or online & ~(released | 1)
            or last & ~online or (last and not last & 1)):
        raise OSError("invalid SMP startup report")
    return dict(version=2, maximum=maximum, error=SMP_ERRORS.get(error, "unknown startup error"),
                code=error, detail=detail, released=released, signalled=signalled,
                online=online, last=last, last_cores=last.bit_count())
SCRATCH = 3 * DIM * DIM  # first 3 MiB reserved for transient solver tiles
ERRORS = ("ok", "checksum", "opcode", "length", "bounds", "overlap", "shape", "storage",
          "Hyper Memory full", "Hyper Memory data error")


def encode(values):
    a = array.array("f", values)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def decode(data):
    a = array.array("f")
    a.frombytes(data)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tolist()


def pack(seq, op, args, data=b""):
    if len(data) % 4 or len(data) > 4*CHUNK:
        raise ValueError("invalid payload size")
    header = HEADER.pack(MAGIC, seq, OPS.index(op), *args, len(data)//4, 0)
    crc = zlib.crc32(data, zlib.crc32(header))
    return header[:-4] + struct.pack("<I", crc) + data


class Process:
    """One child per node. Deadlines bound partial frames and unplugged USB."""
    def __init__(self, command):
        self.directory = tempfile.TemporaryDirectory(prefix="ram64-")
        try:
            self.p = subprocess.Popen(command, cwd=self.directory.name, stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        except Exception:
            self.directory.cleanup()
            raise
        for pipe in (self.p.stdin, self.p.stdout):
            os.set_blocking(pipe.fileno(), False)

    def read(self, size):
        if not select.select([self.p.stdout], [], [], 5)[0]:
            raise TimeoutError("worker read timeout")
        return os.read(self.p.stdout.fileno(), size)

    def write(self, data):
        if not select.select([], [self.p.stdin], [], 5)[1]:
            raise TimeoutError("worker write timeout")
        return os.write(self.p.stdin.fileno(), data[:16384])

    def close(self):
        self.p.stdin.close()
        try:
            self.p.wait(timeout=.4)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
        self.p.stdout.close()
        self.directory.cleanup()


class Serial:
    def __init__(self, port):
        spec = importlib.util.spec_from_file_location("diamond_serial", ROOT/"tools/diamond-debug.py")
        transport = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(transport)
        self.stream = transport.serial_transport(port, io_timeout=5)
        if os.name != "posix":
            self.read, self.write = self.stream.__enter__()
        else:
            # The shared transport sets raw mode and restores the port on
            # close. A physical UART bridge also needs the UART0 baud rate.
            import termios
            try:
                self.read, self.write = self.stream.__enter__()
            except termios.error as exc:
                raise OSError("cannot open serial port") from exc
            try:
                fd = os.open(port,os.O_RDWR | os.O_NONBLOCK | os.O_NOCTTY)
                try:
                    settings = termios.tcgetattr(fd)
                    settings[4] = settings[5] = termios.B115200
                    termios.tcsetattr(fd,termios.TCSANOW,settings)
                    termios.tcflush(fd,termios.TCIFLUSH)
                finally:
                    os.close(fd)
            except (OSError,termios.error) as exc:
                self.close()
                raise OSError("cannot configure UART") from exc

    def close(self):
        self.stream.__exit__(None, None, None)


def simulator(board, kind="qemu"):
    folder = OUT / board
    if kind == "native":
        return Process([folder / "native"])
    image = folder / "worker.bin"
    if not image.exists() or not (OUT/"monitor.bin").exists():
        raise FileNotFoundError("Run RAM64/build.py first")
    return Process(["qemu-system-arm", "-M", "virt", "-m", "64M", "-cpu", "cortex-a15",
                    "-display", "none", "-monitor", "none", "-serial", "none",
                    "-semihosting-config", "enable=on,target=native",
                    "-device", f"loader,file={image},addr=0x40410000,force-raw=on",
                    "-device", f"loader,file={OUT}/monitor.bin,addr=0x40400000,force-raw=on,cpu-num=0"])


class Node:
    def __init__(self, key, link, transport):
        self.key, self.link, self.transport = key, link, transport
        self.lock = threading.RLock()
        self.seq = self.solved = self.busy = self.rate = self.active_bytes = 0
        self.unit, self.error = "MFLOP/s", ""
        self.activity = deque(maxlen=256)
        try:
            self.cores = 1
            self.power = None
            self.smp = None
            storage = self.request("hello", k=CPU2 if transport != "app" else 0)
            if transport != "app" and self.smp is None and self.board in (1, 2):
                storage = self.request("hello", k=CPU1)
            self.storage, = struct.unpack("<Q", storage)
            valid = (self.board == 4 and self.words == 64*262144 and not self.storage
                     if transport == "app" else self.board in (1, 2, 3))
            if not valid or not SCRATCH <= self.words <= 0x3fffffff:
                raise OSError("unrecognized RAM64 worker")
        except Exception:
            self.close()
            raise

    def close(self):
        with self.lock:
            self.link.close()

    def _read(self, size):
        data = bytearray()
        while len(data) < size:
            part = self.link.read(size-len(data))
            if not part:
                raise OSError("disconnected")
            data.extend(part)
        return bytes(data)

    def request(self, op, a=0, b=0, out=0, m=0, n=0, k=0, data=b""):
        with self.lock:
            self.seq = (self.seq + 1) & 0xffffffff
            if op == "hello" and k == CPU2 and self.transport == "serial":
                a = PWR1
            packet = memoryview(pack(self.seq, op, (a,b,out,m,n,k), data))
            while packet:
                sent = self.link.write(packet)
                if not sent:
                    raise OSError("short write")
                packet = packet[sent:]
            head = self._read(HEADER.size)
            magic, seq, code, status, words, board, solved, chunk, dim, count, crc = HEADER.unpack(head)
            if ((magic,seq,code,chunk,dim) != (MAGIC,self.seq,OPS.index(op),CHUNK,DIM)
                    or count > CHUNK):
                raise OSError("unexpected frame")
            payload = self._read(count*4)
            if crc != zlib.crc32(payload, zlib.crc32(head[:-4] + bytes(4))):
                raise OSError("invalid reply checksum")
            if status:
                raise ValueError(ERRORS[status] if status < len(ERRORS) else "worker error")
            no_input = None
            if op == "hello" and k == CPU2 and a == PWR1 and board == 1 and count == 11:
                no_input, = struct.unpack_from("<I", payload, 40)
                payload, count = payload[:40], 10
            if op == "hello" and k == CPU2 and count == 10:
                self.smp = cpu_report(board, payload)
                count = 7 if board == 1 else 3
            if op == "hello" and k in (CPU1, CPU2) and count == 7 and board == 1:
                self.power = dict(zip(("checks","errors","skipped","restored"),struct.unpack_from("<4I",payload,12)))
                if no_input is not None:
                    self.power["no_input"] = no_input
                    self.power["watchdog_off"] = (self.power["skipped"] - no_input) & 0xffffffff
                count = 3
            if op == "hello" and k in (CPU1, CPU2) and count == 3:
                cores, = struct.unpack_from("<I",payload,8)
                if not 1 <= cores <= (8 if board == 1 else 4):
                    raise OSError("invalid CPU count")
                self.cores = cores
                if k == CPU1 and self.smp is None:
                    self.smp = dict(version=1, maximum=8 if board == 1 else 4)
                payload, count = payload[:8], 2
            expected = {"hello": 2, "get": n, "hyper_info": 12, "hyper_stats": 8}.get(op, 0)
            if count != expected:
                raise OSError("short response")
            if hasattr(self,"board") and (self.board,self.words) != (board,words):
                raise OSError("worker changed during session")
            if op == "hello" and hasattr(self,"storage") and self.storage != int.from_bytes(payload,"little"):
                raise OSError("storage changed during session")
            self.words, self.board, self.solved = words, board, solved
            return payload

    def put(self, offset, data):
        if len(data)%4 or offset < 0 or offset+len(data)//4 > self.words:
            raise ValueError("invalid RAM write")
        with self.lock:
            for pos in range(0,len(data),4*CHUNK):
                self.request("put",offset+pos//4, data=data[pos:pos+4*CHUNK])

    def get(self, offset, words):
        if words < 0 or offset < 0 or offset+words > self.words:
            raise ValueError("invalid RAM read")
        with self.lock:
            return b"".join(self.request("get",offset+i,n=min(CHUNK,words-i))
                            for i in range(0,words,CHUNK))

    def spill(self, op, ram, disk, words):
        if (op not in ("save","load") or min(ram,disk,words)<0 or
                disk+words > self.storage//4 or ram+words > self.words):
            raise ValueError("invalid spill region")
        self.request(op,ram,disk & 0xffffffff,disk>>32,n=words)

    def stats(self):
        now = time.monotonic()
        busy = self.busy
        intervals = list(self.activity)
        if busy:
            intervals.append((busy,now))
        used = sum(max(0,end-max(start,now-2)) for start,end in intervals)
        return dict(key=self.key, board=self.board, name=NAMES[self.board-1], soc=SOC[self.board-1],
                    transport=self.transport, ram=self.words*4, storage=self.storage, cores=self.cores, power=self.power,
                    smp=self.smp,
                    solved=self.solved, load=min(100,round(50*used)), active=bool(busy),
                    working=self.active_bytes, rate=round(self.rate,2), unit=self.unit)


class Memory:
    """Word-addressed pool striped by node in contiguous RAM then scratch-file spans.

    Keep a fixed membership throughout the lifetime of a buffer. If the link
    drops, fail the access instead of redirecting a pointer to another node.
    """
    def __init__(self, nodes):
        self.segments = []
        self.words = self.ram = 0
        nodes = tuple(nodes)
        if len({n.key for n in nodes}) != len(nodes):
            raise ValueError("duplicate worker")
        for disk in (False,True):
            for node in nodes:
                size = node.storage//4 if disk else node.words-SCRATCH
                if size:
                    self.segments.append((self.words,size,node,disk))
                    self.words += size
            if not disk:
                self.ram = self.words

    def _transfer(self, pos, size, data=None):
        if min(pos,size)<0 or pos+size > self.words:
            raise ValueError("pool bounds")
        result, cursor = bytearray(), 0
        for start, length, node, disk in self.segments:
            while size and start <= pos < start+length:
                n = min(size, start+length-pos, CHUNK)
                addr = 0 if disk else SCRATCH+pos-start
                with node.lock:
                    if data is None:
                        if disk:
                            node.spill("load",addr,pos-start,n)
                        result.extend(node.get(addr,n))
                    else:
                        node.put(addr,data[cursor:cursor+4*n])
                        if disk:
                            node.spill("save",addr,pos-start,n)
                size -= n
                pos += n
                cursor += n*4
        return bytes(result)

    def read(self, offset, words):
        return self._transfer(offset,words)

    def write(self, offset, data):
        if len(data)%4:
            raise ValueError("use whole words")
        self._transfer(offset,len(data)//4,data)


def solve(nodes, op, left, right, m, n, k=0, progress=None, cancelled=None):
    """Dense row-major arrays in, row-major FP32 results out. Row tiles are
    independent. A lost worker's unfinished tile can be recomputed elsewhere."""
    if op not in MATH or not 1 <= n <= DIM or not 1 <= m <= 4096:
        raise ValueError("invalid operation or shape")
    if (op == "matmul" and not 1 <= k <= DIM) or (op != "matmul" and k != 0):
        raise ValueError("invalid inner dimension")
    width = k or n
    if len(left) != m*width or len(right) != (k*n if k else m*n if op in ("add","mul") else 0):
        raise ValueError("incorrect input length")
    if not nodes:
        raise RuntimeError("No workers online")
    a,b = encode(left),encode(right)
    result = bytearray(4*m*n)
    # Seed each participant before letting faster workers drain the queue.
    # Even a short block like four rows on three boards should seed all
    # three. Keep the maximum tile height at 64 for larger calculations.
    groups = min(m, max(len(nodes), math.ceil(m/64)))
    tiles = [(m*i//groups, m*(i+1)//groups - m*i//groups) for i in range(groups)]
    pending = deque(tiles)
    team = list(nodes)[:len(tiles)]
    first = [pending.popleft() for _ in team]
    guard = threading.Lock()
    done = 0
    counts = {}
    failures = []

    def run(node, tile):
        nonlocal done
        with node.lock:
            cached = False
            while tile is not None:
                if cancelled and cancelled():
                    return
                i, rows = tile
                start = node.busy = time.monotonic()
                node.active_bytes = 4*(rows*(width+n)+(k*n if k else rows*n if b else 0))
                try:
                    node.put(0,a[4*i*width:4*(i+rows)*width])
                    if k and not cached:
                        node.put(DIM*DIM,b)
                        cached = True
                    elif b and not k:
                        node.put(DIM*DIM,b[4*i*n:4*(i+rows)*n])
                    node.request(op,0,DIM*DIM,2*DIM*DIM,rows,n,k)
                    block = node.get(2*DIM*DIM,rows*n)
                except (OSError,ValueError) as exc:
                    node.error = str(exc)
                    with guard:
                        failures.append(str(exc))
                        pending.appendleft(tile)
                    return
                finally:
                    end = time.monotonic()
                    node.activity.append((start,end))
                    node.busy = node.active_bytes = 0
                units = rows*n*(2*k if k else 1)
                node.rate = units / max(end-start,1e-9) / 1e6
                node.unit = "MFLOP/s" if k else "M elem/s"
                with guard:
                    result[4*i*n:4*(i+rows)*n] = block
                    done += 1
                    counts[node.key] = counts.get(node.key,0)+1
                    if progress:
                        progress(done,len(tiles),node.key)
                    tile = pending.popleft() if pending else None

    with ThreadPoolExecutor(max_workers=len(team)) as workers:
        jobs = [workers.submit(run,node,tile) for node,tile in zip(team,first)]
        for future in jobs:
            future.result()
    # A failed node may have been the last one still running.
    for node in team:
        if pending and not node.error:
            run(node,pending.popleft())
    if cancelled and cancelled():
        raise InterruptedError("Stopped")
    if done != len(tiles):
        raise RuntimeError("Unfinished tiles: " + ", ".join(failures))
    return decode(result), counts


def usb_callouts(registry):
    # The private test PIDs are shared. Require the RAM64 product too.
    # Each USB device has its own serial service under its data interface.
    for device in registry:
        if (device.get("USB Product Name") != "RAM64" or
                device.get("idVendor") != 0x1209 or device.get("idProduct") not in (1,2,3)):
            continue
        pending = [device]
        while pending:
            node = pending.pop()
            port = node.get("IOCalloutDevice","")
            if port.startswith("/dev/cu."):
                yield port
            pending.extend(node.get("IORegistryEntryChildren",[]))


def linux_acm_ports(root=Path("/sys/class/tty")):
    # Identical boards can share a by-id symlink. Enumerate every tty.
    for tty in root.glob("ttyACM*"):
        try:
            for parent in tty.resolve(strict=True).parents:
                if not (parent/"idVendor").is_file():
                    continue
                if ((parent/"idVendor").read_text().strip()=="1209" and
                        (parent/"idProduct").read_text().strip() in ("0001","0002","0003") and
                        (parent/"product").read_text().strip()=="RAM64"):
                    yield "/dev/"+tty.name
                break
        except OSError:
            continue  # disconnected mid-scan


def serial_ports(patterns):
    """Only dedicated RAM64 devices, or ports explicitly selected by the user."""
    paths = {p for pattern in patterns for p in glob.glob(pattern)}
    if sys.platform == "darwin":
        # macOS names CDC ports cu.usbmodem* independently of the product.
        data = subprocess.check_output(["ioreg","-a","-r","-l","-n","RAM64"],timeout=3)
        if data.strip():
            paths.update(usb_callouts(plistlib.loads(data)))
    elif sys.platform.startswith("linux"):
        paths.update(linux_acm_ports())
    return {os.path.realpath(p):p for p in sorted(paths)}


def boot_ports(tree):
    """Read only the macOS USB tree. Never open a bootloader's serial port."""
    names = {(0x0e8d,3):"MediaTek download mode", (0x0e8d,0x2000):"MediaTek preloader",
             (0x05c6,0x9008):"Qualcomm download mode"}
    for block in tree.split("+-o "):
        entry = re.match(r".+?@([0-9a-f]+) +<class IOUSBHostDevice, id (0x[0-9a-f]+),",block)
        if entry:
            props = dict(re.findall(r'"(idVendor|idProduct)" = (\d+)',block))
            ids = int(props.get("idVendor",0)), int(props.get("idProduct",0))
            if ids in names:
                yield names[ids],entry[1],entry[2]


class Fleet:
    """Discover preprovisioned workers. A failed or busy link cannot block state reads."""
    def __init__(self, mode="usb", ports=()):
        self.mode, self.ports = mode, ports
        self.nodes = {}
        self.notes = {}
        self.stop = threading.Event()
        self.thread = None
        self.lock = threading.Lock()
        self.boots = {}
        self.recent = []

    def observe_boots(self):
        if self.mode != "usb" or sys.platform != "darwin":
            return
        try:
            tree = subprocess.check_output(["ioreg","-p","IOUSB","-w0","-l"],
                                           text=True,errors="replace",timeout=2)
        except (OSError,subprocess.SubprocessError):
            self.recent = []
            return
        now = time.monotonic()
        for item in boot_ports(tree):
            self.boots[item] = now
        self.boots = {key:t for key,t in self.boots.items() if now-t < 60}
        # Count distinct registry entries, never repeated samples of one port.
        counts = {}
        for name,port,_ in self.boots:
            counts[name,port] = counts.get((name,port),0)+1
        self.recent = [dict(name=name,port=port,count=count)
                       for (name,port),count in counts.items()]

    def targets(self):
        if self.mode != "usb":
            return {board: (self.mode, lambda b=board: simulator(b,self.mode)) for board in BOARDS}
        patterns = (*self.ports, "/dev/cu.RAM64*", "/dev/serial/by-id/*RAM64*")
        return {path: ("serial", lambda p=port: Serial(p)) for path,port in serial_ports(patterns).items()}

    def snapshot(self):
        with self.lock:
            return list(self.nodes.values())

    def refresh(self):
        try:
            targets = self.targets()
            self.notes.pop("discovery",None)
        except (OSError,subprocess.SubprocessError,plistlib.InvalidFileException) as e:
            self.notes["discovery"] = str(e)
            return
        for key in list(self.notes):
            if key not in targets:
                self.notes.pop(key,None)
        for node in self.snapshot():
            if not node.lock.acquire(False):
                continue
            try:
                if node.key not in targets or node.error:
                    raise OSError(node.error or "disconnected")
                node.request("hello", k=CPU2 if node.smp and node.smp["version"] == 2
                             else CPU1 if node.power is not None else 0)
            except (OSError,ValueError) as exc:
                with self.lock:
                    self.nodes.pop(node.key,None)
                node.close()
                if node.key in targets:
                    self.notes[node.key] = str(exc)
            finally:
                node.lock.release()
        for key,(kind,create) in targets.items():
            if self.stop.is_set() or key in self.nodes:
                continue
            try:
                node = Node(key,create(),kind)
            except (ValueError,OSError,struct.error) as exc:
                self.notes[key] = str(exc)
                continue
            with self.lock:
                self.nodes[key] = node
                self.notes.pop(key,None)

    def __enter__(self):
        def watch():
            while not self.stop.wait(2):
                self.observe_boots()
                self.refresh()
        self.observe_boots()
        self.refresh()
        self.thread = threading.Thread(target=watch,daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join()
        for node in self.snapshot():
            node.close()
