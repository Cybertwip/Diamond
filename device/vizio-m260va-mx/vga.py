# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""M260VA V2.19 X935 NOR service via the M260VA Mega adapter."""
from contextlib import contextmanager, suppress
import errno
import hashlib
import os
import re
import stat
import struct
import time

import stock

BLOCK = stock.BLOCK_BYTES
PAGE = 4096
# Decoded X935 +0x1000, containing the NOR command handlers.
CODE_SHA256 = "31f09a344132f9954b86c473ae2c7838deb9293e9e09d93ad117f9e1ec58b469"
PROJECT = "5387DTD_TPVLST_P_atdna"
BANNER = b"VZ1 MEGA2560"
DIAMOND_IMAGE = (stock.PACKAGE_DIR / stock.VGA_NAME).as_posix()
STOCK_IMAGE = "firmware/vizio-m260va-mx/VIZIO_M260VA.bin"
ROW = re.compile(rb"0x([0-9a-fA-F]{8}) \| " + b" ".join([rb"([0-9A-Fa-f]{8})"] * 4))
MAP_ROW = re.compile(rb"([0-9]+): 0x([0-9a-fA-F]{8}) - 0x([0-9a-fA-F]{8})")


def digest(data):
    return hashlib.sha256(data).hexdigest()


@contextmanager
def serial_link(port):
    if os.name == "nt":
        try:
            import serial
        except ImportError as exc:
            raise RuntimeError("Install pyserial for Windows serial access") from exc
        with serial.Serial(port, 115200, timeout=0.2, write_timeout=2) as channel:
            yield Link(lambda: channel.read(max(1, min(channel.in_waiting, 4096))), channel.write)
        return
    import fcntl
    import select
    import termios
    import tty
    try:
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    except OSError as exc:
        if exc.errno == errno.EBUSY:
            raise RuntimeError(f"{port} is busy. Close the other serial session before using Probe.") from exc
        raise
    exclusive = False
    try:
        if not os.isatty(fd):
            raise ValueError("Select a serial terminal")
        if hasattr(termios, "TIOCEXCL") and hasattr(termios, "TIOCNXCL"):
            fcntl.ioctl(fd, termios.TIOCEXCL)
            exclusive = True
        saved = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            config = termios.tcgetattr(fd)
            config[2] = termios.CLOCAL | termios.CREAD | termios.CS8
            config[4] = config[5] = termios.B115200
            termios.tcsetattr(fd, termios.TCSANOW, config)
            termios.tcflush(fd, termios.TCIFLUSH)

            def read():
                if not select.select([fd], [], [], 0.2)[0]:
                    return b""
                data = os.read(fd, 4096)
                if not data:
                    raise OSError(errno.ENXIO, "Mega disconnected")
                return data

            def write(data):
                if not select.select([], [fd], [], 2)[1]:
                    raise TimeoutError("Mega USB write timed out")
                return os.write(fd, data)

            yield Link(read, write)
        finally:
            try:
                termios.tcsetattr(fd, termios.TCSANOW, saved)
            except termios.error:
                pass  # unplugged during the operation
    except termios.error as exc:
        raise RuntimeError(f"Could not configure the Mega on {port}. Check USB and rescan. {exc}") from exc
    finally:
        if exclusive:
            with suppress(OSError):  # A removed USB device has no lock to clear.
                fcntl.ioctl(fd, termios.TIOCNXCL)
        os.close(fd)


class NoHandshake(TimeoutError):
    """USB accepted HELLO but returned no bytes while the Mega was starting."""


