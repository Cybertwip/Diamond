# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Offline tests for the packaged M260VA flash path. Never open hardware."""
from contextlib import contextmanager, nullcontext
import errno
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
BOARD = HERE.parent / "device/vizio-m260va-mx"
sys.path.insert(0, str(BOARD))
import stock
import vga
import direct_spi
spec = importlib.util.spec_from_file_location("vizio_flash", BOARD / "flash.py")
flash = importlib.util.module_from_spec(spec)
spec.loader.exec_module(flash)
sys.path.pop(0)


class VizioHostTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Unix callout names")
    def test_magnos_discovery_without_arduino_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("cu.BLTH", "cu.Bluetooth-Incoming-Port", "cu.debug-console", "tty.usbmodem1"):
                (root / name).touch()
            self.assertEqual(flash.serial_ports(root), [])
            for name in ("cu.usbmodem1", "cu.wchusbserial42", "ttyACM0", "ttyUSB0"):
                (root / name).touch()
            ports = flash.serial_ports(root)
            self.assertEqual(len(ports), 4)
            with patch.object(flash, "serial_ports", return_value=ports), \
                    patch.object(flash, "arduino", side_effect=RuntimeError("Discovery failed")):
                self.assertEqual(list(flash.ports()), ports)

    def test_native_ports_survive_partial_cli_detection(self):
        native = ["/dev/cu.usbmodem1", "/dev/cu.usbserial2"]
        row = {"port": {"address": "/dev/tty.usbmodem1"}, "matching_boards": [{"fqbn": flash.BOARD}]}
        for listing in ([row], {"detected_ports": [row]}):
            with patch.object(flash, "serial_ports", return_value=native), \
                    patch.object(flash, "arduino", return_value=json.dumps(listing)):
                self.assertEqual(flash.ports(), {native[0]: [flash.BOARD], native[1]: []})

    def test_picker_prefers_fitted_component_then_stock_then_blank(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            warm = root / vga.DIAMOND_IMAGE
            self.assertEqual(warm, root / "build/package/armv5te/vizio-m260va-mx/diamond-vga.p935")
            warm.parent.mkdir(parents=True)
            stage = root / "build/stage/armv5te/vizio-m260va-mx"
            (stage / "warm").mkdir(parents=True)
            (stage / "diamond-virt.bin").write_bytes(b"QEMU")
            (stage / "warm/diamond-vga.p935").write_bytes(b"stale")
            self.assertIsNone(vga.default_image([root]))
            backup = root / vga.STOCK_IMAGE
            backup.parent.mkdir(parents=True)
            backup.touch()
            self.assertEqual(vga.default_image([root]), backup)
            warm.touch()
            self.assertEqual(vga.default_image([root]), warm)
            self.assertEqual(vga.default_image([root], stock_only=True), backup)
            backup.unlink()
            self.assertIsNone(vga.default_image([root], stock_only=True))

    def test_component_integrity_and_merge_with_live_nor(self):
        original = bytearray(stock.HEADER_BYTES)
        for at, value in [(0, b"P935"), (32, b"TPV"), (48, b"VIZIO_VA"), (80, b"IDTV")]:
            original[at:at+len(value)] = value
        struct.pack_into("<II", original, 8, 2, 0x10000)
        payload = b"diagnostic data"
        header = struct.pack("<8s16sII32s", b"DMLX0001", b"vizio-m260va-mx", 1,
                             len(payload), bytes.fromhex(vga.digest(payload)))
        program = bytes(4) + stock.WARM_ID + header + bytes(64) + payload
        component = next(stock.tpv.records(stock.warm_record(original, program))).payload()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.p935"
            path.write_bytes(component)
            self.assertEqual(vga.image_bytes(path), component)
            path.write_bytes(component[:-1])
            with self.assertRaisesRegex(ValueError, "P935"):
                vga.image_bytes(path)
            path.write_bytes(b"QEMU" * 14500)
            with self.assertRaisesRegex(ValueError, "QEMU"):
                vga.image_bytes(path)
        data = b"a" * stock.NOR_SIZE
        with patch.object(vga, "nor_component", return_value=component):
            result = vga.target_bytes(data, component)
            self.assertEqual(result[:stock.FIRM], data[:stock.FIRM])
            self.assertEqual(result[stock.RESOURCES:], data[stock.RESOURCES:])
            self.assertTrue(result.startswith(component, stock.FIRM))
            self.assertEqual(result[stock.FIRM+len(component):stock.RESOURCES].strip(b"\xff"), b"")
            with self.assertRaisesRegex(ValueError, "header differs"):
                vga.target_bytes(data, b"bad" + component[3:])

    def test_mega_upload_is_isolated_and_verified(self):
        calls = []

        def arduino(*args, cache=None):
            calls.append(args)
            source = args[-1]
            self.assertNotEqual(source, flash.SKETCH.parent)
            self.assertEqual((source / "M260VA.ino").read_bytes(), flash.SKETCH.read_bytes())
            self.assertEqual(args[args.index("--fqbn")+1], "arduino:avr:mega:cpu=atmega2560")
            self.assertEqual(args[args.index("--build-path")+1], source.parent / "build")
            if args[0] == "compile":
                self.assertEqual(cache, source.parent / "cache")
            return ""

        port = "/dev/example"
        with patch.object(flash, "ports", return_value={port: ["arduino:avr:mega"]}), \
                patch.object(flash, "arduino", side_effect=arduino):
            flash.sketch(port, Mock())
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], "compile")
        self.assertEqual(calls[1][:4], ("upload", "--verify", "--port", port))
        self.assertFalse(calls[0][-1].exists())

    def test_wrong_board_and_cancel_never_upload(self):
        with patch.object(flash, "ports", return_value={"P": ["arduino:avr:uno"], "Q": []}), \
                patch.object(flash, "sketch") as compile_sketch:
            for port in ("P", "missing"):
                with self.assertRaises(ValueError):
                    flash.check_port(port)
            with self.assertRaisesRegex(ValueError, "cancel"):
                flash.execute("upload", "Q", None, None, False, Mock(), Mock(side_effect=ValueError("cancel")))
            compile_sketch.assert_not_called()

    def test_offline_check_and_invalid_image_do_no_io(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(flash, "ports") as ports, \
                patch.object(vga, "serial_link") as serial:
            bad = Path(tmp) / "upgrade.pkg"
            bad.write_bytes(b"BDC\tCDB\t")
            with self.assertRaisesRegex(ValueError, "8 MiB"):
                flash.main(["flash", "--image", str(bad), "--dry-run"])
            with patch.object(vga, "image_bytes", return_value=bytes(stock.NOR_SIZE)), patch("builtins.print"):
                flash.main(["flash", "--image", "local.bin", "--dry-run"])
            ports.assert_not_called()
            serial.assert_not_called()

    def test_double_read_must_match_and_backup_is_exclusive(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "stock.bin"
            link = Mock()
            link.read_block.return_value = bytes(vga.BLOCK)
            with patch.object(vga, "snapshot", side_effect=[b"one", b"two"]):
                with self.assertRaisesRegex(ValueError, "reads differ"):
                    vga.backup(link, dest, Mock())
            self.assertFalse(dest.exists())
            vga.backup(link, dest, Mock())
            self.assertEqual(dest.read_bytes(), bytes(stock.NOR_SIZE))
            with self.assertRaisesRegex(ValueError, "new file"):
                vga.backup(link, dest, Mock())
            self.assertEqual(link.read_block.call_count, 256)

    def test_protected_bytes_noop_and_changed_block_order(self):
        before = bytes(stock.NOR_SIZE)
        target = bytearray(before)
        link = Mock()
        vga.program(link, before, before, Mock())
        self.assertEqual(link.mock_calls, [])
        target[stock.FIRM] = 1
        target[stock.RESOURCES-1] = 1
        self.assertEqual(vga.changed_blocks(before, target), [0x5d, 3])
        for i in (0, stock.FIRM-1, stock.RESOURCES, stock.CONFIG, -1):
            target[i] = 1
            with self.assertRaisesRegex(ValueError, "settings bytes differ"):
                vga.program(link, before, target, Mock())
            target[i] = 0
        link.read_block.return_value = b"unexpected"
        with self.assertRaisesRegex(ValueError, "changed after backup"):
            vga.program(link, before, target, Mock())
        link.write_block.assert_not_called()

    def test_reject_incomplete_or_shifted_dump_and_geometry(self):
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            vga.parse_dump(b"", 0)
        with self.assertRaisesRegex(ValueError, "Invalid"):
            vga.parse_dump(b"0x00000000 | 00000000 00000000 00000000 00000000\n" * 256, 0)
        with self.assertRaisesRegex(ValueError, "128 contiguous"):
            vga.check_map(b"00: 0x00000000 - 0x0000ffff\nTotal NorFlash size is 0x00800000(8 MB)")

    def test_host_rejects_wrong_firmware_and_short_writes(self):
        with self.assertRaisesRegex(ValueError, "Wrong Mega"):
            vga.Link(lambda: b"other\n", len).request("HELLO")
        with self.assertRaisesRegex(OSError, "Incomplete Mega"):
            vga.Link(Mock(), lambda _: 0).request("FETCH 00")

    def test_only_an_unanswered_usb_hello_retries_once(self):
        report = Mock()
        write = Mock(side_effect=len)
        read = Mock(return_value=vga.BANNER + b"\r\n")
        with patch.object(vga.time, "monotonic", side_effect=[0, 5, 5, 6]):
            vga.Link(read, write).handshake(report)
        self.assertEqual([c.args[0] for c in write.call_args_list], [b"HELLO\n"] * 2)
        report.assert_called_once()
        write.reset_mock()
        with patch.object(vga.time, "monotonic", side_effect=[0, 5, 5, 10]):
            with self.assertRaisesRegex(TimeoutError, "HELLO.*USB"):
                vga.Link(read, write).handshake(report)
        self.assertEqual(write.call_count, 2)
        for fail in (TimeoutError("USB write timed out"), OSError(errno.ENXIO, "unplugged")):
            write = Mock(side_effect=fail)
            with self.assertRaises(OSError):
                vga.Link(read, write).handshake(report)
            write.assert_called_once()

    def test_lost_usb_never_replays_a_tv_request(self):
        for cmd in ("LISTEN", "BOOT", "BURN 03 fc"):
            write = Mock(side_effect=len)
            link = vga.Link(Mock(side_effect=OSError(errno.ENXIO, "Device not configured")), write)
            with self.assertRaisesRegex(ConnectionError, "USB connection lost during " + cmd.split()[0]):
                link.request(cmd)
            write.assert_called_once_with((cmd + "\n").encode())
        write = Mock(side_effect=len)
        link = vga.Link(Mock(side_effect=[vga.BANNER + b"\n", OSError(errno.EIO, "USB lost")]), write)
        with patch.object(flash, "check_port"), patch.object(flash.time, "sleep"), \
                patch.object(vga, "serial_link", return_value=nullcontext(link)):
            with self.assertRaisesRegex(ConnectionError, "USB connection lost during LISTEN"):
                flash.execute("listen", "test", None, None, False, Mock(), Mock())
        self.assertEqual([c.args[0] for c in write.call_args_list], [b"HELLO\n", b"LISTEN\n"])

    def test_mega_error_and_usb_silence_are_distinct(self):
        for cmd, reason in (("LISTEN", "boot banner.*RX1"), ("BOOT", "DTV prompt")):
            with self.assertRaisesRegex(ValueError, reason):
                vga.Link(lambda: b"\nERROR\n", len).request(cmd)
            with self.assertRaisesRegex(TimeoutError, "USB reply"):
                vga.Link(lambda: b"", len).request(cmd, 0)

    @unittest.skipIf(os.name == "nt", "Requires a POSIX pseudo-terminal")
    def test_serial_terminal_reopens_after_session(self):
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        port = os.ttyname(slave)
        for _ in range(2):
            with vga.serial_link(port) as link:
                os.write(master, vga.BANNER + b"\r\n")
                link.request("HELLO", 1)
                self.assertEqual(os.read(master, 64), b"HELLO\n")


class DirectSPITests(unittest.TestCase):
    def test_recovery_rejects_component_before_serial_access(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(flash, "check_port") as port:
            image = Path(tmp) / "diamond.p935"
            image.write_bytes(b"P935" + bytes(512))
            with self.assertRaisesRegex(ValueError, "8 MiB stock"):
                flash.main(["flash", "--spi", "--dry-run", "--image", str(image)])
            port.assert_not_called()

    def test_spi_upload_uses_other_sketch_and_never_waits_for_uart(self):
        with patch.object(flash, "check_port"), patch.object(flash, "sketch") as sketch, \
                patch.object(vga, "serial_link") as uart, patch("builtins.print"):
            flash.main(["upload", "--spi", "--port", "test", "--yes"])
            self.assertEqual(sketch.call_args.args[2].name, "M260VASPI.ino")
            self.assertTrue(sketch.call_args.args[2].is_file())
            uart.assert_not_called()

    def test_spi_backup_and_restore_faults(self):
        original = b"A" * stock.NOR_SIZE
        target = b"B" * stock.NOR_SIZE
        for fault in ("mismatch", "cancel", "error", "readback", "noop", "restore"):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as tmp:
                backup = Path(tmp) / "preserved.bin"
                operations = []
                def invoke(command, **kw):
                    self.assertEqual(command[:5], ["flashrom", "-p", "serprog:dev=test:115200", "-c", "test-chip"])
                    op, path = command[-2:]
                    operations.append(op)
                    result = 0
                    if op == "-r":
                        wrong = fault == "mismatch" and len(operations) == 2
                        restored = "-w" in operations and fault != "readback"
                        path.write_bytes(target if wrong or restored else original)
                    else:
                        self.assertEqual(op, "-w")
                        self.assertEqual(backup.read_bytes(), original)
                        self.assertEqual(path.read_bytes(), target)
                        result = int(fault == "error")
                    return subprocess.CompletedProcess(command, result, stdout="simulated")

                def confirm(msg):
                    if fault == "cancel" and backup.exists():
                        raise ValueError("cancelled")

                errors = {"mismatch": "reads differ", "cancel": "cancelled",
                          "error": "flashrom stopped", "readback": "readback mismatch"}
                check = self.assertRaisesRegex((ValueError, RuntimeError), errors[fault]) if fault in errors else nullcontext()
                with patch.object(direct_spi, "flashrom", return_value="flashrom"), \
                        patch.object(direct_spi.subprocess, "run", side_effect=invoke), check:
                    direct_spi.run("flash", "test", "test-chip", original if fault == "noop" else target,
                                   backup, Mock(), confirm)
                self.assertEqual(operations[:2], ["-r", "-r"])
                self.assertEqual(operations.count("-w"), int(fault in ("error", "readback", "restore")))
                self.assertEqual(backup.exists(), fault != "mismatch")

    @unittest.skipUnless(os.name == "posix" and shutil.which("c++"), "POSIX sketch simulation")
    def test_flashrom_serprog_and_sketch_over_pseudoterminal(self):
        import tty
        local = HERE.parent / "build/package/tools/flashrom"
        binary = os.environ.get("FLASHROM") or shutil.which("flashrom") or (str(local) if local.is_file() else None)
        if not binary:
            self.skipTest("Install flashrom with serprog for this integration test")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("Arduino.h", "SPI.h"):
                (root / name).touch()
            exe = root / "spi-simulator"
            subprocess.run(["c++", "-std=c++11", "-I", root, HERE / "vizio_spi.cpp", "-o", exe], check=True)
            before = root / "simulated-chip.bin"
            backup = root / "backup.bin"
            data = bytes(range(256)) * (stock.NOR_SIZE // 256)
            before.write_bytes(data)
            changed = bytearray(data)
            for offset in (0, stock.FIRM, stock.PICTURE, stock.NOR_SIZE - 1):
                changed[offset] ^= 0x5a
            master, slave = os.openpty()
            self.addCleanup(os.close, master)
            self.addCleanup(os.close, slave)
            tty.setraw(slave)
            with subprocess.Popen([exe, before], stdin=master, stdout=master) as simulator, \
                    patch.object(direct_spi, "flashrom", return_value=binary):
                try:
                    direct_spi.run("flash", os.ttyname(slave), "MX25L6405D", changed, backup, Mock(), Mock())
                    self.assertEqual(backup.read_bytes(), data)
                finally:
                    simulator.terminate()


@unittest.skipUnless(shutil.which("c++"), "C++ compiler required for sketch simulation")
class VizioSketchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "Arduino.h").touch()
        cls.exe = root / "mega-simulator"
        subprocess.run(["c++", "-std=c++11", "-I", root, HERE / "vizio_mega.cpp", "-o", cls.exe], check=True)

    @contextmanager
    def bridge(self, fault=""):
        with subprocess.Popen([self.exe, fault], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            def send(data):
                n = proc.stdin.write(data)
                proc.stdin.flush()
                return n

            def read():
                data = proc.stdout.read1(1024)
                if not data:
                    raise OSError("Simulator disconnected")
                return data

            try:
                link = vga.Link(read, send)
                link.request("HELLO")
                yield link
            finally:
                proc.stdin.close()
                self.assertEqual(proc.wait(timeout=3), 0)

    def test_complete_host_sketch_program_and_readback(self):
        before = bytes(stock.NOR_SIZE)
        target = bytearray(before)
        target[stock.FIRM:stock.FIRM+vga.BLOCK] = bytes(range(256)) * 256
        with self.bridge() as link, patch.object(vga, "CODE_SHA256", vga.digest(bytes(vga.PAGE))):
            link.request("LISTEN")
            link.identify()
            vga.program(link, before, target, Mock())
            with self.assertRaisesRegex(ValueError, "BURN"):
                link.request("BURN 03 fc")  # replay without another verified stage

    def test_unknown_code_and_forbidden_requests(self):
        with self.bridge() as link:
            with self.assertRaisesRegex(ValueError, "Unrecognized running"):
                link.identify()
            for cmd in ("BEGIN 02", "BEGIN 5e", "FETCH 80", "DUMP 30", "BURN 04 fb", "nor.we", "X"*300):
                link.request("BOOT")
                with self.assertRaises(ValueError):
                    link.request(cmd)

    def test_stage_echo_and_readback_faults_stop_the_write(self):
        for fault, expected in (("stage", "staging mismatch"), ("echo", "BURN"), ("readback", "readback mismatch")):
            with self.subTest(fault=fault), self.bridge(fault) as link:
                link.request("BOOT")
                with self.assertRaisesRegex(ValueError, expected):
                    link.write_block(3, bytes(vga.BLOCK))
