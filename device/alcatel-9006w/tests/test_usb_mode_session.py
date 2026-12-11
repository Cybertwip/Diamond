# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise the actual Pixi USB supervisor with isolated gadget and power files."""
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "runtime/usb-mode.sh"


class UsbModeSession(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.run = root / "run"
        (self.run / "diagnostics").mkdir(parents=True)
        sys = root / "sys"
        self.gadget = sys / "kernel/config/usb_gadget"
        self.pad = self.gadget / "mixos-pad"
        self.acm = self.gadget / "diamond-9006w"
        self.acm.mkdir(parents=True)
        (self.acm / "UDC").write_text("fixture-udc\n")
        (sys / "class/udc/fixture-udc").mkdir(parents=True)
        self.power = sys / "class/power_supply/pm8916-usb/online"
        self.power.parent.mkdir(parents=True)
        self.power.write_text("1\n")
        log = self.run / "pad-start"
        self.log = log

        runtime = root / "runtime"
        helper = runtime / "usr/bin/diamond-gamepad-usb"
        helper.parent.mkdir(parents=True)
        helper.write_text(f"""#!/bin/sh
if [ "$1" = --clean ]; then
    rm -rf '{self.pad}'
    exit 0
fi
mkdir -p '{self.pad}'
printf '%s\\n' "$2" >'{self.pad}/UDC'
printf '%s %s\\n' "$1" "$$" >>'{log}'
while :; do sleep 0.04; done
""")
        helper.chmod(0o755)
        busybox = root / "busybox"
        busybox.write_text("""#!/bin/sh
case "$1" in
  usleep) exec sleep 0.04;;
  sync) exit 0;;
  cat|mv|rm) applet=$1; shift; exec "$applet" "$@";;
  *) echo "unexpected fixture applet: $*" >&2; exit 127;;
esac
""")
        busybox.chmod(0o755)
        fixture = root / "usb-mode.sh"
        fixture.write_text(SCRIPT.read_text().replace("/sys/", str(sys)+"/")
                           .replace("/sbin/mixos-usb-debug-mode", str(SCRIPT.with_name("usb-debug-mode.sh")))
                           .replace("RUN=/run\n", f"RUN={self.run}\n")
                           .replace("RUNTIME=/opt/mixos/runtime", f"RUNTIME={runtime}")
                           .replace("BB=/bin/busybox", f"BB={busybox}"))
        diagnostic = (root / "supervisor.log").open("w+")
        self.addCleanup(diagnostic.close)
        self.child = subprocess.Popen(["sh", str(fixture), "fixture-udc"], stderr=diagnostic,
                                      stdout=diagnostic, start_new_session=True)
        self.addCleanup(self.stop)
        self.wait_for("mixos-usb-attachment", "1")

    def stop(self):
        (self.run / "mixos-shutdown").touch()
        try:
            self.child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            os.killpg(self.child.pid, signal.SIGKILL)
            self.child.wait()

    def lines(self, leaf):
        try:
            return (self.run / leaf).read_text().strip()
        except FileNotFoundError:
            return ""

    def wait_for(self, leaf, value):
        end = time.monotonic() + 4
        while time.monotonic() < end and self.child.poll() is None:
            if self.lines(leaf) == value:
                return
            time.sleep(0.01)
        self.fail(f"{leaf} did not become {value!r}: {self.lines(leaf)!r}")

    def request(self, text):
        incoming = self.run / "dashboard-new"
        incoming.write_text(text + "\n")
        incoming.replace(self.run / "mixos-usb-mode-request")

    def pad_process(self, count):
        end = time.monotonic() + 4
        while time.monotonic() < end and self.child.poll() is None:
            lines = self.lines("pad-start").splitlines()
            if len(lines) == count:
                mode, pid = lines[-1].split()
                self.assertEqual("gip", mode)
                return int(pid)
            time.sleep(0.01)
        self.fail(f"expected {count} launches; saw {self.lines('pad-start')!r}")

    def test_gamepad_retries_same_protocol_then_falls_back_to_standard_not_pc(self):
        self.request("1 gip")
        self.wait_for("mixos-usb-mode-state", "gip")
        for launch in (1, 2, 3):
            pid = self.pad_process(launch)
            self.assertEqual("gip", self.lines("mixos-usb-mode-state"))
            self.assertEqual("1", self.lines("mixos-usb-attachment"))
            self.assertEqual("", (self.acm / "UDC").read_text().strip())
            os.kill(pid, signal.SIGKILL)
        self.wait_for("mixos-usb-mode-state", "standard")
        self.assertIn("unavailable after retry", self.lines("mixos-usb-mode-error"))
        self.assertEqual("fixture-udc", (self.acm / "UDC").read_text().strip())

    def test_charge_only_ignores_stale_requests_and_rearms_on_cable_removal(self):
        self.request("1 charge")
        self.wait_for("mixos-usb-mode-state", "charge")
        self.assertEqual("", (self.acm / "UDC").read_text().strip())
        self.request("2 gip")
        self.wait_for("mixos-usb-mode-request", "")
        self.assertEqual("charge", self.lines("mixos-usb-mode-state"))
        self.power.write_text("0\n")
        self.wait_for("mixos-usb-mode-state", "standard")
        self.assertEqual("", self.lines("mixos-usb-attachment"))
        self.power.write_text("1\n")
        self.wait_for("mixos-usb-attachment", "2")
        self.assertEqual("standard", self.lines("mixos-usb-mode-state"))


if __name__ == "__main__":
    unittest.main()
