# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise flash --update selection and transport fallback without any board."""
import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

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
            cmd = [str(ROOT / "flash"), board, "--update"]
            names = subprocess.check_output([*cmd, "--list"], text=True)
            self.assertIn("dashboard", names)
            self.assertNotIn("system-runtime", names)
        for slug in ("lk", "usr-bin", "libc", "system-runtime", "windows-runtime", "full", "../"):
            self.args.apps = [slug]
            with self.assertRaises(ValueError):
                app.catalog(self.args)
        self.args.apps = ["dashboard", "xbox"]
        with self.assertRaisesRegex(ValueError, "separately"):
            app.catalog(self.args)

    def test_aliases_and_dependency_closure(self):
        self.args.apps = ["xbox", "android", "windows", "virtua", "android-runtime"]
        expected = [*app.components.RUNTIMES, "openxcloud", "android-runtime", "windows", "virtua"]
        for slug in expected:
            (self.source / slug).mkdir()
            (self.source / slug / "component.ctw").touch()
        with patch.object(app.components, "read_manifest", side_effect=lambda p, _: manifest(p.name, 20)):
            self.assertEqual(list(app.catalog(self.args)), expected)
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


if __name__ == "__main__":
    unittest.main()
