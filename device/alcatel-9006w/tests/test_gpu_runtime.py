# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise GPU firmware packaging/boot exposure without touching hardware."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

BOARD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BOARD))
spec = importlib.util.spec_from_file_location("gpu_runtime_builder", BOARD / "board_drivers.py")
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


class FirmwareExposure(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="diamond-gpu-fixture-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "opt/diamond/drivers/usr/lib/firmware/qcom"
        self.source.mkdir(parents=True)
        (self.root / "run").mkdir()
        (self.root / "proc/device-tree").mkdir(parents=True)
        self.compatible = self.root / "proc/device-tree/compatible"
        self.compatible.write_bytes(b"alcatel,9006w\0qcom,msm8916\0")
        receipt = self.root / "opt/diamond/drivers/opt/diamond/gpu-firmware.json"
        receipt.parent.mkdir(parents=True)
        receipt.write_text("{}\n")
        for i, name in enumerate(runtime.GPU_FIRMWARE_FILES):
            (self.source / name).write_bytes(bytes([i + 1]) * 256)
        self.target = self.root / "lib/firmware/qcom"
        self.ready = self.root / "run/diamond-gpu-firmware-ready"
        commands = {name: shutil.which(name) for name in ("tr", "grep", "mkdir", "stat", "cmp", "cp", "chmod")}
        self.assertTrue(all(commands.values()))
        shim = self.root / "busybox-fixture"
        shim.write_text(f'''#!{sys.executable}
import os, sys
commands={commands!r}
applet=sys.argv[1]
if applet not in commands: raise SystemExit("unexpected applet: " + applet)
arm=os.environ.get("DIAMOND_TEST_ARM_BUSYBOX")
command=([os.environ["QEMU_ARM"], arm, applet] if arm else [commands[applet]]) + sys.argv[2:]
os.execv(command[0], command)
''')
        shim.chmod(0o755)
        script = (BOARD / "runtime/diamond-gpu-firmware.sh").read_text()
        script = script.replace("BB=/bin/busybox", "BB=" + str(shim))
        # Only redirect absolute filesystem roots. The shell control flow,
        # actual applet arguments and firmware bytes are the production code.
        for name in ("/opt/diamond/drivers", "/proc/device-tree/compatible", "/lib/firmware/qcom", "/run/diamond-gpu-firmware-ready"):
            script = script.replace(name, str(self.root) + name)
        # The source path suffix contains /lib/firmware too; it must remain
        # relative to ROOT rather than receive a second fixture prefix.
        script = script.replace("$ROOT/usr" + str(self.root) + "/lib/firmware/qcom", "$ROOT/usr/lib/firmware/qcom")
        self.script = self.root / "expose.sh"
        self.script.write_text(script)

    def run_helper(self):
        return subprocess.run(["sh", str(self.script)], text=True, capture_output=True)

    def test_matching_board_gets_only_two_identical_gpu_files_and_readiness(self):
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.ready.is_file())
        self.assertEqual(sorted(p.name for p in self.target.iterdir()), sorted(runtime.GPU_FIRMWARE_FILES))
        for name in runtime.GPU_FIRMWARE_FILES:
            self.assertEqual((self.target / name).read_bytes(), (self.source / name).read_bytes())
        self.assertEqual(self.run_helper().returncode, 0, "repeated setup must be idempotent")

    def test_other_board_cannot_publish_gpu_readiness(self):
        self.compatible.write_bytes(b"other,tablet\0qcom,msm8916\0")
        self.assertNotEqual(self.run_helper().returncode, 0)
        self.assertFalse(self.target.exists())
        self.assertFalse(self.ready.exists())

    def test_existing_different_firmware_is_preserved_without_false_readiness(self):
        self.target.mkdir(parents=True)
        path = self.target / runtime.GPU_FIRMWARE_FILES[0]
        path.write_bytes(b"pre-existing different content")
        self.assertNotEqual(self.run_helper().returncode, 0)
        self.assertEqual(path.read_bytes(), b"pre-existing different content")
        self.assertFalse(self.ready.exists())

    def test_missing_or_symlinked_source_never_publishes_readiness(self):
        path = self.source / runtime.GPU_FIRMWARE_FILES[0]
        path.unlink()
        self.assertNotEqual(self.run_helper().returncode, 0)
        path.symlink_to(runtime.GPU_FIRMWARE_FILES[1])
        self.assertNotEqual(self.run_helper().returncode, 0)
        self.assertFalse(self.ready.exists())


