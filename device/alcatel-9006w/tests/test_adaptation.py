# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from boot_image import build_image, parse_stock, validate_qcdt
from safe_output import check_output_paths, write_atomic


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


rawprogram = load("rawprogram", "generate-rawprogram.py")
probe_module = load("probe", "probe-device.py")
initramfs = load("initramfs", "build-initramfs.py")


def kernel():
    data = bytearray(128)
    data[56:60] = b"ARM\x64"
    struct.pack_into("<Q", data, 16, 4096)
    return bytes(data)


def qcdt():
    data = bytearray(104)
    struct.pack_into("<4sII6I", data, 0, b"QCDT", 2, 1, 206, 1, 0, 0, 64, 40)
    struct.pack_into(">10I", data, 64, 0xD00DFEED, 40, 40, 40, 40, 17, 16, 0, 0, 0)
    return bytes(data)


def stock():
    header = bytearray(2048)
    header[:8] = b"ANDROID!"
    struct.pack_into("<10I", header, 8, 128, 0x80080000, 8, 0x82000000, 0, 0, 0x80000100, 2048, 104, 0)
    header[48:64] = b"test-board".ljust(16, b"\0")
    header[64:576] = b"console=ttyHSL0,115200,n8".ljust(512, b"\0")
    return bytes(header) + kernel().ljust(2048, b"\0") + b"ramdisk!".ljust(2048, b"\0") + qcdt().ljust(2048, b"\0")


class BootImageTests(unittest.TestCase):
    def test_arm32_appended_dtb_and_architecture_match(self):
        arm = bytearray(128)
        struct.pack_into("<III", arm, 36, 0x016F2818, 0, 128)
        dtb = qcdt()[64:]
        template = bytearray(stock()[:2048])
        struct.pack_into("<I", template, 8, len(arm) + len(dtb))
        struct.pack_into("<I", template, 40, 0)
        template += (arm + dtb).ljust(2048, b"\0") + b"ramdisk!".ljust(2048, b"\0")
        image, meta = build_image(template, bytes(arm), b"newram", dtb, 8192)
        self.assertEqual(meta["kernel_arch"], "arm")
        self.assertTrue(meta["appended_dtb"])
        self.assertEqual(meta["dt_size"], 0)
        self.assertEqual(image[2048 + len(arm):2048 + len(arm) + len(dtb)], dtb)
        with self.assertRaisesRegex(ValueError, "architecture"):
            build_image(template, kernel(), b"R", dtb, 8192)
        with self.assertRaisesRegex(ValueError, "appended DTB"):
            build_image(template, bytes(arm), b"R", b"", 8192)

    def test_binary_layout_and_digest(self):
        ramdisk = b"\x1f\x8b" + b"R" * 5000
        image, metadata = build_image(stock(), kernel(), ramdisk, qcdt(), 32768)
        self.assertEqual(len(image), 12288)
        self.assertEqual(struct.unpack_from("<I", image, 12)[0], 0x80080000)
        self.assertEqual(struct.unpack_from("<I", image, 20)[0], 0x82000000)
        self.assertEqual(image[2048:2176], kernel())
        self.assertEqual(image[4096:4096 + len(ramdisk)], ramdisk)
        self.assertEqual(image[10240:10344], qcdt())
        digest = hashlib.sha1()
        for component in (kernel(), ramdisk, b"", qcdt()):
            digest.update(component + struct.pack("<I", len(component)))
        self.assertEqual(image[576:596], digest.digest())
        self.assertEqual(metadata["board_name"], "test-board")
        self.assertFalse(metadata["authenticated_signature"])

    def test_partition_boundary(self):
        image, _ = build_image(stock(), kernel(), b"ramdisk!", qcdt(), 8192)
        self.assertEqual(len(image), 8192)
        with self.assertRaisesRegex(ValueError, "exceeds verified"):
            build_image(stock(), kernel(), b"ramdisk!", qcdt(), 8191)

    def test_mtk_and_unknown_kernel_rejected(self):
        for invalid in (b"\x88\x16\x88\x58" + bytes(80), bytes(128)):
            with self.assertRaises(ValueError):
                build_image(stock(), invalid, b"ramdisk", qcdt(), 8192)

    def test_large_kernel_memory_range_rejected(self):
        big = bytearray(kernel())
        struct.pack_into("<Q", big, 16, 0x4000000)
        with self.assertRaisesRegex(ValueError, "overlap"):
            build_image(stock(), big, b"ramdisk", qcdt(), 8192)

    def test_arm32_vmlinux_footprint_catches_overlap_hidden_by_compression(self):
        arm = bytearray(128)
        struct.pack_into("<III", arm, 36, 0x016F2818, 0, len(arm))
        template = bytearray(stock())
        template[2048:2176] = arm
        # The small zImage fits, but its measured decompressed/BSS extent does not.
        build_image(template, arm, b"ramdisk", qcdt(), 8192, kernel_memory_size=4096)
        with self.assertRaisesRegex(ValueError, "overlap"):
            build_image(template, arm, b"ramdisk", qcdt(), 8192, kernel_memory_size=0x4000000)
        for invalid in (True, 0, 64, -1, 0x100000000):
            with self.subTest(size=invalid), self.assertRaisesRegex(ValueError, "memory size"):
                build_image(template, arm, b"ramdisk", qcdt(), 8192, kernel_memory_size=invalid)

    def test_qcdt_boundaries_and_dtb_magic(self):
        for offset, value in ((8, 9999), (28, 1000), (32, 99999), (64, 0)):
            invalid = bytearray(qcdt())
            struct.pack_into("<I", invalid, offset, value)
            with self.assertRaises(ValueError):
                validate_qcdt(invalid)

    def test_modern_headers_and_truncation_rejected(self):
        modern = bytearray(stock())
        struct.pack_into("<I", modern, 40, 2)
        for invalid in (modern, stock()[:1024], stock()[:6190]):
            with self.assertRaises(ValueError):
                parse_stock(invalid)

    def test_cmdline_split_and_limit(self):
        cmdline = "x" * 700
        image, meta = build_image(stock(), kernel(), b"R", qcdt(), 8192, cmdline)
        self.assertEqual(meta["cmdline"], cmdline)
        self.assertEqual(image[575], 0)
        with self.assertRaises(ValueError):
            build_image(stock(), kernel(), b"R", qcdt(), 8192, "x" * 1535)


