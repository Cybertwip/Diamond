# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import apps_verity as v
import apps


class VerityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "data.img"
        self.salt = bytes(range(32))

    def seal(self, n):
        with self.path.open("wb") as f:
            for i in range(n):
                f.write(i.to_bytes(4, "little") * 1024)
        fields = v.seal(self.path, 128*v.MIB, salt=self.salt)
        return {**fields, "num_sectors": str(128*v.MIB//512)}

    def test_root_first_tree_matches_hand_computed_two_levels(self):
        fields = self.seal(129)
        H = lambda block: hashlib.sha256(self.salt+block).digest()
        data = self.path.read_bytes()
        leaves = [H(data[i*4096:(i+1)*4096]) for i in range(129)]
        first = b"".join(leaves[:128])
        second = leaves[128] + bytes(4096-32)
        top = H(first)+H(second)+bytes(4096-64)
        self.assertEqual(data[129*4096:132*4096], top+first+second)
        self.assertEqual(fields["verity_root_hash"], H(top).hex())
        self.assertEqual(data[132*4096:], bytes(v.MIB-132*4096))
        self.assertEqual(v.verify(self.path, fields), v.MIB)

    def test_multilevel_geometry_and_capacity(self):
        for n in (2, 128, 129, 16385):
            with self.subTest(n=n):
                fields = self.seal(n)
                self.assertEqual(v.verify(self.path, fields), v.image_bytes(n))
        for mib in (32, 64, 1024, 2048):
            capacity = mib*v.MIB
            self.assertLessEqual(v.image_bytes(v.data_capacity(capacity)//4096), capacity)
            self.assertEqual(v.image_bytes(v.data_capacity(capacity)//4096) % v.MIB, 0)

    def test_data_tree_padding_corruption_rejected(self):
        fields = self.seal(129)
        for offset in (1, 128*4096, 129*4096, 130*4096+15, 132*4096-1, 132*4096, v.MIB-1):
            with self.subTest(offset=offset):
                with self.path.open("r+b") as f:
                    f.seek(offset); old = f.read(1); f.seek(offset); f.write(bytes([old[0]^1]))
                with self.assertRaises(ValueError): v.verify(self.path, fields)
                with self.path.open("r+b") as f:
                    f.seek(offset); f.write(old)
        self.assertEqual(v.verify(self.path, fields), v.image_bytes(129))

    def test_mismatched_root_salt_size_and_geometry(self):
        fields = self.seal(129)
        for changes in ({"verity_root_hash":"a"*64}, {"verity_salt":"b"*64},
                        {"verity_data_blocks":"128"}, {"num_sectors":"16"},
                        {"verity_data_blocks":"000129"}, {"verity_data_blocks":"99999999"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                v.verify(self.path, {**fields, **changes})
        with self.path.open("ab") as f: f.write(b"x")
        with self.assertRaises(ValueError): v.verify(self.path, fields)

    def test_config_rejects_partial_and_unknown_verity_fields(self):
        fields = self.seal(129)
        base = {"board":"alcatel-pixi7", "architecture":"arm", "start_sector":"192",
                "filesystem_uuid":"cf83b238-bad8-4cb9-9e34-50a7f21cf17b", "release_id":"a"*64,
                "manifest_sha256":"b"*64, **fields}
        encode = lambda d: "".join(f"{k}={value}\n" for k,value in d.items()).encode()
        self.assertEqual(apps.validate_config(encode(base)), base)
        for k in v.KEYS:
            d = dict(base); del d[k]
            with self.assertRaises(ValueError): apps.validate_config(encode(d))
        with self.assertRaises(ValueError): apps.validate_config(encode({**base,"verity_ignore_corruption":"1"}))

    def test_tree_rejects_escape_and_hardlink(self):
        root = Path(self.tmp.name)/"tree"
        b = root/"opt/diamond/bin"; r = root/"opt/diamond/runtime"
        b.mkdir(parents=True); r.mkdir()
        for name in ("dashboard", "diamond-target"):
            p = b/name; p.write_bytes(b"exe"); p.chmod(0o755)
        (r/"lib").write_bytes(b"lib")
        (r/"alias").symlink_to("lib")
        v.validate_tree_policy(root)
        (r/"bad").symlink_to("../bin/dashboard")
        with self.assertRaises(ValueError): v.validate_tree_policy(root)
        (r/"bad").unlink()
        os.link(r/"lib",r/"bad")
        with self.assertRaises(ValueError): v.validate_tree_policy(root)

    @unittest.skipUnless(shutil.which("veritysetup"), "cryptsetup-bin not installed")
    def test_cryptsetup_verifies_format_independently(self):
        fields = self.seal(129)
        v.verify_standard(self.path, fields)
        with self.path.open("r+b") as f:
            f.seek(1); f.write(b"X")
        with self.assertRaises(ValueError): v.verify_standard(self.path, fields)

if __name__ == "__main__":
    unittest.main()
