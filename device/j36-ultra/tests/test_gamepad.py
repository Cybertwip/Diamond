"""J36 wiring and ARM Linux evdev -> app-runner -> SDL game controller tests.

Run the wiring test with python3 test_gamepad.py. For the integration test use
a private mount namespace on Linux with uinput, J36_APP_RUNTIME pointing to a
staged system/apps, and J36_GAMEPAD_FIXTURE containing the production app-runner,
gamepad-sdl (built against the staged SDL) and the VM fixture's fb.so.
"""
import contextlib
import fcntl
import os
from pathlib import Path
import re
import select
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time
import unittest

BOARD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BOARD))
import generate_dts


def wiring():
    dts = generate_dts.generate(generate_dts.read_sources(BOARD / "mvii-board"))

    def cells(name, width):
        values = re.search(r"j36," + name + r" = <([^>]+)>", dts)[1].split()
        return list(zip(*[iter(int(v, 0) for v in values)] * width))

    return dict(cells("direct-key-map", 2)), dict(cells("matrix-key-map", 2)), cells("axis-map", 3)


class Wiring(unittest.TestCase):
    def test_stock_controls(self):
        direct, matrix, axes = wiring()
        self.assertEqual(direct, {93: 0x220, 45: 0x221, 20: 0x222, 8: 0x223,
                                  7: 0x13d, 46: 0x13e, 0: 88})
        self.assertEqual(matrix, {0: 0x136, 1: 0x138, 2: 0x137, 3: 0x139,
                                  9: 0x133, 10: 0x134, 11: 0x131, 12: 0x130,
                                  27: 114, 28: 115, 29: 0x13a, 30: 0x13b, 31: 139})
        self.assertEqual(axes, [(15, 0, 1), (14, 1, 1), (12, 3, 0), (13, 4, 0)])


class VirtualInput:
    def __init__(self, directory, name, bus, vendor, product, *, keys=(), axes=(), rel=(), switches=()):
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        self.node = None
        try:
            for kind, request, codes in ((1, 101, keys), (3, 103, axes),
                                         (2, 102, rel), (5, 109, switches)):
                if not codes:
                    continue
                fcntl.ioctl(self.fd, 0x40045564, kind)  # UI_SET_EVBIT
                for code in codes:
                    fcntl.ioctl(self.fd, 0x40045500 + request, code)
            maxima, minima = [0] * 64, [0] * 64
            for code in axes:
                maxima[code], minima[code] = 4096, -4096
            # struct uinput_user_dev, followed by UI_DEV_CREATE.
            os.write(self.fd, struct.pack("=80s4HI256i", name.encode(), bus, vendor, product, 1,
                                          0, *maxima, *minima, *([0] * 128)))
            fcntl.ioctl(self.fd, 0x5501)
            sysname = bytearray(64)
            fcntl.ioctl(self.fd, 0x8040552c, sysname)  # UI_GET_SYSNAME
            path = Path("/sys/class/input") / bytes(sysname).split(b"\0")[0].decode()
            event, = path.glob("event*")
            self.node = directory / event.name
            major, minor = map(int, (event / "dev").read_text().split(":"))
            os.mknod(self.node, stat.S_IFCHR | 0o600, os.makedev(major, minor))
        except BaseException:
            self.close()
            raise

    def send(self, *events):
        # Native input_event (including the ARM32 kernel's two 32-bit time fields).
        for kind, code, value in (*events, (0, 0, 0)):
            os.write(self.fd, struct.pack("@llHHi", 0, 0, kind, code, value))

    def close(self):
        if self.fd >= 0:
            if self.node:
                self.node.unlink(missing_ok=True)
            os.close(self.fd)
            self.fd = -1


