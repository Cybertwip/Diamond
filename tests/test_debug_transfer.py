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


class DebugTransferTests(unittest.TestCase):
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
