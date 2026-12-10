#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise private APT caches and source-clean dashboard font inputs."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
BOARD = REPO / "device/j36-ultra"


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class PrivateAptCacheTests(unittest.TestCase):
    def test_real_apt_uses_private_binary_caches(self):
        if not shutil.which("apt-cache"):
            self.skipTest("APT is only available on the Linux worker")
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "lists/partial").mkdir(parents=True)
            (root / "status").write_text("")
            (root / "sources").write_text("")
            # Do not load host sources or update hooks in this isolated test.
            (root / "apt.conf").write_text('Dir::Etc::parts "-";\nDir::Etc::main "-";\n')
            env = dict(os.environ, APT_CONFIG=str(root / "apt.conf"))
            script = '''source "$1"
diamond_apt_cache_options "$2/cache"
apt-cache "${DIAMOND_APT_CACHE_OPTIONS[@]}" \\
  -o "Dir::Etc::sourcelist=$2/sources" -o Dir::Etc::sourceparts=- \\
  -o "Dir::State::lists=$2/lists" -o "Dir::State::status=$2/status" \\
  -o Debug::NoLocking=true gencaches
apt-config "${DIAMOND_APT_CACHE_OPTIONS[@]}" dump
'''
            result = subprocess.run(["bash", "-eu", "-c", script, "test",
                                     str(REPO / "device/common/apt-cache.sh"), str(root)],
                                    env=env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("Problem unlinking", result.stderr)
            self.assertIn(f'Dir::Cache::pkgcache "{root}/cache/pkgcache.bin";', result.stdout)
            self.assertIn(f'Dir::Cache::srcpkgcache "{root}/cache/srcpkgcache.bin";', result.stdout)
            self.assertTrue((root / "cache/pkgcache.bin").is_file())

    def test_authenticated_runtime_resolution_scopes_every_apt_command(self):
        runtime = module(REPO / "device/alcatel-9006w/application_runtime.py", "apt_runtime")
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            payload = b"test authenticated package archive"
            digest = hashlib.sha256(payload).hexdigest()
            calls = []

            def run(command, **kwargs):
                calls.append([str(x) for x in command])
                if "--simulate" in command:
                    return "Inst sample (1.0 Debian:stable [armhf])\n"
                if "show" in command:
                    return f"Package: sample\nVersion: 1.0\nArchitecture: armhf\nSHA256: {digest}\n"
                if "--download-only" in command:
                    (root / "archives/sample_1.0_armhf.deb").write_bytes(payload)

            with mock.patch.object(runtime, "run", side_effect=run), mock.patch.object(
                    runtime.subprocess, "check_output", return_value="Package: sample\nVersion: 1.0\nArchitecture: armhf\n"):
                archives, records = runtime.apt_download(root, ["sample"])
            self.assertEqual(len(archives), 1)
            self.assertEqual(records[0]["sha256"], digest)
            self.assertEqual(len(calls), 4)
            for call in calls:
                for setting in ("Dir::Cache", "Dir::Cache::pkgcache", "Dir::Cache::srcpkgcache"):
                    self.assertEqual(sum(x.startswith(setting + "=") for x in call), 1)
                self.assertIn(f"Dir::Cache::pkgcache={root}/cache/pkgcache.bin", call)
                self.assertIn(f"Dir::Cache::srcpkgcache={root}/cache/srcpkgcache.bin", call)
                self.assertIn("APT::Get::AllowUnauthenticated=false", call)

    def test_all_changed_shell_scripts_parse(self):
        for name in ("usb", "mali", "openxcloud", "app-gl", "debug-crypto"):
            with self.subTest(name=name):
                subprocess.run(["bash", "-n", str(BOARD / f"build-{name}.sh")], check=True)


class FontInputTests(unittest.TestCase):
    def snapshot(self, root):
        return {p.name: (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
                for p in (root / "assets/ui").iterdir() if p.is_file()}

    def test_normal_check_needs_no_pillow_and_never_rewrites_source(self):
        before = self.snapshot(BOARD)
        for arguments in ([], ["--check"]):
            subprocess.run([sys.executable, "-S", str(BOARD / "generate-localized-font.py"), *arguments],
                           check=True, capture_output=True, text=True)
        self.assertEqual(self.snapshot(BOARD), before)

    def test_explicit_external_generation_reproduces_committed_outputs(self):
        before = self.snapshot(BOARD)
        with tempfile.TemporaryDirectory() as name:
            subprocess.run([sys.executable, str(BOARD / "generate-localized-font.py"),
                            "--output-dir", name], check=True, capture_output=True, text=True)
            for output in ("font.a8", "localized-glyphs.bin"):
                self.assertEqual((Path(name) / output).read_bytes(), (BOARD / "assets/ui" / output).read_bytes())
        self.assertEqual(self.snapshot(BOARD), before)

    def test_modified_input_or_output_is_reported_without_repairing_source(self):
        receipt = json.loads((BOARD / "assets/ui/font-assets.json").read_text())
        for relative in ("rust/src/localization.tsv", "assets/ui/font.a8"):
            with self.subTest(relative=relative), tempfile.TemporaryDirectory() as name:
                root = Path(name)
                paths = {*receipt["inputs"], *("assets/ui/" + x for x in receipt["outputs"]), "assets/ui/font-assets.json"}
                for path in paths:
                    destination = root / path
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(BOARD / path, destination)
                with (root / relative).open("ab") as output:
                    output.write(b"changed")
                before = self.snapshot(root)
                result = subprocess.run([sys.executable, "-S", str(root / "generate-localized-font.py"), "--check"],
                                        text=True, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("regenerate intentionally", result.stderr)
                self.assertEqual(self.snapshot(root), before)


if __name__ == "__main__":
    unittest.main()
