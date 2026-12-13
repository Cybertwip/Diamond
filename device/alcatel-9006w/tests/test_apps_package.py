# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Actual ext4 apps packaging, captured geometry and ramdisk binding; no device access."""
import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import apps
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'common'))
import tablet_apps
import test_gpt_capture as fixture
from test_runtime_packaging import elf, packager


class AppsContractTests(unittest.TestCase):
    def config(self):
        return apps.make_config({"start_sector": 192, "num_sectors": 131072},
                                {"filesystem": {"uuid": "cf83b238-bad8-4cb9-9e34-50a7f21cf17b"}},
                                "a" * 64, "b" * 64)

    def test_config_is_strict_and_never_shell_evaluated(self):
        data = self.config()
        self.assertEqual(apps.validate_config(data)["architecture"], "arm")
        self.assertEqual(apps.validate_config(data.replace(b"architecture=arm", b"architecture=arm64"))["architecture"], "arm64")
        for invalid in (data + b"board=alcatel-pixi7\n", data + b"other=value\n",
                        data.replace(b"architecture=arm", b"architecture=x86_64"),
                        data.replace(b"start_sector=192", b"start_sector=$(touch bad)"),
                        data.replace(b"num_sectors=131072", b"num_sectors=0"),
                        data.replace(b"filesystem_uuid=cf83b238-bad8-4cb9-9e34-50a7f21cf17b",
                                     b"filesystem_uuid=00000000-0000-0000-0000-000000000000")):
            with self.subTest(data=invalid), self.assertRaises(ValueError):
                apps.validate_config(invalid)

    def test_system_partition_requires_unique_supported_measured_geometry(self):
        valid = {"disk_sectors": 160000, "partitions": [{"name": "system", "start_sector": 192, "num_sectors": 131072}]}
        self.assertEqual(apps.system_partition(valid), valid["partitions"][0])
        for changed in (dict(valid, partitions=[]), dict(valid, partitions=valid["partitions"] * 2),
                        dict(valid, partitions=[dict(valid["partitions"][0], name="SYSTEM")]),
                        dict(valid, partitions=[dict(valid["partitions"][0], start_sector=True)]),
                        dict(valid, partitions=[dict(valid["partitions"][0], num_sectors=160000)])):
            with self.subTest(capture=changed), self.assertRaises(ValueError):
                apps.system_partition(changed)


@unittest.skipUnless(all(shutil.which(name) for name in ("mke2fs", "e2fsck", "resize2fs", "debugfs", "veritysetup")),
                     "actual e2fsprogs and cryptsetup tools are required")
class AppsFilesystemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.disk_patch = patch.multiple(fixture, DISK_SECTORS=160000, BACKUP_START=159935)
        cls.disk_patch.start()
        cls.addClassCleanup(cls.disk_patch.stop)
        cls.capture_fixture = fixture.CaptureFixture("runTest")
        cls.capture_fixture.setUp()
        cls.addClassCleanup(cls.capture_fixture.tearDown)
        f = cls.capture_fixture
        f.disk = fixture.disk_fixture(entries=fixture.default_entries() + [fixture.partition("system", 256, 131072, 3)])
        cls.capture = f.capture()
        cls.root = f.path
        cls.capture_path = f.output / "capture.json"
        cls.inputs = {}
        for name in ("dashboard", "diamond-target", "busybox"):
            path = cls.root / name
            path.write_bytes(elf() + name.encode())
            if name == "busybox":
                path.write_bytes(path.read_bytes() + b"\0" + b"\0".join(applet.encode() for applet in packager.APPS_APPLETS) + b"\0")
            cls.inputs[name] = path
        cls.kernel = {"profile": "msm8916-mainline", "arch": "arm", "kernel_release": "6.12-test+",
                      "kernel": {"sha256": "c" * 64}}
        cls.package, cls.stage = cls.root / "package", cls.root / "stage"
        cls.supervisor = cls.root / "diamond-app-supervisor"
        cls.supervisor.write_bytes(elf())
        source = cls.root / "runtime"
        (source / "usr/bin").mkdir(parents=True)
        (source / "usr/bin/app").write_bytes(b"shared app")
        cls.runtime = {"kernel_arch": "arm", "supervisor": str(cls.supervisor),
                       "supervisor_sha256": apps.file_sha256(cls.supervisor),
                       "runtime_sha256": tablet_apps.runtime.runtime_inventory(source)[1]}
        with contextlib.redirect_stdout(io.StringIO()):
            cls.receipt = tablet_apps.seal_runtime(source, cls.runtime, cls.package, 64 * 1024 * 1024)
            cls.report, cls.config_path = cls.build()

    @classmethod
    def build(cls, **overrides):
        arguments = {"capture_path": cls.capture_path, "receipt": cls.receipt,
                     "kernel_report": cls.kernel, "package": cls.package, "stage": cls.stage,
                     "application_report": cls.runtime}
        arguments.update(overrides)
        return apps.bind_apps(**arguments)

    def extract(self, name):
        output = self.root / ("extracted-" + name.replace("/", "_"))
        subprocess.run([shutil.which("debugfs"), "-R", f"dump /{name} {output}",
                        str(self.package / "diamond-apps.img")], check=True, capture_output=True)
        return output.read_bytes()

    def test_real_filesystem_contains_exact_compiled_inputs_and_pinned_manifest(self):
        image = self.package / "diamond-apps.img"
        receipt = json.loads((self.package / "apps-image.json").read_text())
        self.assertEqual(receipt["board"], "alcatel-pixi7")
        self.assertEqual(receipt["partition_capacity_bytes"], 64 * 1024 * 1024)
        self.assertEqual(receipt["image_sha256"], apps.file_sha256(image))
        self.assertLessEqual(image.stat().st_size, receipt["partition_capacity_bytes"])
        self.assertEqual(image.stat().st_size % (1024*1024), 0)
        self.assertLess(receipt["flash_alignment_padding_bytes"], 1024*1024)
        self.assertEqual(self.extract("opt/diamond/bin/diamond-app-supervisor"), self.supervisor.read_bytes())
        self.assertEqual(self.extract("opt/diamond/runtime/usr/bin/app"), b"shared app")
        self.assertEqual(self.extract("etc/diamond-apps-board"), b"diamond-tablet\narm\n")
        self.assertEqual(set(receipt["executables"]), {"diamond-app-supervisor"})
        manifest = self.extract("etc/diamond-apps.sha256")
        self.assertNotIn(b"etc/diamond-apps-kernel", manifest)
        for name in self.inputs:
            self.assertNotIn(b"opt/diamond/bin/" + name.encode(), manifest)
        config = apps.validate_config(self.config_path.read_bytes())
        self.assertEqual(hashlib.sha256(manifest).hexdigest(), config["manifest_sha256"])
        for line in manifest.decode().splitlines():
            digest, name = line.split("  ", 1)
            self.assertEqual(hashlib.sha256(self.extract(name)).hexdigest(), digest, name)
        self.assertEqual(self.extract("etc/diamond-apps-release").decode().strip(), config["release_id"])
        self.assertEqual(config["filesystem_uuid"], receipt["filesystem"]["uuid"])
        self.assertEqual(receipt["veritysetup_verification"], "passed")
        self.assertEqual(apps.apps_verity.verify(image, config), image.stat().st_size)
        self.assertGreater(receipt["verity_hash_tree_bytes"], 0)

    def test_xml_programs_only_the_captured_system_extent(self):
        root = ET.fromstring((self.package / "rawprogram-apps.xml").read_bytes())
        self.assertEqual([entry.tag for entry in root], ["program"])
        row = root[0].attrib
        self.assertEqual(row["filename"], "diamond-apps.img")
        self.assertEqual(row["label"], "system")
        self.assertEqual(int(row["start_sector"]), 256)
        self.assertEqual(int(row["num_partition_sectors"]) * 512, (self.package / "diamond-apps.img").stat().st_size)
        self.assertEqual(row["physical_partition_number"], "0")
        self.assertEqual(self.report["capture_sha256"], apps.file_sha256(self.capture_path))
        metadata = json.loads((self.package / "rawprogram-apps.xml.json").read_text())
        self.assertFalse(metadata["patch_required"])
        self.assertEqual(metadata["build_report_sha256"], apps.file_sha256(self.package / "apps-build.json"))

    def test_ramdisk_binds_apps_without_removing_embedded_console_or_dashboard(self):
        entries = {name: (data, mode) for name, data, mode in packager.archive_entries(
            self.inputs["busybox"], None, None, self.inputs["diamond-target"], self.inputs["dashboard"],
            "configfs", self.config_path)}
        self.assertEqual(entries["etc/diamond-apps.conf"][0], self.config_path.read_bytes())
        self.assertEqual(entries["sbin/diamond-apps-mount"][1], stat.S_IFREG | 0o755)
        self.assertEqual(entries["opt/diamond/bin/dashboard"][0], self.inputs["dashboard"].read_bytes())
        self.assertIn("sbin/diamond-target", entries)
        self.assertIn("sbin/diamond-usb-console-mainline", entries)
        with self.assertRaises(ValueError):
            packager.archive_entries(self.inputs["busybox"], None, None, self.inputs["diamond-target"],
                                     self.inputs["dashboard"], "android", self.config_path)

    def test_incompatible_executable_or_kernel_preserves_existing_image(self):
        image_hash = apps.file_sha256(self.package / "diamond-apps.img")
        wrong = self.root / "wrong-arm64"
        wrong.write_bytes(elf("arm64"))
        missing_applets = self.root / "busybox-without-apps-applets"
        missing_applets.write_bytes(elf())
        with self.assertRaises(ValueError):
            self.build(kernel_report=dict(self.kernel, arch="arm64"))
        for dashboard, busybox in ((wrong, self.inputs["busybox"]), (self.inputs["dashboard"], missing_applets)):
            with self.subTest(dashboard=dashboard, busybox=busybox), self.assertRaises(ValueError):
                packager.archive_entries(busybox, None, None, self.inputs["diamond-target"],
                                         dashboard, "configfs", self.config_path)
        self.assertEqual(apps.file_sha256(self.package / "diamond-apps.img"), image_hash)

    def test_destination_inside_capture_is_rejected_without_mutating_backups(self):
        before = apps.file_sha256(self.capture_path.parent / "stock-boot.img")
        with self.assertRaises(ValueError):
            self.build(package=self.capture_path.parent)
        self.assertEqual(apps.file_sha256(self.capture_path.parent / "stock-boot.img"), before)
        self.assertFalse((self.capture_path.parent / "diamond-apps.img").exists())
