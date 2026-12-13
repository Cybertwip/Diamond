"""RAM-only uploader tests; all serial handles/processes are fakes."""
import base64
import contextlib
import hashlib
import importlib.util
import io
from pathlib import Path
import re
import struct
import tempfile
import types
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location("install_target_helper", Path(__file__).parents[1] / "install-target-helper.py")
uploader = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(uploader)
TOKEN = "a1b2c3d4e5f60718"


def elf(payload=b"\x00\n$();'\"\xff" * 600):
    data = bytearray(84 + len(payload))
    ident = b"\x7fELF\x01\x01\x01" + b"\x00" * 9
    struct.pack_into("<16sHHIIIIIHHHHHH", data, 0, ident, 2, 40, 1, 0x10054,
                     52, 0, 0x05000000, 52, 32, 1, 40, 0, 0)
    struct.pack_into("<8I", data, 52, 1, 0, 0x10000, 0x10000, len(data), len(data), 5, 4096)
    data[84:] = payload
    return bytes(data)


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


class Peer:
    """An independent line-protocol peer, including PySerial's size-fill wait."""
    def __init__(self, clock, expected, fault=None, **settings):
        self.clock, self.expected, self.fault = clock, expected, fault
        self.settings = settings
        self.timeout, self.write_timeout = settings["timeout"], settings["write_timeout"]
        self.pending, self.outgoing = bytearray(), bytearray()
        self.script64, self.payload64 = bytearray(), bytearray()
        self.lines, self.read_sizes = [], []
        self.sequence = 0
        self.closed = False

    def open(self):
        if self.fault == "open-close":
            raise OSError("original open failed")

    def reply(self, response):
        nonce = "0000000000000000" if self.fault == "wrong-nonce" else TOKEN
        if self.fault != "echo-only":
            self.outgoing.extend(f"\r\nMXHELP/{nonce} {response}\r\n".encode())

    def process(self, line):
        self.lines.append(line)
        if line.startswith(b"if ( "):
            self.outgoing.extend(line)  # command echo must never count as ACK
            label = line.split(b"then printf '\\nMXHELP/%s ", 1)[1].split(b"\\n'", 1)[0].decode()
            if label == "PRECHECK" and self.fault == "precheck":
                self.reply("ERROR PRECHECK")
                return
            if label.startswith("SCRIPT "):
                chunk = re.search(rb"printf '%s' '([A-Za-z0-9+/=]+)' >>", line).group(1)
                self.script64.extend(chunk)
            if label == "SCRIPT_VERIFIED":
                assert base64.b64decode(self.script64, validate=True) == uploader.RECEIVER
            self.reply(label)
        elif line.startswith(b"/bin/busybox timeout "):
            assert b" -k " not in line, "BusyBox 1.31 has no -k option"
            self.reply("READY")
        elif line.startswith((TOKEN + ":END:").encode()):
            decoded = base64.b64decode(self.payload64, validate=True)
            assert decoded == self.expected
            if self.fault == "hash":
                self.reply("ERROR HASH_MISMATCH")
            else:
                self.reply(f"INSTALLED {len(decoded)} {hashlib.sha256(decoded).hexdigest()} /run/diamond-helper-{TOKEN}/diamond-target")
        else:
            nonce, sequence, payload = line.rstrip(b"\n").split(b":", 2)
            assert nonce.decode() == TOKEN and int(sequence) == self.sequence
            self.payload64.extend(payload)
            self.reply("ACK 999" if self.fault == "sequence" else f"ACK {self.sequence}")
            self.sequence += 1

    def write(self, data):
        count = min(37, len(data))  # genuine short writes must be completed
        self.pending.extend(data[:count])
        while b"\n" in self.pending:
            line, _, rest = self.pending.partition(b"\n")
            self.pending = bytearray(rest)
            self.process(bytes(line) + b"\n")
        return count

    def read(self, count):
        self.read_sizes.append(count)
        # A real PySerial read(size) delays a short result until its timeout.
        if len(self.outgoing) < count:
            self.clock.now += self.timeout
        else:
            self.clock.now += 0.000001
        data = bytes(self.outgoing[:count])
        del self.outgoing[:count]
        return data

    def close(self):
        self.closed = True
        if self.fault == "open-close":
            raise AttributeError("secondary partial-open cleanup failure")


