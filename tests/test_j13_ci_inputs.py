# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Check only the inputs shipped to the J13 ARM32 job, without local backups."""
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import struct
import subprocess
import tarfile
import tempfile
import unittest
from unittest import mock
import zipfile


BOARD = Path(__file__).resolve().parents[1] / "device/joinet-j13"
ARCHIVE = BOARD / "kernel/stock-inputs.zip"
CI = runpy.run_path(str(BOARD / "ci-inputs.py"))


class J13RunnerInputs(unittest.TestCase):
    @unittest.skipUnless(shutil.which("clang") and shutil.which("ld.lld"), "ARM Clang and LLD required")
    def test_sgx_worker_from_bundled_inputs_without_staged_sdk(self):
        graphics = runpy.run_path(str(BOARD / "graphics.py"))
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            stock = stage / "stock"
            CI["restore"](ARCHIVE, stock)
            files = {}
            with mock.patch.dict(os.environ, J13_PVR="1", J13_PVR_CC="clang", J13_PVR_INCLUDE=""):
                graphics["add_to_boot"](files, stage, stock)
            worker, mode = files["opt/diamond/bin/pvr-render"]
            self.assertTrue(mode & 0o111)
            self.assertEqual(worker[16:20], b"\x03\x00\x28\x00")
            for name in ("EGL", "GLES"):
                self.assertIn(graphics[name].encode() + b"\0", worker)
            self.assertIn(b"libhardware.so\0", worker)
            self.assertIn(b"glEGLImageTargetRenderbufferStorageOES\0", worker)
            self.assertIn(b"glReadPixels\0", worker)
            self.assertIn(b"/sys/devices/platform/act_de.1/display/de/vsync_cnt\0", worker)
            self.assertIn(b"lseek\0", worker)
            self.assertIn(b"usleep\0", worker)
            self.assertNotIn("etc/pvr-properties", files)
            with tarfile.open(fileobj=io.BytesIO(files["etc/pvr-libs.tar.gz"][0]), mode="r:gz") as libs:
                self.assertIn("system/vendor/lib/hw/gralloc.ATM702X.so", libs.getnames())
                self.assertIn("system/lib/libhardware.so", libs.getnames())
                props = libs.getmember("etc/pvr-properties")
                self.assertEqual(props.mode, 0o444)
                header = struct.pack("<4I", 20, 0, 0x504F5250, 0xFC6ED0AB)
                self.assertEqual(libs.extractfile(props).read(), header.ljust(128 * 1024, b"\0"))
            self.assertIn(b"/data/pvrsrv\0", files["system/vendor/bin/pvrsrvctl"][0])
            self.assertEqual(files["data"], (b"", stat.S_IFDIR | 0o700))
            self.assertNotIn(b"libc.so.6\0", worker)
            with mock.patch.dict(os.environ, J13_PVR="0"):
                disabled = {}
                graphics["add_to_boot"](disabled, stage, stock)
                self.assertFalse(disabled)

    def test_make_uses_bundled_inputs_without_overwriting_a_capture(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "stage"
            command = ["make", "-s", "ARCHITECTURE=32", f"J13_STAGE={stage}",
                       f"J13_STOCK_ROOTS={stage}/stock"]
            def make(*args):
                return subprocess.check_output(command + list(args), cwd=BOARD.parents[1], text=True)

            plan = make("-n", "joinet-j13")
            self.assertIn("ci-inputs.py restore", plan)
            self.assertNotIn("build-apps.py", plan)
            self.assertNotIn("--apps ", plan)
            self.assertIn("joinet-j13/build-mainline.py", plan)
            kernel_plan = make("-n", "joinet-j13-kernel")
            self.assertIn("mainline/initramfs.cpio.gz", kernel_plan)
            self.assertNotIn("--stock", kernel_plan)
            self.assertNotIn("ci-inputs.py", kernel_plan)
            self.assertNotIn("joinet-j13/package.py", kernel_plan)
            legacy = make("-n", "joinet-j13-kernel", "J13_KERNEL_SOURCE=/bsp", "J13_KERNEL_CONFIG=/config")
            self.assertIn("joinet-j13/build-kernel.py", legacy)
            self.assertNotIn("build-mainline.py", legacy)
            with_apps = make("-n", "joinet-j13", "WITH_APPS=1")
            self.assertIn("build-apps.py", with_apps)
            self.assertIn(f"--apps {stage}/apps/diamond-apps.img", with_apps)
            self.assertIn("joinet-j13/package.py", plan)
            make("joinet-j13-inputs")
            make("joinet-j13-inputs")
            stock = stage / "bundled-stock"
            self.assertTrue((stock / "misc/boot.img").is_file())
            stock.rename(stage / "stock")
            plan = make("-n", "joinet-j13")
            self.assertNotIn("ci-inputs.py restore", plan)
            self.assertIn(f'--stock "{stage}/stock"', plan)
            self.assertNotIn("joinet-j13/package.py", make("-n", "joinet-j13", "J13_STOCK="))

    def test_restore_and_identify_pinned_arm32_kernel(self):
        profile = json.loads((BOARD / "device.json").read_text())
        boot = runpy.run_path(str(BOARD / "build-boot.py"))
        with tempfile.TemporaryDirectory() as tmp:
            stock = Path(tmp) / "stock"
            CI["restore"](ARCHIVE, stock)
            self.assertEqual({p.relative_to(stock).as_posix() for p in stock.rglob("*") if p.is_file()},
                             set(dict(CI["inputs"]())))
            _, kernel, _ = boot["unpack"]((stock / "misc/boot.img").read_bytes())
            self.assertEqual(hashlib.sha256(kernel).hexdigest(), profile["boot"]["stock_kernel_sha256"])
            self.assertTrue((stock / "system/vendor/bin/pvrsrvctl").is_file())
            self.assertTrue((stock / "misc/modules/kitkat/pvrsrvkm.ko").is_file())
            for name in ("misc/modules/kitkat/dc_owl.ko","misc/modules/udc.ko","misc/modules/g_android.ko"):
                self.assertTrue((stock / name).is_file(),name)

    def test_upgrade_previous_bundled_extraction(self):
        with tempfile.TemporaryDirectory() as tmp:
            stock=Path(tmp)/"stock"
            CI["restore"](ARCHIVE,stock)
            driver=stock/"misc/modules/udc.ko"
            expected=driver.read_bytes()
            driver.unlink()
            CI["restore"](ARCHIVE,stock)
            self.assertEqual(driver.read_bytes(),expected)
            driver.write_bytes(b"other")
            with self.assertRaisesRegex(ValueError,"Existing J13 input differs"):
                CI["restore"](ARCHIVE,stock)
            self.assertEqual(driver.read_bytes(),b"other")

    def test_reject_unrelated_files_and_modified_payloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "inputs.zip"
            stock = Path(tmp) / "stock"
            with zipfile.ZipFile(path, "w") as output:
                for name, _ in CI["inputs"]():
                    output.writestr(name, b"incorrect")
            with self.assertRaisesRegex(ValueError, "differs from the pinned"):
                CI["restore"](path, stock)
            self.assertFalse(stock.exists())
            with zipfile.ZipFile(path, "a") as output:
                output.writestr("capture.json", b"extra")
            with self.assertRaisesRegex(ValueError, "exactly the pinned"):
                CI["restore"](path, stock)