class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.image = self.path / "boot.img"
        self.image.write_bytes(b"\x00" * 1000)
        self.probe = probe_module.parse_probe(
            "PROP\tro.product.device\t9006W\n"
            "PART\tboot\tmmcblk0p20\tmmcblk0\t2048\t65536\t8388608\t512\n"
            "PART\tsystem\tmmcblk0p21\tmmcblk0\t67584\t262144\t8388608\t512\n", "TEST-SERIAL")

    def tearDown(self):
        self.temp.cleanup()

    def generate(self, probe=None, serial="TEST-SERIAL"):
        return rawprogram.make_rawprogram(probe or self.probe, serial, {"boot": self.image}, self.path / "rawprogram.xml")

    def test_exact_xml_and_capacity(self):
        xml, manifest = self.generate()
        entry = ET.fromstring(xml).find("program")
        self.assertEqual(entry.attrib["start_sector"], "2048")
        self.assertEqual(entry.attrib["num_partition_sectors"], "2")
        self.assertEqual(entry.attrib["physical_partition_number"], "0")
        self.assertEqual(entry.attrib["filename"], "boot.img")
        self.assertEqual(manifest["device_serial"], "TEST-SERIAL")

    def test_4k_sector_conversion(self):
        changed = copy.deepcopy(self.probe)
        changed["partitions"][0]["logical_block_size"] = 4096
        xml, _ = self.generate(changed)
        entry = ET.fromstring(xml).find("program")
        self.assertEqual(entry.attrib["start_sector"], "256")
        self.assertEqual(entry.attrib["num_partition_sectors"], "1")

    def test_identity_missing_and_invalid_geometry(self):
        with self.assertRaisesRegex(ValueError, "serial"):
            self.generate(serial="WRONG")
        for field, value in (("start_sector_512", -1), ("num_sectors_512", 999999999), ("logical_block_size", 777), ("disk", "sda")):
            changed = copy.deepcopy(self.probe)
            changed["partitions"][0][field] = value
            with self.assertRaises(ValueError):
                self.generate(changed)

    def test_oversize_sparse_and_parent_paths_rejected(self):
        changed = copy.deepcopy(self.probe)
        changed["partitions"][0]["num_sectors_512"] = 1
        with self.assertRaisesRegex(ValueError, "exceeds"):
            self.generate(changed)
        self.image.write_bytes(struct.pack("<I", 0xED26FF3A) + bytes(1024))
        with self.assertRaisesRegex(ValueError, "sparse"):
            self.generate()
        self.image.write_bytes(bytes(512))
        with self.assertRaisesRegex(ValueError, "parent-directory"):
            rawprogram.make_rawprogram(self.probe, "TEST-SERIAL", {"boot": self.image}, self.path / "child/rawprogram.xml")

    def test_partition_overlaps_rejected(self):
        changed = copy.deepcopy(self.probe)
        changed["partitions"][1]["start_sector_512"] = 3000
        with self.assertRaisesRegex(ValueError, "overlapping"):
            rawprogram.make_rawprogram(changed, "TEST-SERIAL", {"boot": self.image, "system": self.image}, self.path / "rawprogram.xml")

    def test_read_only_probe_rejects_ambiguous_alias(self):
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            probe_module.parse_probe(
                "PART\tboot\tmmcblk0p1\tmmcblk0\t2048\t8\t8388608\t512\n"
                "PART\tboot\tmmcblk0p2\tmmcblk0\t4096\t8\t8388608\t512\n", "serial")