class InstallerTests(unittest.TestCase):
    def options(self):
        return {"port": "/dev/cu.usbmodem14301", "seconds": 180}

    def execute(self, data=None, fault=None):
        data = data if data is not None else elf()
        clock, events, peers = Clock(), [], []

        def factory(**settings):
            peer = Peer(clock, data, fault, **settings)
            peers.append(peer)
            return peer

        try:
            result = uploader.transfer(data, self.options(), factory, events.append, clock, TOKEN)
        except Exception as error:
            error.test_peer, error.test_events = peers[0], events
            raise
        return result, peers[0], events, clock

    def test_verified_transfer_preserves_binary_and_never_executes_helper(self):
        data = elf()
        result, peer, events, clock = self.execute(data)
        self.assertEqual(base64.b64decode(peer.payload64), data)
        self.assertEqual(result["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(result["path"], f"/run/diamond-helper-{TOKEN}/diamond-target")
        self.assertLessEqual(max(map(len, peer.lines)), uploader.COMMAND_LIMIT)
        self.assertTrue(peer.closed)
        self.assertTrue(peer.dtr)
        self.assertFalse(peer.rts)
        self.assertFalse(peer.settings["rtscts"])
        self.assertFalse(peer.settings["xonxoff"])
        wire = b"".join(peer.lines)
        self.assertNotIn(b"/sbin/diamond-target", wire)
        self.assertNotIn(b" reboot-edl", wire)
        self.assertNotIn(b" edl\n", wire)
        self.assertNotIn(b"/dev/block", wire)

    def test_full_size_transfer_has_no_per_ack_fill_timeout(self):
        data = elf(bytes(range(256)) * 6912)  # about the real 1.77 MiB helper
        result, peer, events, clock = self.execute(data)
        self.assertGreater(peer.sequence, 3000)
        self.assertEqual(set(peer.read_sizes), {1})
        self.assertLess(clock.now, 2, "small ACKs must not accumulate 0.2-second read-fill waits")
        self.assertEqual(result["bytes"], len(data))

    def test_echo_or_wrong_nonce_never_satisfies_handshake(self):
        for fault in ("echo-only", "wrong-nonce"):
            with self.subTest(fault=fault), self.assertRaises(TimeoutError) as caught:
                self.execute(fault=fault)
            self.assertEqual(caught.exception.transfer_stage, "PRECHECK")
            self.assertEqual(len(caught.exception.test_peer.lines), 1)
            self.assertTrue(caught.exception.test_peer.closed)

    def test_precheck_failure_stops_before_directory_creation(self):
        with self.assertRaisesRegex(RuntimeError, "ERROR PRECHECK") as caught:
            self.execute(fault="precheck")
        self.assertEqual(len(caught.exception.test_peer.lines), 1)
        self.assertTrue(caught.exception.test_peer.closed)

    def test_bad_ack_stops_without_resend_or_later_frames(self):
        with self.assertRaisesRegex(RuntimeError, "ACK 999") as caught:
            self.execute(fault="sequence")
        self.assertEqual(caught.exception.test_peer.sequence, 1)
        self.assertFalse(any(event["kind"] == "installed" for event in caught.exception.test_events))
        self.assertTrue(caught.exception.test_peer.closed)

    def test_hash_failure_never_reports_installation(self):
        with self.assertRaisesRegex(RuntimeError, "HASH_MISMATCH") as caught:
            self.execute(fault="hash")
        self.assertFalse(any(event["kind"] == "installed" for event in caught.exception.test_events))
        self.assertEqual(caught.exception.transfer_stage, "VERIFY")

    def test_open_failure_keeps_original_error_when_close_fails(self):
        with self.assertRaisesRegex(OSError, "original open failed") as caught:
            self.execute(fault="open-close")
        self.assertEqual(caught.exception.transfer_stage, "OPEN")
        self.assertTrue(caught.exception.test_peer.closed)
        self.assertTrue(any("Secondary close" in event.get("text", "") for event in caught.exception.test_events))

    def test_global_deadline_and_invalid_write_fail_closed(self):
        clock = Clock()
        peer = Peer(clock, b"", timeout=.2, write_timeout=1)
        link = uploader.Link(peer, TOKEN, -1, clock)
        with self.assertRaises(TimeoutError):
            link.write(b"x")
        self.assertEqual(peer.lines, [])
        peer.write = lambda data: 0
        with self.assertRaises(OSError):
            uploader.Link(peer, TOKEN, 10, clock).write(b"x")

    def test_static_elf_validation_and_dry_run_opens_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "diamond-target"
            path.write_bytes(elf())
            data, digest = uploader.validate_helper(path)
            self.assertEqual(digest, hashlib.sha256(data).hexdigest())
            with mock.patch.object(uploader, "supervise", side_effect=AssertionError("no serial")), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(uploader.main(["--helper", str(path), "--dry-run"]), 0)
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                uploader.validate_helper(path, "0" * 64)
            cases = []
            dynamic = bytearray(data)
            struct.pack_into("<I", dynamic, 52, 3)
            cases.append(dynamic)
            other_arch = bytearray(data)
            struct.pack_into("<H", other_arch, 18, 183)
            cases.append(other_arch)
            overflow = bytearray(data)
            struct.pack_into("<I", overflow, 68, len(data) + 1)
            cases.append(overflow)
            for invalid in cases:
                path.write_bytes(invalid)
                with self.assertRaises(ValueError):
                    uploader.validate_helper(path)

    def test_argument_guards_and_nonce_reject_before_open(self):
        for args in (["--helper", "x"], ["--helper", "x", "--dry-run", "--seconds", "nan"],
                     ["--helper", "x", "--port", "socket://example"],
                     ["--helper", "x", "--port", "/dev/cu.bad;command"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                uploader.main(args)
        factory = mock.Mock(side_effect=AssertionError("must not open"))
        with self.assertRaises(ValueError):
            uploader.transfer(elf(), self.options(), factory, lambda event: None, token="bad;nonce")
        factory.assert_not_called()

    def test_hard_watchdog_terminates_stuck_worker(self):
        receiver, sender, process = mock.Mock(), mock.Mock(), mock.Mock()
        receiver.poll.return_value = False
        process.is_alive.side_effect = [True, False]
        context = types.SimpleNamespace(Pipe=lambda **kwargs: (receiver, sender), Process=lambda **kwargs: process)
        output = io.StringIO()
        with mock.patch.object(uploader.time, "monotonic", side_effect=[0, 183]):
            self.assertEqual(uploader.supervise(elf(), self.options(), output, context), 1)
        self.assertIn("hard deadline", output.getvalue())
        process.terminate.assert_called_once()
        receiver.close.assert_called_once()
        sender.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
