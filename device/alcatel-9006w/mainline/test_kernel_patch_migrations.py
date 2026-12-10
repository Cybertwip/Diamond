#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check the production Alcatel patch stack on clean and cached kernel files.

The full list comes from the production builder. Upstream files come from the
resolved kernel's HEAD; r22.3 inputs use frozen fixtures, independent of the
migration diffs being tested. No shared kernel checkout is changed.
"""
import ast
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("diamond_patch_migration_build", HERE / "build.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)
LEGACY = {
    "drm-arm32-dma-domain.patch": HERE / "tests/fixtures/drm-arm32-dma-domain-r22.3.patch",
    "kxtj9-iio.patch": HERE / "tests/fixtures/kxtj9-iio-r22.3.patch",
    "drm-takeover-backlight.patch": HERE / "tests/fixtures/drm-takeover-backlight-r22.3.1.patch",
}


@unittest.skipUnless(os.environ.get("ALCATEL_TEST_KERNEL_SOURCE"), "set ALCATEL_TEST_KERNEL_SOURCE")
class KernelPatchMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tree = ast.parse((HERE / "build.py").read_text())
        cls.patches = next(ast.literal_eval(node.value) for node in ast.walk(tree)
                           if isinstance(node, ast.Assign) and any(
                               isinstance(target, ast.Name) and target.id == "patch_inputs"
                               for target in node.targets))
        cls.paths = sorted({path for filename, _ in cls.patches
                            for path in re.findall(r"^\+\+\+ b/(.+)$", (HERE / filename).read_text(), re.M)})
        cls.original = {path: subprocess.check_output([
            "git", "-C", os.environ["ALCATEL_TEST_KERNEL_SOURCE"], "show", "HEAD:" + path])
            for path in cls.paths}

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for path, content in self.original.items():
            destination = self.root / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)

    def snapshot(self):
        return {path: (self.root / path).read_bytes() for path in self.paths}

    def preflight(self):
        for filename, description in self.patches:
            builder.install_kernel_patch(self.root, filename, description, preflight_only=True)

    def install(self):
        receipts = [builder.install_kernel_patch(self.root, filename, description)
                    for filename, description in self.patches]
        # Like compile_kernel(), report the complete final stack rather than
        # intermediate hashes when separate patches touch the same file.
        for receipt in receipts:
            for item in receipt["files"]:
                item["sha256"] = builder.file_hash(self.root / item["path"])
        return receipts

    def legacy(self, release="r22.3"):
        legacy = LEGACY if release == "r22.3" else {
            "drm-takeover-backlight.patch": LEGACY["drm-takeover-backlight.patch"]}
        for filename, _ in self.patches:
            patch = legacy.get(filename, HERE / filename)
            subprocess.run(["git", "-C", str(self.root), "apply", str(patch)], check=True,
                           capture_output=True)

    def test_complete_clean_stack_and_second_build_preflight_are_idempotent(self):
        before = self.snapshot()
        self.preflight()
        self.assertEqual(before, self.snapshot())
        receipt = self.install()
        installed = self.snapshot()
        self.preflight()
        self.assertEqual(installed, self.snapshot())
        self.assertEqual(receipt, self.install())
        self.assertEqual(installed, self.snapshot())

    def test_complete_r22_3_stack_migrates_once_and_second_build_reuses_it(self):
        self.legacy()
        before = self.snapshot()
        self.preflight()
        self.assertEqual(before, self.snapshot())
        receipt = self.install()
        installed = self.snapshot()
        self.assertNotEqual(before, installed)
        self.preflight()
        self.assertEqual(receipt, self.install())
        self.assertEqual(installed, self.snapshot())

    def test_complete_r22_3_1_stack_migrates_once_and_second_build_reuses_it(self):
        self.legacy("r22.3.1")
        before = self.snapshot()
        self.preflight()
        self.assertEqual(before, self.snapshot())
        receipt = self.install()
        installed = self.snapshot()
        self.assertNotEqual(before, installed)
        self.preflight()
        self.assertEqual(receipt, self.install())
        self.assertEqual(installed, self.snapshot())

    def test_takeover_conflict_is_preserved_before_any_stack_migration(self):
        self.legacy("r22.3.1")
        path = self.root / "drivers/gpu/drm/msm/disp/mdp5/mdp5_kms.c"
        text = path.read_text()
        original = "ret = diamond_pixi7_splash_guard(dev->dev);"
        self.assertEqual(text.count(original), 1)
        path.write_text(text.replace(original, "ret = 0; /* custom takeover */"))
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "preserved"):
            self.preflight()
        self.assertEqual(before, self.snapshot())

    def test_sensor_conflict_prevents_every_stack_migration_and_preserves_files(self):
        self.legacy()
        path = self.root / "drivers/iio/accel/kxcjk-1013.c"
        text = path.read_text()
        original = "ret != 0x05 && ret != 0x07 && ret != 0x08"
        self.assertEqual(text.count(original), 1)
        path.write_text(text.replace(original, "ret != 0x05 && ret != 0x07 && ret != 0x44"))
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "preserved"):
            self.preflight()
        self.assertEqual(before, self.snapshot())

    def test_gpu_conflict_prevents_every_stack_migration_and_preserves_files(self):
        self.legacy()
        path = self.root / "drivers/gpu/drm/msm/msm_iommu.c"
        text = path.read_text()
        original = "return group_dev == data ? 0 : -EBUSY;"
        self.assertEqual(text.count(original), 1)
        path.write_text(text.replace(original, "return 0; /* user changes */"))
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "preserved"):
            self.preflight()
        self.assertEqual(before, self.snapshot())

    def test_unrelated_local_edit_survives_the_complete_cached_stack_upgrade(self):
        self.legacy()
        path = self.root / "drivers/iio/accel/kxcjk-1013.c"
        suffix = b"\n/* unrelated local review note */\n"
        path.write_bytes(path.read_bytes() + suffix)
        self.preflight()
        self.install()
        self.assertTrue(path.read_bytes().endswith(suffix))
        installed = self.snapshot()
        self.preflight()
        self.install()
        self.assertEqual(installed, self.snapshot())


if __name__ == "__main__":
    unittest.main()
