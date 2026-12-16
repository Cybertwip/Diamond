# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise Pixi's actual Diamond USB Debug framing, identity and consent over a local PTY."""
import importlib.util
import os
from pathlib import Path
import pty
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
TOOLS = ROOT / "device/j36-ultra/tools"
spec = importlib.util.spec_from_file_location("diamond_debug", ROOT / "tools/diamond-debug.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("cc") and shutil.which("ssh-keygen"),
                     "Linux PTY, C compiler and OpenSSH needed")
class PixiDebugTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pixi-diamond-debug-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.app_dir = self.root / "apps"
        self.file_dir = self.root / "files"
        self.file_dir.mkdir()
        self.app_dir.mkdir()
        self.peer = self.root / "launch"
        self.ready = self.root / "ready"
        self.trusted = self.root / "paired"
        self.env = patch.dict(os.environ, XDG_CONFIG_HOME=str(self.root / "host"))
        self.env.start()
        self.addCleanup(self.env.stop)
        source = self.root / "fixture.c"
        source.write_text("""#define DIAMOND_DEBUG_PIXI7 1
#define main production_main
#include "usb-debug.c"
#undef main
int main(int argc, char **argv) {
    if (argc != 8) return 2;
    const struct debug_paths paths = {argv[2], argv[3], argv[4]};
    const struct trust_paths trust = {argv[5], argv[6], argv[7], argv[4]};
    serve(atoi(argv[1]), !strcmp(argv[2], "-") ? NULL : &paths, &trust);
    return 0;
}
""")
        self.helper = self.root / "helper"
        subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-O2", "-I", TOOLS, source,
                        "-l:libsodium.so.23", "-o", self.helper], check=True)

    def open(self, storage):
        master, slave = pty.openpty()
        self.addCleanup(os.close, slave)
        port = os.ttyname(slave)
        proc = subprocess.Popen([self.helper, str(master), self.file_dir if storage else "-", self.app_dir,
                                 self.peer, self.trusted, self.root / "temporary", self.ready],
                                pass_fds=(master,))
        os.close(master)
        self.addCleanup(proc.wait, 2)
        self.addCleanup(proc.terminate)
        return port

    def prove(self, ch):
        key, public = bridge.host_identity(True)
        nonce = bridge.request(ch, "challenge")
        proof = bridge.sign_challenge(key, bytes.fromhex(nonce))
        return bridge.request(ch, f"prove {public.hex()} {proof.hex()}").strip()

    def consent_direct(self, ch, allow):
        try:
            dashboard=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
        except PermissionError:
            self.skipTest("Host disallows AF_UNIX IPC; separate handshake gate still runs")
        with dashboard:
            dashboard.bind(str(self.peer))
            dashboard.settimeout(4)
            try:
                self.assertEqual(bridge.request(ch, "pair Fixture Computer").strip(), "pending")
                packet, client = dashboard.recvfrom(256)
                self.assertRegex(packet, rb"^PAIR [a-f0-9]{24} Fixture Computer$")
                dashboard.sendto(b"allow" if allow else b"deny", client)
                return bridge.request(ch, "pair-result").strip()
            finally:
                self.peer.unlink()

    def test_pixi_identity_and_explicit_pairing_gate_application_commands(self):
        self.ready.touch()
        port = self.open(True)
        with bridge.connection(port) as ch:
            self.assertEqual(bridge.request(ch, "hello"), "Diamond Pixi7 debug 1\n")
            self.assertIn("Alcatel Pixi 7 (9006W)", bridge.request(ch, "identity"))
            self.assertIn("typed-apps-v1", bridge.request(ch, "capabilities"))
            self.assertEqual(self.prove(ch), "unpaired")
            bridge.write_all(ch, b"MIXDBG/2 BEGIN example\n")
            with self.assertRaisesRegex(bridge.CommandError, "Pair"):
                bridge.transfer_header(ch, b"OK")
            self.assertFalse(any(self.app_dir.iterdir()))
            # A new proof for the same key is still unpaired without an
            # accept reply from the local dashboard.
            self.assertEqual(self.prove(ch), "unpaired")

    def test_pixi_deny_does_not_enrol_and_fresh_consent_does(self):
        self.ready.touch()
        port=self.open(True)
        with bridge.connection(port) as ch:
            self.assertEqual(self.prove(ch), "unpaired")
            with self.assertRaises(bridge.CommandError):
                self.consent_direct(ch, False)
            self.assertFalse(self.trusted.exists())
            self.assertEqual(self.consent_direct(ch, True), "paired")
            local = self.root / "breakpoints.json"
            local.write_text("{}")
            path = "example/PowerBridgeDebug/00000000-0000-0000-0000-000000000001/breakpoints.json"
            bridge.operation(ch, "push", [str(local), path], {"files-v2"})
            target = self.file_dir / path
            self.assertEqual(target.read_text(), "{}")
            self.assertEqual(target.parent.stat().st_mode & 0o7777, 0o755)
            self.assertEqual(target.stat().st_mode & 0o7777, 0o644)
            bridge.write_all(ch, b"MIXDBG/2 BEGIN example\n")
            bridge.transfer_header(ch, b"OK")
            self.assertTrue(any(p.is_dir() for p in self.app_dir.iterdir()))

    def test_local_revoke_takes_effect_on_the_connected_host(self):
        self.ready.touch()
        port = self.open(True)
        with bridge.connection(port) as ch:
            self.assertEqual(self.prove(ch), "unpaired")
            self.assertEqual(self.consent_direct(ch, True), "paired")
            record, = self.trusted.iterdir()
            record.unlink()
            bridge.write_all(ch, b"MIXDBG/2 BEGIN example\n")
            with self.assertRaisesRegex(bridge.CommandError, "Pair"):
                bridge.transfer_header(ch, b"OK")
            self.assertFalse(any(self.app_dir.iterdir()))

    def test_no_storage_remains_diagnostics_only_even_after_temporary_consent(self):
        port = self.open(False)
        with bridge.connection(port) as ch:
            self.assertNotIn("typed-apps-v1", bridge.request(ch, "capabilities"))
            self.assertEqual(self.prove(ch), "unpaired")
            # Seed the ephemeral store to represent an already-approved
            # computer using a new proof even on hosts without AF_UNIX.
            _,public=bridge.host_identity(False)
            temporary=self.root/"temporary"
            temporary.mkdir(mode=0o700)
            key=temporary/public.hex()
            key.write_text("Fixture Computer")
            key.chmod(0o600)
            self.assertEqual(self.prove(ch), "trusted")
            bridge.write_all(ch, b"MIXDBG/2 BEGIN example\n")
            with self.assertRaisesRegex(bridge.CommandError, "ext4"):
                bridge.transfer_header(ch, b"OK")
            self.assertFalse(self.trusted.exists())
            self.assertFalse(any(self.app_dir.iterdir()))


if __name__ == "__main__":
    unittest.main()
