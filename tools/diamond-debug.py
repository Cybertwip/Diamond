#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Pair with Diamond devices and deploy, run or inspect apps over USB CDC ACM."""
import argparse
import base64
import hashlib
import json
import socket
import stat
from contextlib import contextmanager
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import time
import struct
import tempfile
import zipfile
import zlib

PRODUCT = "Diamond-Debug"
PRODUCT_NAMES = (PRODUCT, "Diamond_Debug", "MixOS-Debug", "MixOS_Debug")
USB_PRODUCTS = {(0x1d6b, 0x0106): PRODUCT_NAMES,
                (0x1209, 0x0004): ("Diamond Pixi 7 USB Debug", "Diamond-J13-Debug")}
# The Pixi USB product name stayed the same across the rename. Only the
# exact protocol greeting identifies the signing namespace for this link.
BRIDGE_NAMESPACES = {
    "Diamond J36 debug 1\n": "diamond-usb",
    "Diamond J13 debug 1\n": "diamond-usb",
    "Diamond Pixi7 debug 1\n": "diamond-usb",
    "MixOS J36 debug 1\n": "mixos-usb",
    "MixOS Pixi7 debug 1\n": "mixos-usb",
}
APP_KINDS = ("linux", "apk", "windows")
APK_INSTALL_TIMEOUT = 240
SERIAL_BURST = 64 * 1024
LAN_PENDING = 1024 * 1024
LAN_FILE = 256 * 1024
CHUNK_BYTES = 1024 * 1024
RESUME_MIN = 4 * CHUNK_BYTES

def is_debug_device(vid, pid, product, allow_missing=False):
    accepted=USB_PRODUCTS.get((vid,pid), ())
    return bool(accepted) and (product in accepted or allow_missing and not product)
COMMANDS = ("devices", "status", "usb", "power", "kernel", "last-kernel", "dashboard-crash", "init-crash", "pc-log",
            "browser", "xbox", "media", "services", "modem", "wifi", "audio", "gamepad", "storage")


def ports():
    if sys.platform == "darwin":
        # Limit the XML to the gadget. Unrelated drivers sometimes return
        # strings that cannot be represented in an XML property list.
        tree = []
        for product in (name for names in USB_PRODUCTS.values() for name in names):
            data = subprocess.check_output(["ioreg", "-a", "-r", "-l", "-n", product])
            if data.strip():
                tree.extend(plistlib.loads(data))
        def visit(node, matched=False):
            if "idVendor" in node and "idProduct" in node and "USB Product Name" in node:
                matched = is_debug_device(node["idVendor"], node["idProduct"], node["USB Product Name"])
            if matched and "IOCalloutDevice" in node:
                yield node["IOCalloutDevice"]
            for child in node.get("IORegistryEntryChildren", []):
                yield from visit(child, matched)
        return sorted({port for node in tree for port in visit(node)})
    if sys.platform.startswith("linux"):
        found = []
        for tty in Path("/sys/class/tty").glob("ttyACM*"):
            for parent in (tty / "device").resolve().parents:
                if (parent / "idVendor").exists():
                    try:
                        ids = [(parent / key).read_text().strip() for key in ("idVendor", "idProduct", "product")]
                    except OSError:
                        break
                    try:
                        if is_debug_device(int(ids[0],16),int(ids[1],16),ids[2]):
                            found.append("/dev/" + tty.name)
                    except ValueError:
                        pass
                    break
        return sorted(found)
    from serial.tools import list_ports
    return sorted(p.device for p in list_ports.comports()
                  if is_debug_device(p.vid,p.pid,p.product,allow_missing=True))


def serial_write(fd, data, timeout, early_reply=None):
    # A CDC driver can accept a short write before it reaches the write
    # low-water mark used by select(). Retry the actual nonblocking write
    # even if the driver misses a writable notification.
    import select
    deadline = time.monotonic() + timeout
    while True:
        try:
            return os.write(fd, data[:SERIAL_BURST])
        except BlockingIOError:
            pass
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Bridge write timed out")
        if timeout - remaining > .1:
            data = data[:512]  # A single CDC packet can fit a nearly full queue.
        # At high speed a missed wakeup can otherwise stall each 64 KiB
        # window for 50 ms. Keep polling bounded by the original deadline.
        readable, _, _ = select.select([fd] if early_reply else [], [fd], [], min(remaining, .002))
        if readable:
            early_reply()


@contextmanager
def serial_transport(port, io_timeout=3, early_reply=None):
    if os.name == "nt":
        import serial
        with serial.Serial(port, 115200, timeout=io_timeout, write_timeout=io_timeout) as channel:
            channel.reset_input_buffer()
            yield channel.read, lambda data: channel.write(data[:SERIAL_BURST])
        return
    import select
    import termios
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        saved = termios.tcgetattr(fd)
        # Disable inherited software and modem flow control on the binary
        # CDC stream. The line coding does not set the negotiated USB speed.
        raw = saved[:]
        raw[0] = raw[1] = raw[3] = 0
        raw[2] = (saved[2] & termios.HUPCL) | termios.CS8 | termios.CREAD | termios.CLOCAL
        raw[4] = raw[5] = termios.B115200
        raw[6] = saved[6][:]
        raw[6][termios.VMIN] = 1
        raw[6][termios.VTIME] = 0
        termios.tcsetattr(fd, termios.TCSAFLUSH, raw)
        def read(count):
            deadline = time.monotonic() + io_timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
                    raise TimeoutError("Bridge response timed out")
                try:
                    return os.read(fd, count)
                except BlockingIOError:
                    continue
        def write(data):
            return serial_write(fd, data, io_timeout, on_reply)
        on_reply = (lambda: early_reply((read, write))) if early_reply else None
        try:
            yield read, write
        finally:
            try:
                termios.tcsetattr(fd, termios.TCSANOW, saved)
            except termios.error:
                pass  # Unplugged during the request.
    finally:
        os.close(fd)


