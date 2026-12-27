# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise flash --ota selection and transport fallback without any board."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "device/common"))
import app_update as app
sys.path.pop(0)


def manifest(name, version, payload=b"changed"):
    return app.components.Manifest(name, 32, version, 1024, 1, (), bytes(24) + payload + bytes(64))


class AppUpdate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name)
        self.args = SimpleNamespace(board="j36-ultra", arch="arm", source=self.source, apps=[],
                                    usb=False, port=None, host=None)

    def test_wrapper_and_private_targets(self):
        for board in app.BOARDS:
            cmd = [str(ROOT / "flash"), board, "--ota"]
            names = subprocess.check_output([*cmd, "--list"], text=True)
            self.assertIn("dashboard", names)
            self.assertNotIn("system-runtime", names)
            self.assertIn("./flash BOARD --ota", subprocess.check_output([*cmd, "--help"], text=True))
            old = subprocess.run([*cmd[:2], "--update", "--list"], text=True, capture_output=True)
            self.assertEqual(old.returncode, 2)
            self.assertIn(f"./flash {board} --ota", old.stderr)
        for slug in ("lk", "usr-bin", "libc", "system-runtime", "windows-runtime", "full", "../"):
            self.args.apps = [slug]
            with self.assertRaises(ValueError):
                app.catalog(self.args)
        self.args.apps = ["dashboard", "xbox"]
        with self.assertRaisesRegex(ValueError, "separately"):
            app.catalog(self.args)

    def test_aliases_and_dependency_closure(self):
        self.args.apps = ["xbox", "android", "windows", "virtua", "android-runtime"]
        expected = [*app.components.RUNTIMES, "openxcloud", "android-runtime", "windows", "virtua", "aurora-store"]
        for slug in expected:
            (self.source / slug).mkdir()
            (self.source / slug / "component.ctw").touch()
        with patch.object(app.components, "read_manifest", side_effect=lambda p, _: manifest(p.name, 20)):
            self.assertEqual(list(app.catalog(self.args)), expected)
            self.args.apps = ["virtua"]
            self.assertEqual(list(app.catalog(self.args)), [
                *app.components.RUNTIMES, "virtua", "windows", "android-runtime", "aurora-store"])
        with patch.object(app.components, "read_manifest",
                          side_effect=lambda p, _: manifest(p.name, 19 if p.name == "launcher-runtime" else 20)):
            with self.assertRaisesRegex(ValueError, "outdated"):
                app.catalog(self.args)

    def test_installed_comparison(self):
        incoming = {s: manifest(s, 20) for s in ("system-runtime", "launcher-runtime", "virtua")}
        state = {"components": {s: {"version": "10", "content": app.components.content_id(m)}
                                for s, m in incoming.items()}}
        self.assertEqual(app.select(incoming, state), set())
        system = state["components"]["system-runtime"]
        system["content"] = "4" * 64
        self.assertEqual(app.select(incoming, state), {"system-runtime"})
        system["version"] = "20"
        with self.assertRaisesRegex(ValueError, "version increase"):
            app.select(incoming, state)
        system["version"] = "21"
        self.assertEqual(app.select(incoming, state), set())
        state["components"]["virtua"]["content"] = ""
        self.assertEqual(app.select(incoming, state), {"virtua"})

    def test_only_private_ipv4(self):
        for ip in ("127.0.0.1", "169.254.1.1", "0.0.0.0", "8.8.8.8", "::1", "host.example"):
            with self.assertRaises(ValueError):
                app.lan_ip(ip)
        self.assertEqual(app.lan_ip("192.168.0.12"), "192.168.0.12")

    def test_fallback_and_explicit_usb(self):
        channel = object()
        for address, usb in ((None, False), ("192.168.1.24", False), (None, True)):
            self.args.usb = usb
            with patch.object(app, "discover", return_value=address) as find, \
                 patch.object(app.socket, "create_connection", side_effect=TimeoutError), \
                 patch.object(app.debug, "ports", return_value=["j36"]), \
                 patch.object(app.debug, "connection", return_value=contextlib.nullcontext(channel)), \
                 patch.object(app.debug, "greet", return_value=(["app-update-v1"], "diamond-usb")), \
                 patch.object(app.debug, "authenticate") as auth, patch.object(app.debug, "reply_command") as start, \
                 patch.object(app, "session") as run, contextlib.redirect_stdout(io.StringIO()), \
                 contextlib.redirect_stderr(io.StringIO()):
                app.transfer(self.args, {})
                self.assertEqual(find.called, not usb)
                auth.assert_called_once()
                start.assert_called_once_with(channel, "CTW")
                run.assert_called_once_with(channel, self.args, {})

    def test_multiple_boards_never_retarget_usb(self):
        with patch.object(app, "discover", side_effect=ValueError("multiple boards")), \
             patch.object(app.debug, "ports") as ports, self.assertRaisesRegex(ValueError, "multiple boards"):
            app.transfer(self.args, {})
        ports.assert_not_called()

    def test_delayed_usb_enumeration(self):
        self.args.usb = True
        with patch.object(app.debug, "ports", side_effect=[[], [], ["j36"]]), \
             patch.object(app.time, "sleep"), \
             patch.object(app.debug, "connection", side_effect=app.debug.PortBusy("busy")) as opened, \
             self.assertRaises(app.debug.PortBusy):
            app.transfer(self.args, {})
        self.assertEqual(opened.call_args.args, ("j36",))

    def test_invalid_inventory_releases_the_connection(self):
        self.args.check = True
        hello = f"{app.PROTOCOL} j36-ultra arm {'0' * 64}\n".encode()
        for inventory in (b"{", b"[]"):
            replies = io.BytesIO(hello + inventory + b"\nDONE\n")
            sent = io.BytesIO()
            with patch.object(app.debug, "host_identity", return_value=(None, b"key")), \
                 patch.object(app.debug, "sign_challenge", return_value=b"proof"), \
                 self.assertRaises(ValueError):
                app.session((replies.read, sent.write), self.args, {})
            self.assertEqual(sent.getvalue().splitlines()[1:], [b"QUIT"])
            self.assertFalse(replies.read())

    def test_updater_only_change_works_with_old_and_new_receivers(self):
        incoming = {s: manifest(s, 20) for s in ("system-runtime", "launcher-runtime", "books")}
        state = {"board": self.args.board, "arch": self.args.arch,
                 "components": {s: {"version": "10", "content": app.components.content_id(m)}
                                for s, m in incoming.items()}}
        state["components"]["system-runtime"]["content"] = "4" * 64
        hello = f"{app.PROTOCOL} j36-ultra arm {'0' * 64}\n".encode()
        for staging in (False, True):
            if staging:
                state["staging"] = 1
            for check in (True, False):
                self.args.check = check
                sent = io.BytesIO()
                output = io.StringIO()
                responses = (b"Available\n" if staging else b"") if check else b"OK\n"
                replies = io.BytesIO(hello + json.dumps(state).encode() + b"\n" + responses + b"DONE\n")
                with self.subTest(staging=staging, check=check), contextlib.redirect_stdout(output), \
                     patch.object(app.debug, "host_identity", return_value=(None, b"key")), \
                     patch.object(app.debug, "sign_challenge", return_value=b"proof"), \
                     patch.object(app.components, "validate_previous", return_value=incoming["system-runtime"]) as verify, \
                     patch.object(app, "send_file") as send_file:
                    app.session((replies.read, sent.write), self.args, incoming)
                    verify.assert_called_once_with(self.source / "system-runtime", app.PUBLIC_KEY, 32, 20)
                    commands = sent.getvalue().splitlines()[1:]
                    if check:
                        self.assertEqual(commands, [b"CHECK 20" if staging else b"QUIT"])
                        self.assertIn("Installed updater in system-runtime 10", output.getvalue())
                        send_file.assert_not_called()
                    else:
                        self.assertEqual(commands[0], b"BEGIN 20" if staging else b"BEGIN")
                        self.assertTrue(commands[1].startswith(b"COMMIT "))
                        self.assertIn("after restart", output.getvalue())
                        self.assertEqual(send_file.call_count, len(incoming))
                    self.assertFalse(replies.read())

    def test_dashboard_progress_is_throttled_and_cumulative(self):
        log = io.StringIO()
        with patch.object(app.time, "monotonic", side_effect=[10, 11, 12, 13, 14]), \
             contextlib.redirect_stdout(log):
            progress = app.upload_progress("update.ctw")
            for _ in range(4):
                progress(1 << 20)
        self.assertEqual(log.getvalue().splitlines(), [
            "  update.ctw  2.0 MiB sent  1.00 MiB/s",
            "  update.ctw  4.0 MiB sent  1.00 MiB/s",
        ])

    def test_transfer_framing_and_short_writes(self):
        data = bytes(range(256)) * 16384 + b"end"
        for windowed in (False, True):
            with self.subTest(windowed=windowed):
                out = io.BytesIO()
                def short_write(buf):
                    return out.write(buf[:3071])
                count = (len(data) + app.TRANSFER_WINDOW - 1) // app.TRANSFER_WINDOW
                responses = io.BytesIO(b"READY\n" * (count if windowed else 0) + b"OK\n")
                progress = []
                app.send_file((responses.read, short_write), "test", data, windowed, progress.append)
                header = f"{'STREAM' if windowed else 'FILE'} test {len(data)}\n".encode()
                self.assertEqual(out.getvalue(), header + data)
                self.assertEqual(sum(progress), len(data))
                self.assertLessEqual(max(progress), app.TRANSFER_WINDOW)
                self.assertFalse(responses.read())

    def test_device_storage_error_stops_next_window(self):
        out = io.BytesIO()
        replies = io.BytesIO(b"READY\nERR no space left on device\n")
        with self.assertRaisesRegex(app.debug.CommandError, "no space"):
            app.send_file((replies.read, out.write), "test", bytes(app.TRANSFER_WINDOW + 1), True)
        self.assertEqual(len(out.getvalue().split(b"\n", 1)[1]), app.TRANSFER_WINDOW)

    def test_recipe_keeps_split_headers_names_links_and_offsets(self):
        path = b"opt/diamond/runtime/usr/bin/foo"
        file = app.components.RECORD.pack(1, len(path), 0o755, 8192) + path
        link = app.components.RECORD.pack(2, len(path), 0o777, 3) + path + b"foo"
        for cut in (1, 16, 24, len(file)):
            cursor = app.ComponentCursor()
            self.assertIsNone(cursor.recipe(file[:cut]))
            first = zlib.decompress(cursor.recipe(file[cut:] + bytes(4096)))
            self.assertEqual(first, b"\x01\x00" + app.COPY_RANGE.pack(len(file)-cut, 4096, 0, len(path))
                             + path + file[cut:])
            second = zlib.decompress(cursor.recipe(bytes(4096) + link))
            self.assertEqual(second, b"\x01\x00" + app.COPY_RANGE.pack(0, 4096, 4096, len(path))
                             + path + link)
        self.assertIsNone(app.ComponentCursor().recipe(bytes(10000)))

    def test_compressed_retry_and_usb_flow_control(self):
        # Compressible data large enough to cross a second CDC window.
        data = os.urandom(app.TRANSFER_WINDOW + 1) + bytes(app.TRANSFER_WINDOW)
        for usb in (False, True):
            out = io.BytesIO()
            replies = io.BytesIO(b"MISS\n" + b"READY\n" * (2 if usb else 0) + b"OK\n")
            sent, reused = app.send_file((replies.read, out.write), "part", data, usb,
                                         packed=True, recipe=b"hint")
            self.assertFalse(reused)
            header, body = out.getvalue().split(b"\n", 1)
            self.assertEqual(header, f"REUSE part {len(data)} 4".encode())
            header, raw = body.split(b"\n", 1)
            verb = "ZSTREAM" if usb else "ZFILE"
            self.assertEqual(header, f"hint{verb} part {len(data)} {len(raw)}".encode())
            self.assertEqual(sent, len(raw) + 4)
            self.assertEqual(zlib.decompress(raw), data)
            self.assertEqual(replies.read(), b"")

    def test_tcp_uses_file_on_older_windowed_receiver(self):
        self.args.check = False
        data = os.urandom(app.TRANSFER_WINDOW + 17)
        hello = f"{app.PROTOCOL} j36-ultra arm {'0' * 64}\n".encode()
        inventory = json.dumps({"window_bytes": app.TRANSFER_WINDOW}).encode() + b"\n"
        replies = io.BytesIO(hello + inventory + b"OK\nOK\nDONE\n")
        out = io.BytesIO()
        with patch.object(app.debug, "host_identity", return_value=(None, b"key")), \
             patch.object(app.debug, "sign_challenge", return_value=b"proof"), \
             patch.object(app, "plan", return_value={"dashboard"}), \
             patch.object(app, "dashboard_files", return_value=[("update.ctw", data)]), \
             contextlib.redirect_stdout(io.StringIO()):
            app.session((replies.read, out.write), self.args, {"dashboard": None}, lan=True)
        self.assertIn(f"FILE update.ctw {len(data)}\n".encode() + data + b"COMMIT ", out.getvalue())


if __name__ == "__main__":
    unittest.main()
