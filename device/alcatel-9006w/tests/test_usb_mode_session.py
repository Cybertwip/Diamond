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
        self.pad = self.gadget / "diamond-pad"
        self.pc = self.gadget / "diamond-pc"
        self.image = Path("/storage/.diamond-card/storage/share.img")
        (self.run / "diamond-sd-ready").write_text("mmcblk1p1 ext4 7\n")
        self.lun = self.pc / "functions/mass_storage.share/lun.0"
        self.acm = self.gadget / "diamond-9006w"
        self.acm.mkdir(parents=True)
        (self.acm / "UDC").write_text("fixture-udc\n")
        self.link = sys / "class/udc/fixture-udc/state"
        self.link.parent.mkdir(parents=True)
        self.power = sys / "class/power_supply/pm8916-usb/online"
        self.power.parent.mkdir(parents=True)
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
        self.samples = self.run / "power-samples"
        busybox.write_text(f"""#!/bin/sh
case "$1" in
  usleep) exec sleep 0.04;;
  sync) exit 0;;
  cat)
    if [ "$2" = '{self.power}' ]; then
      value=$(cat "$2") || exit
      printf '%s\n' "$value" >>'{self.samples}'
      printf '%s\n' "$value"
      exit
    fi
    shift; exec cat "$@";;
  mkdir)
    shift
    mkdir "$@" || exit
    for arg; do
      if [ "$arg" = '{self.pc}' ]; then : >'{self.pc}/UDC'; fi
      if [ "$arg" = '{self.lun.parent}' ]; then mkdir '{self.lun}' || exit; fi
    done;;
  rmdir)
    shift
    case "$1" in
      '{self.pc}'|'{self.pc}/'*) exec rm -rf -- "$1";;
      *) exit 127;;
    esac;;
  mv)
    shift
    mv "$@" || exit
    if [ "$2" = '{self.run}/diamond-sd-export' ]; then
      if [ -e '{self.run}/decline' ]; then
        echo busy >'{self.run}/diamond-sd-export-ready'
      else
        echo '{self.image}' >'{self.lun}/file'
        cp "$2" '{self.run}/diamond-sd-export-ready'
      fi
    fi;;
  ln|rm) applet=$1; shift; exec "$applet" "$@";;
  *) echo "unexpected fixture applet: $*" >&2; exit 127;;
esac
""")
        busybox.chmod(0o755)
        fixture = root / "usb-mode.sh"
        fixture.write_text(SCRIPT.read_text().replace("/sys/", str(sys)+"/")
                           .replace("/sbin/diamond-usb-debug-mode", str(SCRIPT.with_name("usb-debug-mode.sh")))
                           .replace("RUN=/run\n", f"RUN={self.run}\n")
                           .replace("DRIVERS=/opt/diamond/drivers", f"DRIVERS={runtime}")
                           .replace("BB=/bin/busybox", f"BB={busybox}"))
        self.vault = self.gadget / "diamond-vault"
        self.vault_tool = root / "diamond-vault"
        self.vault_tool.write_text(f"""#!/bin/sh
if [ "$1" = --unbind ]; then
    rm -f '{self.vault}/UDC'
    rmdir '{self.vault}'
    exit $?
fi
[ "$1" = --bind ] && [ "$2" = fixture-udc ] || exit 1
[ ! -e '{self.run}/refuse-vault' ] || exit 1
[ -z "$(cat '{self.acm}/UDC')" ] || exit 1
mkdir '{self.vault}' || exit 1
echo "$2" >'{self.vault}/UDC'
""")
        self.vault_tool.chmod(0o755)
        fixture.write_text(fixture.read_text().replace("VAULT=/opt/diamond/runtime/usr/bin/diamond-vault", f"VAULT={self.vault_tool}"))
        self.fixture = fixture
        self.diag = root / "supervisor.log"

    def start(self, link="configured", power="1", policy="owner"):
        if link is not None:
            self.link.write_text(link + "\n")
        self.power.write_text(power + "\n")
        diagnostic = self.diag.open("w+")
        self.addCleanup(diagnostic.close)
        self.child = subprocess.Popen(["sh", str(self.fixture), "fixture-udc", policy], stderr=diagnostic,
                                      stdout=diagnostic, start_new_session=True)
        self.addCleanup(self.stop)
        if link == "configured" and power == "1":
            self.wait_for("diamond-usb-attachment", "1")

    def wait_samples(self, count):
        end = time.monotonic() + 4
        before = len(self.lines("power-samples").splitlines())
        while len(self.lines("power-samples").splitlines()) < before + count:
            self.assertLess(time.monotonic(), end, self.diag.read_text())
            time.sleep(0.01)

    def stop(self):
        (self.run / "diamond-shutdown").touch()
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
        self.fail(f"{leaf} did not become {value!r}: {self.lines(leaf)!r}; {self.diag.read_text()}")

    def request(self, text):
        incoming = self.run / "dashboard-new"
        incoming.write_text(text + "\n")
        incoming.replace(self.run / "diamond-usb-mode-request")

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

    def test_vault_takes_only_idle_usb_and_yields_to_manual_charge(self):
        self.start()
        self.assertFalse(self.vault.exists())
        (self.run / "diamond-vault-ready").touch()
        end = time.monotonic() + 5
        while not (self.vault / "UDC").exists():
            self.assertLess(time.monotonic(), end, self.diag.read_text())
            time.sleep(.02)
        self.assertEqual("", (self.acm / "UDC").read_text().strip())
        self.assertEqual("fixture-udc", (self.vault / "UDC").read_text().strip())
        self.request("1 charge")
        self.wait_for("diamond-usb-mode-state", "charge")
        self.assertFalse(self.vault.exists())
        self.assertEqual("fixture-udc", (self.acm / "UDC").read_text().strip())

    def test_vault_does_not_take_a_recovery_console(self):
        (self.run / "diamond-vault-ready").touch()
        self.start(policy="none")
        self.wait_samples(3)
        self.assertFalse(self.vault.exists())
        self.assertEqual("fixture-udc", (self.acm / "UDC").read_text().strip())

    def test_gamepad_retries_same_protocol_then_falls_back_to_standard_not_pc(self):
        self.start()
        self.request("1 gip")
        self.wait_for("diamond-usb-mode-state", "gip")
        for launch in (1, 2, 3):
            pid = self.pad_process(launch)
            self.assertEqual("gip", self.lines("diamond-usb-mode-state"))
            self.assertEqual("1", self.lines("diamond-usb-attachment"))
            self.assertEqual("", (self.acm / "UDC").read_text().strip())
            os.kill(pid, signal.SIGKILL)
        self.wait_for("diamond-usb-mode-state", "standard")
        self.assertIn("unavailable after retry", self.lines("diamond-usb-mode-error"))
        self.assertEqual("fixture-udc", (self.acm / "UDC").read_text().strip())

    def test_pc_exports_only_the_card_granted_by_the_storage_service(self):
        self.start()
        self.request("1 pc")
        self.wait_for("diamond-usb-mode-state", "pc")
        self.assertEqual(str(self.image), (self.lun / "file").read_text().strip())
        (self.run / "diamond-sd-export-ready").unlink()
        self.wait_for("diamond-usb-mode-state", "standard")
        self.assertFalse(self.pc.exists())
        self.assertFalse((self.run / "diamond-sd-export").exists())

    def test_host_eject_releases_disk_and_restores_power_negotiation(self):
        self.start()
        self.request("1 pc")
        self.wait_for("diamond-usb-mode-state", "pc")
        (self.lun / "file").write_text("\n")
        self.wait_for("diamond-usb-mode-state", "standard")
        self.assertFalse(self.pc.exists())
        self.assertEqual("fixture-udc", (self.acm / "UDC").read_text().strip())

    def test_charge_only_disconnects_explicit_recovery_console(self):
        self.start(policy="none")
        self.request("1 charge")
        self.wait_for("diamond-usb-mode-state", "charge")
        self.assertEqual("", (self.acm / "UDC").read_text().strip())

    def test_pc_missing_card_restores_acm(self):
        (self.run / "diamond-sd-ready").unlink()
        self.start()
        self.request("1 pc")
        self.wait_for("diamond-usb-mode-error", "The SD card is unavailable or still saving files.")
        self.wait_samples(3)
        self.assertFalse(self.pc.exists())
        self.assertEqual("fixture-udc", (self.acm / "UDC").read_text().strip())

    def test_pc_refuses_a_busy_card_and_restores_acm(self):
        (self.run / "decline").touch()
        self.start()
        self.request("1 pc")
        self.wait_for("diamond-usb-mode-error", "The SD card is unavailable or still saving files.")
        self.wait_samples(3)
        self.assertEqual("fixture-udc", (self.acm / "UDC").read_text().strip())
        self.assertFalse(self.pc.exists())

    def test_transient_power_report_does_not_reset_active_modes(self):
        self.start()
        for mode in ("pc", "charge", "gip", "hid"):
            with self.subTest(mode=mode):
                self.request(f"1 {mode}")
                self.wait_for("diamond-usb-mode-state", mode)
                before = self.samples.read_text().splitlines().count("0")
                self.power.write_text("0\n")
                end = time.monotonic() + 4
                try:
                    while self.samples.read_text().splitlines().count("0") < before + 3:
                        self.assertLess(time.monotonic(), end, "no simulated VBUS samples")
                        time.sleep(0.005)
                finally:
                    self.power.write_text("1\n")
                time.sleep(0.12)
                self.assertEqual("1", self.lines("diamond-usb-attachment"))
                self.assertEqual(mode, self.lines("diamond-usb-mode-state"))
                self.assertEqual("fixture-udc" if mode == "charge" else "", (self.acm / "UDC").read_text().strip())
                if mode == "pc":
                    self.assertEqual(str(self.image), (self.lun / "file").read_text().strip())
                else:
                    self.assertFalse(self.pc.exists())

    def test_charge_only_ignores_stale_requests_and_rearms_on_cable_removal(self):
        self.start()
        self.request("1 charge")
        self.wait_for("diamond-usb-mode-state", "charge")
        self.assertEqual("fixture-udc", (self.acm / "UDC").read_text().strip())
        self.request("2 gip")
        self.wait_for("diamond-usb-mode-request", "")
        self.assertEqual("charge", self.lines("diamond-usb-mode-state"))
        self.power.write_text("0\n")
        self.wait_for("diamond-usb-mode-state", "standard")
        self.assertEqual("", self.lines("diamond-usb-attachment"))
        self.power.write_text("1\n")
        self.wait_for("diamond-usb-attachment", "2")
        self.assertEqual("standard", self.lines("diamond-usb-mode-state"))

    def test_idle_observation_yields_discovery_until_unplug(self):
        self.start("not attached")
        self.wait_for("diamond-usb-mode-state", "charge")
        self.wait_samples(10)
        idle = self.run / "diamond-usb-idle"
        idle.write_text("unattached")
        self.wait_samples(4)
        self.assertEqual((self.acm / "UDC").read_text().strip(), "")
        self.power.write_text("0\n")
        self.wait_for("diamond-usb-mode-state", "standard")
        self.assertEqual((self.acm / "UDC").read_text().strip(), "fixture-udc")
        self.link.write_text("configured\n")
        self.power.write_text("1\n")
        self.wait_samples(5)
        idle.write_text("unattached")
        self.wait_samples(4)
        self.assertEqual((self.acm / "UDC").read_text().strip(), "fixture-udc")

    def test_wall_power_never_prompts_and_late_configuration_works(self):
        self.start(link=None)
        self.wait_for("diamond-usb-mode-state", "charge")
        for state in ("not attached", "powered", "default", "addressed", "suspended", "unknown"):
            self.link.write_text(state + "\n")
            self.wait_samples(3)
            self.assertEqual("", self.lines("diamond-usb-attachment"))
            self.assertEqual("charge", self.lines("diamond-usb-mode-state"))
        self.request("1 pc")
        self.wait_for("diamond-usb-mode-request", "")
        self.assertFalse(self.pc.exists())
        self.assertEqual("fixture-udc", (self.acm / "UDC").read_text().strip())
        self.link.write_text("configured\n")
        self.wait_for("diamond-usb-attachment", "1")
        self.assertEqual("standard", self.lines("diamond-usb-mode-state"))

    def test_no_incoming_power_even_with_stale_usb_state(self):
        self.start(power="0")
        self.wait_samples(4)
        self.assertEqual("", self.lines("diamond-usb-attachment"))
        self.assertEqual("standard", self.lines("diamond-usb-mode-state"))
        self.link.write_text("powered\n")
        self.power.write_text("1\n")
        self.wait_for("diamond-usb-mode-state", "charge")
        self.wait_samples(4)
        self.assertEqual("", self.lines("diamond-usb-attachment"))
        self.power.write_text("0\n")
        self.wait_for("diamond-usb-mode-state", "standard")

    def test_recheck_power_before_standard_and_preserve_session_on_reset(self):
        self.start()
        self.link.write_text("suspended\n")
        self.wait_samples(11)
        self.assertEqual("1", self.lines("diamond-usb-attachment"))
        self.link.write_text("powered\n")
        self.wait_samples(3)
        self.assertEqual("1", self.lines("diamond-usb-attachment"))
        self.request("1 pc")
        self.wait_for("diamond-usb-mode-request", "")
        self.wait_samples(1)
        self.assertFalse(self.pc.exists())
        self.link.write_text("configured\n")
        self.request("1 gip")
        self.wait_for("diamond-usb-mode-state", "gip")
        self.link.write_text("not attached\n")
        self.wait_samples(11)
        self.assertEqual("gip", self.lines("diamond-usb-mode-state"))
        self.request("1 standard")
        self.wait_for("diamond-usb-mode-state", "charge")
        self.assertEqual("", self.lines("diamond-usb-attachment"))
        self.link.write_text("configured\n")
        self.wait_for("diamond-usb-attachment", "2")
        self.assertEqual("standard", self.lines("diamond-usb-mode-state"))

    def test_idle_link_loss_retires_menu_without_waiting_for_power_removal(self):
        self.start()
        self.link.write_text("powered\n")
        self.wait_for("diamond-usb-mode-state", "charge")
        self.assertEqual("", self.lines("diamond-usb-attachment"))
        self.link.write_text("configured\n")
        self.wait_for("diamond-usb-attachment", "2")
        self.assertEqual("standard", self.lines("diamond-usb-mode-state"))

    def test_failed_mode_with_power_but_no_host_cannot_restore_standard(self):
        self.start()
        self.request("1 charge")
        self.wait_for("diamond-usb-mode-state", "charge")
        self.link.write_text("not attached\n")
        self.request("1 debug")  # debug is disabled by this fixture
        self.wait_for("diamond-usb-attachment", "")
        self.assertEqual("charge", self.lines("diamond-usb-mode-state"))
        self.assertEqual("fixture-udc", (self.acm / "UDC").read_text().strip())

    def test_rebinding_to_discovery_waits_for_enumeration_without_detaching(self):
        self.start()
        self.request("1 hid")
        self.wait_for("diamond-usb-mode-state", "hid")
        self.link.write_text("addressed\n")
        self.request("1 standard")
        self.wait_for("diamond-usb-mode-request", "")
        self.wait_samples(4)
        self.assertEqual("1", self.lines("diamond-usb-attachment"))
        self.assertEqual("hid", self.lines("diamond-usb-mode-state"))
        self.link.write_text("configured\n")
        self.wait_for("diamond-usb-mode-state", "standard")
        self.assertEqual("1", self.lines("diamond-usb-attachment"))

    def test_cable_presence_survives_charger_current_cutoff(self):
        present = self.power.with_name("present")
        present.write_text("1\n")
        self.start()
        self.request("1 hid")
        self.wait_for("diamond-usb-mode-state", "hid")
        self.power.write_text("0\n")
        time.sleep(0.8)
        self.assertEqual("hid", self.lines("diamond-usb-mode-state"))
        present.write_text("0\n")
        self.wait_for("diamond-usb-attachment", "")

    def test_debug_serial_survives_mode_switch_without_soc_serial(self):
        script=SCRIPT.with_name("usb-debug-mode.sh")
        helper=self.run.parent / "serial-test.sh"
        helper.write_text("""set -eu
BB="$1"
RUN="$2"
G="$RUN"
DRIVERS="$RUN"
publish() { printf '%s' "$2" > "$1"; }
""" + script.read_text().replace("/sys/devices/",str(self.run)+"/absent/") + """
mkdir "$DEBUG_RUN"
debug_serial
first=$(cat "$DEBUG_RUN/serial")
printf enabled > "$DEBUG_RUN/persistent"
stop_debug
test "$(cat "$DEBUG_RUN/persistent")" = enabled
test ! -e "$DEBUG_RUN/serial"
debug_serial
test -n "$first" && test "$first" = "$(cat "$DEBUG_RUN/serial")"
""")
        box=self.run.parent / "serial-box"
        box.write_text('#!/bin/sh\napplet=$1; shift; exec "$applet" "$@"\n')
        box.chmod(0o755)
        subprocess.run(["sh",helper,box,self.run],check=True)


if __name__ == "__main__":
    unittest.main()
