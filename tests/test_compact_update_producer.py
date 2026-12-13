#!/usr/bin/env python3
"""Exercise actual signed compact/legacy packages with isolated test keys."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CHUNK = 1 << 20
CAPACITY = 1200 * CHUNK


@unittest.skipUnless(shutil.which("openssl"), "OpenSSL is required for real test signatures")
class CompactProducerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool_dir = tempfile.TemporaryDirectory(prefix="diamond-ctw-producer-tools-")
        cls.tools = Path(cls.tool_dir.name)
        cls.script = cls.tools / "build-update.py"
        shutil.copy2(ROOT / "device/j36-ultra/build-update.py", cls.script)
        cls.key = cls.tools / "test-private.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "Ed25519", "-out", str(cls.key)], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        cls.public = cls.tools / "resources/update-public.pem"
        cls.public.parent.mkdir()
        subprocess.run(["openssl", "pkey", "-in", str(cls.key), "-pubout", "-out", str(cls.public)], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        cls.public_der = subprocess.check_output(["openssl", "pkey", "-in", str(cls.key), "-pubout", "-outform", "DER"])
        cls.reader = None

    @classmethod
    def tearDownClass(cls):
        cls.tool_dir.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="diamond-ctw-producer-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()
        self.destination = self.root / "package"
        # Production uses a seventeen-byte version token.
        (self.artifacts / "firmware-version.txt").write_text("Diamond 20261208-12000000\n")
        self.assertEqual(len((self.artifacts / "firmware-version.txt").read_text().split()[-1]), 17)
        self.loader = self.root / "diamond-lk.img"
        self.loader.write_bytes(b"test loader")
        self.payload = self.root / "MVIIFlash.bin"
        self.payload.write_bytes(b"test payload")
        self.apps = self.artifacts / "diamond-apps.img"
        self.boot = self.artifacts / "boot.img"
        self.environment = dict(os.environ, OPENSSL=shutil.which("openssl"), J36_UPDATE_KEY=str(self.key))

    def fixtures(self, apps=2 * CHUNK, boot=CHUNK + 512):
        # Protocol fixtures, not a real root filesystem or bootable kernel.
        with self.apps.open("wb") as stream:
            stream.truncate(apps)
            if apps >= 1024:
                stream.write(b"apps first chunk\n")
                stream.seek(apps - 128)
                stream.write(b"apps final chunk\n")
        with self.boot.open("wb") as stream:
            stream.truncate(boot)
            if boot >= 512:
                stream.write(b"boot first chunk\n")
                stream.seek(boot - 128)
                stream.write(b"boot final chunk\n")
        (self.artifacts / "apps-image.json").write_text(json.dumps({"test_fixture": True, "image_bytes": apps}) + "\n")

    def produce(self, success=True):
        result = subprocess.run([sys.executable, str(self.script), str(self.destination), str(self.artifacts),
                                 str(self.loader), str(self.payload)], env=self.environment,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
        return result

    def check_package(self, magic):
        path = self.destination / "update.ctw"
        with path.open("rb") as stream:
            header = stream.read(16)
            self.assertEqual(header[:8], b"-rom1fs-")
            extent = struct.unpack_from(">I", header, 8)[0]
            self.assertEqual(stream.read(16), b"DIAMOND_J36".ljust(16, b"\0"))
            stream.seek(80)
            self.assertEqual(stream.read(16), b"apps.img".ljust(16, b"\0"))
            stream.seek(extent)
            tail = stream.read()
            manifest, signature = tail[:-64], tail[-64:]
            self.assertEqual(manifest[:8], magic)
            declared, apps, boot = struct.unpack_from(">III", manifest, 8)
            self.assertEqual((declared, apps, boot), (extent, self.apps.stat().st_size, self.boot.stat().st_size))
            self.assertEqual(len(manifest), 69 + 32 * (apps // CHUNK + (boot + CHUNK - 1) // CHUNK))
            self.assertEqual(extent, (128 + apps + boot + 1023) & ~1023)
            stream.seek(0)
            digest = hashlib.sha256()
            left = extent
            while left:
                block = stream.read(min(CHUNK, left))
                self.assertTrue(block)
                digest.update(block)
                left -= len(block)
            self.assertEqual(digest.digest(), manifest[37:69])
            offset = 69
            for source, at in ((self.apps, 96), (self.boot, 128 + apps)):
                stream.seek(at)
                with source.open("rb") as original:
                    while block := original.read(CHUNK):
                        self.assertEqual(stream.read(len(block)), block)
                        self.assertEqual(manifest[offset:offset + 32], hashlib.sha256(block).digest())
                        offset += 32
        manifest_file = self.root / "manifest"
        signature_file = self.root / "signature"
        manifest_file.write_bytes(manifest)
        signature_file.write_bytes(signature)
        subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(self.public),
                        "-rawin", "-in", str(manifest_file), "-sigfile", str(signature_file)],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for line in (self.destination / "SHA256SUMS").read_text().splitlines():
            expected, name = line.split("  ", 1)
            with (self.destination / name).open("rb") as stream:
                self.assertEqual(hashlib.file_digest(stream, "sha256").hexdigest(), expected)
        self.assertEqual((self.destination / "apps-image.json").read_bytes(),
                         (self.artifacts / "apps-image.json").read_bytes())
        return path

    @classmethod
    def target_reader(cls):
        if cls.reader is None:
            path = ROOT / "tests/test_compact_ctw.py"
            spec = importlib.util.spec_from_file_location("diamond_compact_ctw_tests", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            directory = cls.tools / "reader"
            cls.reader = module.build_reader(directory, cls.public_der[-32:])
        return cls.reader

    def test_real_compact_producer_signature_chunks_and_target_reader(self):
        self.fixtures()
        result = self.produce()
        self.assertIn("J36CTW02", result.stdout)
        path = self.check_package(b"J36CTW02")
        reader = self.target_reader()
        subprocess.run([str(reader), "--ctw-verify", str(path)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        legacy = subprocess.run([str(reader), "--legacy-authenticate", str(path)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertNotEqual(legacy.returncode, 0)

    def test_real_full_slot_producer_remains_legacy_compatible(self):
        self.fixtures(apps=CAPACITY, boot=512)
        self.produce()
        path = self.check_package(b"J36CTW01")
        subprocess.run([str(self.target_reader()), "--ctw-verify", str(path)], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        subprocess.run([str(self.target_reader()), "--legacy-authenticate", str(path)], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_geometry_rejected_before_publishing(self):
        for apps, boot in ((0, 512), (CHUNK + 512, 512), (CAPACITY + CHUNK, 512),
                           (CHUNK, 0), (CHUNK, 513), (CHUNK, 9 * CHUNK + 512)):
            with self.subTest(apps=apps, boot=boot):
                self.fixtures(apps, boot)
                result = self.produce(success=False)
                self.assertIn("Invalid J36 image geometry", result.stderr)
                self.assertFalse(self.destination.exists())

    def test_signing_key_mismatch_preserves_existing_output(self):
        self.fixtures()
        other = self.root / "other-private.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "Ed25519", "-out", str(other)], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.environment["J36_UPDATE_KEY"] = str(other)
        self.destination.mkdir()
        sentinel = self.destination / "update.ctw"
        sentinel.write_bytes(b"previous package")
        result = self.produce(success=False)
        self.assertIn("Signing key does not match", result.stderr)
        self.assertEqual(sentinel.read_bytes(), b"previous package")
        self.assertEqual([p.name for p in self.destination.iterdir()], ["update.ctw"])


if __name__ == "__main__":
    unittest.main()
