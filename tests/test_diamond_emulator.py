# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Host-side checks. Set DIAMOND_EMULATOR_TEST_BITS=32 or 64 to boot QEMU too."""
import argparse
import hashlib
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
VIRT = ROOT / "device/diamond-virtual"
SAMSUNG = ROOT / "device/samsung"
saved_path = sys.path[:]
try:
    sys.path.insert(0, str(VIRT))
    emulator = runpy.run_path(str(VIRT / "run.py"))
finally:
    sys.path[:] = saved_path
GALAXY = emulator["GALAXY"]


class EmulatorTests(unittest.TestCase):
    def test_profile_variants(self):
        self.assertEqual({p["device"] for p in GALAXY.values()}, {"a06", "a06x", "a15", "a15x", "a55x"})
        models = set()
        for name, profile in GALAXY.items():
            self.assertFalse(models.intersection(profile["models"]))
            models.update(profile["models"])
            w, h = emulator["dimensions"](name, False)
            native = emulator["dimensions"](name, True)
            self.assertEqual(native, tuple(reversed(profile["panel"])))
            self.assertEqual(w * native[1], h * native[0])
            self.assertIn(name, (ROOT / "Makefile").read_text())

    def test_device_guard(self):
        for name, profile in GALAXY.items():
            def accepts(text):
                command = ["awk", "-v", "device=" + profile["device"], "-v",
                           "models=" + " ".join(profile["models"]), "-f", SAMSUNG / "identify.awk"]
                return subprocess.run(command, input=text, text=True, check=False).returncode == 0

            with self.subTest(name=name):
                self.assertFalse(accepts("androidboot.hardware=mtk"))
                device = "androidboot.product.device=" + profile["device"]
                self.assertTrue(accepts(device))
                self.assertFalse(accepts(device + " androidboot.product.model=SM-A000X"))
                for other, p in GALAXY.items():
                    for model in p["models"]:
                        self.assertEqual(accepts(f'androidboot.product.model = "{model}/DS"'), other == name)
                        self.assertEqual(accepts("androidboot.bootloader=" + model[3:] + "XXU1"), other == name)
                    self.assertEqual(accepts("androidboot.product.device=" + p["device"]), other == name)

    def test_explicit_architecture_and_inputs(self):
        for arguments in (["galaxy-a06-4g", "ARCHITECTURE=32"], ["--battery", "101"],
                          ["--diagnostic"], ["galaxy-a15-5g", "--diagnostic", "--usb", "."]):
            with self.subTest(arguments=arguments):
                result = subprocess.run([ROOT / "emulate", *arguments], capture_output=True, text=True)
                self.assertEqual(result.returncode, 1)
                self.assertIn("Diamond Emulator:", result.stderr)

    def test_tv_profiles_reject_tablet_images(self):
        for model in ("vizio-m260va", "vizio-m260va-mx"):
            with self.subTest(model=model):
                result = subprocess.run([ROOT / "emulate", model, "--apps", "apps.img"],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 1)
                self.assertIn("native TV prototype", result.stderr)

    def test_virtual_devices(self):
        args = argparse.Namespace(board="diamond-virtual", rotation=0, smoke=True, offline=True,
                                  charging=True, battery=46)
        for bits, executable in [(32, "arm"), (64, "aarch64")]:
            cmd = emulator["qemu_args"](bits, Path("virtual"), 1024, 600, args)
            self.assertEqual(cmd[0], "qemu-system-" + executable)
            self.assertIn("virtio-mmio.force-legacy=false", cmd)
            self.assertIn("diamond.charging=1", cmd[cmd.index("-append") + 1])
            self.assertNotIn("-netdev", cmd)

    def test_disks(self):
        with tempfile.TemporaryDirectory() as d:
            directory = Path(d)
            regular = directory / "test,apps.img"
            regular.write_bytes(b"preserve")
            link = directory / "link"
            link.symlink_to(regular)
            for invalid in (link, directory, directory / "missing"):
                with self.assertRaises(ValueError):
                    emulator["disk"]("apps", invalid, readonly=True)
            opts = emulator["disk"]("apps", regular, readonly=True)[1]
            self.assertIn("test,,apps.img,readonly=on", opts)
            self.assertIn("snapshot=on", emulator["disk"]("sd", regular, snapshot=True)[1])
            emulator["ext4"](regular, 4)
            self.assertEqual(regular.read_bytes(), b"preserve")

    @unittest.skipUnless(os.environ.get("DIAMOND_EMULATOR_TEST_BITS"), "requires built emulator and QEMU")
    def test_virtual_storage_boot(self):
        # A small fixture exercises the filesystem contract while the actual
        # shared apps build runs separately. It contains no application code.
        bits = int(os.environ["DIAMOND_EMULATOR_TEST_BITS"])
        arch = emulator["ARCH"][bits]
        other = "arm64" if bits == 32 else "arm"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tree = root / "fixture"
            (tree / "etc").mkdir(parents=True)
            (tree / "opt/diamond/runtime").mkdir(parents=True)
            (tree / "opt/diamond/bin").mkdir()
            supervisor = tree / "opt/diamond/bin/diamond-app-supervisor"
            supervisor.write_text("#!/bin/sh\nexit 1\n")
            supervisor.chmod(0o755)
            media = root / "media"
            media.mkdir()
            (media / "sample.txt").write_text("unchanged")
            for marker in (other, arch):
                (tree / "etc/diamond-apps-board").write_text(f"diamond-tablet\n{marker}\n")
                apps = root / f"{marker}.img"
                emulator["ext4"](apps, 16, tree)
                before = hashlib.sha256(apps.read_bytes()).digest()
                result = subprocess.run([ROOT / "emulate", f"ARCHITECTURE={bits}", "--smoke",
                                         "--apps", apps, "--usb", media, "--battery", "67", "--charging"],
                                        capture_output=True, text=True, timeout=165)
                if marker != arch:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("wrong apps architecture", result.stderr)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(before, hashlib.sha256(apps.read_bytes()).digest())
            self.assertEqual(list(media.iterdir()), [media / "sample.txt"])


if __name__ == "__main__":
    unittest.main()
