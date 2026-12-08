"""Console diagnostics tests. Every serial, registry and process handle is fake."""
import contextlib
import importlib.util
import io
from pathlib import Path
import plistlib
import sys
import types
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location("console_probe", Path(__file__).parents[1] / "console-probe.py")
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class FakeSerial:
    def __init__(self, clock, chunks=(), fail_write=False, fail_read=False, **kwargs):
        self.clock = clock
        self.kwargs = kwargs
        self.timeout = kwargs["timeout"]
        self.write_timeout = kwargs["write_timeout"]
        self.chunks = list(chunks)
        self.fail_write = fail_write
        self.fail_read = fail_read
        self.writes = []
        self.closed = False
        self.opened = False
        self.dsr = True
        self.cd = True

    def open(self):
        self.opened = True

    def write(self, data):
        if self.fail_write:
            self.clock.now += self.write_timeout
            raise TimeoutError("fake write timeout")
        count = min(7, len(data))
        self.writes.append(data[:count])
        return count

    def read(self, count):
        self.clock.now += self.timeout
        if self.fail_read:
            raise OSError("fake read error")
        if not self.chunks:
            return b""
        chunk = self.chunks.pop(0)
        if len(chunk) > count:
            self.chunks.insert(0, chunk[count:])
        return chunk[:count]

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self, events=()):
        self.events = list(events)
        self.closed = False

    def send(self, event):
        self.events.append(event)

    def close(self):
        self.closed = True

    def poll(self, timeout):
        return bool(self.events)

    def recv(self):
        return self.events.pop(0)


