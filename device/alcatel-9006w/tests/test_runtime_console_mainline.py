# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Mock configfs/sysfs only: no mounts, device nodes, USB or reboot requests."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "runtime/usb-console-mainline.sh"
CONSOLE = ROOT / "runtime/usb-console.sh"


class MainlineUSBConsoleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.sysfs = self.root / "sys"
        self.configfs = self.sysfs / "kernel/config"
        self.gadget = self.configfs / "usb_gadget/diamond-9006w"
        self.compatible = self.sysfs / "firmware/devicetree/base/compatible"
        self.compatible.parent.mkdir(parents=True)
        self.compatible.write_bytes(b"alcatel,pixi7\0qcom,msm8916\0")
        self.device = self.root / "dev"
        self.device.mkdir()
        self.runtime = self.root / "run"
        self.runtime.mkdir()
        self.calls = self.root / "calls.jsonl"
        self.sleep_count = self.root / "sleep-count"
        self.uptime = self.root / "uptime"
        self.uptime.write_text("100.00 0.00\n")
        self.helper_calls = self.root / "helper-calls.txt"
        self.helper = self.root / "console"
        self.helper.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >"$FAKE_HELPER_CALLS"\nexit 0\n')
        self.helper.chmod(0o755)
        self.busybox = self.root / "mock-busybox"
        commands = {name: shutil.which(name) for name in ("cat", "ln", "readlink", "tr", "grep", "sh")}
        self.busybox.write_text(f"""#!{sys.executable}
import json, os, pathlib, sys
applet, arguments = sys.argv[1], sys.argv[2:]
with open(os.environ['FAKE_CALLS'], 'a') as stream:
    stream.write(json.dumps([applet, *arguments]) + '\\n')
configfs = pathlib.Path(os.environ['DIAMOND_SYSFS_ROOT']) / 'kernel/config'
gadget = configfs / 'usb_gadget/diamond-9006w'
def attributes(path, names):
    for name in names:
        destination = path / name
        if str(destination.relative_to(gadget)) == os.environ.get('FAKE_MISSING_ATTRIBUTE'):
            continue
        if not destination.exists():
            destination.write_text('')
def mkdir(path):
    path.mkdir(parents=True, exist_ok=True)
    if gadget.exists():
        for group in ('configs', 'functions', 'strings'):
            (gadget / group).mkdir(exist_ok=True)
        attributes(gadget, ('UDC', 'idVendor', 'idProduct', 'bcdUSB', 'bcdDevice',
                            'bDeviceClass', 'bDeviceSubClass', 'bDeviceProtocol'))
    if (gadget / 'strings/0x409').exists():
        attributes(gadget / 'strings/0x409', ('manufacturer', 'product', 'serialnumber'))
    if (gadget / 'configs/c.1').exists():
        attributes(gadget / 'configs/c.1', ('MaxPower', 'bmAttributes'))
    if (gadget / 'configs/c.1/strings/0x409').exists():
        attributes(gadget / 'configs/c.1/strings/0x409', ('configuration',))
    function = gadget / 'functions/acm.usb0'
    if function.exists() and not (function / 'port_num').exists():
        (function / 'port_num').write_text(os.environ.get('FAKE_PORT_NUM', '0') + '\\n')
if applet == 'mount':
    assert arguments == ['-t', 'configfs', 'none', str(configfs)], arguments
    (configfs / 'usb_gadget').mkdir(parents=True, exist_ok=True)
    sys.exit(0)
if applet == 'mkdir':
    assert arguments[0] == '-p', arguments
    for path in arguments[1:]:
        mkdir(pathlib.Path(path))
    sys.exit(0)
if applet == 'sleep':
    assert arguments == ['1'], arguments
    counter = pathlib.Path(os.environ['FAKE_SLEEP_COUNT'])
    count = int(counter.read_text()) + 1 if counter.exists() else 1
    counter.write_text(str(count))
    pathlib.Path(os.environ['DIAMOND_USB_UPTIME_PATH']).write_text(str(100 + count) + '.00 0.00\\n')
    if count == int(os.environ.get('FAKE_UDC_AFTER_WAITS', '-1')):
        root = pathlib.Path(os.environ['DIAMOND_SYSFS_ROOT'])
        target = root / 'devices/platform/soc/78d9000.usb/ci_hdrc.0/udc/ci_hdrc.0'
        (root / 'class/udc/ci_hdrc.0').symlink_to(target)
    sys.exit(0)
if applet == 'mdev':
    sys.exit(0)
if applet == 'mknod':
    # Record the kernel-provided major/minor, but never create a real node.
    sys.exit(47)
commands = {commands!r}
if applet not in commands:
    raise SystemExit('Unexpected applet in fake hardware test: ' + applet)
os.execv(commands[applet], [commands[applet], *arguments])
""")
        self.busybox.chmod(0o755)
        self.env = {**os.environ,
                    "DIAMOND_SYSFS_ROOT": str(self.sysfs), "DIAMOND_DEV_ROOT": str(self.device),
                    "DIAMOND_RUN_ROOT": str(self.runtime), "DIAMOND_BUSYBOX": str(self.busybox),
                    "DIAMOND_USB_UDC_WAIT": "0", "DIAMOND_USB_TTY_WAIT": "0",
                    "DIAMOND_USB_UPTIME_PATH": str(self.uptime),
                    "DIAMOND_USB_CONSOLE": "on", "DIAMOND_USB_CONSOLE_HELPER": str(self.helper),
                    "FAKE_CALLS": str(self.calls), "FAKE_HELPER_CALLS": str(self.helper_calls),
                    "FAKE_SLEEP_COUNT": str(self.sleep_count)}
        self.add_udc("ci_hdrc.0")

    def tearDown(self):
        self.temporary.cleanup()

    def add_udc(self, name, compatible=b"qcom,ci-hdrc\0", parent="78d9000.usb"):
        controller = self.sysfs / "devices/platform/soc" / parent
        of_node = controller / "of_node"
        of_node.mkdir(parents=True, exist_ok=True)
        (of_node / "compatible").write_bytes(compatible)
        generated = controller / name
        udc = generated / "udc" / name
        udc.mkdir(parents=True)
        (udc / "device").symlink_to(generated)
        classdir = self.sysfs / "class/udc"
        classdir.mkdir(parents=True, exist_ok=True)
        (classdir / name).symlink_to(udc)

    def run_helper(self, *args, **environment):
        return subprocess.run(["sh", str(SCRIPT), *args], env={**self.env, **environment},
                              text=True, capture_output=True, timeout=10)

    def read_calls(self):
        if not self.calls.exists():
            return []
        return [json.loads(line) for line in self.calls.read_text().splitlines()]

    def test_creates_only_acm_and_binds_the_actual_qualcomm_controller(self):
        self.add_udc("dummy_udc.0", b"test,dummy-udc\0", "dummy")
        result = self.run_helper("--configure-only")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.gadget / "UDC").read_text(), "ci_hdrc.0\n")
        self.assertEqual((self.gadget / "idVendor").read_text(), "0x18d1\n")
        self.assertEqual((self.gadget / "idProduct").read_text(), "0x0001\n")
        self.assertEqual((self.gadget / "configs/c.1/MaxPower").read_text(), "500\n")
        self.assertEqual((self.gadget / "strings/0x409/product").read_text(), "Diamond 9006W diagnostic\n")
        self.assertEqual([entry.name for entry in (self.gadget / "functions").iterdir()], ["acm.usb0"])
        self.assertEqual([entry.name for entry in (self.gadget / "configs").iterdir()], ["c.1"])
        self.assertEqual((self.gadget / "configs/c.1/acm.usb0").resolve(), self.gadget / "functions/acm.usb0")
        self.assertEqual(list(self.device.iterdir()), [])
        self.assertFalse(self.helper_calls.exists())
        self.assertEqual(sum(call[0] == "mount" for call in self.read_calls()), 1)

    def test_reconfiguration_reuses_one_acm_function_without_remounting(self):
        for _ in range(2):
            result = self.run_helper("--configure-only")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.gadget / "UDC").read_text(), "ci_hdrc.0\n")
        self.assertEqual(sum(call[0] == "mount" for call in self.read_calls()), 1)
        self.assertEqual(sum(call[0] == "ln" for call in self.read_calls()), 1)

    def test_explicit_disable_does_not_mount_or_change_usb(self):
        result = self.run_helper("--configure-only", DIAMOND_USB_CONSOLE="off")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.read_calls(), [])
        self.assertFalse(self.configfs.exists())

    def test_invalid_options_do_not_change_usb(self):
        for arguments, environment in [(["--serve-only"], {}),
                                       (["--configure-only", "extra"], {}),
                                       (["--configure-only"], {"DIAMOND_USB_UDC_WAIT": "61"})]:
            with self.subTest(arguments=arguments, environment=environment):
                result = self.run_helper(*arguments, **environment)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.read_calls(), [])
                self.assertFalse(self.configfs.exists())

    def test_missing_or_conflicting_board_identity_is_rejected_before_usb_setup(self):
        for identity in (b"qcom,msm89160\0", b"mediatek,mt6592\0", None):
            with self.subTest(identity=identity):
                if identity is None:
                    self.compatible.unlink()
                else:
                    self.compatible.write_bytes(identity)
                result = self.run_helper("--configure-only")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("live device-tree token qcom,msm8916", result.stdout)
                self.assertFalse(self.configfs.exists())

    def test_udc_name_alone_is_not_identity_and_wait_is_bounded(self):
        (self.sysfs / "devices/platform/soc/78d9000.usb/of_node/compatible").write_bytes(b"test,ci-hdrc\0")
        result = self.run_helper("--configure-only", DIAMOND_USB_UDC_WAIT="2")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No Qualcomm ChipIdea UDC", result.stdout)
        self.assertIn("2s elapsed (2 polling waits)", result.stdout)
        self.assertEqual(sum(call[0] == "sleep" for call in self.read_calls()), 2)
        self.assertFalse(self.configfs.exists())

    def test_default_wait_allows_controller_after_initial_deferred_probe_window(self):
        del self.env["DIAMOND_USB_UDC_WAIT"]
        (self.sysfs / "class/udc/ci_hdrc.0").unlink()
        result = self.run_helper("--configure-only", FAKE_UDC_AFTER_WAITS="12")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(sum(call[0] == "sleep" for call in self.read_calls()), 12)
        self.assertEqual(result.stdout.count("Waiting up to 60s"), 1)
        self.assertIn("Found Qualcomm ChipIdea UDC ci_hdrc.0 after 12s elapsed", result.stdout)
        self.assertEqual((self.gadget / "UDC").read_text(), "ci_hdrc.0\n")

    def test_default_wait_stops_at_sixty_without_touching_usb(self):
        del self.env["DIAMOND_USB_UDC_WAIT"]
        (self.sysfs / "class/udc/ci_hdrc.0").unlink()
        result = self.run_helper("--configure-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(sum(call[0] == "sleep" for call in self.read_calls()), 60)
        self.assertEqual(result.stdout.count("Waiting up to 60s"), 1)
        self.assertIn("60s elapsed (60 polling waits)", result.stdout)
        self.assertFalse(self.configfs.exists())

    def test_explicit_zero_wait_does_not_poll_for_a_late_controller(self):
        (self.sysfs / "class/udc/ci_hdrc.0").unlink()
        result = self.run_helper("--configure-only", DIAMOND_USB_UDC_WAIT="0")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(call[0] == "sleep" for call in self.read_calls()))
        self.assertNotIn("Waiting up to", result.stdout)
        self.assertIn("0s elapsed (0 polling waits)", result.stdout)
        self.assertFalse(self.configfs.exists())

    def test_missing_uptime_does_not_prevent_usb_configuration(self):
        self.uptime.unlink()
        result = self.run_helper("--configure-only")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("0 polling waits; elapsed time unavailable", result.stdout)
        self.assertEqual((self.gadget / "UDC").read_text(), "ci_hdrc.0\n")

    def test_ambiguous_matching_controllers_are_not_selected(self):
        self.add_udc("ci_hdrc.1", parent="78d9000.second")
        result = self.run_helper("--configure-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Multiple Qualcomm ChipIdea UDCs", result.stdout)
        self.assertFalse(self.configfs.exists())

    def test_another_gadgets_controller_is_not_stolen(self):
        other = self.configfs / "usb_gadget/other"
        other.mkdir(parents=True)
        (other / "UDC").write_text("ci_hdrc.0\n")
        result = self.run_helper("--configure-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already owned by another gadget", result.stdout)
        self.assertEqual((other / "UDC").read_text(), "ci_hdrc.0\n")
        self.assertFalse(self.gadget.exists())

    def test_unexpected_function_is_preserved_and_not_exposed_by_this_adapter(self):
        result = self.run_helper("--configure-only")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        (self.gadget / "functions/mass_storage.0").mkdir()
        before = (self.gadget / "UDC").read_bytes()
        result = self.run_helper("--configure-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unexpected function", result.stdout)
        self.assertEqual((self.gadget / "UDC").read_bytes(), before)
        self.assertTrue((self.gadget / "functions/mass_storage.0").is_dir())

    def test_unexpected_function_link_is_not_replaced(self):
        result = self.run_helper("--configure-only")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        link = self.gadget / "configs/c.1/acm.usb0"
        link.unlink()
        link.symlink_to(self.root)
        result = self.run_helper("--configure-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unexpected function link", result.stdout)
        self.assertEqual(link.resolve(), self.root)
        self.assertEqual((self.gadget / "UDC").read_text(), "ci_hdrc.0\n")

    def test_nonzero_acm_port_is_not_mistaken_for_ttygs0(self):
        result = self.run_helper("--configure-only", FAKE_PORT_NUM="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ttyGS1; ttyGS0 is unavailable", result.stdout)
        self.assertEqual((self.gadget / "UDC").read_text(), "\n")
        self.assertFalse((self.gadget / "configs/c.1/acm.usb0").exists())

    def test_missing_configfs_attribute_fails_with_gadget_unbound(self):
        result = self.run_helper("--configure-only", FAKE_MISSING_ATTRIBUTE="idProduct")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Required configfs attribute is missing", result.stdout)
        self.assertEqual((self.gadget / "UDC").read_text(), "\n")

    def test_adapter_calls_the_shared_supervisor_with_explicit_serve_only_mode(self):
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.helper_calls.read_text(), "--serve-only\n")
        self.assertFalse((self.sysfs / "class/android_usb").exists())

    def test_failure_in_shared_tty_setup_unbinds_only_the_console_gadget(self):
        result = self.run_helper(DIAMOND_USB_CONSOLE_HELPER=str(CONSOLE))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("kernel did not expose", result.stdout)
        self.assertIn("configfs gadget was unbound", result.stdout)
        self.assertEqual((self.gadget / "UDC").read_text(), "\n")
        self.assertEqual(list(self.device.iterdir()), [])

    def test_tty_fallback_uses_the_running_kernels_major_and_minor(self):
        tty_attribute = self.sysfs / "class/tty/ttyGS0/dev"
        tty_attribute.parent.mkdir(parents=True)
        tty_attribute.write_text("246:7\n")
        result = self.run_helper(DIAMOND_USB_CONSOLE_HELPER=str(CONSOLE))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(["mknod", str(self.device / "ttyGS0"), "c", "246", "7"], self.read_calls())
        self.assertEqual((self.gadget / "UDC").read_text(), "\n")
        self.assertEqual(list(self.device.iterdir()), [])

    def test_invalid_tty_major_minor_is_not_used(self):
        tty_attribute = self.sysfs / "class/tty/ttyGS0/dev"
        tty_attribute.parent.mkdir(parents=True)
        tty_attribute.write_text("246:7:8\n")
        result = self.run_helper(DIAMOND_USB_CONSOLE_HELPER=str(CONSOLE))
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(call[0] == "mknod" for call in self.read_calls()))
        self.assertEqual((self.gadget / "UDC").read_text(), "\n")


if __name__ == "__main__":
    unittest.main()
