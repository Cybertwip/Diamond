#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Execute the patched upstream MSM display/GPU handoff and failure cleanup.

Set ALCATEL_TEST_KERNEL_SOURCE to the resolved kernel tree. Only copies of its
three C files are patched. The actual C functions run against a host fixture of
the ARM mapping reference counts, DMA ops and IOMMU domain-ownership rules.
These tests do not open hardware or modify the source kernel checkout.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
PATCH = "drm-arm32-dma-domain.patch"
DRIVER = "drivers/gpu/drm/msm/msm_iommu.c"
KMS = "drivers/gpu/drm/msm/msm_kms.c"
ADRENO = "drivers/gpu/drm/msm/adreno/adreno_gpu.c"
SOURCES = (DRIVER, KMS, ADRENO)
LEGACY_PATCH = HERE / "tests/fixtures/drm-arm32-dma-domain-r22.3.patch"
spec = importlib.util.spec_from_file_location("diamond_drm_domain_build", HERE / "build.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def block(source: str, marker: str) -> str:
    start = source.index(marker)
    opening = source.index("{", start)
    depth = 1
    pos = opening + 1
    while depth:
        depth += (source[pos] == "{") - (source[pos] == "}")
        pos += 1
    return source[start:pos] + (";\n" if marker.startswith("struct msm_iommu {") else "\n")


def production_header(driver: str, kms: str, adreno: str) -> str:
    header = block(driver, "struct msm_iommu {")
    header += "#define to_msm_iommu(x) ((struct msm_iommu *)(x))\n"
    header += block(driver, "static void msm_iommu_detach(")
    header += block(driver, "static void msm_iommu_destroy(")
    header += "static const struct msm_mmu_funcs funcs = { msm_iommu_detach, msm_iommu_destroy };\n"
    if "static int msm_iommu_group_is_device(" in driver:
        begin = driver.rfind("#if IS_ENABLED(CONFIG_ARM_DMA_USE_IOMMU)", 0,
                             driver.index("static int msm_iommu_group_is_device("))
        end = driver.index("struct msm_mmu *msm_iommu_new(")
        header += driver[begin:end]
    header += block(driver, "struct msm_mmu *msm_iommu_new(")
    header += block(driver, "struct msm_mmu *msm_iommu_gpu_new(")
    header += block(driver, "struct iommu_domain_geometry *msm_iommu_get_geometry(")
    header += block(kms, "struct msm_gem_address_space *msm_kms_init_aspace(")
    header += block(adreno, "struct msm_gem_address_space *\nadreno_iommu_create_address_space(")
    return header


class PatchedDRMDomainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = os.environ.get("ALCATEL_TEST_KERNEL_SOURCE")
        cls.compiler = os.environ.get("CC") or shutil.which("cc")
        if not source or not cls.compiler:
            raise unittest.SkipTest("set ALCATEL_TEST_KERNEL_SOURCE and provide a native C compiler")
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name)
        # Use this exact checkout's upstream revision as the clean baseline.
        # The r22.3 patch is a frozen fixture, independent of the new migration.
        cls.original = {name: subprocess.check_output(
            ["git", "-C", source, "show", "HEAD:" + name], text=True)
            for name in SOURCES}
        for name, data in cls.original.items():
            destination = cls.root / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(data)
        legacy = cls.root / "legacy-source"
        for name, data in cls.original.items():
            destination = legacy / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(data)
        subprocess.run(["git", "-C", str(legacy), "apply", str(LEGACY_PATCH)], check=True)
        cls.legacy = {name: (legacy / name).read_text() for name in SOURCES}
        cls.legacy_executable = cls.compile_fixture("r22.3", cls.legacy, arm=True)
        cls.original_executable = cls.compile_fixture("original", cls.original, arm=True)
        before = {name: (cls.root / name).read_bytes() for name in SOURCES}
        builder.install_kernel_patch(cls.root, PATCH, "ARM32 DRM domain handoff", preflight_only=True)
        assert before == {name: (cls.root / name).read_bytes() for name in SOURCES}
        cls.receipt = builder.install_kernel_patch(cls.root, PATCH, "ARM32 DRM domain handoff")
        cls.patched = {name: (cls.root / name).read_text() for name in SOURCES}
        cls.arm_executable = cls.compile_fixture("arm", cls.patched, arm=True)
        cls.nonarm_executable = cls.compile_fixture("nonarm", cls.patched, arm=False)

    @classmethod
    def compile_fixture(cls, name, sources, *, arm):
        directory = cls.root / name
        directory.mkdir()
        (directory / "drm-domain-production.h").write_text(production_header(sources[DRIVER], sources[KMS], sources[ADRENO]))
        executable = directory / "check"
        subprocess.run([cls.compiler, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                        "-Wno-unused-function", "-Wno-unused-parameter", "-DCONFIG_ARM_DMA_USE_IOMMU=" + str(int(arm)),
                        "-I", str(directory), str(HERE / "tests/drm_arm32_dma_domain_harness.c"),
                        "-o", str(executable)], check=True, capture_output=True, text=True)
        return executable

    def run_case(self, name, executable=None):
        subprocess.run([str(executable or self.arm_executable), name],
                       check=True, capture_output=True, text=True)

    def test_original_function_reproduces_the_busy_domain_failure(self):
        self.run_case("original-bug", self.original_executable)

    def test_r22_3_mdp_fix_still_reproduces_gpu_busy_domain_failure(self):
        self.run_case("legacy", self.legacy_executable)
        self.run_case("gpu-original-bug", self.legacy_executable)

    def test_gpu_paths_use_the_same_checked_handoff_and_failure_lifetimes(self):
        cases = ("legacy", "no-mapping", "no-iommu", "aspace-no-iommu",
                 "foreign-with-mapping", "foreign-without-mapping", "shared-group",
                 "missing-group", "other-board", "other-device",
                 "domain-allocation-failure", "object-allocation-failure",
                 "attach-failure-retry", "repeat-bind", "aspace-allocation-failure")
        for case in cases:
            with self.subTest(case=case):
                self.run_case("gpu-" + case)

    def test_gpu_non_arm_behavior_is_unchanged(self):
        self.run_case("gpu-non-arm-legacy", self.nonarm_executable)
        self.run_case("gpu-no-mapping", self.nonarm_executable)

    def test_known_arm_dma_owner_releases_both_references_before_attach(self):
        self.run_case("legacy")

    def test_direct_dma_path_already_without_mapping_is_unchanged(self):
        self.run_case("no-mapping")

    def test_absent_iommu_does_not_allocate_or_detach(self):
        self.run_case("no-iommu")
        self.run_case("aspace-no-iommu")

    def test_foreign_current_owner_preserves_mapping_and_dma_ops(self):
        self.run_case("foreign-with-mapping")

    def test_foreign_domain_without_arm_mapping_is_not_displaced(self):
        self.run_case("foreign-without-mapping")

    def test_shared_group_is_rejected_before_void_detach_api(self):
        self.run_case("shared-group")

    def test_missing_group_is_rejected_without_dropping_mapping(self):
        self.run_case("missing-group")

    def test_other_boards_and_other_devices_retain_their_ownership(self):
        self.run_case("other-board")
        self.run_case("other-device")

    def test_domain_allocation_failure_leaves_original_owner_intact(self):
        self.run_case("domain-allocation-failure")

    def test_object_allocation_failure_frees_only_candidate_domain(self):
        self.run_case("object-allocation-failure")

    def test_failed_attach_frees_candidate_and_permits_retry(self):
        self.run_case("attach-failure-retry")

    def test_destroy_and_rebind_do_not_release_legacy_mapping_twice(self):
        self.run_case("repeat-bind")

    def test_aspace_allocation_failure_detaches_before_domain_free_and_retries(self):
        self.run_case("aspace-allocation-failure")

    def test_non_arm_build_keeps_existing_domain_behavior(self):
        self.run_case("non-arm-legacy", self.nonarm_executable)
        self.run_case("no-mapping", self.nonarm_executable)

    def test_patch_is_idempotent_and_changes_only_owned_driver_files(self):
        again = builder.install_kernel_patch(self.root, PATCH, "ARM32 DRM domain handoff")
        self.assertEqual(again, self.receipt)
        self.assertEqual({entry["path"] for entry in again["files"]}, set(SOURCES))
        self.assertEqual(self.patched, {name: (self.root / name).read_text() for name in SOURCES})

    def migration_tree(self, directory, sources):
        for name, data in sources.items():
            destination = directory / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(data)

    def snapshot(self, directory):
        return {name: (directory / name).read_text() for name in SOURCES}

    def test_frozen_r22_3_cache_migrates_to_canonical_and_repeats_without_changes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.migration_tree(root, self.legacy)
            before = self.snapshot(root)
            builder.install_kernel_patch(root, PATCH, "GPU domain handoff", preflight_only=True)
            self.assertEqual(before, self.snapshot(root))
            receipt = builder.install_kernel_patch(root, PATCH, "GPU domain handoff")
            self.assertEqual(self.patched, self.snapshot(root))
            builder.install_kernel_patch(root, PATCH, "GPU domain handoff", preflight_only=True)
            self.assertEqual(receipt, builder.install_kernel_patch(root, PATCH, "GPU domain handoff"))
            self.assertEqual(self.patched, self.snapshot(root))

    def test_conflicting_r22_3_helper_is_preserved_before_migration(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.migration_tree(root, self.legacy)
            path = root / DRIVER
            path.write_text(path.read_text().replace(
                "return group_dev == data ? 0 : -EBUSY;", "return 0; /* local owner policy */"))
            before = self.snapshot(root)
            for preflight in (True, False):
                with self.assertRaisesRegex(ValueError, "preserved"):
                    builder.install_kernel_patch(root, PATCH, "GPU domain handoff", preflight_only=preflight)
                self.assertEqual(before, self.snapshot(root))

    def test_unrelated_local_change_survives_checked_cache_migration(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.migration_tree(root, self.legacy)
            path = root / ADRENO
            suffix = "\n/* unrelated local review note */\n"
            path.write_text(path.read_text() + suffix)
            builder.install_kernel_patch(root, PATCH, "GPU domain handoff")
            self.assertEqual(self.patched[ADRENO] + suffix, path.read_text())
            installed = self.snapshot(root)
            builder.install_kernel_patch(root, PATCH, "GPU domain handoff")
            self.assertEqual(installed, self.snapshot(root))


if __name__ == "__main__":
    unittest.main()