def config_dir():
    default = Path(os.environ.get("APPDATA", Path.home() / ".config")) if os.name == "nt" else Path.home() / ".config"
    return Path(os.environ.get("XDG_CONFIG_HOME", default)) / "diamond-debug"


def port_record(port):
    name = hashlib.sha256(os.path.realpath(port).encode("utf-8")).hexdigest()[:24]
    directory = config_dir() / "ports"
    directory.mkdir(parents=True,mode=0o700,exist_ok=True)
    return directory / name


class PortBusy(OSError):
    pass


@contextmanager
def connection(port, timeout=5, io_timeout=3, transferring=False, early_reply=None):
    # Every process sharing a CDC stream must finish its frame before another
    # can begin authentication or a transfer. Followers release each poll.
    with port_record(port).with_suffix(".lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            if not lock.tell():
                lock.write(b"0")
                lock.flush()
            def acquire():
                lock.seek(0)
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            def acquire():
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        deadline=time.monotonic()+timeout
        while True:
            try:
                acquire()
                break
            except (BlockingIOError,PermissionError):
                if time.monotonic()>=deadline:
                    raise PortBusy("Diamond debug port is busy") from None
                time.sleep(.05)
        # An editor Stop or lost client can leave the gadget reading binary
        # payload. Retain this marker across process death. Even a greeting
        # counts as payload until the gadget's ten-second receive timeout.
        interrupted = port_record(port).with_suffix(".transfer")
        if interrupted.exists():
            time.sleep(11)
            interrupted.unlink(missing_ok=True)
        options = {"early_reply": early_reply} if early_reply else {}
        with serial_transport(port, io_timeout, **options) as channel:
            if transferring:
                interrupted.touch()
            try:
                yield channel
            except CommandError:
                # Local validation and acknowledged device errors end on a command boundary.
                if transferring:
                    interrupted.unlink(missing_ok=True)
                raise
            if transferring:
                interrupted.unlink(missing_ok=True)


class CommandError(Exception):
    pass


def write_all(channel, data):
    view = memoryview(data)
    while view:
        n = channel[1](view)
        if not n:
            raise OSError("USB disconnected during write")
        view = view[n:]


def exact(channel, size):
    result = bytearray()
    while len(result) < size:
        chunk = channel[0](size - len(result))
        if not chunk:
            raise OSError("USB disconnected or response timed out")
        result.extend(chunk)
    return bytes(result)


def response_header(channel, version):
    header = bytearray()
    while len(header) < 64 and not header.endswith(b"\n"):
        header.extend(exact(channel, 1))
    match = re.fullmatch(rb"MIXDBG/" + version + rb" (OK|ERR|READY) ([0-9]{1,19})\n", header)
    if not match:
        raise OSError("Invalid Diamond debug response")
    return match[1], int(match[2])


def request(channel, command):
    write_all(channel, f"MIXDBG/1 {command}\n".encode("utf-8"))
    status, size = response_header(channel, b"1")
    if status == b"READY" or size > 65536:
        raise OSError("Invalid diagnostic response")
    body = exact(channel, size).decode("utf-8", errors="replace")
    if status == b"ERR":
        raise CommandError(body.strip())
    return body


def transfer_header(channel, expected):
    status, size = response_header(channel, b"2")
    if status == b"ERR" and size <= 4096:
        raise CommandError(exact(channel, size).decode("utf-8", errors="replace"))
    if status != expected or size > (1 << 63) - 1:
        raise OSError("Unexpected file transfer response")
    return size


def ssh_field(data):
    if len(data) < 4:
        raise CommandError("Incomplete OpenSSH signature")
    size = int.from_bytes(data[:4], "big")
    if size > len(data)-4:
        raise CommandError("Truncated OpenSSH field")
    return data[4:4+size], data[4+size:]


def host_identity(create):
    config = config_dir()
    key = config / "id_ed25519"
    if not key.exists():
        if not create:
            raise CommandError("Pair this computer first with diamond-debug pair")
        config.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=config) as tmp:
            new = Path(tmp) / "key"
            subprocess.run(["ssh-keygen","-q","-t","ed25519","-N","","-f",str(new)], check=True)
            try:
                os.link(new, key)
            except FileExistsError:
                pass
    fields = subprocess.check_output(["ssh-keygen","-y","-P","","-f",str(key)]).split()
    algorithm, rest = ssh_field(base64.b64decode(fields[1], validate=True))
    public, end = ssh_field(rest)
    if algorithm != b"ssh-ed25519" or len(public) != 32 or end:
        raise CommandError("Invalid Diamond host identity")
    return key, public


def sign_challenge(key, nonce, namespace="diamond-usb"):
    if namespace != "diamond-ota" and namespace not in BRIDGE_NAMESPACES.values():
        raise CommandError("Unknown debug bridge protocol")
    result = subprocess.run(["ssh-keygen","-Y","sign","-n",namespace,"-O","hashalg=sha512","-f",str(key)],
                            input=nonce, capture_output=True, check=True)
    lines = result.stdout.splitlines()
    data = base64.b64decode(b"".join(lines[1:-1]), validate=True)
    if not data.startswith(b"SSHSIG\0\0\0\1"):
        raise CommandError("Invalid OpenSSH signature")
    rest = data[10:]
    fields = []
    for _ in range(5):
        value, rest = ssh_field(rest)
        fields.append(value)
    kind, value = ssh_field(fields[4])
    signature, end = ssh_field(value)
    if rest or end or fields[1:4] != [namespace.encode("ascii"), b"", b"sha512"] or kind != b"ssh-ed25519" or len(signature)!=64:
        raise CommandError("Unexpected OpenSSH signature format")
    return signature


def computer_name():
    if sys.platform == "darwin":
        p = subprocess.run(["scutil","--get","ComputerName"], capture_output=True, text=True)
        if p.returncode == 0 and p.stdout.strip():
            return p.stdout.strip()
    return socket.gethostname()