class ConsoleProbeTests(unittest.TestCase):
    def options(self, send=False):
        return {"port": "/dev/cu.usbmodem14301", "list": False,
                "send_shell_probe": send, "seconds": 3.0}

    def session(self, send=False, chunks=(), **fake_options):
        clock = FakeClock()
        events = []
        ports = []

        def factory(**kwargs):
            port = FakeSerial(clock, chunks, **fake_options, **kwargs)
            ports.append(port)
            return port

        summary = probe.serial_session(self.options(send), factory, events.append, clock)
        return ports[0], events, summary, clock

    def test_passive_session_never_writes_and_closes(self):
        port, events, summary, clock = self.session(chunks=[b"boot\x00\n"])
        self.assertEqual(port.writes, [])
        self.assertEqual(port.kwargs["port"], None)
        self.assertTrue(port.dtr)
        self.assertFalse(port.rts)
        for option in ("xonxoff", "rtscts", "dsrdtr"):
            self.assertFalse(port.kwargs[option])
        self.assertEqual(port.port, self.options()["port"])
        self.assertTrue(port.closed)
        self.assertEqual(summary["received_bytes"], 6)
        self.assertEqual([e["stage"] for e in events if e["kind"] == "stage"], ["OPEN", "RX", "CLOSE"])
        self.assertLessEqual(clock.now, 3.01)

    def test_explicit_probe_is_fixed_handles_short_writes_and_initial_receive(self):
        port, events, summary, clock = self.session(True, [b"initial log\n"])
        self.assertEqual(b"".join(port.writes), probe.SHELL_PROBE)
        self.assertNotIn(probe.MARKER, probe.SHELL_PROBE)
        first_tx = next(i for i, event in enumerate(events) if event.get("direction") == "TX")
        first_rx = next(i for i, event in enumerate(events) if event.get("direction") == "RX")
        self.assertLess(first_rx, first_tx)
        self.assertEqual(summary["transmitted_bytes"], len(probe.SHELL_PROBE))
        self.assertEqual([e["stage"] for e in events if e["kind"] == "stage"], ["OPEN", "RX", "TX", "RX", "CLOSE"])
        self.assertLessEqual(port.write_timeout, 1.0)

    def test_transmit_timeout_keeps_initial_and_later_receive(self):
        chunks = [b"early\n", b"", b"", b"late\n"]
        port, events, summary, clock = self.session(True, chunks, fail_write=True)
        self.assertIn("fake write timeout", summary["write_error"])
        self.assertEqual(summary["received_bytes"], 11)
        error_index = next(i for i, event in enumerate(events) if event["kind"] == "error")
        self.assertTrue(any(event.get("direction") == "RX" for event in events[error_index + 1:]))
        self.assertTrue(port.closed)

    def test_marker_requires_actual_complete_output_line_not_echo(self):
        for chunks, expected in (([probe.SHELL_PROBE], False), ([probe.MARKER], False),
                                 ([b"\r\nDIAMOND_CON", b"SOLE_PROBE_OK\r\n"], True)):
            with self.subTest(chunks=chunks):
                self.assertEqual(self.session(chunks=chunks)[2]["marker_observed"], expected)

    def test_read_failure_keeps_summary_and_closes(self):
        clock, events = FakeClock(), []
        port = FakeSerial(clock, fail_read=True, timeout=.2, write_timeout=1)
        with self.assertRaisesRegex(OSError, "fake read error"):
            probe.serial_session(self.options(), lambda **kwargs: port, events.append, clock)
        self.assertTrue(port.closed)
        self.assertTrue(any(event["kind"] == "summary" for event in events))

    def test_open_deadline_prevents_transmit_and_closes(self):
        clock, events = FakeClock(), []
        port = FakeSerial(clock, timeout=.2, write_timeout=1)
        port.open = lambda: setattr(clock, "now", 20)
        with self.assertRaisesRegex(TimeoutError, "open consumed"):
            probe.serial_session(self.options(True), lambda **kwargs: port, events.append, clock)
        self.assertEqual(port.writes, [])
        self.assertTrue(port.closed)

    def test_open_and_read_errors_keep_original_stage_when_close_also_fails(self):
        for failure_stage in ("OPEN", "RX"):
            with self.subTest(stage=failure_stage):
                clock, events = FakeClock(), []
                port = FakeSerial(clock, timeout=.2, write_timeout=1)

                def fail(*args):
                    raise OSError("primary serial failure")

                def fail_close():
                    port.closed = True
                    raise AttributeError("missing abort pipe after partial open")

                if failure_stage == "OPEN":
                    port.open = fail
                else:
                    port.read = fail
                port.close = fail_close
                with self.assertRaisesRegex(OSError, "primary serial failure") as caught:
                    probe.serial_session(self.options(), lambda **kwargs: port, events.append, clock)
                self.assertEqual(caught.exception.console_probe_stage, failure_stage)
                self.assertTrue(port.closed)
                self.assertTrue(any("secondary cleanup failure" in event.get("text", "") for event in events))
                serial = types.ModuleType("serial")
                serial.Serial = lambda **kwargs: port
                serial_tools = types.ModuleType("serial.tools")
                serial_tools.list_ports = types.SimpleNamespace(comports=lambda: [])
                connection = FakeConnection()
                with mock.patch.dict(sys.modules, {"serial": serial, "serial.tools": serial_tools}), \
                     mock.patch.object(probe.sys, "platform", "linux"), \
                     mock.patch.object(probe, "serial_session", side_effect=caught.exception):
                    probe.probe_worker(self.options(), connection)
                error = next(event for event in connection.events if event["kind"] == "error")
                self.assertTrue(error["text"].startswith(failure_stage + ": OSError:"))

    def test_modem_status_changes_only_and_unsupported_is_nonfatal(self):
        port, events, summary, clock = self.session()
        self.assertEqual(len([event for event in events if event["kind"] == "modem-lines"]), 1)
        clock, events = FakeClock(), []
        port = FakeSerial(clock, timeout=.2, write_timeout=1)
        del port.dsr
        probe.serial_session(self.options(), lambda **kwargs: port, events.append, clock)
        self.assertEqual(len([event for event in events if "DSR/CD status is unavailable" in event.get("text", "")]), 1)
        self.assertTrue(port.closed)

    def test_receive_byte_limit(self):
        clock, events = FakeClock(), []
        port = FakeSerial(clock, chunks=[b"x" * (probe.MAX_RECEIVE + 100)], timeout=0, write_timeout=1)
        original_read = port.read

        def fast_read(count):
            port.timeout = 0
            return original_read(count)

        port.read = fast_read
        summary = probe.serial_session(self.options(), lambda **kwargs: port, events.append, clock)
        self.assertEqual(summary["received_bytes"], probe.MAX_RECEIVE)
        self.assertTrue(port.closed)

    def test_native_registry_exact_port_and_nearest_device_ancestry(self):
        selected = self.options()["port"]
        tree = [{"idVendor": 0x18d1, "idProduct": 1, "USB Product Name": probe.EXPECTED_PRODUCT,
                 "IORegistryEntryChildren": [{"IOClass": "IOUSBHostInterface", "idVendor": 99,
                     "idProduct": 99, "USB Product Name": "interface is not a device",
                     "IORegistryEntryChildren": [{"IOCalloutDevice": selected},
                                                  {"IOCalloutDevice": "/dev/cu.unrelated"}]}]}]
        records = probe.native_bindings(plistlib.dumps(tree), selected)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["product"], probe.EXPECTED_PRODUCT)
        self.assertEqual(records[0]["vid"], 0x18d1)
        self.assertIn("matches", probe.identity_message(selected, [], records))
        self.assertIn("disagree", probe.identity_message(selected, [{"device": selected, "product": "Other"}], records))
        self.assertIn("unavailable", probe.identity_message(selected, [{"device": selected, "product": None}], []))
        with self.assertRaises(ValueError):
            probe.native_bindings(b"x" * (probe.MAX_IOREG + 1), selected)

    def test_native_lookup_falls_back_only_when_needed(self):
        selected = self.options()["port"]
        result = plistlib.dumps([{"idVendor": 0x18d1, "idProduct": 1,
                                "USB Product Name": probe.EXPECTED_PRODUCT,
                                "IORegistryEntryChildren": [{"IOCalloutDevice": selected}]}])
        calls = []

        def reader(argv):
            calls.append(argv)
            return plistlib.dumps([]) if len(calls) == 1 else result

        self.assertEqual(len(probe.mac_identity(selected, lambda event: None, reader)), 1)
        self.assertEqual([args[-1] for args in calls], ["IOUSBHostDevice", "IOUSBDevice"])
        calls.clear()
        probe.mac_identity(selected, lambda event: None, lambda argv: calls.append(argv) or result)
        self.assertEqual(len(calls), 1)

    def test_list_mode_does_not_open_and_unknown_identity_explicit_probe_is_allowed(self):
        serial = types.ModuleType("serial")
        serial_tools = types.ModuleType("serial.tools")
        serial_tools.list_ports = types.SimpleNamespace(comports=lambda: [types.SimpleNamespace(device=self.options()["port"])])
        serial.Serial = mock.Mock(side_effect=AssertionError("must not open a real port"))
        modules = {"serial": serial, "serial.tools": serial_tools}
        with mock.patch.dict(sys.modules, modules), mock.patch.object(probe.sys, "platform", "linux"):
            connection = FakeConnection()
            options = {**self.options(), "list": True, "port": None}
            probe.probe_worker(options, connection)
            serial.Serial.assert_not_called()
            self.assertTrue(connection.closed)
            self.assertEqual(connection.events[-1], {"kind": "done", "status": 0})
            connection = FakeConnection()
            with mock.patch.object(probe, "serial_session", return_value={"write_error": None}) as session:
                probe.probe_worker(self.options(True), connection)
                session.assert_called_once()
                self.assertTrue(session.call_args.args[0]["send_shell_probe"])
            serial_tools.list_ports.comports = mock.Mock(side_effect=OSError("inventory unavailable"))
            connection = FakeConnection()
            with mock.patch.object(probe, "serial_session", return_value={"write_error": None}) as session:
                probe.probe_worker(self.options(True), connection)
                session.assert_called_once()
                self.assertEqual(connection.events[-1], {"kind": "done", "status": 0})

    def test_watchdog_reports_last_stage_and_terminates_worker(self):
        receiver = FakeConnection([{"kind": "stage", "stage": "OPEN", "elapsed": 0, "detail": "fake"}])
        sender = FakeConnection()
        worker = mock.Mock()
        worker.is_alive.side_effect = [True, False]
        context = types.SimpleNamespace(Pipe=lambda **kwargs: (receiver, sender), Process=lambda **kwargs: worker)
        output = io.StringIO()
        with mock.patch.object(probe.time, "monotonic", side_effect=[0, 0, 31]):
            status = probe.supervise(self.options(), output, context)
        self.assertEqual(status, 1)
        self.assertIn("during OPEN", output.getvalue())
        worker.terminate.assert_called_once()
        self.assertTrue(receiver.closed)
        self.assertTrue(sender.closed)

    def test_argument_validation_and_terminal_bytes_escaped(self):
        for args in ([], ["--port", "socket://host:1"], ["--port", "/dev/pts/1"],
                     ["--port", "/dev/cu.foo;reboot"], ["--list", "--send-shell-probe"],
                     ["--list", "--seconds", "nan"], ["--list", "--seconds", "16"]):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                probe.parse_args(args)
        self.assertFalse(probe.parse_args(["--port", "/dev/cu.usbmodem14301"])["send_shell_probe"])
        output = io.StringIO()
        probe.print_event({"kind": "bytes", "data": b"\x1b[2J\x00", "direction": "RX", "elapsed": .1}, output)
        self.assertNotIn("\x1b", output.getvalue())
        self.assertIn("1b 5b 32 4a 00", output.getvalue())


if __name__ == "__main__":
    unittest.main()