@unittest.skipUnless(shutil.which("dpkg-deb"), "requires Debian package extraction")
class FirmwarePackaging(unittest.TestCase):
    def test_only_command_processor_files_enter_runtime_and_provenance_is_retained(self):
        with tempfile.TemporaryDirectory(prefix="diamond-gpu-package-") as temporary:
            work = Path(temporary)
            package = work / "package"
            (package / "DEBIAN").mkdir(parents=True)
            (package / "DEBIAN/control").write_text(
                "Package: firmware-qcom-soc\nVersion: 0-fixture\nArchitecture: all\n"
                "Maintainer: Fixture <fixture@example.invalid>\nDescription: GPU packaging fixture\n")
            firmware = package / "usr/lib/firmware/qcom"
            firmware.mkdir(parents=True)
            for name in (*runtime.GPU_FIRMWARE_FILES, "unrelated-radio.mbn"):
                (firmware / name).write_bytes(name.encode() * 10)
            notice = package / "usr/share/doc/firmware-qcom-soc/copyright"
            notice.parent.mkdir(parents=True)
            notice.write_text("fixture notice\n")
            archive = work / "fixture.deb"
            subprocess.run(["dpkg-deb", "--build", str(package), str(archive)], check=True, stdout=subprocess.DEVNULL)
            root = work / "runtime"
            records = [{"package": "firmware-qcom-soc", "version": "0-fixture", "sha256": runtime.sha256(archive)}]
            with patch.object(runtime, "apt_download", return_value=([archive], records)) as download:
                report = runtime.prepare_gpu_firmware(root, work)
            download.assert_called_once_with(work / "apt-gpu-firmware", ("firmware-qcom-soc",), components=("main", "non-free-firmware"))
            installed = root / "usr/lib/firmware/qcom"
            self.assertEqual(sorted(p.name for p in installed.iterdir()), sorted(runtime.GPU_FIRMWARE_FILES))
            self.assertEqual(report["authenticated_packages"], records)
            for name in runtime.GPU_FIRMWARE_FILES:
                self.assertEqual(report["files"][name]["sha256"], runtime.sha256(installed / name))
            self.assertEqual((root / "opt/diamond/licenses/gpu-firmware/copyright").read_text(), "fixture notice\n")
            self.assertEqual(json.loads((root / "opt/diamond/gpu-firmware.json").read_text()), report)
            # Only the explicit production option adds the one APQ8016 image.
            self.assertFalse((installed / "apq8016").exists())
            apq = firmware / "apq8016"
            apq.mkdir()
            image = b"\x7fELF\x01\x01" + b"firmware fixture" * 20
            (apq / "wcnss.mbn").write_bytes(image)
            (apq / "modem.mbn").write_bytes(b"must not be packaged")
            (apq / "WCNSS_qcom_wlan_nv_sbc.bin").write_bytes(b"must not be packaged")
            subprocess.run(["dpkg-deb", "--build", str(package), str(archive)], check=True, stdout=subprocess.DEVNULL)
            records = [{"package": "firmware-qcom-soc", "version": "0-fixture", "sha256": runtime.sha256(archive)}]
            with patch.object(runtime, "apt_download", return_value=([archive], records)):
                runtime.prepare_gpu_firmware(root, work, include_wcnss=True)
            self.assertEqual(sorted(p.name for p in (installed / "apq8016").iterdir()), ["wcnss.mbn"])
            self.assertEqual((installed / "apq8016/wcnss.mbn").read_bytes(), image)
            self.assertEqual((root / "opt/diamond/wcnss-firmware.sha256").read_text().strip(), runtime.sha256(installed / "apq8016/wcnss.mbn"))
            wifi = json.loads((root / "opt/diamond/wcnss-firmware.json").read_text())
            self.assertEqual(wifi["authenticated_packages"], records)
            self.assertEqual(wifi["file"], "qcom/apq8016/wcnss.mbn")
            candidate = installed / "apq8016/wcnss.mbn"
            self.assertEqual(runtime.validated_wcnss_image(root), candidate)
            candidate.chmod(0o755)
            with self.assertRaises(RuntimeError):
                runtime.validated_wcnss_image(root)
            candidate.chmod(0o644)
            candidate.write_bytes(image + b"changed")
            with self.assertRaises(RuntimeError):
                runtime.validated_wcnss_image(root)
            candidate.write_bytes(image)
            (root / "opt/diamond/wcnss-firmware.sha256").unlink()
            with self.assertRaises(RuntimeError):
                runtime.validated_wcnss_image(root)



if __name__ == "__main__":
    unittest.main()
