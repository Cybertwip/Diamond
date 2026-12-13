#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Execute the real startup snapshot shell with entirely local fake devices."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1]
SCRIPT = HERE / "runtime/startup-log.sh"


class StartupLogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.kmsg = self.root / "dev/kmsg"
        self.calls = self.root / "calls.jsonl"
        self.put("dev/kmsg", b"")
        self.put("etc/diamond-usb-stack", b"configfs\n")
        self.put("sys/firmware/devicetree/base/compatible", b"alcatel,9006w\0qcom,msm8916\0")
        self.put("proc/uptime", b"3.25 9.00\n")
        self.put("run/diagnostics/boot.log", b"[usb-console-mainline] Bound CDC ACM on ci_hdrc.0\n")
        self.put("run/diagnostics/apps.log", b"apps verified and mounted read-only\n")
        self.put("run/diagnostics/diamond.log", b"waiting for framebuffer\n")
        self.put("run/diagnostics/boot-keys.log", b"EDL handler unavailable; normal startup continued\n")
        self.put("sys/kernel/diamond_edl/ready", b"msm8916-scm-edl-v1\n")
        self.put("sys/kernel/diamond_edl/method", b"scm-boot\n")
        self.put("proc/asound/cards", b"--- no soundcards ---\n")
        self.put("run/diamond-audio/status.json", b'{"available":false,"error":"QDSP6 card has not registered"}\n')
        self.put("sys/class/udc/ci_hdrc.0/state", b"not attached\n")
        self.put("sys/class/udc/ci_hdrc.0/current_speed", b"UNKNOWN\n")
        self.put("sys/class/udc/ci_hdrc.0/function", b"configfs-gadget.diamond-9006w\n")
        self.put("sys/class/extcon/extcon0/name", b"pm8941-misc\n")
        self.put("sys/class/extcon/extcon0/state", b"USB=1\nUSB-HOST=0\n")
        self.put("sys/kernel/config/usb_gadget/diamond-9006w/UDC", b"ci_hdrc.0\n")
        self.put("sys/class/tty/ttyGS0/dev", b"245:0\n")
        self.put("sys/class/graphics/fb0/dev", b"29:0\n")
        for path, driver in (("sys/bus/platform/devices/78d9000.usb", "msm_hsusb"),
                             ("sys/bus/ulpi/devices/ci_hdrc.0.ulpi", "qcom_usb_hs_phy")):
            self.put(path + "/power/runtime_status", b"active\n")
            (self.root / path / "driver").symlink_to("../../../drivers/" + driver)
        commands = {name: shutil.which(name) for name in ("head", "tail", "od", "awk", "tr", "grep", "readlink")}
        if not all(commands.values()):
            self.skipTest("host text utilities required for fake BusyBox")
        self.busybox = self.root / "busybox"
        # The only simulated device-type checks refer to this test's regular
        # kmsg file. All actual file opens are confined to the temporary tree.
        self.busybox.write_text(f"""#!{sys.executable}
import json, os, sys
applet, args = sys.argv[1], sys.argv[2:]
entry = {{"applet": applet, "args": args}}
if applet == "printf":
    assert args[0] == "%s\\\\n" and len(args) == 2
    data = (args[1] + "\\n").encode("ascii")
    entry["write_bytes"] = len(data)
    entry["sink_inode"] = os.fstat(1).st_ino
with open({str(self.calls)!r}, "a") as stream:
    stream.write(json.dumps(entry) + "\\n")
if applet == "test":
    assert args == ["-c", {str(self.kmsg)!r}]
    sys.exit(0 if os.environ.get("TEST_IS_CHARACTER", "1") == "1" else 1)
if applet == "stat":
    assert args == ["-c", "%t:%T", {str(self.kmsg)!r}]
    print(os.environ.get("TEST_DEVICE_NUMBER", "1:b"))
    sys.exit(0)
if applet == "sleep":
    assert len(args) == 1
    sys.exit(1 if args[0] == os.environ.get("TEST_FAIL_SLEEP") else 0)
if applet == "printf":
    os.write(1, data)
    sys.exit(0)
commands = {commands!r}
if applet not in commands:
    raise SystemExit("unexpected applet " + applet)
os.execv(commands[applet], [commands[applet], *args])
""")
        self.busybox.chmod(0o755)
        self.env = dict(os.environ, DIAMOND_BUSYBOX=str(self.busybox),
                        DIAMOND_SYSFS_ROOT=str(self.root / "sys"),
                        DIAMOND_RUN_ROOT=str(self.root / "run"),
                        DIAMOND_DEV_ROOT=str(self.root / "dev"),
                        DIAMOND_ETC_ROOT=str(self.root / "etc"),
                        DIAMOND_PROC_ROOT=str(self.root / "proc"))

    def put(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def run_helper(self):
        result = subprocess.run(["sh", str(SCRIPT)], env=self.env, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        calls = [json.loads(line) for line in self.calls.read_text().splitlines()] if self.calls.exists() else []
        return self.kmsg.read_bytes(), calls

    def check_bounds(self, data, calls, checkpoints=3):
        records = data.splitlines(keepends=True)
        self.assertEqual(len(records), checkpoints * 10)
        self.assertLessEqual(len(data), checkpoints * 10 * 800)
        for index in range(1, checkpoints + 1):
            self.assertEqual(sum(record.startswith(f"<6>diamond-userspace checkpoint={index} ".encode())
                                 for record in records), 10)
        for record in records:
            self.assertLessEqual(len(record), 800)  # Includes priority, label and newline; kernel limit is 1024.
            self.assertTrue(all(32 <= value <= 126 for value in record[:-1]))
        writes = [call for call in calls if call["applet"] == "printf"]
        self.assertEqual(len(writes), checkpoints * 10)
        self.assertTrue(all(call["sink_inode"] == self.kmsg.stat().st_ino for call in writes))
        self.assertTrue(all(call["write_bytes"] <= 800 for call in writes))
        self.assertEqual(sum(call["applet"] == "test" for call in calls), 1)
        self.assertEqual(sum(call["applet"] == "stat" for call in calls), 1)

    def test_three_finite_checkpoints_include_usb_binding_vbus_and_runtime_logs(self):
        data, calls = self.run_helper()
        self.check_bounds(data, calls)
        self.assertEqual([call["args"] for call in calls if call["applet"] == "sleep"], [["2"], ["8"], ["55"]])
        for marker in (b"state=not attached\\x0a", b"configfs.UDC=ci_hdrc.0\\x0a",
                       b"USB=1\\x0aUSB-HOST=0\\x0a", b"ttyGS0.dev=245:0\\x0a",
                       b"controller.driver=msm_hsusb", b"ULPI.driver=qcom_usb_hs_phy",
                       b"waiting for framebuffer", b"ui-ready=absent",
                       b"fb0.dev=29:0\\x0a", b"fb0.node=missing", b"EDL handler unavailable",
                       b"ready=msm8916-scm-edl-v1", b"method=scm-boot", b"no soundcards", b"QDSP6 card has not registered"):
            self.assertIn(marker, data)
        self.assertEqual(data.count(b"last 160B only; earlier bytes omitted"), 9)
        self.assertNotIn(b"DIAMOND_BOOTLOG_ACTIVE", data)

    def test_control_heavy_oversized_logs_have_bounded_escaped_tail_records(self):
        controls = bytes([0, 1, 10, 13, 27, 92, 127, 255]) * 20000
        for name in ("boot.log", "apps.log", "diamond.log"):
            self.put("run/diagnostics/" + name, controls)
        data, calls = self.run_helper()
        self.check_bounds(data, calls)
        for value in (b"\\x00", b"\\x01", b"\\x0a", b"\\x0d", b"\\x1b", b"\\\\", b"\\x7f", b"\\xff"):
            self.assertIn(value, data)
        tails = [call for call in calls if call["applet"] == "tail"]
        self.assertEqual(len(tails), 12)
        self.assertTrue(all(call["args"][:2] == ["-c", "160"] for call in tails))

    def test_many_devices_do_not_add_records_or_unbounded_polls(self):
        for index in range(1, 40):
            self.put(f"sys/class/udc/ci_hdrc.{index}/state", b"unknown\n")
            self.put(f"sys/class/extcon/extcon{index}/state", b"USB=0\n")
        data, calls = self.run_helper()
        self.check_bounds(data, calls)
        self.assertEqual(data.count(b"count=5(capped at 5)"), 6)

    def test_unsupported_runtime_pm_is_annotated_without_masking_an_actual_error(self):
        path = "sys/bus/ulpi/devices/ci_hdrc.0.ulpi/power/runtime_status"
        self.put(path, b"unsupported\n")
        data, calls = self.run_helper()
        self.check_bounds(data, calls)
        self.assertIn(b"ULPI.driver=qcom_usb_hs_phy runtime=unsupported (runtime-PM disabled)", data)
        self.calls.unlink()
        self.kmsg.write_bytes(b"")
        self.put(path, b"error\n")
        data, calls = self.run_helper()
        self.check_bounds(data, calls)
        self.assertIn(b"ULPI.driver=qcom_usb_hs_phy runtime=error", data)
        self.assertNotIn(b"runtime-PM disabled", data)

    def test_stock_profile_or_wrong_board_or_sink_performs_no_snapshot_writes(self):
        cases = ("android", "other-board", "not-character", "wrong-device-number", "symlink")
        for case in cases:
            with self.subTest(case=case):
                self.put("etc/diamond-usb-stack", b"configfs\n")
                self.put("sys/firmware/devicetree/base/compatible", b"alcatel,9006w\0qcom,msm8916\0")
                self.env.pop("TEST_IS_CHARACTER", None)
                self.env.pop("TEST_DEVICE_NUMBER", None)
                self.calls.unlink(missing_ok=True)
                self.kmsg.unlink(missing_ok=True)
                self.kmsg.write_bytes(b"")
                if case == "android":
                    self.put("etc/diamond-usb-stack", b"android\n")
                elif case == "other-board":
                    self.put("sys/firmware/devicetree/base/compatible", b"other,board\0qcom,msm8916\0")
                elif case == "not-character":
                    self.env["TEST_IS_CHARACTER"] = "0"
                elif case == "wrong-device-number":
                    self.env["TEST_DEVICE_NUMBER"] = "1:3"
                else:
                    target = self.put("dev/other", b"")
                    self.kmsg.unlink()
                    self.kmsg.symlink_to(target)
                data, calls = self.run_helper()
                self.assertEqual(data, b"")
                self.assertFalse(any(call["applet"] in ("sleep", "printf", "tail") for call in calls))

    def test_fifo_or_symlink_runtime_logs_are_not_opened(self):
        log = self.root / "run/diagnostics/boot.log"
        log.unlink()
        os.mkfifo(log)
        log = self.root / "run/diagnostics/apps.log"
        log.unlink()
        log.symlink_to(self.put("secret", b"DO_NOT_READ_THIS_TARGET"))
        data, calls = self.run_helper()
        self.check_bounds(data, calls)
        self.assertEqual(data.count(b"missing or not a regular runtime log"), 6)
        self.assertNotIn(b"DO_NOT_READ_THIS_TARGET", data)
        self.assertTrue(all(call["args"][-1].endswith(("diamond.log", "boot-keys.log"))
                            for call in calls if call["applet"] == "tail"))

    def test_failed_checkpoint_sleep_stops_without_retry(self):
        self.env["TEST_FAIL_SLEEP"] = "8"
        data, calls = self.run_helper()
        self.check_bounds(data, calls, checkpoints=1)
        self.assertEqual([call["args"] for call in calls if call["applet"] == "sleep"], [["2"], ["8"]])


if __name__ == "__main__":
    unittest.main()