class InitramfsTests(unittest.TestCase):
    def test_newc_header_contract(self):
        stream = io.BytesIO()
        initramfs.cpio_entry(stream, "dev/console", b"", stat.S_IFCHR | 0o600, 1, 5, 1)
        data = stream.getvalue()
        self.assertEqual(data[:6], b"070701")
        fields = [int(data[6 + index * 8:14 + index * 8], 16) for index in range(13)]
        self.assertEqual(fields[1], stat.S_IFCHR | 0o600)
        self.assertEqual(fields[9:11], [5, 1])
        self.assertEqual(data[110:122], b"dev/console\x00")
        self.assertEqual(len(data) % 4, 0)

    def test_static_arm64_validation(self):
        elf = bytearray(120)
        elf[:6] = b"\x7fELF\x02\x01"
        struct.pack_into("<H", elf, 16, 2)
        struct.pack_into("<H", elf, 18, 183)
        struct.pack_into("<Q", elf, 32, 64)
        struct.pack_into("<HH", elf, 54, 56, 1)
        struct.pack_into("<I", elf, 64, 1)
        self.assertEqual(initramfs.require_static_arm(elf), "arm64")
        struct.pack_into("<I", elf, 64, 3)
        with self.assertRaisesRegex(ValueError, "PT_INTERP"):
            initramfs.require_static_arm(elf)
        elf[18:20] = bytes(2)
        with self.assertRaisesRegex(ValueError, "ARM64"):
            initramfs.require_static_arm(elf)

    def test_static_arm32_validation(self):
        elf = bytearray(84)
        elf[:6] = b"\x7fELF\x01\x01"
        struct.pack_into("<H", elf, 16, 2)
        struct.pack_into("<H", elf, 18, 40)
        struct.pack_into("<I", elf, 28, 52)
        struct.pack_into("<HH", elf, 42, 32, 1)
        struct.pack_into("<I", elf, 52, 1)
        self.assertEqual(initramfs.require_static_arm(elf), "arm")


class OutputSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.original = self.path / "stock.img"
        self.original.write_bytes(stock())
        self.kernel = self.path / "Image"
        self.kernel.write_bytes(kernel())
        self.ramdisk = self.path / "ramdisk.img"
        self.ramdisk.write_bytes(b"RAMDISK")
        self.dt = self.path / "dt.img"
        self.dt.write_bytes(qcdt())

    def tearDown(self):
        self.temp.cleanup()

    def packing_command(self, output, stock_path=None, script="create-boot-image.py"):
        result = [sys.executable, str(ROOT / script), "--stock-boot", str(stock_path or self.original),
                  "--ramdisk", str(self.ramdisk), "--dt-image", str(self.dt),
                  "--partition-size", "32768", "--output", str(output)]
        result += ["--kernel-image" if script == "build.py" else "--kernel", str(self.kernel)]
        if script == "build.py":
            result += ["--input-dir", str(self.path), "--stage", str(self.path / "stage")]
        return result

    def test_direct_hardlink_and_symlink_aliases_preserve_stock(self):
        hardlink, symlink = self.path / "hard.img", self.path / "sym.img"
        os.link(self.original, hardlink)
        symlink.symlink_to(self.original)
        for output in (self.original, hardlink, symlink):
            run = subprocess.run(self.packing_command(output), capture_output=True, text=True)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn("aliases an input", run.stderr)
            self.assertEqual(self.original.read_bytes(), stock())
            self.assertFalse(output.with_suffix(output.suffix + ".json").exists())

    def test_metadata_alias_fails_before_any_image_write(self):
        output = self.path / "new.img"
        metadata = output.with_suffix(".img.json")
        os.link(self.original, metadata)
        run = subprocess.run(self.packing_command(output), capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertFalse(output.exists())
        self.assertEqual(self.original.read_bytes(), stock())

    def test_build_wrapper_rejects_input_overwrite(self):
        run = subprocess.run(self.packing_command(self.kernel, script="build.py"), capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("aliases an input", run.stderr)
        self.assertEqual(self.kernel.read_bytes(), kernel())

    def test_rawprogram_metadata_preserves_probe(self):
        output = self.path / "rawprogram.xml"
        probe = output.with_suffix(".xml.json")
        probe.write_bytes(b"important measured partition backup")
        run = subprocess.run([sys.executable, str(ROOT / "generate-rawprogram.py"), "--probe", str(probe),
                              "--expected-serial", "serial", "--image", f"boot={self.kernel}", "--output", str(output)],
                             capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("aliases an input", run.stderr)
        self.assertFalse(output.exists())
        self.assertEqual(probe.read_bytes(), b"important measured partition backup")

    def test_initramfs_preserves_busybox_input(self):
        run = subprocess.run([sys.executable, str(ROOT / "build-initramfs.py"), "--busybox", str(self.kernel),
                              "--output", str(self.kernel)], capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("aliases an input", run.stderr)
        self.assertEqual(self.kernel.read_bytes(), kernel())

    def test_normal_rebuild_replaces_generated_output(self):
        output = self.path / "boot.img"
        for script in ("create-boot-image.py", "create-boot-image.py", "build.py", "build.py"):
            run = subprocess.run(self.packing_command(output, script=script), capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(parse_stock(output.read_bytes())["kernel_arch"], "arm64")
        self.assertEqual(self.original.read_bytes(), stock())

    def test_atomic_replacement_preserves_unrelated_link_targets(self):
        for name, symlink in (("hard-output", False), ("symbolic-output", True)):
            output = self.path / name
            if symlink:
                output.symlink_to(self.original)
            else:
                os.link(self.original, output)
            # Even when a caller explicitly replaces a generated output whose
            # other link is not an input, atomic replace never truncates it.
            check_output_paths([output], [])
            write_atomic(output, b"new generated output")
            self.assertEqual(output.read_bytes(), b"new generated output")
            self.assertEqual(self.original.read_bytes(), stock())


if __name__ == "__main__":
    unittest.main()
