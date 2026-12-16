# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
import copy
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import component_ota as ota


def component(id_, data):
    digest = hashlib.sha256(data).hexdigest()
    return {"id": id_, "version": "2.0", "size": len(data), "sha256": digest,
            "path": "blobs/" + digest}


class OTATests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keydir = tempfile.TemporaryDirectory()
        folder = Path(cls.keydir.name)
        cls.secret = folder/"private.pem"
        public = folder/"release.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt",
                        "rsa_keygen_bits:2048", "-out", str(cls.secret)],
                       check=True, capture_output=True)
        subprocess.run(["openssl", "pkey", "-in", str(cls.secret), "-pubout", "-out", str(public)],
                       check=True, capture_output=True)
        cls.public = public
        cls.boot = b"b" * 2048
        cls.apps = b"a" * ota.MIB

    @classmethod
    def tearDownClass(cls):
        cls.keydir.cleanup()

    def signed(self, obj):
        raw = obj if isinstance(obj, bytes) else json.dumps(obj, separators=(",", ":")).encode()
        return raw, subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(self.secret)],
                                   input=raw, check=True, capture_output=True).stdout

    def manifest(self, board="j36-ultra", sequence=8):
        return {"schema": 1, "board": board, "channel": "stable", "sequence": sequence,
                "components": [component("kernel", self.boot), component("apps", self.apps)]}

    def load(self, obj, board="j36-ultra"):
        return ota.load_signed(*self.signed(obj), self.public.read_bytes(), board, "stable")

    def test_reject_tampering_and_duplicate_members(self):
        obj = self.manifest()
        raw, sig = self.signed(obj)
        with self.assertRaisesRegex(ValueError, "signature"):
            ota.load_signed(raw+b" ", sig, self.public.read_bytes(), "j36-ultra", "stable")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.load(raw.replace(b'"sequence":8', b'"sequence":8,"sequence":9'))

    def test_reject_invalid_manifest_targets_alignment_and_paths(self):
        for mutate in (lambda m: m.update(channel="beta"),
                       lambda m: m.update(sequence=True),
                       lambda m: m["components"].append(m["components"][0]),
                       lambda m: m["components"][0].update(path="blobs/../../file"),
                       lambda m: m["components"][0].update(id="userdata"),
                       lambda m: m["components"][0].update(size=513)):
            obj = self.manifest()
            mutate(obj)
            with self.subTest(obj=obj), self.assertRaises(ValueError):
                self.load(obj)

    def test_incremental_selection_and_replay_gate(self):
        old = self.manifest(sequence=7)
        new = copy.deepcopy(old)
        new["sequence"] = 8
        new["components"][0] = component("kernel", b"k"*2048)
        previous = self.load(old)
        latest = self.load(new)
        self.assertEqual(ota.plan_update(latest, previous, "j36-ultra"), ["kernel"])
        self.assertEqual(ota.plan_update(latest, latest, "j36-ultra"), [])
        with self.assertRaisesRegex(ValueError, "rollback"):
            ota.plan_update(previous, latest, "j36-ultra")
        with self.assertRaisesRegex(ValueError, "reuses"):
            ota.plan_update((7, latest[1]), previous, "j36-ultra")

    def test_pixi_requires_pair_even_for_one_changed_image(self):
        old = self.manifest("alcatel-pixi7", 7)
        new = copy.deepcopy(old)
        new["sequence"] = 8
        new["components"][1] = component("apps", b"x"*ota.MIB)
        a, b = self.load(old, old["board"]), self.load(new, old["board"])
        self.assertEqual(ota.plan_update(b, a, old["board"]), ["apps", "kernel"])
        new["components"].pop()
        with self.assertRaisesRegex(ValueError, "matched"):
            self.load(new, old["board"])

    def test_archive_rejects_unexpected_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            archive = path/"metadata.zip"
            with zipfile.ZipFile(archive, "w") as f:
                f.writestr("../release.json", b"bad")
                f.writestr("SHA256SUMS", b"x")
                f.writestr("MVIIFlash.bin", b"x")
            with self.assertRaisesRegex(ValueError, "unexpected"):
                ota.unpack_metadata(archive, path, "j36-ultra")

    def test_local_feed_preflight_fetches_only_changed_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            feed_dir = root/"feed"
            blobs = feed_dir/"blobs"
            blobs.mkdir(parents=True)
            old = self.manifest(sequence=7)
            new = copy.deepcopy(old)
            new["sequence"] = 8
            updated = b"k"*2048
            boot, apps = component("kernel", updated), old["components"][1]
            new["components"][0] = boot
            meta = io.BytesIO()
            with zipfile.ZipFile(meta, "w") as f:
                f.writestr("release.json", json.dumps({"board": "j36-ultra", "images": {
                    label: {"filename": filename, "size_bytes": item["size"], "sha256": item["sha256"]}
                    for label, filename, item in [("diamond", "boot.img", boot),
                                                   ("apps", "diamond-apps.img", apps)]}}))
                f.writestr("SHA256SUMS", "fixture; checked by actual native preflight")
                f.writestr("MVIIFlash.bin", "mock loader")
            contents = meta.getvalue()
            metadata = component(ota.METADATA, contents)
            new["components"].append(metadata)
            for item, data in ((boot, updated), (metadata, contents)):
                (feed_dir/item["path"]).write_bytes(data)
            release = feed_dir/"stable"/"j36-ultra"
            release.mkdir(parents=True)
            for obj, where in ((old, root), (new, release)):
                raw, sig = self.signed(obj)
                (where/"latest.json").write_bytes(raw)
                (where/"latest.json.sig").write_bytes(sig)
            calls = []
            real = subprocess.run

            def native(cmd, **kwargs):
                if Path(cmd[0]).name != "flash":
                    return real(cmd, **kwargs)
                calls.append(cmd)
                stage = Path(cmd[cmd.index("--package")+1])
                self.assertEqual((stage/"boot.img").read_bytes(), updated)
                self.assertFalse((stage/"diamond-apps.img").exists())
                self.assertEqual((stage/"MVIIFlash.bin").read_bytes(), b"mock loader")

            args = ["j36-ultra", "--feed-dir", str(feed_dir), "--installed", str(root/"latest.json"),
                    "--key", str(self.public), "--cache", str(root/"cache")]
            with patch.object(ota.subprocess, "run", side_effect=native):
                ota.main(args+["--preflight"])
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][-1], "--dry-run")
                self.assertEqual(calls[0][1:3], ["j36-ultra", "diamond"])
                with patch.object(ota.subprocess, "run", side_effect=native):
                    ota.main(args+["--apply", "--yes", "--receipt", str(root/"installed")])
                self.assertEqual([c[-1] for c in calls], ["--dry-run", "--dry-run", "--yes"])
                self.assertTrue(all("--verify" in c for c in calls))
                self.assertEqual((root/"installed"/"latest.json").read_bytes(), (release/"latest.json").read_bytes())
            self.assertFalse((root/"cache"/apps["sha256"]).exists())

    def test_bad_digest_and_truncated_blob_never_pass(self):
        item = component("kernel", b"abc")
        for data in (b"ab", b"abd", b"abcd"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                ota.verify_blob(io.BytesIO(data), item)

    def test_native_dry_runs_all_before_writes(self):
        with patch.object(ota.subprocess, "run",
                          side_effect=[None, subprocess.CalledProcessError(1, ["flash"])]) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                ota.run_native(Path("/unused/flash"), "alcatel-pixi7", Path("/unused/package"),
                               ["apps", "kernel"], True, True, None)
            self.assertEqual(len(run.call_args_list), 2)
            self.assertTrue(all("--dry-run" in x.args[0] for x in run.call_args_list))
            self.assertTrue(all("--verify" in x.args[0] for x in run.call_args_list))


if __name__ == "__main__":
    unittest.main()
