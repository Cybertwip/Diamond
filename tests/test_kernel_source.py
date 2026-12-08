# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Shared kernel-source selection, using tiny local Git repositories only."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
HELPER = REPO / "device/common/kernel_source.py"
spec = importlib.util.spec_from_file_location("diamond_kernel_source", HELPER)
kernel_source = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kernel_source)


class KernelSourceSelection(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="diamond kernel source ")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.upstream = self.root / "upstream linux"
        self.upstream.mkdir()
        self.git("init", self.upstream)
        self.git("-C", self.upstream, "config", "user.email", "fixture@example.invalid")
        self.git("-C", self.upstream, "config", "user.name", "Kernel Source Test")
        self.git("-C", self.upstream, "checkout", "-b", kernel_source.DEFAULT_BRANCH)
        self.first = self.commit_version(121)
        self.url = str(self.upstream)
        self.cache = self.root / "shared cache"
        self.j36 = self.root / "j36 work" / "kernel-sources"
        self.alcatel = self.root / "alcatel work" / "kernel-sources"

    def git(self, *arguments):
        result = subprocess.run(["git", *map(str, arguments)], text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def commit_version(self, sublevel):
        (self.upstream / "Makefile").write_text(
            f"VERSION = 6\nPATCHLEVEL = 12\nSUBLEVEL = {sublevel}\nEXTRAVERSION =\nNAME = fixture\n")
        (self.upstream / "driver.c").write_text("/* upstream driver */\n")
        self.git("-C", self.upstream, "add", "Makefile", "driver.c")
        self.git("-C", self.upstream, "commit", "-m", f"Linux 6.12.{sublevel}")
        return self.git("-C", self.upstream, "rev-parse", "HEAD")

    def prepare(self, work=None, **kwargs):
        return kernel_source.prepare(self.cache, work or self.j36,
                                     url=self.url, **kwargs)

    def test_two_boards_share_upstream_commit_but_not_modified_sources(self):
        j36 = self.prepare()
        j36_source = Path(j36["source_directory"])
        (j36_source / "driver.c").write_text("/* J36-specific hardware code */\n")
        alcatel = self.prepare(self.alcatel)
        self.assertEqual(j36["commit"], self.first)
        self.assertEqual(j36["commit"], alcatel["commit"])
        self.assertEqual(j36["cache_directory"], alcatel["cache_directory"])
        self.assertNotEqual(j36["source_directory"], alcatel["source_directory"])
        self.assertEqual((Path(alcatel["source_directory"]) / "driver.c").read_text(),
                         "/* upstream driver */\n")
        self.assertEqual(j36["version"], "6.12.121")
        self.assertTrue(j36["fetched"])
        self.assertFalse(alcatel["fetched"])
        self.assertFalse(j36["source_snapshot_bundled"])

    def test_update_selects_branch_head_and_preserves_dirty_previous_tree(self):
        old = self.prepare()
        old_source = Path(old["source_directory"])
        (old_source / "driver.c").write_text("/* user work that must survive */\n")
        (old_source / "new-driver.c").write_text("/* untracked user work */\n")
        second = self.commit_version(122)
        cached = self.prepare()
        self.assertEqual(cached["commit"], self.first)
        self.assertTrue(cached["source_dirty"])
        current = self.prepare(update=True)
        self.assertEqual(current["commit"], second)
        self.assertEqual(current["version"], "6.12.122")
        self.assertNotEqual(current["source_directory"], str(old_source))
        self.assertEqual(current["preserved_source_directory"], str(old_source))
        self.assertTrue(current["preserved_source_dirty"])
        self.assertEqual((old_source / "driver.c").read_text(), "/* user work that must survive */\n")
        self.assertEqual((old_source / "new-driver.c").read_text(), "/* untracked user work */\n")
        self.assertEqual(self.git("-C", old_source, "rev-parse", "HEAD"), self.first)
        self.assertFalse(current["source_dirty"])

    def test_refresh_once_then_both_boards_select_same_cached_head(self):
        self.prepare()
        second = self.commit_version(122)
        refreshed = kernel_source.refresh(self.cache, self.url)
        self.assertEqual(refreshed["commit"], second)
        self.assertNotIn("source_directory", refreshed)
        self.commit_version(123)
        j36, alcatel = self.prepare(), self.prepare(self.alcatel)
        self.assertEqual(j36["commit"], second)
        self.assertEqual(alcatel["commit"], second)
        self.assertFalse(j36["fetched"])
        self.assertFalse(alcatel["fetched"])

    def test_custom_branch_can_change_version_without_changing_default(self):
        self.git("-C", self.upstream, "checkout", "-b", "maintainer/next")
        (self.upstream / "Makefile").write_text("VERSION = 7\nPATCHLEVEL = 1\nSUBLEVEL = 0\nEXTRAVERSION = -rc1\n")
        self.git("-C", self.upstream, "add", "Makefile")
        self.git("-C", self.upstream, "commit", "-m", "future maintainer branch")
        custom = self.prepare(branch="maintainer/next")
        self.assertEqual(custom["version"], "7.1.0-rc1")
        self.assertEqual(custom["branch"], "maintainer/next")
        ordinary = self.prepare()
        self.assertEqual(ordinary["commit"], self.first)
        self.assertEqual(ordinary["version"], "6.12.121")

    def test_changed_checkout_head_fails_instead_of_resetting_user_commit(self):
        report = self.prepare()
        source = Path(report["source_directory"])
        self.git("-C", source, "config", "user.email", "fixture@example.invalid")
        self.git("-C", source, "config", "user.name", "Kernel Source Test")
        (source / "driver.c").write_text("/* committed local changes */\n")
        self.git("-C", source, "add", "driver.c")
        self.git("-C", source, "commit", "-m", "local work")
        custom = self.git("-C", source, "rev-parse", "HEAD")
        with self.assertRaisesRegex(ValueError, "HEAD was changed; no reset"):
            self.prepare()
        self.assertEqual(self.git("-C", source, "rev-parse", "HEAD"), custom)
        self.assertEqual((source / "driver.c").read_text(), "/* committed local changes */\n")

    def test_changed_cache_origin_is_preserved_and_rejected(self):
        report = self.prepare()
        bare = Path(report["cache_directory"])
        self.git("--git-dir", bare, "remote", "set-url", "origin", "user-modified-origin")
        with self.assertRaisesRegex(ValueError, "origin was changed"):
            self.prepare()
        self.assertEqual(self.git("--git-dir", bare, "remote", "get-url", "origin"),
                         "user-modified-origin")

    def test_cache_and_sources_must_be_separate(self):
        with self.assertRaisesRegex(ValueError, "separate directories"):
            self.prepare(self.cache / "sources")
        with self.assertRaisesRegex(ValueError, "separate directories"):
            kernel_source.prepare(self.j36 / "cache", self.j36, url=self.url)

    def test_cli_refresh_and_prepare_emit_machine_readable_receipts(self):
        refreshed = subprocess.run([sys.executable, str(HELPER), "--cache", str(self.cache),
                                   "--url", self.url, "--refresh-only"], text=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(refreshed.returncode, 0, refreshed.stderr)
        self.assertEqual(json.loads(refreshed.stdout)["commit"], self.first)
        prepared = subprocess.run([sys.executable, str(HELPER), "--cache", str(self.cache),
                                  "--url", self.url, "--work-source", str(self.j36)], text=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        report = json.loads(prepared.stdout)
        self.assertEqual(report, json.loads((self.j36 / "kernel-source.json").read_text()))
        self.assertTrue((Path(report["source_directory"]) / "Makefile").is_file())


if __name__ == "__main__":
    unittest.main()