@unittest.skipUnless(os.environ.get("J36_GAMEPAD_FIXTURE"), "requires the Linux ARM app fixture")
class GamepadApplication(unittest.TestCase):
    def test_deployed_game(self):
        fixture = Path(os.environ["J36_GAMEPAD_FIXTURE"]).resolve()
        runtime = Path(os.environ["J36_APP_RUNTIME"]).resolve()
        direct, matrix, axes = wiring()
        codes = direct.values() | matrix.values() if False else set(direct.values()) | set(matrix.values())
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            root = Path(tmp) / "root"
            for name in ("dev/input", "etc", "run/diamond-library-card/.diamond-deploy/files", "usb/system/apps", "run/diamond-library-card/.diamond-deploy/apps"):
                (root / name).mkdir(parents=True, exist_ok=True)
            apps = root / "usb/system/apps"

            def bind(source, target):
                subprocess.run(["mount", "--bind", source, target], check=True)
                stack.callback(subprocess.run, ["umount", target], check=True)

            # The runner makes / private after entering its mount namespace.
            bind(root, root)
            bind(runtime, apps)
            packages = root / "run/diamond-library-card/.diamond-deploy/apps"
            shutil.copy(fixture / "app-runner", root / "runner")
            shutil.copy(fixture / "gamepad-sdl", packages / "probe")
            shutil.copy(fixture / "fb.so", root / "fb.so")
            for name in ("null", "zero", "urandom", "random"):
                target = root / "dev" / name
                target.touch()
                bind(Path("/dev") / name, target)
            (root / "dev/fb0").write_bytes(bytes(1296 * 242))
            (root / "etc/resolv.conf").touch()

            def device(*args, **kwargs):
                pad = VirtualInput(root / "dev/input", *args, **kwargs)
                stack.callback(pad.close)
                return pad

            builtin = device("J36 Ultra built-in gamepad", 0x19, 0x2454, 0x6500,
                             keys={k for k in codes if k >= 0x100}, axes=[a[1] for a in axes])
            system = device("J36 Ultra system keys", 0x19, 0, 0, keys={k for k in codes if k < 0x100})
            keyboard = device("USB keyboard", 3, 1, 1, keys=[1, 15, 28, 30, 50, 116, 125, 126])
            device("USB mouse", 3, 1, 2, rel=[0, 1], keys=[0x110])
            device("Composite input", 3, 1, 3, keys=[0x130, 30, 115], axes=[0, 1])
            device("Old mixed J36 gamepad", 0x19, 0x2454, 0x6500, keys=[0x130, 0x13c], axes=[0, 1])
            device("Headphone jack", 0x19, 0, 0, switches=[2])

            def enter_fixture():
                os.chroot(root)
                os.chdir("/")

            parent, child = socket.socketpair()
            stack.callback(parent.close)
            with child:
                process = subprocess.Popen(["/runner", "debug-app", "probe"], stdin=child, stdout=subprocess.PIPE,
                                           env={"LD_PRELOAD": "/fb.so"}, preexec_fn=enter_fixture)
            def stop():
                parent.close()
                process.wait(timeout=10)
                process.stdout.close()
            stack.callback(stop)

            buffered = b""
            def expect(line):
                nonlocal buffered
                deadline = time.monotonic() + 20
                while True:
                    while b"\n" not in buffered:
                        wait = max(0, deadline - time.monotonic())
                        self.assertTrue(select.select([process.stdout], [], [], wait)[0], f"waiting for {line}")
                        chunk = os.read(process.stdout.fileno(), 4096)
                        self.assertTrue(chunk, f"game exited while waiting for {line}")
                        buffered += chunk
                    actual, buffered = buffered.split(b"\n", 1)
                    if actual.decode() == line:
                        return
                    # SDL may publish initial axis states while opening a pad.
                    self.assertRegex(actual.decode(), r"^pad [0-9a-f]{4} (left|right|.*trigger)(x|y)? 0$")

            expect("pad added 2454")
            parent.settimeout(20)
            live = b""
            while b"H\n" not in live:
                block = parent.recv(128)
                self.assertTrue(block, "runner stopped before the GUI showed its first frame")
                live += block
            self.assertEqual(stat.S_IMODE(builtin.node.stat().st_mode), 0o600)
            for code in (88, 114, 115, 139):
                system.send((1, code, 1), (1, code, 0))
            for code, name in [(1, "Escape"), (15, "Tab"), (28, "Return"), (50, "M")]:
                keyboard.send((1, code, 1), (1, code, 0))
                expect(f"key {name} 1")
                expect(f"key {name} 0")
            for meta, name in [(125, "Left GUI"), (126, "Right GUI")]:
                keyboard.send((1, meta, 1), (1, 50, 1), (1, meta, 0), (1, 50, 0))
                expect(f"key {name} 1")
                expect(f"key {name} 0")
            for code, button in [(matrix[k], v) for k, v in [
                (12, "a"), (11, "b"), (9, "x"), (10, "y"), (0, "leftshoulder"),
                (2, "rightshoulder"), (29, "back"), (30, "start")]] + [
                    (direct[k], v) for k, v in [(7, "leftstick"), (46, "rightstick"),
                    (93, "dpup"), (45, "dpdown"), (20, "dpleft"), (8, "dpright")]]:
                for state in (1, 0):
                    builtin.send((1, code, state))
                    expect(f"pad 2454 {button} {state}")
            for bit, name in [(1, "lefttrigger"), (3, "righttrigger")]:
                for pressed in (1, 0):
                    builtin.send((1, matrix[bit], pressed))
                    expect(f"pad 2454 {name} {32767 * pressed}")
            for (_, axis, _), name in zip(axes, ["leftx", "lefty", "rightx", "righty"]):
                for value, target in [(4096, 32767), (-4096, -32768), (0, 0)]:
                    builtin.send((3, axis, value))
                    expect(f"pad 2454 {name} {target}")
            builtin.send((1, direct[93], 1), (1, direct[8], 1))
            expect("pad 2454 dpup 1")
            expect("pad 2454 dpright 1")
            usb = device("USB gamepad fixture", 3, 0x1209, 1, keys=[0x130, 0x131, 0x13b], axes=[0, 1])
            expect("pad added 1209")
            usb.send((1, 0x130, 1))
            expect("pad 1209 a 1")
            usb.send((1, 0x130, 0))
            expect("pad 1209 a 0")
            usb.close()
            expect("pad removed 1209")
            builtin.send((1, matrix[29], 1), (1, matrix[30], 1))
            self.assertEqual(process.wait(timeout=15), 0)


if __name__ == "__main__":
    unittest.main()