def authenticate(channel, capabilities, enroll=False, name=None, inspect=False, *, namespace="diamond-usb"):
    if "pair-v1" not in capabilities:
        if enroll:
            raise CommandError("The running firmware predates USB pairing")
        return False
    if inspect and not (config_dir() / "id_ed25519").exists():
        return False
    key, public = host_identity(enroll)
    nonce = request(channel,"challenge")
    if not re.fullmatch("[0-9a-f]{64}",nonce):
        raise CommandError("Invalid handheld challenge")
    signature = sign_challenge(key,bytes.fromhex(nonce),namespace)
    state = request(channel,f"prove {public.hex()} {signature.hex()}").strip()
    if state == "trusted":
        if enroll:
            output("This computer is already paired.\n")
        return True
    if inspect and state=="unpaired":
        return False
    if state != "unpaired" or not enroll:
        raise CommandError("The handheld has not approved this computer. Run diamond-debug pair.")
    name = name or computer_name()
    if not name.strip() or len(name.encode("utf-8")) > 63 or not name.isprintable():
        raise CommandError("Use --name with a printable computer name of 1 to 63 UTF-8 bytes")
    if request(channel,"pair "+name).strip() != "pending":
        raise CommandError("The handheld could not open the pairing request")
    fingerprint = hashlib.sha256(public).hexdigest()[:24].upper()
    output(f"Confirm {name} on the handheld. Key {' '.join(fingerprint[i:i+4] for i in range(0,24,4))}\n")
    deadline = time.monotonic()+70
    while time.monotonic() < deadline:
        result = request(channel,"pair-result").strip()
        if result in ("paired","paired for this boot"):
            output(result.capitalize()+"\n")
            return True
        if result != "pending":
            raise CommandError("Unexpected pairing response")
        time.sleep(.25)
    raise CommandError("Pairing request expired")


def greet(channel):
    identity = request(channel,"hello")
    namespace = BRIDGE_NAMESPACES.get(identity)
    if namespace is None:
        raise OSError(f"Unexpected bridge identity {ascii(identity[:80])}")
    try:
        caps = request(channel,"capabilities").split()
    except CommandError:
        caps = []
    return caps, namespace


def describe_port(port):
    device={"port":port,"name":"Diamond device","platform":"linux","architecture":"armv7hf",
            "version":None,"serial":None,"paired":False,"busy":False}
    cache=port_record(port).with_suffix(".json")
    try:
        with connection(port,timeout=0) as channel:
            caps, namespace=greet(channel)
            if "identity-v1" in caps:
                fields = dict(line.split(": ",1) for line in request(channel,"identity").splitlines() if ": " in line)
                for prop in ("name","platform","architecture","serial","version"):
                    if fields.get(prop.capitalize()):
                        device[prop]=fields[prop.capitalize()]
            device["paired"]=authenticate(channel,caps,inspect=True,namespace=namespace)
            device["capabilities"]=caps
            with tempfile.NamedTemporaryFile(mode="w",dir=cache.parent,delete=False) as out:
                json.dump(device,out)
                tmp=Path(out.name)
            try:
                os.replace(tmp,cache)
            finally:
                tmp.unlink(missing_ok=True)
    except PortBusy:
        try:
            device.update(json.loads(cache.read_text()))
        except (ValueError,OSError):
            pass
        device["busy"]=True
    except (OSError,CommandError,subprocess.SubprocessError) as error:
        device["error"]=str(error)
    return device


def send_command(channel, text):
    if any(ord(c)<32 or ord(c)==127 for c in text):
        raise CommandError("Invalid control character in device path")
    header = ("MIXDBG/2 " + text + "\n").encode("utf-8")
    if len(header)>1023:
        raise CommandError("Device path is too long")
    write_all(channel,header)


def reply_command(channel, command, limit=8192):
    send_command(channel,command)
    count=transfer_header(channel,b"OK")
    if count>limit:
        raise OSError("Invalid bridge reply length")
    return exact(channel,count)


def video_stream(channel, capabilities, out, follow):
    """Pull one frame at a time so that a slow receiver never queues stale frames."""
    if "video-dvf1" not in capabilities:
        raise CommandError("This device firmware does not advertise DVF1 video")
    reader = None
    if follow and os.name == "posix":
        # The viewer can go away during a long stretch of unchanged frames.
        # A write would never notice in that case and we'd hold the debug port.
        import select
        reader = select.poll()
        reader.register(out, select.POLLERR | select.POLLHUP | select.POLLNVAL)
    first = True
    fps, slow, fast = 30, 0, 0
    while True:
        if reader is not None and reader.poll(0):
            return
        start = time.monotonic()
        data = reply_command(channel, "VIDEO" if first else "VIDEO-NEXT", 16 + 600 * 1028)
        if data or first:
            if (len(data) < 16 or data[:4] != b"DVF1" or
                    struct.unpack_from("<I", data, 8)[0] != len(data) - 16):
                raise CommandError("Invalid DVF1 frame")
            try:
                out.write(data)
                out.flush()
            except BrokenPipeError:
                if out is sys.stdout.buffer:
                    with open(os.devnull, "wb") as null:
                        os.dup2(null.fileno(), out.fileno())
                return
            first = False
        if not follow:
            return
        elapsed = time.monotonic() - start
        if data:
            slow = slow + 1 if elapsed > 1/30 else 0
            fast = fast + 1 if elapsed < .028 else 0
            if slow >= 4:
                fps = 24
            elif fast >= 48:
                fps = 30
        time.sleep(max(0, 1/fps - elapsed))


