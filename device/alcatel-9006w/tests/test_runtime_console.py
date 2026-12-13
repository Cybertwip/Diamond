# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise fake USB sysfs and a host PTY, never USB hardware or ARM binaries."""
import errno
import fcntl
import json
import os
from pathlib import Path
import pty
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "runtime/usb-console.sh"


class USBConsoleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.gadget = self.root / "sys/class/android_usb/android0"
        (self.gadget / "f_acm").mkdir(parents=True)
        self.values = {"enable": "0\n", "functions": "\n", "idVendor": "18d1\n",
                       "idProduct": "d001\n", "bDeviceClass": "0\n",
                       "f_acm/acm_transports": "\n", "iProduct": "Android\n"}
        for name, value in self.values.items():
            (self.gadget / name).write_text(value)
        self.device = self.root / "dev"
        self.device.mkdir()
        self.runtime = self.root / "run"
        self.runtime.mkdir()
        self.busybox = self.root / "mock-busybox"
        self.busybox.write_text("#!/bin/sh\ncase \"$1\" in\n"
                                "mdev|sleep) exit 0 ;;\n"
                                "cat|mkdir) exec \"$@\" ;;\n"
                                "*) printf 'Unexpected applet in fake-hardware test: %s\\n' \"$1\" >&2; exit 99 ;;\n"
                                "esac\n")
        self.busybox.chmod(0o755)
        self.env = {**os.environ, "DIAMOND_SYSFS_ROOT": str(self.root / "sys"),
                    "DIAMOND_DEV_ROOT": str(self.device), "DIAMOND_RUN_ROOT": str(self.runtime),
                    "DIAMOND_BUSYBOX": str(self.busybox), "DIAMOND_USB_TTY_WAIT": "0",
                    "DIAMOND_USB_CONSOLE": "on"}

    def tearDown(self):
        self.temporary.cleanup()

    def run_helper(self, *args, **environment):
        return subprocess.run(["sh", str(SCRIPT), *args], env={**self.env, **environment},
                              text=True, capture_output=True, timeout=5)

    def snapshot(self):
        return {name: (self.gadget / name).read_text() for name in self.values if (self.gadget / name).exists()}

    def test_pure_acm_setup_preserves_kernel_identifiers(self):
        result = self.run_helper("--configure-only")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual((self.gadget / "enable").read_text(), "1\n")
        self.assertEqual((self.gadget / "functions").read_text(), "acm\n")
        self.assertEqual((self.gadget / "f_acm/acm_transports").read_text(), "tty\n")
        self.assertEqual((self.gadget / "idVendor").read_text(), self.values["idVendor"])
        self.assertEqual((self.gadget / "idProduct").read_text(), self.values["idProduct"])
        self.assertIn("Preserving kernel USB descriptors 18d1:d001", result.stdout)
        self.assertEqual(list(self.device.iterdir()), [])

    def test_explicit_disable_makes_no_changes(self):
        before = self.snapshot()
        result = self.run_helper("--configure-only", DIAMOND_USB_CONSOLE="off")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertIn("left unchanged", result.stdout)

    def test_missing_kernel_attribute_fails_before_configuration(self):
        (self.gadget / "f_acm/acm_transports").unlink()
        before = self.snapshot()
        result = self.run_helper("--configure-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Required legacy ACM attribute is missing", result.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_invalid_kernel_descriptor_is_not_replaced_by_a_guessed_id(self):
        (self.gadget / "idVendor").write_text("not-a-USB-ID\n")
        before = self.snapshot()
        result = self.run_helper("--configure-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.snapshot(), before)
        self.assertIn("not valid 16-bit", result.stdout)

    def test_failure_to_create_tty_disables_prepared_gadget(self):
        result = self.run_helper()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.gadget / "functions").read_text(), "acm\n")
        self.assertEqual((self.gadget / "enable").read_text(), "0\n")
        self.assertIn("kernel did not expose", result.stdout)
        self.assertIn("gadget was disabled", result.stdout)
        self.assertEqual(list(self.device.iterdir()), [])

    def test_setup_is_repeatable_without_changing_the_identifiers(self):
        for _ in range(2):
            result = self.run_helper("--configure-only")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual((self.gadget / "idVendor").read_text(), self.values["idVendor"])
        self.assertEqual((self.gadget / "idProduct").read_text(), self.values["idProduct"])
        self.assertEqual((self.gadget / "enable").read_text(), "1\n")

    def test_invalid_arguments_and_wait_limit_do_not_change_usb(self):
        before = self.snapshot()
        for args, env in [(["--unexpected"], {}), (["--configure-only"], {"DIAMOND_USB_TTY_WAIT": "61"})]:
            result = self.run_helper(*args, **env)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.snapshot(), before)

    @unittest.skipUnless(shutil.which("setsid") and shutil.which("stty"),
                         "host setsid and stty are required for the PTY session test")
    def test_persistent_rdwr_tty_serves_commands_and_restarts_with_controlling_tty(self):
        self.assert_persistent_tty_session([])

    @unittest.skipUnless(shutil.which("setsid") and shutil.which("stty"),
                         "host setsid and stty are required for the PTY session test")
    def test_mainline_serve_only_shares_the_working_interactive_tty_supervisor(self):
        compatible = self.root / "sys/firmware/devicetree/base/compatible"
        compatible.parent.mkdir(parents=True)
        compatible.write_bytes(b"alcatel,pixi7\0qcom,msm8916\0")
        shutil.rmtree(self.gadget)
        self.assert_persistent_tty_session(["--serve-only"])
        self.assertFalse(self.gadget.exists())

    def test_serve_only_without_live_msm8916_identity_makes_no_usb_changes(self):
        before = self.snapshot()
        result = self.run_helper("--serve-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("live device-tree token qcom,msm8916", result.stdout)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(list(self.device.iterdir()), [])

    def assert_persistent_tty_session(self, arguments):
        """Use native utilities as a stand-in, not an emulation of stock USB.

        The stty shim rejects baud requests and -F, modelling the concrete
        unsupported-baud regression. A real PTY then exercises descriptor
        sharing, controlling-terminal attachment, command I/O and restart.
        """
        calls = self.root / "tty-calls.jsonl"
        commands = {name: shutil.which(name) for name in ("stty", "setsid", "sh", "cat", "mkdir", "tr", "grep")}
        self.busybox.write_text(f"""#!{sys.executable}
import fcntl, json, os, sys, time
applet, arguments = sys.argv[1], sys.argv[2:]
if applet == "mdev":
    sys.exit(0)
if applet == "sleep":
    time.sleep(0.05)
    sys.exit(0)
if applet in ("stty", "setsid", "sh"):
    record = {{"applet": applet, "args": arguments, "pid": os.getpid(),
               "sid": os.getsid(0),
               "stdin_access": fcntl.fcntl(0, fcntl.F_GETFL) & os.O_ACCMODE}}
    with open({str(calls)!r}, "a") as stream:
        stream.write(json.dumps(record) + "\\n")
if applet == "stty" and ("-F" in arguments or any(arg.isdigit() for arg in arguments)):
    sys.exit(65)
commands = {commands!r}
if applet not in commands:
    sys.exit(99)
os.execv(commands[applet], [commands[applet], *arguments])
""")
        self.busybox.chmod(0o755)
        diagnostics = self.runtime / "diagnostics"
        diagnostics.mkdir()
        (diagnostics / "boot.log").write_text("BULK_BOOT_LOG_MUST_NOT_PRECEDE_SHELL\n" * 10000)
        master, slave = pty.openpty()
        (self.device / "ttyGS0").symlink_to(os.ttyname(slave))
        # Do not keep an extra slave open: that would hide last-close defects.
        os.close(slave)
        # A process group allows cleanup without making the supervisor a
        # session leader that would acquire the PTY before setsid -c does.
        process = subprocess.Popen(["sh", str(SCRIPT), *arguments], env=self.env,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, preexec_fn=os.setpgrp)
        pending = bytearray()
        transcript = bytearray()

        def read_until(marker):
            deadline = time.monotonic() + 5
            while marker not in pending:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self.fail(f"PTY did not produce {marker!r}; received {bytes(transcript)!r}")
                if not select.select([master], [], [], min(remaining, 0.1))[0]:
                    continue
                try:
                    chunk = os.read(master, 8192)
                except OSError as error:
                    if error.errno == errno.EIO:  # Before the initial slave open.
                        time.sleep(0.01)
                        continue
                    raise
                pending.extend(chunk)
                transcript.extend(chunk)
            end = pending.index(marker) + len(marker)
            result = bytes(pending[:end])
            del pending[:end]
            return result

        try:
            read_until(b"Diamond 9006W USB diagnostic console (r8)")
            read_until(b"diamond-9006w# ")
            self.assertNotIn(b"BULK_BOOT_LOG", transcript)
            # Construct markers in the shell and require entire output lines:
            # echoing the transmitted command cannot satisfy these checks.
            os.write(master, b"printf '\\n__COMMAND_%s__\\n' OK; : </dev/tty && printf '\\n__CTTY_%s__\\n' OK\n")
            read_until(b"\r\n__COMMAND_OK__\r\n")
            read_until(b"\r\n__CTTY_OK__\r\n")
            os.write(master, b"exit\n")
            read_until(b"Diamond 9006W USB diagnostic console (r8)")
            read_until(b"diamond-9006w# ")
            os.write(master, b"printf '\\n__RESTART_%s__\\n' OK\n")
            read_until(b"\r\n__RESTART_OK__\r\n")
            records = [json.loads(line) for line in calls.read_text().splitlines()]
            for record in records:
                self.assertEqual(record["stdin_access"], os.O_RDWR, record)
            tty_calls = [record for record in records if record["applet"] == "stty"]
            self.assertGreaterEqual(len(tty_calls), 2)
            for record in tty_calls:
                self.assertNotIn("-F", record["args"])
                self.assertFalse(any(arg.isdigit() for arg in record["args"]))
            session_calls = [record for record in records if record["applet"] == "setsid"]
            self.assertGreaterEqual(len(session_calls), 2)
            self.assertTrue(all(record["args"][0] == "-c" for record in session_calls))
            shell_calls = [record for record in records if record["applet"] == "sh"]
            self.assertGreaterEqual(len(shell_calls), 2)
            self.assertTrue(all(record["pid"] == record["sid"] for record in shell_calls))
        finally:
            os.close(master)
            # Each interactive shell has its own session. Clean those up as
            # well as the supervisor, including on a failed assertion.
            if calls.exists():
                for line in calls.read_text().splitlines():
                    record = json.loads(line)
                    if record["applet"] == "sh":
                        try:
                            os.killpg(record["pid"], signal.SIGTERM)
                        except ProcessLookupError:
                            pass
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate(timeout=3)


if __name__ == "__main__":
    unittest.main()
