"""J36 BOOTIMG boundary tests; no device or partition is opened."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

BOARD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BOARD))
import create_boot_image as boot


class BootImageBudget(unittest.TestCase):
    def test_reported_r22_overflow_is_rejected(self):
        # Reconstruct the kernel allocation from the user's exact slot budget.
        kernel = boot.BOOTIMG_LIMIT - boot.PAGE_SIZE - 1316352 - 1024
        self.assertEqual(boot.ramdisk_budget(kernel), 1316352)
        with self.assertRaisesRegex(ValueError, "1316352 bytes available"):
            boot.boot_layout(kernel, 1505220)

    def test_exact_budget_and_one_byte_over(self):
        for kernel in (1, 1536, 1537, 2048, 1024 * 1024, 8117760):
            budget = boot.ramdisk_budget(kernel)
            self.assertEqual(boot.boot_layout(kernel, budget)["boot_image_bytes"], boot.BOOTIMG_LIMIT)
            with self.assertRaises(ValueError):
                boot.boot_layout(kernel, budget + 1)

    def test_kernel_page_boundary_accounts_for_mtk_header(self):
        self.assertEqual(boot.ramdisk_budget(1536) - boot.ramdisk_budget(1537), boot.PAGE_SIZE)

    def test_empty_components_and_exhausted_kernel_are_rejected(self):
        for kernel in (0, -1, boot.BOOTIMG_LIMIT, boot.BOOTIMG_LIMIT - boot.PAGE_SIZE - 512):
            with self.assertRaises(ValueError):
                boot.ramdisk_budget(kernel)
        for ramdisk in (0, -1):
            with self.assertRaises(ValueError):
                boot.boot_layout(1024, ramdisk)

    def test_packer_headers_digest_and_report_match_final_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            kernel = bytes(range(256)) * 7
            ramdisk = b"compressed ramdisk fixture" * 97
            (root / "kernel").write_bytes(kernel)
            (root / "ramdisk").write_bytes(ramdisk)
            subprocess.run([sys.executable, str(BOARD / "create_boot_image.py"),
                            "--kernel", str(root / "kernel"), "--ramdisk", str(root / "ramdisk"),
                            "--output", str(root / "boot.img"), "--layout-report", str(root / "layout.json")],
                           check=True, capture_output=True)
            image = (root / "boot.img").read_bytes()
            report = json.loads((root / "layout.json").read_text())
            self.assertEqual(report, boot.boot_layout(len(kernel), len(ramdisk)))
            self.assertEqual(len(image), report["boot_image_bytes"])
            self.assertLessEqual(len(image), boot.BOOTIMG_LIMIT)
            self.assertEqual(image[:8], boot.ANDROID_MAGIC)
            kp = boot.mtk_header("KERNEL", len(kernel)) + kernel
            rp = boot.mtk_header("ROOTFS", len(ramdisk)) + ramdisk
            self.assertEqual(struct.unpack_from("<I", image, 8)[0], len(kp))
            self.assertEqual(struct.unpack_from("<I", image, 16)[0], len(rp))
            digest = hashlib.sha1()
            for payload in (kp, rp, b""):
                digest.update(payload)
                digest.update(struct.pack("<I", len(payload)))
            self.assertEqual(image[576:596], digest.digest())
            self.assertEqual(image[boot.PAGE_SIZE:boot.PAGE_SIZE + len(kp)], kp)
            ramdisk_offset = boot.PAGE_SIZE + report["kernel_padded_bytes"]
            self.assertEqual(image[ramdisk_offset:ramdisk_offset + len(rp)], rp)

    def test_budget_cli_rejects_impossible_kernel_before_output(self):
        with tempfile.TemporaryDirectory() as directory:
            kernel = Path(directory) / "kernel"
            with kernel.open("wb") as stream:
                stream.truncate(boot.BOOTIMG_LIMIT)
            result = subprocess.run([sys.executable, str(BOARD / "create_boot_image.py"),
                                     "--kernel", str(kernel), "--ramdisk-budget"], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("no ramdisk space", result.stderr)
            self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
