"""End-to-end tests using the Linux dummy_hcd virtual bus and real gadget service.

Run as root with J36_USB_GAMEPAD pointing to the service binary in an isolated
Linux VM with dummy_udc.0, uinput, configfs, usb_f_fs and usb_f_hid available.
"""
import ctypes
import os
from pathlib import Path
import select
import struct
import subprocess
import tempfile
import time
import unittest

from test_gamepad import VirtualInput, wiring


def until(lookup, proc):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"controller exited with {proc.returncode}")
        result = lookup()
        if result:
            return result
        time.sleep(0.02)
    raise TimeoutError("USB enumeration timed out")


def transfer(fd, endpoint, data):
    class Bulk(ctypes.Structure):
        _fields_ = [("ep", ctypes.c_uint), ("length", ctypes.c_uint),
                    ("timeout", ctypes.c_uint), ("data", ctypes.c_void_p)]
    request = Bulk(endpoint, len(data), 2000, ctypes.addressof(data))
    return usbio(fd, 0xc0005502 | ctypes.sizeof(request) << 16, request)


def control_in(fd, kind, request, value, index):
    class Setup(ctypes.Structure):
        _fields_ = [("kind", ctypes.c_uint8), ("request", ctypes.c_uint8),
                    ("value", ctypes.c_uint16), ("index", ctypes.c_uint16),
                    ("length", ctypes.c_uint16), ("timeout", ctypes.c_uint),
                    ("data", ctypes.c_void_p)]
    buf = ctypes.create_string_buffer(64)
    setup = Setup(kind, request, value, index, len(buf), 2000, ctypes.addressof(buf))
    length = usbio(fd, 0xc0005500 | ctypes.sizeof(setup) << 16, setup)
    return buf.raw[:length]


def usbio(fd, request, arg):
    libc = ctypes.CDLL(None, use_errno=True)
    rc = libc.ioctl(fd.fileno(), ctypes.c_ulong(request), ctypes.byref(arg))
    if rc < 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    return rc


@unittest.skipUnless(os.environ.get("J36_USB_GAMEPAD"), "requires the virtual USB fixture")
class Controller(unittest.TestCase):
    def exercise(self, mode):
        direct, matrix, axes = wiring()
        with tempfile.TemporaryDirectory() as directory:
            pad = VirtualInput(Path(directory), "J36 fixture", 0x19, 0x2454, 0x6500,
                               keys=set(direct.values()) | set(matrix.values()),
                               axes=[code for _, code, _ in axes])
            self.addCleanup(pad.close)
            proc = subprocess.Popen([os.environ["J36_USB_GAMEPAD"], mode, "dummy_udc.0", "virtua-fixture"])
            def cleanup():
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                subprocess.run([os.environ["J36_USB_GAMEPAD"], "--clean"], check=True)
            self.addCleanup(cleanup)
            device = until(lambda: next((p.parent for p in Path("/sys/bus/usb/devices").glob("*/serial")
                                         if p.read_text().strip() == "virtua-fixture"), None), proc)
            if mode == "hid":
                node = until(lambda: next(iter(device.glob("*:*/**/hidraw/hidraw*")), None), proc)
                fd = open(Path("/dev") / node.name, "rb", buffering=0)
            else:
                usb = Path("/dev/bus/usb") / f"{int((device/'busnum').read_text()):03}" / f"{int((device/'devnum').read_text()):03}"
                fd = open(usb, "r+b", buffering=0)
            self.addCleanup(fd.close)
            if mode == "gip":
                iface, = device.glob("*:1.0")
                self.assertEqual((iface / "bInterfaceSubClass").read_text().strip(),"47")
                compatibility, = device.glob("*:1.1")
                self.assertEqual((compatibility / "bInterfaceClass").read_text().strip(),"03")
                usbio(fd, 0x8004550f, ctypes.c_uint(0))  # USBDEVFS_CLAIMINTERFACE
                ms = control_in(fd, 0x80, 6, 0x03ee, 0)
                self.assertEqual(ms[2:16], "MSFT100".encode("utf-16-le"))
                compat = control_in(fd, 0xc0, ms[16], 0, 4)
                self.assertEqual(compat[18:26], b"WINUSB\0\0")
                msg = ctypes.create_string_buffer(64)
                self.assertEqual(transfer(fd, 0x81, msg), 18)
                self.assertEqual(msg.raw[0], 2)
                self.assertEqual(transfer(fd, 2, ctypes.create_string_buffer(bytes([5,32,1,1,0]),5)), 5)

            # Queue a tap without a delay between press and release.
            pad.send((1, 0x130, 1), (3, 0, 4096))
            pad.send((1, 0x130, 0))
            states = []
            deadline = time.monotonic() + 3
            while states != [True, False] and time.monotonic() < deadline:
                if mode == "gip":
                    n = transfer(fd, 0x81, msg)
                    if n != 18 or msg.raw[0] != 0x20:
                        continue
                    data, button, axis = msg.raw, 4, 10
                    down = bool(data[button] & 16)
                else:
                    self.assertTrue(select.select([fd], [], [], 2)[0])
                    data, axis = fd.read(64), 3
                    self.assertEqual(len(data),15)
                    down = bool(data[0] & 1)
                if struct.unpack_from("<h", data, axis)[0] == 32767 and (states or down):
                    if not states or states[-1] != down:
                        states.append(down)
            self.assertEqual(states, [True, False])

    def test_hid(self): self.exercise("hid")
    def test_gip(self): self.exercise("gip")


if __name__ == "__main__":
    unittest.main()