class Link:
    def __init__(self, read, write):
        self.read, self.write = read, write
        self.disconnected = False

    def handshake(self, report):
        # A resetting Mega may miss the first HELLO. Never retry a TV operation.
        try:
            self.request("HELLO", 4)
        except NoHandshake:
            report("No USB handshake yet. Retrying HELLO once on the same port.")
            self.request("HELLO", 4)

    def request(self, text, timeout=20):
        try:
            return self._exchange(text, timeout)
        except OSError as exc:
            if exc.errno in (errno.ENXIO, errno.ENODEV, errno.EIO):
                self.disconnected = True
                op = text.split()[0]
                raise ConnectionError(f"Mega USB connection lost during {op}. No command replayed. "
                                      "Check USB with VGA disconnected and use Probe.") from exc
            raise

    def _exchange(self, text, timeout):
        data = (text + "\n").encode("ascii")
        if self.write(data) != len(data):
            raise OSError("Incomplete Mega request")
        deadline = time.monotonic() + timeout
        reply = bytearray()
        op = text.split()[0]
        while time.monotonic() < deadline:
            reply.extend(self.read())
            if len(reply) > 16384:
                raise ValueError(f"Oversized response to {op}")
            if reply.endswith(b"\nERROR\n"):
                if op == "LISTEN":
                    raise ValueError("The Mega responded, but no matching MT5387 boot banner arrived on RX1 in 60 seconds.")
                if op == "BOOT":
                    raise ValueError("The Mega responded, but the MT5387 banner or DTV prompt was missing. "
                                     "Confirm the receive path with Listen only first.")
                raise ValueError(f"Mega stopped during {op}. Check wiring, boot banner and console echo.")
            if op == "HELLO":
                if reply.endswith(b"\n"):
                    if reply.rstrip(b"\r\n") != BANNER:
                        raise ValueError("Wrong Mega firmware. Upload the M260VA sketch first.")
                    return b""
            elif reply.endswith(b"\nOK\n"):
                return bytes(reply[:-4])
        if op == "HELLO":
            error = TimeoutError if reply else NoHandshake
            raise error("No complete HELLO from the Mega over USB. Disconnect VGA, close serial monitors and use Probe.")
        raise TimeoutError(f"No complete USB reply from the Mega during {op}. The TV result is unknown.")

    def console(self, text):
        reply = self.request(text)
        if not reply.endswith(b"DTV>") or re.search(rb"fail|error|invalid|return value", reply, re.I):
            raise ValueError(f"Unexpected X935 reply to {text}: {reply[:150]!r}")
        return reply[:-4].strip().replace(b"\r", b"")

    def identify(self):
        self.request("BOOT", 68)
        code = parse_dump(self.console("CODE"), 0xd01000)
        if digest(code) != CODE_SHA256:
            raise ValueError("Unrecognized running X935 NOR handlers")
        check_map(self.console("MAP"))

    def dump(self, base):
        return b"".join(parse_dump(self.console(f"DUMP {page:02x}"), page * PAGE)
                        for page in range(base, base + BLOCK // PAGE))

    def read_block(self, index):
        reply = self.console(f"FETCH {index:02x}")
        if reply != b"NorFlash read successfully.":
            raise ValueError(f"NOR read {index} was not acknowledged: {reply[:150]!r}")
        return self.dump(0x10)

    def write_block(self, index, data):
        if not stock.FIRM <= index * BLOCK < stock.RESOURCES or len(data) != BLOCK:
            raise ValueError("Write outside the P935 firmware area")
        self.request(f"BEGIN {index:02x}")
        for offset in range(0, BLOCK, 128):
            self.request(f"LOAD {offset:04x} {data[offset:offset+128].hex()}")
        if self.dump(0x20) != data:
            raise ValueError(f"RAM staging mismatch before NOR block {index}")
        reply = self.console(f"BURN {index:02x} {index ^ 255:02x}")
        if (b"0x00020000 - 0x0002ffff ... writing done" not in reply.lower()
                or not reply.endswith(b"NorFlash wrnoe successfully.")):
            raise ValueError(f"NOR block {index} write unconfirmed. Do not retry automatically.")
        if self.read_block(index) != data:
            raise ValueError(f"NOR readback mismatch at block {index}. Keep the backup.")


def parse_dump(reply, address):
    rows = reply.splitlines()
    if len(rows) != PAGE // 16:
        raise ValueError(f"Incomplete X935 dump at {address:#x}")
    result = bytearray()
    for row in rows:
        match = ROW.fullmatch(row.strip())
        if not match or int(match[1], 16) != address + len(result):
            raise ValueError(f"Invalid X935 dump row at {address + len(result):#x}")
        result.extend(struct.pack("<4I", *(int(n, 16) for n in match.groups()[1:])))
    return bytes(result)


def check_map(reply):
    actual = []
    for line in reply.splitlines():
        match = MAP_ROW.fullmatch(line.strip())
        if match:
            actual.append((int(match[1]), int(match[2], 16), int(match[3], 16)))
    expected = [(i, i * BLOCK, (i + 1) * BLOCK - 1) for i in range(stock.NOR_SIZE // BLOCK)]
    if actual != expected or not reply.endswith(b"Total NorFlash size is 0x00800000(8 MB)"):
        raise ValueError("Expected 128 contiguous 64 KiB NOR erase blocks on an 8 MiB TV")


def default_image(roots, *, stock_only=False):
    for name in ((STOCK_IMAGE,) if stock_only else (DIAMOND_IMAGE, STOCK_IMAGE)):
        for root in roots:
            path = root / name
            if path.is_file() and not path.is_symlink():
                return path
    return None


def diamond_program(component):
    program = stock.decode_p935(component)
    if not program.startswith(stock.WARM_ID, 4):
        raise ValueError("Expected the fitted Diamond MT5387 warm entry")
    at = program.find(b"DMLX0001vizio-m260va-mx\0")
    if at < 0 or at + 128 > len(program):
        raise ValueError("Missing embedded M260VA Linux diagnostic")
    version, size = struct.unpack_from("<II", program, at + 24)
    payload = program[at+128:at+128+size]
    if (not version or not size or len(payload) != size
            or hashlib.sha256(payload).digest() != program[at+32:at+64]):
        raise ValueError("Invalid embedded M260VA diagnostic")


def nor_component(data):
    loader = stock.decode_loader(data)
    if digest(loader) != stock.VA_LOADER_SHA256:
        raise ValueError("Incompatible Vizio VA X935 loader")
    size, = struct.unpack_from("<I", data, stock.FIRM+4)
    end = stock.FIRM + stock.HEADER_BYTES + size
    if end > stock.RESOURCES or data[end:stock.RESOURCES].strip(b"\xff"):
        raise ValueError("Unexpected data following the P935 component")
    if not data.startswith(b"PQHD", stock.PICTURE):
        raise ValueError("Missing picture settings header")
    return data[stock.FIRM:end]


def image_bytes(path, *, stock_only=False):
    info = path.lstat()
    if stock_only and info.st_size != stock.NOR_SIZE:
        raise ValueError("Direct recovery requires a full 8 MiB stock backup from this TV.")
    if not stat.S_ISREG(info.st_mode) or not stock.HEADER_BYTES <= info.st_size <= stock.NOR_SIZE:
        raise ValueError("Select a fitted Diamond P935 image or an 8 MiB M260VA NOR backup")
    data = path.read_bytes()
    if data.startswith(b"P935") and not stock_only:
        diamond_program(data)
        return data
    if len(data) != stock.NOR_SIZE:
        raise ValueError("Expected a fitted Diamond P935 image or an 8 MiB NOR backup. QEMU binaries are unsupported.")
    component = nor_component(data)
    program = stock.decode_p935(component)
    if program.startswith(stock.WARM_ID, 4):
        if stock_only:
            raise ValueError("Choose a known-good stock backup for direct SPI recovery.")
        diamond_program(component)
    else:
        stock.stock_identity(program)
        if stock.identify_project(stock.decode_loader(data), program) != PROJECT:
            raise ValueError("Incompatible Vizio VA project")
    return data


def target_bytes(current, image):
    if len(image) == stock.NOR_SIZE:
        return image
    # A fitted component inherits the TV's own loader, resources and settings.
    # Only the length and checksum can differ in the P935 header.
    original = nor_component(current)
    stock.decode_p935(original)
    for start, end in ((0, 4), (8, 24), (28, stock.HEADER_BYTES)):
        if original[start:end] != image[start:end]:
            raise ValueError("The TV's P935 header differs from the fitted image")
    return (current[:stock.FIRM] + image.ljust(stock.RESOURCES-stock.FIRM, b"\xff")
            + current[stock.RESOURCES:])


def changed_blocks(before, target):
    if len(before) != stock.NOR_SIZE or len(target) != stock.NOR_SIZE:
        raise ValueError("Incomplete NOR input")
    if before[:stock.FIRM] != target[:stock.FIRM] or before[stock.RESOURCES:] != target[stock.RESOURCES:]:
        raise ValueError("Boot, resource or settings bytes differ. Use a matching backup from this TV.")
    # Commit the P935 header last. This is a single-bank update.
    return [i for i in reversed(range(stock.FIRM // BLOCK, stock.RESOURCES // BLOCK))
            if before[i*BLOCK:(i+1)*BLOCK] != target[i*BLOCK:(i+1)*BLOCK]]


def snapshot(link, report, label):
    data = bytearray()
    count = stock.NOR_SIZE // BLOCK
    for i in range(count):
        block = link.read_block(i)
        if len(block) != BLOCK:
            raise ValueError(f"Short NOR block {i}")
        data.extend(block)
        report(f"{label}  {i+1}/{count}")
    return bytes(data)


def backup(link, path, report):
    if path.exists() or path.is_symlink():
        raise ValueError(f"Backup must be a new file: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    current = snapshot(link, report, "Reading NOR")
    if snapshot(link, report, "Checking NOR") != current:
        raise ValueError("Two NOR reads differ. Check the UART link before programming.")
    return save_backup(path, current, report)


def save_backup(path, current, report):
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600), "wb") as f:
        f.write(current)
        f.flush()
        os.fsync(f.fileno())
    if path.read_bytes() != current:
        raise ValueError("Backup file failed verification")
    report(f"Backup verified  {path}  SHA-256 {digest(current)}")
    return current


def program(link, current, target, report):
    changes = changed_blocks(current, target)
    if not changes:
        report("The TV already matches the image. No NOR writes.")
        return
    for n, index in enumerate(changes, 1):
        start = index * BLOCK
        report(f"Programming block {index}  {n}/{len(changes)}")
        if link.read_block(index) != current[start:start+BLOCK]:
            raise ValueError(f"NOR block {index} changed after backup")
        link.write_block(index, target[start:start+BLOCK])
    if snapshot(link, report, "Final readback") != target:
        raise ValueError("Final 8 MiB NOR verification failed")
    report(f"Verified all 8 MiB after programming {len(changes)} blocks.")