def connect_lan(offer):
    """Use the certificate received over the paired USB connection as the only trust anchor."""
    import ipaddress
    import ssl

    address, port, token, encoded = offer.split()
    ip = ipaddress.IPv4Address(address.decode("ascii"))
    if not any(ip in ipaddress.IPv4Network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("Invalid LAN address")
    if not port.isdigit() or not (1 <= int(port) <= 65535) or not re.fullmatch(rb"[0-9a-fA-F]{64}", token):
        raise ValueError("Invalid LAN offer")
    certificate = base64.b64decode(encoded, validate=True)
    if not getattr(ssl, "HAS_TLSv1_3", False):
        raise OSError("TLS 1.3 unavailable")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_verify_locations(cadata=certificate)

    deadline = time.monotonic() + 3
    def remaining():
        delay = deadline - time.monotonic()
        if delay <= 0:
            raise TimeoutError("LAN handshake timed out")
        return delay

    with socket.create_connection((str(ip), int(port)), timeout=remaining()) as tcp:
        tcp.settimeout(remaining())
        stream = context.wrap_socket(tcp, server_hostname="diamond-deploy.local")
    try:
        if stream.getpeercert(binary_form=True) != certificate:
            raise ValueError("Unexpected LAN certificate")
        stream.settimeout(remaining())
        stream.sendall(bytes.fromhex(token.decode("ascii")))
        for expected in (b"O", b"K"):
            stream.settimeout(remaining())
            if stream.recv(1) != expected:
                raise OSError("LAN session rejected")
        stream.settimeout(15)
        return stream
    except BaseException:
        stream.close()
        raise


def negotiate_lan(channel, remote):
    try:
        offer = reply_command(channel, "LAN-DATA " + remote)
    except CommandError:
        return None
    # Only a complete USB reply permits fallback. A short or corrupt frame
    # leaves the USB stream in an unknown state and must abort deployment.
    try:
        return connect_lan(offer)
    except (ImportError, OSError, ValueError):
        return None


class ChunkInterrupted(Exception):
    """Reconnect and query the receiver before resending any bytes."""
    def __init__(self, target, offset, error):
        super().__init__(f"Transferring {target}: {error}")
        self.target = target
        self.offset = offset


def send_chunk(channel, offset, block, lan):
    verb = "LCHUNK" if lan is not None else "CHUNK"
    send_command(channel, f"{verb} {len(block)} {offset}")
    if transfer_header(channel, b"READY") != 0:
        raise OSError("Unexpected upload handshake")
    crc = struct.pack("!I", zlib.crc32(block))
    if lan is None:
        write_all(channel, block)
        write_all(channel, crc)
    else:
        try:
            lan.sendall(block)
            lan.sendall(crc)
        except OSError:
            # Only a complete USB reply tells us whether the chunk landed.
            lan.close()
    if transfer_header(channel, b"OK") != 0:
        raise OSError("Unexpected upload acknowledgement")


def blob_offset(channel, size, digest, target):
    try:
        answer = reply_command(channel, f"PBLOB {size} {digest}", limit=20)
    except OSError as error:
        raise ChunkInterrupted(target, 0, error) from error
    if not answer.isdigit() or int(answer) > size:
        raise OSError("Invalid upload offset")
    return int(answer)


def upload(channel, command, source, remote, advance=None, *, lan=None):
    def send(data):
        if lan is None:
            write_all(channel, data)
            return
        try:
            lan.sendall(data)
        except OSError:
            # Unblock the receiver, then consume its final USB reply. Only
            # an explicit interruption permits a replay on the same channel.
            lan.close()
            transfer_header(channel, b"OK")
            raise

    with source.open("rb") as file:
        remaining=os.fstat(file.fileno()).st_size
        send_command(channel,f"{command} {remaining} {remote}")
        if transfer_header(channel,b"READY")!=0:
            raise OSError("Unexpected upload handshake")
        crc=0
        while remaining:
            data=file.read(min(LAN_FILE if lan is not None else SERIAL_BURST,remaining))
            if not data:
                raise OSError("Local file changed during upload")
            send(data)
            crc=zlib.crc32(data,crc)
            remaining-=len(data)
            if advance:
                advance(len(data))
        send(struct.pack("!I",crc))
        if transfer_header(channel,b"OK")!=0:
            raise OSError("Unexpected upload acknowledgement")


def directory_tree(source):
    tree=[]
    def visit(directory):
        for path in sorted(directory.iterdir()):
            mode=path.lstat().st_mode
            directory_entry=stat.S_ISDIR(mode)
            relative=path.relative_to(source).as_posix()
            if not directory_entry and not stat.S_ISREG(mode):
                raise CommandError(f"Only regular files and directories can be uploaded: {relative}")
            if path.name.startswith(".mixdbg-") or any(ord(c)<32 or ord(c)==127 for c in relative):
                raise CommandError(f"Unsupported package path: {relative!r}")
            if len(path.relative_to(source).parts)>32:
                raise CommandError("Upload directory nesting exceeds 32 levels")
            tree.append((relative,directory_entry))
            if directory_entry:
                visit(path)
    visit(source)
    return tree


def package_manifest(source, tree, entry, kind="linux", cache=None):
    hashes = {}
    for path, directory in tree:
        if not directory:
            with (source/path).open("rb") as stream:
                # A reconnect should not hash a multi-gigabyte input again.
                # Keep this only for the current invocation. PBLOB also checks
                # the received file against the whole digest before publication.
                st = os.fstat(stream.fileno())
                key = (path, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                if cache is not None and key in cache:
                    hashes[path] = cache[key]
                    continue
                digest = hashlib.sha256()
                for block in iter(lambda: stream.read(1024*1024), b""):
                    digest.update(block)
            hashes[path] = digest.hexdigest()
            if cache is not None:
                cache[key] = hashes[path]
    files=[(path,hashes.get(path)) for path,_ in tree]
    record=[1,entry,files] if kind=="linux" else [2,kind,entry,files]
    manifest = json.dumps(record, ensure_ascii=True,separators=(",",":")).encode("ascii")
    return hashes,manifest


def check_apkm(path):
    """Preflight the container. The guest verifies the original signed APKs."""
    limit = 512 * 1024 * 1024
    if path.stat().st_size > limit:
        raise CommandError("APKM exceeds the 512 MiB upload limit")
    try:
        with zipfile.ZipFile(path) as bundle:
            parts = [f for f in bundle.infolist() if f.filename.lower().endswith(".apk")]
            names = [f.filename for f in parts]
            if names.count("base.apk") != 1 or "AndroidManifest.xml" in bundle.namelist():
                raise CommandError("Select a complete APKM with one base.apk at the archive root")
            if len(parts) > 200 or len(set(names)) != len(parts) or sum(f.file_size for f in parts) > limit:
                raise CommandError("APKM contains duplicate or excessive APK parts")
            if any(f.flag_bits & 1 for f in parts):
                raise CommandError("Encrypted APKM files are unsupported")
    except (zipfile.BadZipFile, zipfile.LargeZipFile):
        raise CommandError("Select a valid, unencrypted .apkm archive") from None


def operation(channel, name, args, capabilities, entry=None, kind=None, *, manifest_cache=None):
    required = "apps-v2" if name in ("deploy","run") else "files-v2"
    if "flash-diagnostics" in capabilities:
        raise CommandError("Diamond app storage is offline. Connect the board’s writable deployment volume. USB diagnostics are available.")
    if required not in capabilities:
        raise CommandError("Install the matching Diamond USB debug service on the handheld")
    if name in ("deploy","push"):
        source=Path(args[0])
        mode=source.lstat().st_mode
        remote=args[1]
        package=name=="deploy"
        single=stat.S_ISREG(mode)
        if not single and not stat.S_ISDIR(mode):
            raise CommandError("Select a regular file or a directory")
        suffix=Path(source.name if single else entry or "").suffix.lower()
        kind=(kind or {".apk":"apk",".apkm":"apk",".exe":"windows"}.get(suffix,"linux")) if package else "linux"
        if single and entry:
            raise CommandError("--exec selects the executable inside a package directory")
        if single and kind=="linux":
            upload(channel,"INSTALL" if package else "PUT",source,remote)
            return
        if kind!="linux" and "typed-apps-v1" not in capabilities:
            raise CommandError("Update this board’s paired bridge for APK and Windows deployments")
        if ("packages-v3" if package else "dirs-v3") not in capabilities:
            raise CommandError("Install the directory-capable USB bridge on the handheld")
        if kind=="apk" and (not single or suffix not in (".apk",".apkm")):
            raise CommandError("Select a standalone .apk or the complete .apkm bundle")
        if kind=="apk" and suffix==".apkm":
            if "apkm-v1" not in capabilities:
                raise CommandError("Update the device’s Diamond boot and apps images for APKM support")
            check_apkm(source)
        if kind=="windows" and suffix!=".exe":
            raise CommandError("Windows deployment needs an x86 .exe; with a directory select --exec")
        if single:
            entry=source.name
            if entry.startswith(".mixdbg-") or any(ord(c)<32 or ord(c)==127 for c in entry):
                raise CommandError("Unsupported package filename")
            tree=[(entry,False)]
            source=source.parent
        else:
            tree=directory_tree(source)
        if package and (entry,False) not in tree:
            raise CommandError("--exec must name a regular file relative to the package root")
        total=sum((source/path).stat().st_size for path,directory in tree if not directory)
        transferred = reported = 0
        last_report = None
        lan = None
        lan_tried = False
        def advance(count):
            nonlocal transferred, reported, last_report
            transferred += count
            now = time.monotonic()
            elapsed = now - last_report
            if elapsed >= 4:
                rate = (transferred - reported) / 1048576 / elapsed
                output(f"Transferred {transferred/1048576:.2f} / {total/1048576:.2f} MiB  {rate:.2f} MiB/s\n")
                reported, last_report = transferred, now

        def send_blob(relative, target, size):
            nonlocal last_report, lan, transferred, reported, lan_tried
            offset = blob_offset(channel, size, hashes[relative], target)
            # Count resumed bytes towards completion, but never towards speed.
            transferred += offset
            reported = transferred
            if offset:
                output(f"Resuming {target} at {offset/1048576:.2f} MiB.\n")
            with (source / relative).open("rb") as file:
                if os.fstat(file.fileno()).st_size != size:
                    raise OSError("Local file changed during upload")
                file.seek(offset)
                last_report = sample_start = time.monotonic()
                sample_offset = offset
                usb_rate = None
                while offset < size:
                    block = file.read(min(CHUNK_BYTES, size - offset))
                    if not block:
                        raise OSError("Local file changed during upload")
                    try:
                        try:
                            send_chunk(channel, offset, block, lan)
                        except CommandError as error:
                            if lan is None or str(error) != "LAN data interrupted":
                                raise
                            lan.close()
                            lan = None
                            output("LAN transfer interrupted. Retrying this chunk over USB.\n")
                            send_chunk(channel, offset, block, None)
                    except OSError as error:
                        raise ChunkInterrupted(target, offset, error) from error
                    offset += len(block)
                    advance(len(block))
                    # USB negotiation describes the bus, not sustained CDC
                    # throughput. Switch only at a confirmed offset, and keep
                    # the direct link when it outperforms the LAN.
                    elapsed = time.monotonic() - sample_start
                    if elapsed > 0 and offset - sample_offset >= 4 * CHUNK_BYTES:
                        rate = (offset - sample_offset) / elapsed
                        if (not lan_tried and size - offset >= 16 * CHUNK_BYTES
                                and "lan-chunks-v1" in capabilities and rate < 3 * CHUNK_BYTES):
                            lan_tried = True
                            try:
                                lan = negotiate_lan(channel, remote)
                            except OSError as error:
                                raise ChunkInterrupted(target, offset, error) from error
                            if lan is not None:
                                usb_rate = rate
                                output("Using TLS over LAN for large files. USB remains connected.\n")
                        elif lan is not None and usb_rate is not None and rate < usb_rate * .85:
                            lan.close()
                            lan = None
                            output("Continuing over USB.\n")
                        sample_offset = offset
                        sample_start = time.monotonic()
            try:
                reply_command(channel, "PEND " + target)
            except OSError as error:
                raise ChunkInterrupted(target, offset, error) from error

        def send_file(relative, target, size=0):
            nonlocal last_report, lan, transferred, reported
            # Exclude manifest hashing, reuse negotiation and SD capacity checks.
            if last_report is None:
                last_report = time.monotonic()
            if resumable and size >= RESUME_MIN:
                return send_blob(relative, target, size)
            if lan is not None and size >= LAN_FILE:
                before = transferred
                try:
                    upload(channel, "LPUT", source/relative, target, advance, lan=lan)
                    return
                except CommandError as error:
                    if str(error) != "LAN data interrupted":
                        raise
                    lan.close()
                    lan = None
                    output("LAN transfer interrupted. Retrying this file over USB.\n")
                    transferred = reported = before
                    last_report = time.monotonic()
            upload(channel, "PPUT" if package else "PUT", source/relative, target, advance)

        incremental = package and "manifest-v1" in capabilities
        resumable = (incremental and "space-v1" in capabilities and "resume-v1" in capabilities
                     and total >= RESUME_MIN and any(not directory and (source / path).stat().st_size >= RESUME_MIN
                                                      for path, directory in tree))
        if incremental:
            hashes,manifest = package_manifest(source,tree,entry,kind,cache=manifest_cache)
            signature = hashlib.sha256(manifest).hexdigest()
            if reply_command(channel,f"CURRENT {signature} {remote}")==b"yes":
                output(f"{remote} is up to date (0 bytes transferred)\n")
                return
        reused = 0
        phase=f"Preparing {remote}"
        try:
            output(f"{phase} ({total/1048576:.1f} MiB)\n")
            begin="MKDIR " if not package else "BEGIN " if kind=="linux" else f"BEGINKIND {kind} "
            if resumable:
                begin = f"RBEGIN {kind} {signature} "
            reply_command(channel,begin+remote)
            check_space = incremental and "space-v1" in capabilities
            pending = []
            for relative,directory in tree:
                target=relative if package else remote+"/"+relative
                phase=f"Transferring {relative}"
                if directory:
                    reply_command(channel,("PDIR " if package else "MKDIR ")+target)
                elif incremental and reply_command(channel,f"REUSE {hashes[relative]} {target}")==b"yes":
                    reused += 1
                elif check_space:
                    pending.append(relative)
                else:
                    send_file(relative, target)
            if check_space:
                phase = "Checking SD deployment space"
                blocks, unit = map(int,reply_command(channel,"SPACE "+remote).split())
                if unit <= 0 or blocks < 0:
                    raise CommandError("Invalid SD capacity from the handheld")
                sizes = [(source/path).stat().st_size for path in pending]
                total = sum(sizes)
                required = sum((size+unit-1)//unit for size in sizes) + (len(manifest)+unit-1)//unit
                if required > blocks:
                    if resumable:
                        # Confirm release of the private partial file immediately.
                        reply_command(channel, "RABORT " + remote)
                    raise CommandError(f"Package needs {required*unit/1048576:.1f} MiB, {blocks*unit/1048576:.1f} MiB available for SD deployments")
                if ("lan-data-v1" in capabilities and total >= LAN_PENDING
                        and any(size >= LAN_FILE for size in sizes)):
                    phase = "Connecting over LAN"
                    lan_tried = True
                    lan = negotiate_lan(channel, remote)
                    output("Using TLS over LAN for large files. USB remains connected.\n" if lan is not None
                           else "LAN unavailable. Continuing over USB.\n")
                for relative, size in zip(pending, sizes):
                    phase = f"Transferring {relative}"
                    send_file(relative, relative, size)
            if incremental:
                with tempfile.TemporaryDirectory() as temp:
                    path=Path(temp)/"manifest"
                    path.write_bytes(manifest)
                    upload(channel,"MANIFEST",path,remote)
                output(f"Reused {reused} files, transferred {transferred} file bytes\n")
            if package:
                phase=f"Installing {remote}"
                output(phase+"\n")
                reply_command(channel,"COMMIT "+entry)
        except CommandError as error:
            raise CommandError(f"{phase}: {error}") from error
        except OSError as error:
            raise OSError(f"{phase}: {error}") from error
        finally:
            if lan is not None:
                lan.close()
        return
    if name=="run":
        output(reply_command(channel,"RUN "+args[0]).decode()+"\n")
        return
    remote=args[0]
    dest = Path(args[1])
    with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".mixdbg-", delete=False) as out:
        temp = Path(out.name)
    try:
        send_command(channel,"GET " + remote)
        count = transfer_header(channel, b"OK")
        with temp.open("wb") as out:
            crc = 0
            while count:
                data = exact(channel, min(65536, count))
                out.write(data)
                crc = zlib.crc32(data, crc)
                count -= len(data)
            if struct.unpack("!I", exact(channel, 4))[0] != crc:
                raise OSError("Download checksum mismatch")
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)


def output(text):
    sys.stdout.write("".join(c if c.isprintable() or c in "\n\t" else " " for c in text))
    sys.stdout.flush()


def appended(previous, current):
    if current.startswith(previous):
        return current[len(previous):]
    # The kernel log is a ring. Locate the last complete records in the new snapshot.
    anchor = previous.splitlines(keepends=True)[-3:]
    marker = "".join(anchor)
    offset = current.find(marker) if marker else -1
    return current[offset + len(marker):] if offset >= 0 else current


class LaunchLogs:
    def __init__(self, app):
        self.app=app
        self.run="latest"
        self.offsets={"stdout":0,"stderr":0}

    def read(self, channel):
        # A noisy game must release the serial lease for a concurrent Stop.
        for _ in range(16):
            ended=True
            busy=False
            for stream,offset in self.offsets.items():
                data=reply_command(channel,f"LOG {self.app} {self.run} {stream} {offset}")
                header,sep,body=data.partition(b"\n")
                fields=header.split()
                if not sep or len(fields)!=3:
                    raise OSError("Invalid application log response")
                token,start,state=fields
                run=token.decode("ascii")
                if not re.fullmatch(r"[0-9a-f]{16}",run) or self.run not in ("latest",run):
                    raise CommandError("The selected launch has expired")
                self.run=run
                start=int(start)
                if start<offset or state not in (b"open",b"closed"):
                    raise OSError("Invalid application log cursor")
                if start>offset:
                    print(f"[{stream}: {start-offset} earlier bytes expired]",file=sys.stderr,flush=True)
                target=sys.stdout.buffer if stream=="stdout" else sys.stderr.buffer
                target.write(body)
                target.flush()
                self.offsets[stream]=start+len(body)
                busy |= len(body)>=4096
                ended &= state==b"closed"
            if busy:
                continue
            return ended
        return False


def main():
    if "--stock-j13" in sys.argv[1:]:
        # The J13 still runs its stock Android OS, not the Diamond USB Debug daemon.
        helper=Path(__file__).resolve().parent.parent/"device/joinet-j13/deploy-app.py"
        argv=list(sys.argv[1:])
        argv.remove("--stock-j13")
        raise SystemExit(subprocess.call([sys.executable,str(helper),*argv]))
    parser = argparse.ArgumentParser(description=__doc__,epilog="For stock Joinet J13, use --stock-j13 with authorized ADB.")
    parser.add_argument("command", choices=COMMANDS + ("pair","unpair","push","pull","deploy","install","run","logs","app-status","stop","video"), nargs="?", default="status")
    parser.add_argument("paths", nargs="*", help="deploy SOURCE APP_ID, install FILE.apk|FILE.apkm [APP_ID], install FOLDER [APP_ID] --exec GAME.exe [--run], run/logs APP_ID")
    parser.add_argument("--port", help="Use a specific serial port")
    parser.add_argument("--json", action="store_true", help="Machine-readable discovery or application status")
    parser.add_argument("--name", help="Computer name shown on the handheld when pairing")
    parser.add_argument("--exec", dest="entry", metavar="PATH", help="Executable relative to the app package root")
    parser.add_argument("--kind", choices=APP_KINDS, help="Deployment type; .apk and .exe are inferred")
    parser.add_argument("--arg", action="append", default=[], metavar="VALUE", help="Literal app argument; repeat for each launcher argument")
    parser.add_argument("--run", action="store_true", help="Launch the app after deployment")
    parser.add_argument("-f","--follow", action="store_true", help="Follow diagnostics, launch logs or paired USB video (DVF1 on stdout)")
    args=parser.parse_intermixed_args()
    if args.command == "video" and sys.stdout.isatty():
        parser.error("video produces binary DVF1 frames. Pipe to receiver-sdl or redirect to a file.")
    counts={"push":2,"pull":2,"deploy":2,"install":2,"run":1,"logs":1,"app-status":1,"stop":1}
    if args.command in ("install","deploy") and args.paths and re.fullmatch(r"split_config\..+\.apk",Path(args.paths[0]).name,re.I):
        parser.error("This is a configuration split. Select the complete .apkm archive containing base.apk.")
    if args.command=="install" and len(args.paths)==1:
        stem=re.sub(r"[^a-zA-Z0-9._-]+","-",Path(args.paths[0]).stem).strip(".-")
        args.paths.append((stem or "diamond-app")[:64])
    if len(args.paths)!=counts.get(args.command,0):
        parser.error(f"{args.command} expects {counts.get(args.command,0)} arguments")
    if args.command=="install" and (args.entry or args.kind=="windows" or Path(args.paths[0]).is_dir()
                                    or Path(args.paths[0]).suffix.lower()==".exe"):
        # A Windows install publishes an entire portable app generation.
        # Launches use the saved relative entry, including on later runs.
        folder=Path(args.paths[0])
        if args.kind not in (None,"windows") or not folder.is_dir() or folder.is_symlink():
            parser.error("Windows install needs the app directory and --exec path/to/game.exe")
        if not args.entry:
            candidates=[p for p,is_dir in directory_tree(folder) if not is_dir and p.lower().endswith(".exe")]
            if len(candidates)!=1:
                parser.error("Select the Windows executable with --exec path/to/game.exe relative to the app directory")
            args.entry=candidates[0]
        args.entry=args.entry.replace("\\","/")
        if not args.entry.lower().endswith(".exe") or args.entry.startswith("/") or any(
                part in ("",".","..") or ":" in part for part in args.entry.split("/")):
            parser.error("--exec must name a relative .exe inside the Windows app directory")
        args.command,args.kind="deploy","windows"
    if args.arg and not (args.command=="run" or (args.command=="deploy" and args.run)):
        parser.error("--arg requires run or deploy --run")
    if len(args.arg)>32 or any("\0" in value for value in args.arg):
        parser.error("Invalid app argument list")
    if (args.entry or args.run or args.kind) and args.command!="deploy":
        parser.error("--exec, --kind and --run apply to deploy")
    if args.name and args.command!="pair":
        parser.error("--name applies to pair")
    if args.follow and (args.command in ("pair","unpair","devices","push","pull","install","app-status","stop") or (args.command=="deploy" and not args.run)):
        parser.error("--follow requires diagnostics, logs, run, or deploy --run")
    if args.json and args.command not in ("devices","app-status"):
        parser.error("--json applies to devices and app-status")
    if args.command=="devices":
        candidates=[args.port] if args.port else ports()
        if args.json:
            print(json.dumps([describe_port(port) for port in candidates]))
        else:
            output("".join(p+"\n" for p in candidates))
        return
    app=args.paths[-1] if args.command in ("deploy","install","run","logs","app-status","stop") else None
    logs=LaunchLogs(app) if app else None
    if app is not None and not re.fullmatch(r"(?!\.)[a-zA-Z0-9._-]{1,64}",app):
        parser.error("Invalid application ID")
    deployed=False
    retry_file, retry_offset, retry_count = None, -1, 0
    manifest_cache = {}
    started=False
    installing_since=None
    previous = ""
    last_error = None
    while True:
        try:
            candidates = [args.port] if args.port else ports()
            if len(candidates) > 1:
                raise SystemExit("Several Diamond devices are connected. Select one with --port.")
            if not candidates:
                raise OSError("No Diamond debug interface detected")
            # Writeback and atomic publication on a large SD card can take
            # tens of seconds. This limits an individual period of inactivity.
            transferring = args.command in ("push","pull","deploy","install") and not deployed
            with connection(candidates[0], io_timeout=120 if transferring else 3, transferring=transferring) as channel:
                caps, namespace=greet(channel)
                authenticated = authenticate(channel,caps,args.command=="pair",args.name,namespace=namespace)
                if not authenticated:
                    caps = [c for c in caps if c not in ("lan-data-v1", "lan-chunks-v1", "resume-v1")]
                if args.command == "video":
                    if not authenticated:
                        raise CommandError("USB video requires a paired device")
                    return video_stream(channel, caps, sys.stdout.buffer, args.follow)
                if args.command=="pair":
                    return
                if args.command=="unpair":
                    output(request(channel,"unpair"))
                    return
                if args.command in ("app-status","stop"):
                    if "control-v1" not in caps:
                        raise CommandError("Update the handheld firmware for application control")
                    verb="APPSTATUS" if args.command=="app-status" else "STOP"
                    result=reply_command(channel,f"{verb} {app}").decode()
                    if result:
                        output(result+"\n")
                    return
                if args.command in counts:
                    if args.command=="install" and "flash-diagnostics" in caps:
                        raise CommandError("USB is in diagnostics-only mode. Verified app storage is offline. Check the Diamond boot and apps images and the writable deployment volume.")
                    if args.command=="install" and ("apk-install-v1" not in caps or "logs-v3" not in caps):
                        raise CommandError("APK installation requires a matching Diamond apps image with APK Starter and ATL")
                    if args.command=="install" and Path(args.paths[0]).suffix.lower()==".apkm" and "apkm-install-v1" not in caps:
                        raise CommandError("Update the device’s Diamond boot and apps images for APKM installation")
                    if args.command in ("deploy","install") and not deployed:
                        operation(channel,"deploy",args.paths,caps,args.entry,"apk" if args.command=="install" else args.kind,
                                  manifest_cache=manifest_cache)
                        deployed=True
                        if args.command=="deploy" and not args.run:
                            return
                    if args.command=="install":
                        if not started:
                            # Never submit the install twice if its acknowledgement is lost.
                            started=True
                            installing_since=time.monotonic()
                            logs.run=reply_command(channel,"INSTALLAPK "+app).decode("ascii")
                            if not re.fullmatch(r"[0-9a-f]{16}",logs.run):
                                raise OSError("Invalid installer launch ID")
                        ended=logs.read(channel)
                        if ended:
                            try:
                                result=json.loads(reply_command(channel,f"RUNSTATUS {app} {logs.run}"))
                                code=result["exit_code"]
                                if code is not None and type(code) is not int:
                                    raise ValueError("non-integer installer status")
                            except (ValueError,TypeError,KeyError) as error:
                                raise OSError("Invalid installer status from the device") from error
                            if code is not None:
                                if code!=0:
                                    raise CommandError(f"APK installer exited with status {code}")
                                output(f"Installed {app}\n")
                                return
                        if time.monotonic()-installing_since>=APK_INSTALL_TIMEOUT:
                            raise CommandError("Install result timed out; check app-status or logs. The installer was not restarted.")
                    elif args.command in ("run","deploy","logs"):
                        if "logs-v3" not in caps:
                            if args.follow or args.arg or args.command=="logs":
                                raise CommandError("The running firmware does not support launch logs")
                            operation(channel,"run",[app],caps)
                            return
                        if args.command!="logs" and not started:
                            # Once a launch is submitted, a lost acknowledgement must never relaunch it.
                            command="START "+app
                            if args.arg:
                                if "argv-v1" not in caps:
                                    raise CommandError("Update the handheld firmware for launch arguments")
                                command="STARTV "+app+" "+" ".join(value.encode().hex() for value in args.arg)
                            started=True
                            logs.run=reply_command(channel,command).decode("ascii")
                            if not re.fullmatch(r"[0-9a-f]{16}",logs.run):
                                raise OSError("Invalid launch ID")
                            if not args.follow:
                                output(f"Queued {app} ({logs.run})\n")
                                return
                        if logs.read(channel) or not args.follow:
                            return
                    else:
                        operation(channel,args.command,args.paths,caps)
                        return
                else:
                    current=request(channel,args.command)
                    if current!=previous:
                        update=current if args.command in ("status","power","usb") else appended(previous,current)
                        output(update)
                    if not args.follow:
                        return
                    previous=current
                last_error=None
            time.sleep(.2 if app else 1)
        except ChunkInterrupted as error:
            # Only a pre-publication chunk may reconnect here. The device
            # authenticates again and checks the entire manifest before reuse.
            if error.target != retry_file or error.offset > retry_offset:
                retry_file, retry_offset, retry_count = error.target, error.offset, 0
            if retry_count >= 2:
                raise SystemExit(str(error)) from None
            retry_count += 1
            args.port = candidates[0]
            output(f"{error}. Reconnecting to resume deployment.\n")
            continue
        except (OSError, CommandError, subprocess.SubprocessError) as error:
            if args.command == "video" or not args.follow or isinstance(error, CommandError):
                raise SystemExit(str(error)) from None
            if str(error) != last_error:
                print(error, file=sys.stderr, flush=True)
            last_error = str(error)
            time.sleep(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (OSError, CommandError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error)) from None
    except ModuleNotFoundError as error:
        raise SystemExit("Windows serial transport requires pyserial (py -m pip install pyserial).") from error
