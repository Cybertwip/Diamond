# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Offline legacy splash bounds, channel order, rotation and backup handling."""
import importlib.util
import io
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location(
    "pixi7_splash_tested", Path(__file__).resolve().parents[1] / "splash.py")
splash = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(splash)

try:
    from PIL import Image
except ImportError:
    Image = None


class RawSplash(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rgb = b"\x11\x22\x33" * (splash.WIDTH * splash.HEIGHT)
        cls.image = splash.build_splash(cls.rgb)

    def test_old_header_raw_order_and_exact_size(self):
        self.assertEqual(len(self.image), 1843712)
        self.assertEqual(self.image[:16], b"SPLASH!!" + struct.pack("<II", 600, 1024))
        self.assertEqual(self.image[16:512], bytes(496))
        self.assertEqual(self.image[512:521], b"\x33\x22\x11" * 3)
        result = splash.inspect_splash(self.image)
        self.assertEqual(result["pixel_order"], "BGR")
        self.assertFalse(result["full_partition_backup"])
        self.assertFalse(result["hardware_display_tested"])

    def test_rows_and_distinct_primary_colors_keep_native_positions(self):
        rgb = bytearray(self.rgb)
        rgb[:9] = b"\xff\0\0\0\xff\0\0\0\xff"
        last_row = (splash.HEIGHT - 1) * splash.WIDTH * 3
        rgb[last_row:last_row + 3] = b"\x66\x77\x88"
        data = splash.build_splash(bytes(rgb))
        self.assertEqual(data[512:521], b"\0\0\xff\0\xff\0\xff\0\0")
        self.assertEqual(data[512 + last_row:515 + last_row], b"\x88\x77\x66")

    def test_bad_magic_geometry_and_new_prefix_are_rejected(self):
        variants = [bytes(512), b"\0" * 4096 + self.image]
        for width, height in ((0, 1024), (600, 0), (1024, 600), (0xffffffff, 1024)):
            data = bytearray(self.image)
            struct.pack_into("<II", data, 8, width, height)
            variants.append(bytes(data))
        for data in variants:
            with self.subTest(prefix=data[:20]), self.assertRaises(ValueError):
                splash.inspect_splash(data)

    def test_rle_or_unrecognized_metadata_is_rejected_even_with_full_raw_bytes(self):
        for offset, value in ((16, 1), (16, 2), (20, 42), (24, 1), (508, 1)):
            data = bytearray(self.image)
            struct.pack_into("<I", data, offset, value)
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                splash.inspect_splash(bytes(data))

    def test_exact_raw_block_count_is_compatible_but_not_compression(self):
        data = bytearray(self.image)
        struct.pack_into("<I", data, 20, splash.PIXEL_BYTES // 512)
        self.assertEqual(splash.inspect_splash(bytes(data))["payload_bytes"], splash.PIXEL_BYTES)

    def test_truncation_unrecognized_tail_and_oversize_are_rejected(self):
        for data in (self.image[:511], self.image[:512], self.image[:-1],
                     self.image + b"\0", self.image + bytes(splash.PARTITION_BYTES)):
            with self.subTest(size=len(data)), self.assertRaises(ValueError):
                splash.inspect_splash(data)
        with self.assertRaises(ValueError):
            splash.build_splash(self.rgb[:-1])

    def test_full_backup_tail_is_preserved_byte_for_byte(self):
        tail = (b"opaque OEM tail\x00\xff" * 500000)[:splash.PARTITION_BYTES - len(self.image)]
        original = self.image + tail
        info = splash.inspect_splash(original)
        self.assertTrue(info["full_partition_backup"])
        replacement = splash.build_splash(bytes(splash.PIXEL_BYTES), original)
        self.assertEqual(replacement[splash.IMAGE_BYTES:], tail)
        self.assertEqual(original[:splash.IMAGE_BYTES], self.image)
        self.assertNotEqual(replacement[:splash.IMAGE_BYTES], self.image)
        self.assertEqual(splash.inspect_splash(replacement)["trailing_sha256"], info["trailing_sha256"])

    def test_minimal_image_is_not_claimed_as_original_partition_backup(self):
        with self.assertRaisesRegex(ValueError, "complete 8 MiB"):
            splash.build_splash(self.rgb, self.image)

    def test_regular_file_reads_and_exclusive_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = root / "original.img"
            splash.write_new(original, self.image)
            with self.assertRaises(FileExistsError):
                splash.write_new(original, b"replacement")
            self.assertEqual(original.read_bytes(), self.image)
            alias = root / "alias.img"
            alias.symlink_to(original)
            with self.assertRaises(ValueError):
                splash.read_regular(alias, splash.PARTITION_BYTES)
            with self.assertRaises(ValueError):
                splash.read_regular(original, 100)
            if hasattr(os, "mkfifo"):
                fifo = root / "fifo"
                os.mkfifo(fifo)
                with self.assertRaisesRegex(ValueError, "regular file"):
                    splash.read_regular(fifo, 100)


@unittest.skipIf(Image is None, "Pillow is required for artwork conversion")
class Artwork(unittest.TestCase):
    @staticmethod
    def png(image):
        result = io.BytesIO()
        image.save(result, format="PNG")
        return result.getvalue()

    def test_native_round_trip_retains_pixels(self):
        image = Image.new("RGB", (600, 1024), (25, 50, 75))
        image.putpixel((599, 1023), (100, 150, 200))
        rgb, report = splash.load_artwork(self.png(image), "native")
        self.assertEqual(rgb, image.tobytes())
        data = splash.build_splash(rgb)
        with Image.open(io.BytesIO(splash.extract_png(data))) as decoded:
            self.assertEqual(decoded.tobytes(), image.tobytes())
        self.assertEqual(report["scaling"], "none")

    def test_landscape_rotation_is_explicit_and_directional(self):
        image = Image.new("RGB", (1024, 600), (0, 0, 0))
        image.putpixel((0, 0), (255, 0, 0))
        source = self.png(image)
        for direction, position in (("cw", (599, 0)), ("ccw", (0, 1023))):
            with self.subTest(direction=direction):
                rgb, report = splash.load_artwork(source, direction)
                native = Image.frombytes("RGB", (600, 1024), rgb)
                self.assertEqual(native.getpixel(position), (255, 0, 0))
                self.assertEqual(report["rotation_to_native"], direction)
        with self.assertRaisesRegex(ValueError, "exact 600x1024"):
            splash.load_artwork(source, "native")

    def test_transparency_is_composited_against_black(self):
        image = Image.new("RGBA", (600, 1024), (255, 128, 0, 0))
        rgb, report = splash.load_artwork(self.png(image), "native")
        self.assertEqual(rgb, bytes(splash.PIXEL_BYTES))
        self.assertEqual(report["alpha_background"], "#000000")

    def test_cli_preserves_existing_output_and_has_no_write_to_device_interface(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artwork, output = root / "art.png", root / "splash.img"
            artwork.write_bytes(self.png(Image.new("RGB", (600, 1024), (200, 0, 0))))
            command = [sys.executable, str(SPEC.origin), "pack", str(artwork), "--output", str(output)]
            first = subprocess.run(command, capture_output=True, text=True, timeout=15)
            self.assertEqual(first.returncode, 0, first.stderr)
            before = output.read_bytes()
            second = subprocess.run(command, capture_output=True, text=True, timeout=15)
            self.assertNotEqual(second.returncode, 0)
            self.assertEqual(output.read_bytes(), before)
            check = subprocess.run([sys.executable, str(SPEC.origin), "inspect", str(output)],
                                   capture_output=True, text=True, timeout=15)
            self.assertEqual(check.returncode, 0, check.stderr)


if __name__ == "__main__":
    unittest.main()
