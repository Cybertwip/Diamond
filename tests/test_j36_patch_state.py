# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise read-only dependent-patch proof and the actual J36 worker stack."""
import difflib
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
HELPER = REPO / "device/j36-ultra/kernel_patch_state.py"
SCRIPT = (REPO / "device/j36-ultra/build-in-vm.sh").read_text()
SPEC = importlib.util.spec_from_file_location("j36_patch_state", HELPER)
STATE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(STATE)


def git(tree, *args):
    environment = {key: value for key, value in os.environ.items()
                   if not key.upper().startswith("GIT_")}
    environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                       GIT_CONFIG_SYSTEM=os.devnull)
    return subprocess.run(["git", "-C", str(tree), *args], env=environment,
                          text=True, capture_output=True, check=True)


def snapshot(tree):
    result = {}
    for path in sorted(tree.rglob("*")):
        if path.is_file() and not path.is_symlink():
            result[path.relative_to(tree).as_posix()] = (
                hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mode & 0o7777)
        elif path.is_symlink():
            result[path.relative_to(tree).as_posix()] = ("symlink", os.readlink(path))
    return result


def initialize(tree):
    git(tree, "init", "--quiet", "--template=")
    git(tree, "add", ".")
    git(tree, "-c", "user.name=Patch Test", "-c", "user.email=fixture@example.invalid",
        "commit", "--quiet", "-m", "upstream fixture")


class PatchStateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="j36 patch proof ")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.tree = self.root / "source"
        self.path = self.tree / "drivers/watchdog/example.c"
        self.path.parent.mkdir(parents=True)
        self.base = ("mode = upstream\n" + "".join("unchanged %d\n" % i for i in range(12))
                     + "handshake = upstream\n" + "".join("tail %d\n" % i for i in range(12)))
        self.first = self.base.replace("mode = upstream", "mode = board").replace("handshake = upstream", "handshake = board")
        self.complete = self.first.replace("mode = board", "mode = recovery\nrecovery = enabled")
        self.path.write_text(self.base)
        initialize(self.tree)
        self.patches = []
        for index, (before, after) in enumerate(((self.base, self.first), (self.first, self.complete))):
            patch = self.root / (str(index) + ".patch")
            patch.write_text("".join(difflib.unified_diff(
                before.splitlines(True), after.splitlines(True),
                fromfile="a/drivers/watchdog/example.c", tofile="b/drivers/watchdog/example.c")))
            self.patches.append(patch)
        self.path.write_text(self.complete)

    def assert_rejected_without_writes(self):
        before = snapshot(self.tree)
        with self.assertRaises((STATE.PatchStateError, OSError)):
            STATE.verify_installed_chain(self.tree, self.patches)
        self.assertEqual(snapshot(self.tree), before)

    def test_installed_pair_and_index_are_unchanged(self):
        before = snapshot(self.tree)
        result = STATE.verify_installed_chain(self.tree, self.patches)
        self.assertEqual(result, {"drivers/watchdog/example.c": hashlib.sha256(self.path.read_bytes()).hexdigest()})
        self.assertEqual(snapshot(self.tree), before)

    def test_unrelated_developer_change_is_preserved(self):
        self.path.write_text(self.complete + "\n/* unrelated developer note */\n")
        before = snapshot(self.tree)
        STATE.verify_installed_chain(self.tree, self.patches)
        self.assertEqual(snapshot(self.tree), before)

    def test_missing_predecessor_hunk_is_not_hidden_by_dependent_patch(self):
        self.path.write_text(self.complete.replace("handshake = board", "handshake = changed"))
        self.assert_rejected_without_writes()

    def test_partial_dependent_patch_is_rejected(self):
        self.path.write_text(self.complete.replace("recovery = enabled\n", ""))
        self.assert_rejected_without_writes()

    def test_clean_or_predecessor_only_are_not_falsely_proved(self):
        for contents in (self.base, self.first):
            with self.subTest(contents=contents):
                self.path.write_text(contents)
                self.assert_rejected_without_writes()

    def test_foreign_git_environment_cannot_redirect_scratch_or_index(self):
        foreign = self.root / "foreign"
        foreign.mkdir()
        (foreign / "sentinel").write_text("foreign checkout\n")
        initialize(foreign)
        before_source, before_foreign = snapshot(self.tree), snapshot(foreign)
        environment = dict(os.environ, GIT_DIR=str(foreign / ".git"),
                           GIT_WORK_TREE=str(foreign), GIT_INDEX_FILE=str(foreign / ".git/index"),
                           GIT_CONFIG_COUNT="2", GIT_CONFIG_KEY_0="core.worktree",
                           GIT_CONFIG_VALUE_0=str(foreign),
                           GIT_CONFIG_KEY_1="apply.ignoreWhitespace", GIT_CONFIG_VALUE_1="true",
                           GIT_COMMON_DIR=str(foreign / ".git"))
        result = subprocess.run([sys.executable, str(HELPER), "--source", str(self.tree),
                                 "--patch", str(self.patches[0]), "--patch", str(self.patches[1])],
                                env=environment, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(snapshot(self.tree), before_source)
        self.assertEqual(snapshot(foreign), before_foreign)

    def test_symlinked_source_file_is_rejected(self):
        external = self.root / "external.c"
        external.write_text(self.complete)
        self.path.unlink()
        self.path.symlink_to(external)
        self.assert_rejected_without_writes()
        self.assertEqual(external.read_text(), self.complete)

    def test_symlinked_source_parent_is_rejected(self):
        original = self.path.parent
        moved = self.root / "external-directory"
        original.rename(moved)
        original.symlink_to(moved, target_is_directory=True)
        self.assert_rejected_without_writes()
        self.assertEqual((moved / "example.c").read_text(), self.complete)

    def test_symlinked_patch_is_rejected(self):
        original = self.patches[1]
        moved = self.root / "external.patch"
        original.rename(moved)
        original.symlink_to(moved)
        self.assert_rejected_without_writes()

    def test_unsafe_or_unsupported_patch_paths_are_rejected(self):
        good = self.patches[1].read_text()
        for target in ("../outside", "/absolute", "drivers/../outside", "drivers//example.c",
                       ".git/config", "drivers/.git/config", "drivers/./example.c", "quoted name.c"):
            with self.subTest(target=target):
                self.patches[1].write_text(good.replace("drivers/watchdog/example.c", target))
                self.assert_rejected_without_writes()
        self.patches[1].write_text(good)
        for prefix in ("new file mode 120000\n", "old mode 100644\nnew mode 120000\n",
                       "rename from other.c\n", "GIT binary patch\n"):
            with self.subTest(prefix=prefix):
                self.patches[1].write_text(prefix + good)
                self.assert_rejected_without_writes()

    def test_mismatching_diff_header_is_rejected(self):
        self.patches[1].write_text("diff --git a/other.c b/other.c\n" + self.patches[1].read_text())
        self.assert_rejected_without_writes()

    def test_concurrent_source_change_is_reported_without_overwriting_it(self):
        original_run = STATE._run_git
        calls = 0
        def changing_run(tree, *arguments):
            nonlocal calls
            result = original_run(tree, *arguments)
            calls += 1
            if calls == 4:
                self.path.write_text(self.complete + "concurrent change\n")
            return result
        with mock.patch.object(STATE, "_run_git", changing_run):
            with self.assertRaisesRegex(STATE.PatchStateError, "source changed"):
                STATE.verify_installed_chain(self.tree, self.patches)
        self.assertEqual(self.path.read_text(), self.complete + "concurrent change\n")


KERNEL_SOURCE = os.environ.get("J36_TEST_KERNEL_SOURCE")


@unittest.skipUnless(KERNEL_SOURCE, "Set J36_TEST_KERNEL_SOURCE for actual full-stack Git integration")
class RealJ36PatchStackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kernel = Path(KERNEL_SOURCE)
        cls.call_lines = [line for line in SCRIPT.splitlines() if line.startswith("apply_kernel_patch ")]
        cls.patch_paths = [REPO / "device/j36-ultra/linux" / shlex.split(line)[1]
                           for line in cls.call_lines]
        targets = set()
        for patch in cls.patch_paths:
            targets.update(STATE._patch_targets(patch.read_bytes()))
        cls.base_files = {name: git(cls.kernel, "show", "HEAD:" + name).stdout for name in targets}
        cls.upstream_commit = git(cls.kernel, "rev-parse", "HEAD").stdout.strip()
        start = SCRIPT.index("apply_kernel_patch() {")
        end = SCRIPT.index("\n}\n", start) + 2
        cls.function = SCRIPT[start:end]

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="j36 real patch stack ")
        self.addCleanup(self.temporary.cleanup)
        self.tree = Path(self.temporary.name) / "kernel"
        self.tree.mkdir()
        for name, contents in self.base_files.items():
            path = self.tree / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents)
        initialize(self.tree)

    def worker(self):
        body = ("set -euo pipefail\nlog() { echo \"$*\"; }\n"
                "die() { echo \"$*\" >&2; exit 1; }\n" + self.function + "\n" +
                "\n".join(self.call_lines) + "\n")
        environment = {key: value for key, value in os.environ.items()
                       if not key.upper().startswith("GIT_")}
        environment.update(ROOT=str(REPO), KERNEL_SRC=str(self.tree), KERNEL_BRANCH="linux-6.12.y",
                           GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
        return subprocess.run(["bash", "-c", body], env=environment, text=True, capture_output=True)

    def apply_complete(self):
        result = self.worker()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_complete_patch_stack_second_pass_is_unchanged(self):
        self.assertEqual(len(self.patch_paths), 13)
        self.apply_complete()
        before = snapshot(self.tree)
        second = self.worker()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("read-only chain check", second.stdout)
        self.assertIn("beneath 0013-musb-j36-idle.patch", second.stdout)
        self.assertEqual(snapshot(self.tree), before)

    def test_charger_patch_keeps_upstream_irq_drain_before_j36_irq_release(self):
        self.apply_complete()
        core = (self.tree / "drivers/usb/musb/musb_core.c").read_text()
        teardown = core[core.index("/* Stop the board PHY"):].split("musb_platform_exit(musb);", 1)[0]
        self.assertLess(teardown.index("phy_set_mode("), teardown.index("musb_host_cleanup("))
        release = teardown.index("free_irq(musb->nIrq, musb);")
        self.assertLess(teardown.index("musb_disable_interrupts("), release)
        self.assertLess(release, teardown.index("musb->nIrq = -1;"))
        if "synchronize_irq(musb->nIrq);" in self.base_files["drivers/usb/musb/musb_core.c"].split("musb_exit_debugfs(musb);")[-1]:
            self.assertLess(teardown.index("synchronize_irq(musb->nIrq);"), release)

    def test_predecessor_only_tree_completes_and_then_remains_unchanged(self):
        predecessor = REPO / "device/j36-ultra/linux/0007-watchdog-mt6592-preloader-handshake.patch"
        git(self.tree, "apply", str(predecessor))
        self.apply_complete()
        before = snapshot(self.tree)
        self.apply_complete()
        self.assertEqual(snapshot(self.tree), before)

    def test_unrelated_edits_in_watchdog_and_another_file_are_preserved(self):
        self.apply_complete()
        for name in ("drivers/watchdog/mtk_wdt.c", "drivers/mmc/host/mtk-sd.c"):
            path = self.tree / name
            path.write_text(path.read_text() + "\n/* unrelated developer sentinel */\n")
        before = snapshot(self.tree)
        self.apply_complete()
        self.assertEqual(snapshot(self.tree), before)

    def test_damaged_predecessor_and_partial_dependent_are_rejected_without_writes(self):
        self.apply_complete()
        watchdog = self.tree / "drivers/watchdog/mtk_wdt.c"
        complete = watchdog.read_text()
        for damaged in (
            complete.replace("#define WDT_NONRST_KERNEL_INIT\tBIT(2)", "#define WDT_NONRST_KERNEL_INIT\tBIT(3)"),
            complete.replace('#include "j36_brom.h"\n', ""),
        ):
            with self.subTest(damaged=hashlib.sha256(damaged.encode()).hexdigest()):
                self.assertNotEqual(damaged, complete)
                watchdog.write_text(damaged)
                before = snapshot(self.tree)
                result = self.worker()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("existing changes were preserved", result.stderr)
                self.assertEqual(snapshot(self.tree), before)


if __name__ == "__main__":
    unittest.main()
