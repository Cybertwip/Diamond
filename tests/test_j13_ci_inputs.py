# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Check only the inputs shipped to the J13 ARM32 job, without local backups."""
import hashlib
import json
from pathlib import Path
import runpy
import tempfile
import unittest
import zipfile


BOARD = Path(__file__).resolve().parents[1] / "device/joinet-j13"
ARCHIVE = BOARD / "kernel/stock-inputs.zip"
CI = runpy.run_path(str(BOARD / "ci-inputs.py"))


class J13RunnerInputs(unittest.TestCase):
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

    def test_reject_unrelated_files_and_modified_payloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "inputs.zip"
            stock = Path(tmp) / "stock"
            with zipfile.ZipFile(path, "w") as output:
                for name, _ in CI["inputs"]():
                    output.writestr(name, b"incorrect")
            with self.assertRaisesRegex(ValueError, "differs from the pinned"):
                CI["restore"](path, stock)
            with zipfile.ZipFile(path, "a") as output:
                output.writestr("capture.json", b"extra")
            with self.assertRaisesRegex(ValueError, "exactly the pinned"):
                CI["restore"](path, stock)
