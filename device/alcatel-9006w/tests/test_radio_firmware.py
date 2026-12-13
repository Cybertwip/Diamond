# SPDX-License-Identifier: GPL-2.0-only
"""Firmware profile and actual shell view assembly, using only temporary files."""
from __future__ import annotations

from copy import deepcopy
import importlib.util
import hashlib
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

BOARD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BOARD))
from radio_firmware import NAMES, profile_for_capture, render_profile


class FirmwareProfile(unittest.TestCase):
    def setUp(self):
        self.profile = {"schema": "diamond.pixi7.oem-firmware.v1", "disk_sectors": 15269888,
                        "gpt_prefix_sectors": 11, "gpt_prefix_sha256": "ab" * 32,
                        "partitions": {name: {"start_sector": 131072 + index * 131072,
                                              "num_sectors": 65536} for index, name in enumerate(NAMES)}}

    def test_profile_contains_only_named_numeric_geometry_and_hash(self):
        result = render_profile(self.profile)
        self.assertIn("MODEM_START=131072\n", result)
        self.assertIn("FSC_SECTORS=65536\n", result)
        self.assertIn("TUNNING_SECTORS=65536\n", result)
        self.assertNotIn("userdata", result)
        self.assertNotIn(". ", result)

    def test_model_tunning_is_measured_and_no_writes_are_added(self):
        profile = profile_for_capture(BOARD / "device.json")
        part = profile["partitions"]["tunning"]
        self.assertEqual(part["num_sectors"], 3072)
        self.assertEqual(profile["device_write_operations"], [])
        self.assertIn(f"TUNNING_START={part['start_sector']}\n", render_profile(profile))
        source = (BOARD / "runtime/diamond-firmware.sh").read_text()
        self.assertIn('tunning) start=$TUNNING_START; sectors=$TUNNING_SECTORS;;', source)

    def test_invalid_geometry_is_rejected_before_rendering(self):
        for key, value in (("disk_sectors", "$(reboot)"), ("gpt_prefix_sectors", 131073),
                           ("gpt_prefix_sha256", "z" * 64)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                profile = deepcopy(self.profile)
                profile[key] = value
                render_profile(profile)
        for start, size in ((0, 20), (15269887, 2), (40, 512 * 1024 + 1)):
            with self.subTest(start=start, size=size), self.assertRaises(ValueError):
                profile = deepcopy(self.profile)
                profile["partitions"]["modem"] = {"start_sector": start, "num_sectors": size}
                render_profile(profile)

    @unittest.skipUnless(os.environ.get("ALCATEL_TEST_CAPTURE"), "set ALCATEL_TEST_CAPTURE for measured GPT test")
    def test_actual_capture_revalidated(self):
        profile = profile_for_capture(Path(os.environ["ALCATEL_TEST_CAPTURE"]))
        self.assertEqual(profile["mount_policy"]["persist"], "ext4:ro,noload,nodev,nosuid,noexec")
        self.assertEqual(profile["mount_policy"]["tctpersist"], "ext4:ro,noload,nodev,nosuid,noexec")
        self.assertEqual(profile["device_write_operations"], [])
        self.assertEqual(set(profile["partitions"]), set(NAMES))
        self.assertIn("SCHEMA=diamond.pixi7.oem-firmware.v1\n", render_profile(profile))


class MachineReadableProfile(unittest.TestCase):
    def test_model_validation_preserves_exit_status_and_silences_success_banner(self):
        source = (BOARD / "runtime/diamond-firmware.sh").read_text()
        line = next(line.strip() for line in source.splitlines() if "/sbin/diamond-target layout-check" in line)
        # Run the exact shell line with an innocuous shim for BusyBox, then
        # simulate a machine-readable result. Never open a real device.
        with tempfile.TemporaryDirectory() as td:
            shim = Path(td) / "bb"
            shim.write_text('#!/bin/sh\nprintf "Validated board and GPT\\n"\nexit "${RESULT:-0}"\n')
            shim.chmod(0o755)
            command = 'set -e\nfail() { exit 1; }\nBB="$1"\n' + line + '\nprintf "%s\\n" "/dev/example"\n'
            for rc in (0, 1):
                result = subprocess.run(["sh", "-c", command, "test", str(shim)],
                                        env=dict(os.environ, RESULT=str(rc)), capture_output=True, text=True)
                self.assertEqual(result.returncode, rc)
                self.assertEqual(result.stdout, "/dev/example\n" if rc == 0 else "")


class FirmwareView(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.run = self.root / "run"
        (self.run / "modem/image").mkdir(parents=True)
        (self.run / "persist").mkdir()
        self.firmware_path = self.root / "firmware-path"
        self.firmware_path.touch()
        shim = self.root / "busybox"
        shim.write_text('#!/bin/sh\nexec "$@"\n')
        shim.chmod(0o755)
        source = (BOARD / "runtime/diamond-firmware.sh").read_text()
        # Execute the production functions, but not the hardware entry point.
        source = source.split('\ncase "${1:-start}" in', 1)[0]
        source = source.replace("/sys/module/firmware_class/parameters/path", str(self.firmware_path))
        source += f'\nBB={shlex.quote(str(shim))}\nRUN={shlex.quote(str(self.run))}\nFILES=$RUN/files\nSTATUS=$RUN/status\ninstall_firmware_view\n'
        self.script = self.root / "view-test.sh"
        self.script.write_text(source)
        for name in ("wcnss.mdt", "wcnss.b00", "modem.mdt", "modem.b00", "mba.mbn"):
            (self.run / "modem/image" / name).write_bytes(b"fixture content\n")

    def execute(self):
        return subprocess.run(["sh", str(self.script)], capture_output=True, text=True, timeout=10)

    def test_view_uses_same_device_calibration_and_preserves_source(self):
        nv = self.run / "persist/WCNSS_qcom_wlan_nv.bin"
        nv.write_bytes(b"\x00" * 29816)
        before = {p: p.read_bytes() for p in self.run.rglob("*") if p.is_file()}
        result = self.execute()
        self.assertEqual(result.returncode, 0, result.stderr)
        target = self.run / "files/wlan/prima/WCNSS_qcom_wlan_nv.bin"
        self.assertEqual(target.resolve(), nv)
        self.assertEqual(self.firmware_path.read_text().strip(), str(self.run / "files"))
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)
        self.assertEqual(self.execute().returncode, 0, "view preparation must be idempotent")

    def test_missing_nv_is_explicit_and_never_substituted(self):
        result = self.execute()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("matching WCNSS_qcom_wlan_nv.bin is absent", (self.run / "status").read_text())
        self.assertFalse((self.run / "files/wlan/prima/WCNSS_qcom_wlan_nv.bin").exists())

    def test_conflicting_firmware_is_refused(self):
        (self.run / "modem/wcnss.mdt").write_bytes(b"different firmware")
        result = self.execute()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("conflicting OEM firmware", result.stderr)

    def test_calibration_link_outside_oem_mount_is_refused(self):
        private = self.root / "private"
        private.mkdir()
        (private / "WCNSS_qcom_wlan_nv.bin").write_bytes(b"outside OEM mount")
        (self.run / "persist/wlan").mkdir()
        (self.run / "persist/wlan/prima").symlink_to(private)
        result = self.execute()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("NV format bounds", result.stderr)
        self.assertFalse((self.run / "files/wlan/prima/WCNSS_qcom_wlan_nv.bin").exists())

    def test_truncated_and_oversized_nv_are_refused(self):
        for content in (b"abcd", b"0" * 50, b"0" * 65537):
            with self.subTest(size=len(content)):
                (self.run / "persist/WCNSS_qcom_wlan_nv.bin").write_bytes(content)
                result = self.execute()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Wi-Fi calibration rejected", result.stderr)
                self.assertFalse((self.run / "files/wlan/prima/WCNSS_qcom_wlan_nv.bin").exists())
                self.assertTrue((self.run / "files/modem.mdt").exists())

    def test_invalid_50_byte_candidate_does_not_mask_complete_same_device_table(self):
        first = self.run / "persist/WCNSS_qcom_wlan_nv.bin"
        first.write_bytes(b"x" * 50)
        second = self.run / "modem/image/wlan/prima/WCNSS_qcom_wlan_nv.bin"
        second.parent.mkdir(parents=True)
        second.write_bytes(b"\x00" * 29816)
        result = self.execute()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("50 bytes; expected 29816", result.stderr)
        self.assertEqual((self.run / "files/wlan/prima/WCNSS_qcom_wlan_nv.bin").resolve(), second)
        self.assertEqual(first.read_bytes(), b"x" * 50)


class FactoryWifiAddress(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.run = self.root / "run"
        self.address = self.run / "tctpersist/data/param/macaddr"
        self.address.parent.mkdir(parents=True)
        shim = self.root / "busybox"
        shim.write_text('#!/bin/sh\nexec "$@"\n')
        shim.chmod(0o755)
        source = (BOARD / "runtime/diamond-firmware.sh").read_text().split('\ncase "${1:-start}" in', 1)[0]
        source += f'\nBB={shlex.quote(str(shim))}\nRUN={shlex.quote(str(self.run))}\nfactory_wifi_address\n'
        self.script = self.root / "address-test.sh"
        self.script.write_text(source)

    def execute(self):
        return subprocess.run(["sh", str(self.script)], capture_output=True, text=True, timeout=10)

    def test_same_device_factory_value_is_read_without_modification(self):
        self.address.write_text("00:12:34:56:78:90\n")
        self.address.chmod(0o444)
        before = self.address.read_bytes()
        result = self.execute()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, before.decode())
        self.assertEqual(self.address.read_bytes(), before)
        self.assertEqual(self.address.stat().st_mode & 0o777, 0o444)

    def test_missing_empty_and_excessive_factory_files_are_rejected(self):
        self.assertNotEqual(self.execute().returncode, 0)
        for value in ("", "0" * 65):
            with self.subTest(bytes=len(value)):
                self.address.write_text(value)
                self.assertNotEqual(self.execute().returncode, 0)
                self.assertEqual(self.address.read_text(), value)

    def test_factory_file_and_parent_links_cannot_escape_measured_mount(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "macaddr").write_text("00:12:34:56:78:90\n")
        self.address.symlink_to(outside / "macaddr")
        self.assertNotEqual(self.execute().returncode, 0)
        self.address.unlink()
        self.address.parent.rmdir()
        self.address.parent.symlink_to(outside)
        result = self.execute()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("leaves the measured filesystem", result.stderr)
        self.assertEqual((outside / "macaddr").read_text(), "00:12:34:56:78:90\n")


class RemoteprocDiscovery(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.devices = self.root / "remoteproc"
        self.devices.mkdir()
        self.status = self.root / "status"
        self.timeout_calls = self.root / "timeout-calls"
        shim = self.root / "busybox"
        busybox = os.environ.get("ALCATEL_TEST_BUSYBOX")
        qemu = os.environ.get("ALCATEL_TEST_QEMU")
        command = ([qemu] if qemu else []) + [busybox] if busybox else []
        shim.write_text(
            '#!/bin/sh\n'
            # A regular file cannot implement the kernel state transition.
            # Model only that acknowledgement; the production shell still
            # performs discovery, timeout invocation and the actual write.
            'if [ "$1" = cat ] && [ "$#" = 2 ]; then\n'
            '  case "$2" in */state)\n'
            '    if [ "$(/bin/cat "$2")" = start ]; then printf "running\\n"; exit 0; fi;;\n'
            '  esac\n'
            'fi\n'
            'if [ "$1" = timeout ]; then\n'
            f'  printf "%s\\n" "$@" >> {shlex.quote(str(self.timeout_calls))}\n'
            # Match the captured 1.31 syntax even on hosts with GNU timeout.
            '  for arg in "$@"; do [ "$arg" != -k ] || { echo "timeout: unrecognized option: k" >&2; exit 2; }; done\n'
            'fi\n'
            + 'exec ' + (shlex.join(command) + ' ' if command else '') + '"$@"\n')
        shim.chmod(0o755)
        source = (BOARD / "runtime/diamond-firmware.sh").read_text()
        source = source.split('\ncase "${1:-start}" in', 1)[0]
        source = source.replace("/sys/class/remoteproc", str(self.devices))
        self.runtime = self.root / "app-runtime"
        self.firmware_files = self.root / "firmware/files"
        self.firmware_files.mkdir(parents=True)
        source = source.replace("/opt/diamond/runtime", str(self.runtime))
        source = source.replace("RUN=/run/diamond-firmware", "RUN=" + shlex.quote(str(self.firmware_files.parent)))
        self.system = self.root / "system"
        self.system.mkdir()
        self.storage_kind = self.root / "storage-kind"
        self.storage_kind.write_text("emmc\n")
        self.vote_param = self.root / "hold-boot-votes"
        self.legacy_param = self.root / "legacy-nv-header"
        source = source.replace("/sys/module/wcnss_ctrl/parameters/diamond_legacy_nv_header", str(self.legacy_param))
        source = source.replace("/run/diamond-data/system", str(self.system))
        source = source.replace("/run/diamond-storage-kind", str(self.storage_kind))
        source = source.replace("/sys/module/qcom_wcnss_pil/parameters/diamond_hold_boot_votes", str(self.vote_param))
        source += f'\nBB={shlex.quote(str(shim))}\nSTATUS={shlex.quote(str(self.status))}\n"$2" "$1"\n'
        self.script = self.root / "discovery-test.sh"
        self.script.write_text(source)

    def device(self, index, compatible):
        path = self.devices / f"remoteproc{index}"
        (path / "device/of_node").mkdir(parents=True)
        (path / "name").write_text("fixture remote processor\n")
        (path / "device/of_node/compatible").write_bytes(compatible)
        (path / "state").write_text("offline\n")
        (path / "recovery").write_text("enabled\n")
        (path / "firmware").write_text("wcnss.mdt\n" if b"pronto" in compatible else "mba.mbn\n")
        return path

    def execute(self, family="modem", operation="remoteproc_path"):
        return subprocess.run(["sh", str(self.script), family, operation], capture_output=True, text=True, timeout=10)

    def test_exact_modem_pil_compatible_and_wifi_are_discovered_separately(self):
        modem = self.device(0, b"qcom,msm8916-mss-pil\0")
        wifi = self.device(1, b"qcom,pronto-v2-pil\0qcom,pronto\0")
        for family, expected in (("modem", modem), ("wifi", wifi)):
            result = self.execute(family)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), str(expected))

    def test_old_missing_suffix_and_partial_names_do_not_match(self):
        self.device(0, b"qcom,msm8916-mss\0")
        self.device(1, b"other-qcom,msm8916-mss-pil\0")
        self.device(2, b"qcom,msm8916-mss-pil-extra\0")
        self.assertNotEqual(self.execute().returncode, 0)

    def test_ambiguous_modem_devices_are_rejected(self):
        self.device(0, b"qcom,msm8916-mss-pil\0")
        self.device(1, b"qcom,msm8916-mss-pil\0")
        result = self.execute()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ambiguous modem", result.stderr)

    def test_start_reaches_both_processors_with_captured_busybox_timeout_syntax(self):
        wifi = self.device(0, b"qcom,pronto-v2-pil\0qcom,pronto\0")
        modem = self.device(1, b"qcom,msm8916-mss-pil\0")
        for family, path, other in (("wifi", wifi, modem), ("modem", modem, wifi)):
            with self.subTest(family=family):
                (path / "state").write_text("offline\n")
                (other / "state").write_text("offline\n")
                other_recovery = (other / "recovery").read_text()
                result = self.execute(family, "start_remoteproc")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((path / "state").read_text(), "start\n")
                self.assertEqual((other / "state").read_text(), "offline\n")
                self.assertIn(f"{family} remoteproc running", self.status.read_text())
                self.assertEqual((path / "recovery").read_text(), "disabled\n")
                # Never change the other remote processor's recovery policy.
                self.assertEqual((other / "recovery").read_text(), other_recovery)
        calls = self.timeout_calls.read_text().splitlines()
        self.assertEqual(calls.count("timeout"), 2)
        self.assertEqual(calls.count("KILL"), 2)
        self.assertEqual(calls.count("30"), 2)
        self.assertNotIn("-k", calls)

    def test_running_processor_is_not_restarted_and_crashed_processor_is_reported(self):
        modem = self.device(1, b"qcom,msm8916-mss-pil\0")
        for state, code in (("running", 0), ("crashed", 1)):
            with self.subTest(state=state):
                (modem / "state").write_text(state + "\n")
                result = self.execute("modem", "start_remoteproc")
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual((modem / "state").read_text(), state + "\n")
                self.assertFalse(self.timeout_calls.exists())

    def test_wifi_crash_remains_visible_and_missing_recovery_prevents_start(self):
        wifi = self.device(1, b"qcom,pronto-v2-pil\0qcom,pronto\0")
        (wifi / "state").write_text("crashed\n")
        result = self.execute("wifi", "start_remoteproc")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((wifi / "recovery").read_text(), "disabled\n")
        self.assertEqual((wifi / "state").read_text(), "crashed\n")
        self.assertFalse(self.timeout_calls.exists())
        (wifi / "state").write_text("offline\n")
        (wifi / "recovery").unlink()
        result = self.execute("wifi", "start_remoteproc")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((wifi / "state").read_text(), "offline\n")
        self.assertFalse(self.timeout_calls.exists())

    def private_marker(self, name):
        path = self.system / name
        path.write_bytes(b"")
        path.chmod(0o600)
        return path

    def test_boot_vote_experiment_requires_explicit_control_only_opt_in(self):
        wifi = self.device(1, b"qcom,pronto-v2-pil\0qcom,pronto\0")
        self.vote_param.write_text("Y\n")
        self.assertEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        self.assertEqual(self.vote_param.read_text(), "N\n")
        (wifi / "state").write_text("offline\n")
        self.private_marker("wifi-hold-boot-votes")
        self.assertNotEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        self.assertEqual((wifi / "state").read_text(), "offline\n")
        self.private_marker("wifi-control-only")
        result = self.execute("wifi", "start_remoteproc")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.vote_param.read_text(), "Y\n")
        self.assertIn("enabled for 90 seconds; control-only", self.status.read_text())

    def test_boot_vote_experiment_refuses_malformed_markers_and_unmatched_kernel(self):
        wifi = self.device(1, b"qcom,pronto-v2-pil\0qcom,pronto\0")
        hold = self.private_marker("wifi-hold-boot-votes")
        control = self.private_marker("wifi-control-only")
        self.assertNotEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        self.vote_param.write_text("N\n")
        for marker, bad_mode in ((hold, 0o644), (control, 0o644)):
            marker.chmod(bad_mode)
            self.assertNotEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
            marker.chmod(0o600)
        control.write_text("not empty")
        self.assertNotEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        self.assertEqual((wifi / "state").read_text(), "offline\n")
        self.assertEqual(self.vote_param.read_text(), "N\n")
        self.assertFalse(self.timeout_calls.exists())

    def test_boot_vote_experiment_never_changes_modem(self):
        modem = self.device(0, b"qcom,msm8916-mss-pil\0")
        self.private_marker("wifi-hold-boot-votes")
        self.private_marker("wifi-control-only")
        self.vote_param.write_text("N\n")
        self.assertEqual(self.execute("modem", "start_remoteproc").returncode, 0)
        self.assertEqual(self.vote_param.read_text(), "N\n")

    def test_legacy_nv_is_opt_in_and_can_run_control_only_or_normal(self):
        wifi = self.device(1, b"qcom,pronto-v2-pil\0qcom,pronto\0")
        self.legacy_param.write_text("Y\n")
        self.assertEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        self.assertEqual(self.legacy_param.read_text(), "N\n")
        self.private_marker("wifi-legacy-nv-header")
        for control in (False, True):
            with self.subTest(control=control):
                (wifi / "state").write_text("offline\n")
                if control:
                    self.private_marker("wifi-control-only")
                result = self.execute("wifi", "start_remoteproc")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.legacy_param.read_text(), "Y\n")
                self.assertIn("legacy NV control framing experiment enabled", self.status.read_text())

    def test_legacy_nv_refuses_malformed_markers_conflicts_and_missing_kernel(self):
        wifi = self.device(1, b"qcom,pronto-v2-pil\0qcom,pronto\0")
        marker = self.private_marker("wifi-legacy-nv-header")
        self.assertNotEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        self.legacy_param.write_text("N\n")
        marker.chmod(0o644)
        self.assertNotEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        marker.chmod(0o600)
        marker.write_text("not empty")
        self.assertNotEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        marker.write_bytes(b"")
        self.storage_kind.write_text("tmpfs\n")
        self.assertNotEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        self.storage_kind.write_text("emmc\n")
        self.private_marker("wifi-hold-boot-votes")
        self.assertNotEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        self.assertEqual(self.legacy_param.read_text(), "N\n")
        self.assertEqual((wifi / "state").read_text(), "offline\n")
        self.assertFalse(self.timeout_calls.exists())

    def test_legacy_nv_marker_never_changes_modem(self):
        self.device(0, b"qcom,msm8916-mss-pil\0")
        self.private_marker("wifi-legacy-nv-header")
        self.legacy_param.write_text("N\n")
        self.assertEqual(self.execute("modem", "start_remoteproc").returncode, 0)
        self.assertEqual(self.legacy_param.read_text(), "N\n")

    def upstream_fixture(self):
        source = self.runtime / "usr/lib/firmware/qcom/apq8016/wcnss.mbn"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"\x7fELF\x01\x01" + b"fixture" * 20)
        receipt = self.runtime / "opt/diamond/wcnss-firmware.sha256"
        receipt.parent.mkdir(parents=True)
        receipt.write_text(hashlib.sha256(source.read_bytes()).hexdigest() + "\n")
        nv = self.firmware_files / "wlan/prima/WCNSS_qcom_wlan_nv.bin"
        nv.parent.mkdir(parents=True)
        nv.write_bytes(b"n" * 29816)
        return source, receipt, nv

    @unittest.skipUnless(os.geteuid() == 0, "root-owned marker fixture")
    def test_upstream_wcnss_selection_and_preserved_nv_and_modem(self):
        wifi = self.device(1, b"qcom,pronto-v2-pil\0qcom,pronto\0")
        modem = self.device(0, b"qcom,msm8916-mss-pil\0")
        source, receipt, nv = self.upstream_fixture()
        original_nv = nv.read_bytes()
        self.private_marker("wifi-upstream-firmware")
        self.legacy_param.write_text("Y\n")
        result = self.execute("wifi", "start_remoteproc")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((wifi / "firmware").read_text(), "diamond-wcnss-apq8016.mbn\n")
        self.assertEqual((self.firmware_files / "diamond-wcnss-apq8016.mbn").resolve(), source)
        self.assertEqual(nv.read_bytes(), original_nv)
        self.assertEqual((modem / "firmware").read_text(), "mba.mbn\n")
        self.assertEqual((modem / "state").read_text(), "offline\n")
        self.assertEqual(self.legacy_param.read_text(), "N\n")
        self.assertIn("normal PAS authentication and OEM NV retained", self.status.read_text())

    @unittest.skipUnless(os.geteuid() == 0, "root-owned marker fixture")
    def test_upstream_refuses_missing_corrupt_conflicting_or_nonprivate_inputs(self):
        wifi = self.device(1, b"qcom,pronto-v2-pil\0qcom,pronto\0")
        marker = self.private_marker("wifi-upstream-firmware")
        self.assertNotEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        source, receipt, nv = self.upstream_fixture()
        original = receipt.read_text()
        receipt.write_text("a" * 64 + "\n")
        self.assertNotEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        receipt.write_text(original)
        marker.chmod(0o644)
        self.assertNotEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        marker.chmod(0o600)
        conflict = self.private_marker("wifi-oem-firmware")
        self.legacy_param.write_text("N\n")
        self.assertNotEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        conflict.unlink()
        nv.write_bytes(b"invalid")
        self.assertNotEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        self.assertEqual((wifi / "state").read_text(), "offline\n")
        self.assertEqual((wifi / "firmware").read_text(), "wcnss.mdt\n")
        self.assertFalse(self.timeout_calls.exists())

    def test_packaged_upstream_requires_explicit_opt_in(self):
        wifi = self.device(1, b"qcom,pronto-v2-pil\0qcom,pronto\0")
        self.upstream_fixture()
        self.private_marker("wifi-legacy-nv-header")
        self.legacy_param.write_text("N\n")
        result = self.execute("wifi", "start_remoteproc")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((wifi / "firmware").read_text(), "wcnss.mdt\n")
        self.assertEqual(self.legacy_param.read_text(), "Y\n")
        self.assertIn("WCNSS profile: OEM signed firmware (default)", self.status.read_text())

    @unittest.skipUnless(os.geteuid() == 0, "root-owned marker fixture")
    def test_explicit_oem_profile_preserves_legacy_diagnostics(self):
        wifi = self.device(1, b"qcom,pronto-v2-pil\0qcom,pronto\0")
        self.upstream_fixture()
        self.private_marker("wifi-oem-firmware")
        self.private_marker("wifi-legacy-nv-header")
        self.legacy_param.write_text("N\n")
        result = self.execute("wifi", "start_remoteproc")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((wifi / "firmware").read_text(), "wcnss.mdt\n")
        self.assertEqual(self.legacy_param.read_text(), "Y\n")

    def test_incomplete_packaged_upstream_does_not_silently_fallback(self):
        wifi = self.device(1, b"qcom,pronto-v2-pil\0qcom,pronto\0")
        image, receipt, nv = self.upstream_fixture()
        receipt.unlink()
        self.private_marker("wifi-upstream-firmware")
        self.assertNotEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        self.assertEqual((wifi / "state").read_text(), "offline\n")
        self.assertIn("image/receipt absent", self.status.read_text())

    def test_unused_incomplete_upstream_package_does_not_block_oem(self):
        wifi = self.device(1, b"qcom,pronto-v2-pil\0qcom,pronto\0")
        _, receipt, _ = self.upstream_fixture()
        receipt.unlink()
        result = self.execute("wifi", "start_remoteproc")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((wifi / "firmware").read_text(), "wcnss.mdt\n")

    def test_upstream_marker_absent_leaves_oem_firmware_selected(self):
        wifi = self.device(1, b"qcom,pronto-v2-pil\0qcom,pronto\0")
        self.assertEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        self.assertEqual((wifi / "firmware").read_text(), "wcnss.mdt\n")

    def test_wifi_isolation_omits_modem_without_changing_wifi(self):
        modem = self.device(0, b"qcom,msm8916-mss-pil\0")
        wifi = self.device(1, b"qcom,pronto-v2-pil\0qcom,pronto\0")
        marker = self.private_marker("wifi-isolate-modem")
        result = self.execute("modem", "start_remoteproc")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("modem startup deliberately omitted", self.status.read_text())
        self.assertEqual((modem / "state").read_text(), "offline\n")
        self.assertEqual((modem / "recovery").read_text(), "enabled\n")
        self.assertFalse(self.timeout_calls.exists())
        self.assertEqual(self.execute("wifi", "start_remoteproc").returncode, 0)
        self.assertEqual((wifi / "state").read_text(), "start\n")
        marker.unlink()
        self.assertEqual(self.execute("modem", "start_remoteproc").returncode, 0)

    def test_wifi_isolation_refuses_malformed_marker(self):
        modem = self.device(0, b"qcom,msm8916-mss-pil\0")
        marker = self.private_marker("wifi-isolate-modem")
        for mode, payload, kind in ((0o644, b"", "emmc"), (0o600, b"x", "emmc"),
                                    (0o600, b"", "tmpfs")):
            with self.subTest(mode=mode, payload=payload, kind=kind):
                marker.write_bytes(payload)
                marker.chmod(mode)
                self.storage_kind.write_text(kind+"\n")
                self.assertNotEqual(self.execute("modem", "start_remoteproc").returncode, 0)
                self.assertIn("Invalid Wi-Fi isolation marker", self.status.read_text())
                self.assertEqual((modem / "state").read_text(), "offline\n")
                self.assertEqual((modem / "recovery").read_text(), "enabled\n")
                self.assertFalse(self.timeout_calls.exists())
        marker.unlink()
        marker.symlink_to(self.root / "missing")
        self.assertNotEqual(self.execute("modem", "start_remoteproc").returncode, 0)
        self.assertFalse(self.timeout_calls.exists())

    def test_missing_modem_recovery_control_prevents_start(self):
        modem = self.device(1, b"qcom,msm8916-mss-pil\0")
        (modem / "recovery").unlink()
        result = self.execute("modem", "start_remoteproc")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("recovery control is unavailable", self.status.read_text())
        self.assertEqual((modem / "state").read_text(), "offline\n")
        self.assertFalse(self.timeout_calls.exists())

    @unittest.skipUnless(os.environ.get("ALCATEL_TEST_MAINLINE_DTB"), "set ALCATEL_TEST_MAINLINE_DTB for actual compiled DT")
    def test_actual_compiled_board_modem_is_discovered(self):
        sys.path.insert(0, str(BOARD / "mainline"))
        from captured import parse_fdt
        nodes = parse_fdt(Path(os.environ["ALCATEL_TEST_MAINLINE_DTB"]).read_bytes())
        compatible = nodes["/soc@0/remoteproc@4080000"]["compatible"]
        self.assertIn(b"qcom,msm8916-mss-pil", compatible.split(b"\0"))
        expected = self.device(0, compatible)
        result = self.execute()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(expected))


if __name__ == "__main__":
    unittest.main()
