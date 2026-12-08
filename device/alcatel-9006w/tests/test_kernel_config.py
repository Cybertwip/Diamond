# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import gzip
from pathlib import Path
import struct
import sys
import unittest
from unittest import mock
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import kernel_config as kc

CONFIG = "# Kernel configuration\nCONFIG_ARM=y\n# CONFIG_DEVTMPFS is not set\nCONFIG_LOCALVERSION=\"\"\n"


def section(text=CONFIG):
    payload = text.encode() if isinstance(text, str) else text
    return b"IKCFG_ST" + gzip.compress(payload, mtime=0) + b"IKCFG_ED"


def zimage(payload):
    header = bytearray(64)
    struct.pack_into("<III", header, 36, 0x016F2818, 0, 64 + len(payload))
    return bytes(header) + payload


class EmbeddedConfigTests(unittest.TestCase):
    def test_direct_section_preserves_exact_text_and_trailing_data(self):
        image = b"kernel prefix\0" + section() + b"kernel suffix and DT framing"
        self.assertEqual(kc.extract_kernel_config(image), CONFIG)

    def test_compressed_zimage_with_inner_config_and_trailing_dtb(self):
        payload = b"Linux version fixture\0" + section() + b"kernel symbols" * 20
        image = zimage(gzip.compress(payload, mtime=0)) + b"\xd0\x0d\xfe\xedtrailing-dtb"
        self.assertEqual(kc.extract_kernel_config(image), CONFIG)

    def test_no_identifiable_section_returns_none(self):
        for image in (b"", b"uncompressed kernel", zimage(gzip.compress(b"kernel without IKCONFIG")),
                      b"noise\x1f\x8b\x08\xe0not a gzip stream"):
            with self.subTest(image=image[:16]):
                self.assertIsNone(kc.extract_kernel_config(image))

    def test_incidental_bad_gzip_signature_does_not_hide_valid_container(self):
        image = b"\x1f\x8b\x08\xe0invalid header\0" + gzip.compress(section(), mtime=0)
        self.assertEqual(kc.extract_kernel_config(image), CONFIG)

    def test_identified_malformed_or_truncated_section_is_error(self):
        valid = section()
        corrupt = bytearray(valid)
        corrupt[-16] ^= 0x80  # inner gzip CRC32, before the 8-byte end marker
        fixtures = {
            "missing payload": b"IKCFG_ST",
            "wrong payload": b"IKCFG_STnot gzipIKCFG_ED",
            "truncated gzip": valid[:-20],
            "truncated end marker": valid[:-2],
            "missing end marker": valid[:-8] + b"not an end marker",
            "corrupt checksum": bytes(corrupt),
        }
        for name, image in fixtures.items():
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "IKCONFIG"):
                kc.extract_kernel_config(image)

    def test_damaged_outer_footer_cannot_hide_identifiable_config(self):
        compressed = gzip.compress(b"prefix" + section() + b"suffix", mtime=0)
        bad_crc = bytearray(compressed)
        bad_crc[-8] ^= 0x80
        for image in (bytes(bad_crc), compressed[:-3]):
            with self.subTest(image=image[-8:]), self.assertRaisesRegex(ValueError, "kernel containing IKCONFIG"):
                kc.extract_kernel_config(zimage(image))

    def test_late_deflate_error_reports_previously_identified_section(self):
        compressor = zlib.compressobj(wbits=-zlib.MAX_WBITS)
        payload = section() + b"padding" * 20000
        unfinished = compressor.compress(payload) + compressor.flush(zlib.Z_SYNC_FLUSH)
        # A reserved BTYPE=3 block after a valid non-final deflate segment.
        malformed = b"\x1f\x8b\x08\0\0\0\0\0\0\xff" + unfinished + b"\x07"
        with self.assertRaisesRegex(ValueError, "kernel containing IKCONFIG"):
            kc.extract_kernel_config(zimage(malformed))

    def test_identical_config_duplicates_are_allowed(self):
        self.assertEqual(kc.extract_kernel_config(section() + section()), CONFIG)

    def test_different_configs_are_rejected_across_sections_or_containers(self):
        other = CONFIG.replace("CONFIG_ARM=y", "CONFIG_ARM64=y")
        for image in (section() + section(other),
                      gzip.compress(section()) + gzip.compress(section(other)),
                      section() + gzip.compress(section(other))):
            with self.subTest(image=image[:12]), self.assertRaisesRegex(ValueError, "ambiguous.*differing"):
                kc.extract_kernel_config(image)

    def test_config_expansion_bound_and_exact_boundary(self):
        with mock.patch.object(kc, "MAX_CONFIG_BYTES", len(CONFIG.encode())):
            self.assertEqual(kc.extract_kernel_config(section()), CONFIG)
            with self.assertRaisesRegex(ValueError, "IKCONFIG.*expansion exceeds"):
                kc.extract_kernel_config(section(CONFIG + "#" * 4096))

    def test_kernel_expansion_budget_rejects_compression_bomb(self):
        with mock.patch.object(kc, "MAX_KERNEL_BYTES", 1024):
            with self.assertRaisesRegex(ValueError, "kernel gzip expansion exceeds"):
                kc.extract_kernel_config(zimage(gzip.compress(b"A" * 100000)))

    def test_kernel_expansion_budget_is_shared_across_candidates(self):
        with mock.patch.object(kc, "MAX_KERNEL_BYTES", 1024):
            image = gzip.compress(b"A" * 700) + gzip.compress(b"B" * 700)
            with self.assertRaisesRegex(ValueError, "kernel gzip expansion exceeds"):
                kc.extract_kernel_config(image)

    def test_input_and_candidate_counts_are_bounded(self):
        with mock.patch.object(kc, "MAX_IMAGE_BYTES", 8):
            with self.assertRaisesRegex(ValueError, "input limit"):
                kc.extract_kernel_config(b"A" * 9)
        with mock.patch.object(kc, "MAX_GZIP_CANDIDATES", 2):
            with self.assertRaisesRegex(ValueError, "too many gzip candidates"):
                kc.extract_kernel_config(gzip.compress(b"no config") * 3)
        with mock.patch.object(kc, "MAX_CONFIG_SECTIONS", 2):
            with self.assertRaisesRegex(ValueError, "too many embedded IKCONFIG"):
                kc.extract_kernel_config(section() * 3)
            with self.assertRaisesRegex(ValueError, "too many embedded IKCONFIG"):
                kc.extract_kernel_config(gzip.compress(section() * 2) + gzip.compress(section()))

    def test_non_configuration_and_binary_payloads_are_rejected(self):
        for data in (b"", b"# comments only\n", b"not a configuration\n", b"CONFIG_X=y\n\x00", b"CONFIG_X=\xff\n"):
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, "IKCONFIG"):
                kc.extract_kernel_config(section(data))

    def test_optional_gzip_header_fields_and_header_crc(self):
        standard = gzip.compress(CONFIG.encode(), mtime=0)
        header = bytearray(standard[:10])
        header[3] = 4 | 8 | 16 | 2
        header += struct.pack("<H", 3) + b"abc" + b"config\0" + b"comment\0"
        header += struct.pack("<H", zlib.crc32(header) & 0xFFFF)
        compressed = bytes(header) + standard[10:]
        self.assertEqual(kc.extract_kernel_config(b"IKCFG_ST" + compressed + b"IKCFG_ED"), CONFIG)
        header[-1] ^= 1
        with self.assertRaisesRegex(ValueError, "header checksum"):
            kc.extract_kernel_config(b"IKCFG_ST" + bytes(header) + standard[10:] + b"IKCFG_ED")


if __name__ == "__main__":
    unittest.main()
