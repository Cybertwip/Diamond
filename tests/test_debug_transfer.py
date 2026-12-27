# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""USB transfer disconnects, using disposable channels and no devices."""
from contextlib import contextmanager
import importlib.util
from io import BytesIO
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("diamond_debug", ROOT / "tools/diamond-debug.py")
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


class ResumeTests(unittest.TestCase):
    caps = ["apps-v2", "packages-v3", "manifest-v1", "space-v1", "resume-v1", "lan-chunks-v1"]

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.data = bytes(range(256)) * 12
        (self.root / "game").write_bytes(self.data)
        self.commands = []
        self.connections = []
        self.received = bytearray()
        self.now = 0
        self.log = []
        self.lan = unittest.mock.Mock()
        self.routes = []
        self.capacity = b"2048 4096"

    def deploy(self, transfer):
        @contextmanager
        def connection(port, **options):
            self.connections.append(port)
            yield None

        def reply(channel, text, **kw):
            self.commands.append(text)
            if text.startswith("SPACE "):
                return self.capacity
            if text.startswith("PBLOB "):
                return str(len(self.received)).encode()
            return b""

        def send(channel, offset, data, lan):
            self.routes.append((offset, lan is self.lan))
            self.assertEqual(offset, len(self.received))
            transfer(offset, data, lan)

        argv = ["diamond-debug", "--port", "fixture", "deploy", str(self.root), "app", "--exec", "game"]
        with patch.object(sys, "argv", argv), patch.object(host, "connection", connection), \
             patch.object(host, "greet", return_value=(self.caps, "diamond-usb")), \
             patch.object(host, "authenticate", return_value=True), patch.object(host, "reply_command", reply), \
             patch.object(host, "upload"), patch.object(host, "send_chunk", send), \
             patch.object(host, "time", unittest.mock.Mock(monotonic=lambda: self.now)), \
             patch.object(host, "negotiate_lan", return_value=self.lan), patch.object(host, "output", self.log.append), \
             patch.object(host, "CHUNK_BYTES", 128), patch.object(host, "RESUME_MIN", 256):
            host.main()

    def test_reconnect_queries_progress_even_if_ack_was_lost(self):
        def send(offset, data, lan):
            self.received.extend(data)
            if offset in (128, 512, 1024):
                raise TimeoutError("ack lost")
        self.deploy(send)
        self.assertEqual(self.connections, ["fixture"] * 4)
        self.assertEqual(self.received, self.data)
        self.assertEqual(self.commands.count("COMMIT game"), 1)
        self.assertEqual(len({c for c in self.commands if c.startswith("RBEGIN linux ")}), 1)

    def test_bounded_retries_without_progress(self):
        def stalled(offset, data, lan):
            raise TimeoutError("host stalled")
        with self.assertRaisesRegex(SystemExit, "host stalled"):
            self.deploy(stalled)
        self.assertEqual(self.connections, ["fixture"] * 3)
        self.assertNotIn("COMMIT game", self.commands)

    def test_slow_high_speed_link_switches_at_confirmed_offset(self):
        def transfer(offset, data, lan):
            self.now += .1 if lan else .8
            if offset == 6 * 128 and lan is not None:
                raise host.CommandError("LAN data interrupted")
            self.received.extend(data)
        self.deploy(transfer)
        self.assertEqual(self.received, self.data)
        self.assertEqual(self.routes[:4], [(i * 128, False) for i in range(4)])
        self.assertEqual(self.routes[4:8], [(512, True), (640, True), (768, True), (768, False)])
        self.assertTrue(all(not lan for _, lan in self.routes[8:]))
        self.lan.close.assert_called_once()

    def test_transfer_reverts_to_usb_when_lan_is_slower(self):
        def transfer(offset, data, lan):
            self.now += 1.2 if lan else .5
            self.received.extend(data)
        self.deploy(transfer)
        self.assertEqual(self.received, self.data)
        self.assertEqual([lan for _, lan in self.routes], [False]*4 + [True]*4 + [False]*16)

    def test_insufficient_space_releases_staging_without_retries(self):
        self.capacity = b"0 4096"
        with self.assertRaisesRegex(SystemExit, "Package needs"):
            self.deploy(None)
        self.assertEqual(self.commands[-1], "RABORT app")
        self.assertEqual(self.connections, ["fixture"])
        self.assertFalse(self.routes)

    def test_small_packages_keep_legacy_framing(self):
        (self.root / "game").write_bytes(b"tiny")
        self.deploy(None)
        self.assertIn("BEGIN app", self.commands)
        self.assertEqual(self.commands[-1], "COMMIT game")
        self.assertFalse(self.routes)

    def test_resume_cache_detects_same_length_replacement(self):
        cache = {}
        def manifest():
            return host.package_manifest(self.root, [("game", False)], "game", cache=cache)
        first = manifest()
        with patch.object(host.hashlib, "sha256", side_effect=AssertionError("rehash")):
            self.assertEqual(first, manifest())
        tmp = self.root / "replacement"
        tmp.write_bytes(self.data[::-1])
        tmp.replace(self.root / "game")
        self.assertNotEqual(first, manifest())

    def test_shrink_unsent_data_to_fit_congested_queues(self):
        def congested(fd, data):
            if len(data) > 512:
                raise BlockingIOError()
            return len(data)
        with patch.object(host.os, "write", side_effect=congested), \
             patch("select.select", return_value=([], [], [])), \
             patch.object(host.time, "monotonic", side_effect=[1, 1.2]):
            self.assertEqual(host.serial_write(42, self.data, 120), 512)


class DebugTransferTests(unittest.TestCase):
    @unittest.skipUnless(hasattr(os, "openpty"), "POSIX tty")
    def test_serial_transport_is_binary_and_restores_flow_control(self):
        import termios
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        mode = termios.tcgetattr(slave)
        flow = termios.IXON | termios.IXOFF | termios.IXANY
        mode[0] |= flow
        termios.tcsetattr(slave, termios.TCSANOW, mode)
        original = termios.tcgetattr(slave)
        with host.serial_transport(os.ttyname(slave), 1) as channel:
            self.assertEqual(termios.tcgetattr(slave)[0] & flow, 0)
            data = bytes(range(256))
            host.write_all(channel, data)
            self.assertEqual(os.read(master, len(data)), data)
        restored = termios.tcgetattr(slave)
        for state in (original, restored):
            state[3] &= ~getattr(termios, "PENDIN", 0)
        self.assertEqual(restored, original)

    def test_write_retries_driver_after_missed_wakeup(self):
        with patch.object(host.os, "write", side_effect=[BlockingIOError(), 4096]) as write, \
             patch("select.select", return_value=([], [], [])) as wait:
            self.assertEqual(host.serial_write(42, bytes(1 << 20), 10), 4096)
            self.assertEqual(write.call_count, 2)
            self.assertEqual(len(write.call_args.args[1]), 65536)
            self.assertLessEqual(wait.call_args.args[-1], .002)

    def test_partial_bulk_writes_retain_every_byte(self):
        payload = bytes(range(251)) * 1025
        received = bytearray()
        def short_write(fd, view):
            self.assertEqual(fd, 42)
            self.assertLessEqual(len(view), 65536)
            count = min(len(view), 3583)
            received.extend(view[:count])
            return count
        with patch.object(host.os, "write", side_effect=short_write):
            host.write_all((None, lambda view: host.serial_write(42, view, 3)), payload)
        self.assertEqual(received, payload)

    def test_blocked_write_checks_early_device_error_and_keeps_deadline(self):
        with patch.object(host.os, "write", side_effect=BlockingIOError()), \
             patch("select.select", return_value=([42], [], [])), \
             patch.object(host.time, "monotonic", side_effect=[0, 1, 0, 11]):
            def rejected():
                raise host.CommandError("rejected")
            with self.assertRaisesRegex(host.CommandError, "rejected"):
                host.serial_write(42, b"data", 10, rejected)
            with self.assertRaises(TimeoutError):
                host.serial_write(42, b"data", 10)

    def test_interrupted_upload_waits_before_next_greeting(self):
        for board in ("J36", "Pixi7", "J13"):
            with self.subTest(board=board), tempfile.TemporaryDirectory() as tmp, \
                    patch.dict(os.environ, XDG_CONFIG_HOME=tmp):
                events = []
                port = str(Path(tmp) / "fake-port")
                marker = host.port_record(port).with_suffix(".transfer")
                source = Path(tmp) / "payload"
                source.write_bytes(b"data")
                greeting = f"Diamond {board} debug 1\n".encode()
                replies = BytesIO(b"MIXDBG/2 READY 0\nMIXDBG/1 OK %d\n" % len(greeting) + greeting +
                                  b"MIXDBG/1 OK 8\npair-v1\n")

                def write(data):
                    if bytes(data) == b"data":
                        raise TimeoutError("abandoned payload")
                    events.append(bytes(data))
                    return len(data)

                @contextmanager
                def transport(name, timeout):
                    events.append("open")
                    yield replies.read, write

                with patch.object(host, "serial_transport", transport), \
                        patch.object(host.time, "sleep", side_effect=events.append):
                    with self.assertRaises(TimeoutError), host.connection(port, transferring=True) as channel:
                        host.upload(channel, "PPUT", source, "entry")
                    self.assertTrue(marker.exists())
                    with host.connection(port) as channel:
                        self.assertFalse(marker.exists())
                        self.assertEqual(host.greet(channel), (["pair-v1"], "diamond-usb"))
                    self.assertEqual(events, ["open", b"MIXDBG/2 PPUT 4 entry\n", 11,
                                              "open", b"MIXDBG/1 hello\n", b"MIXDBG/1 capabilities\n"])

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("cc"), "Linux C helper")
    def test_tablet_reply_aborts_even_when_disconnected_port_reports_writable(self):
        source = r"""
#define main transfer_main
#define poll simulated_poll
#define write simulated_write
#include "debug-transfer.c"
#undef main
#include <assert.h>

static short faults;
static size_t sent, writes;
int simulated_poll(struct pollfd *p, nfds_t n, int timeout) {
    assert(n == 1 && timeout > 0);
    p->revents = POLLOUT | faults;
    return 1;
}
ssize_t simulated_write(int fd, const void *data, size_t size) {
    assert(fd == 3 && data && size <= 480);
    ++writes;
    sent += size;
    return size;
}
int main(void) {
    char reply[961] = {0};
    const short errors[] = {POLLHUP, POLLERR, POLLNVAL};
    for (unsigned i = 0; i < sizeof errors / sizeof errors[0]; ++i) {
        faults = errors[i];
        assert(send_all(3, reply, sizeof reply) < 0 && !writes);
    }
    faults = 0;
    assert(!send_all(3, reply, sizeof reply) && writes == 3 && sent == sizeof reply);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "test-reply"
            subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-ffunction-sections",
                            "-Wl,--gc-sections", "-I", str(ROOT / "device/common"),
                            "-x", "c", "-", "-o", str(binary)], input=source, text=True, check=True)
            subprocess.run([binary], timeout=5, check=True)
