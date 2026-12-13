# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise fake sysfs/RAM preparation and native fake dashboard processes.

The BusyBox stand-in records mknod requests without creating any device node.
No test mounts filesystems, opens hardware or runs an ARM executable.
"""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

BOARD = Path(__file__).resolve().parents[1]
SCRIPT = BOARD / "runtime/diamond-session.sh"


class DiamondSessionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.sysroot = self.root / "sys"
        self.dev = self.root / "dev"
        self.runtime = self.root / "run"
        self.storage = self.root / "storage"
        self.sysroot.mkdir()
        self.dev.mkdir()
        self.calls = self.root / "calls.jsonl"
        self.launches = self.root / "launches.jsonl"
        self.busybox = self.root / "busybox-fake"
        commands = {name: shutil.which(name) for name in ("cat", "mkdir", "ln", "readlink", "grep")}
        self.busybox.write_text(f"""#!{sys.executable} -S
import json, os, sys, time
with open({str(self.calls)!r}, 'a') as stream:
    stream.write(json.dumps(sys.argv[1:]) + '\\n')
applet = sys.argv[1]
if applet in ('mknod', 'chmod', 'chown'):
    # Record the requested operation only; never create a real node.
    sys.exit(0)
if applet == 'sleep':
    time.sleep(0.05)
    sys.exit(0)
commands = {commands!r}
if applet not in commands or commands[applet] is None:
    sys.exit(99)
os.execv(commands[applet], [commands[applet], *sys.argv[2:]])
""")
        self.busybox.chmod(0o755)
        self.dashboard = self.root / "fake-dashboard"
        self.dashboard.write_text(f"""#!{sys.executable} -S
import json, os, sys, time
with open({str(self.launches)!r}, 'a') as stream:
    stream.write(json.dumps({{'argv':sys.argv[1:], 'pid':os.getpid()}}) + '\\n')
time.sleep(30)
""")
        self.dashboard.chmod(0o755)
        self.env = {**os.environ, "DIAMOND_BUSYBOX": str(self.busybox),
                    "DIAMOND_SYS_ROOT": str(self.sysroot), "DIAMOND_DEV_ROOT": str(self.dev),
                    "DIAMOND_RUN_ROOT": str(self.runtime), "DIAMOND_STORAGE_ROOT": str(self.storage),
                    "DIAMOND_DASHBOARD": str(self.dashboard)}
        self.env.pop("DIAMOND_ROTATION", None)

    def tearDown(self):
        self.temporary.cleanup()

    def run_session(self, *args, **environment):
        return subprocess.run(["sh", str(SCRIPT), *args], env={**self.env, **environment},
                              capture_output=True, text=True, timeout=5)

    def recorded(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()] if self.calls.exists() else []

    def attribute(self, name, value):
        path = self.sysroot / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)

    def test_no_node_fixture_prepares_ram_state_without_running_dashboard(self):
        result = self.run_session("--prepare-only")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for relative in ("diagnostics", "diamond-userdata/diamond", "diamond-userdata/Files"):
            self.assertTrue((self.runtime / relative).is_dir())
        self.assertEqual((self.runtime / "diamond-preferences-ready").read_text(), "ram\n")
        self.assertEqual((self.runtime / "diamond-storage-kind").read_text(), "ram\n")
        self.assertTrue((self.storage / "Device").is_symlink())
        self.assertEqual((self.storage / "Device").resolve(), self.runtime / "diamond-userdata/Files")
        self.assertFalse(self.launches.exists())
        self.assertFalse(any(call[0] in ("mknod", "mount", "dd", "rm") for call in self.recorded()))

    def test_repeat_preparation_preserves_existing_preferences_and_device_files(self):
        self.assertEqual(self.run_session("--prepare-only").returncode, 0)
        settings = self.runtime / "diamond-userdata/diamond/alcatel-ui.settings"
        settings.write_text("theme=light\nrotation=90\n")
        document = self.runtime / "diamond-userdata/Files/keep.txt"
        document.write_text("user content")
        self.assertEqual(self.run_session("--prepare-only").returncode, 0)
        self.assertEqual(settings.read_text(), "theme=light\nrotation=90\n")
        self.assertEqual(document.read_text(), "user content")

    def test_existing_regular_fb_and_input_targets_are_preserved(self):
        for attribute, target in (("class/graphics/fb0/dev", "fb0"), ("class/input/event5/dev", "input/event5")):
            with self.subTest(target=target):
                # Each case has only its corresponding sysfs device exposed.
                shutil.rmtree(self.sysroot)
                self.sysroot.mkdir()
                self.attribute(attribute, "29:0\n" if target == "fb0" else "13:69\n")
                path = self.dev / target
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("keep this regular file")
                self.calls.unlink(missing_ok=True)
                result = self.run_session("--prepare-only")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Existing non-character device preserved", result.stdout)
                self.assertEqual(path.read_text(), "keep this regular file")
                self.assertFalse(any(call[0] in ("mknod", "chmod", "rm") for call in self.recorded()))

    def test_dangling_target_symlink_is_preserved(self):
        self.attribute("class/graphics/fb0/dev", "29:0\n")
        link = self.dev / "fb0"
        link.symlink_to(self.root / "missing-target")
        result = self.run_session("--prepare-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(link.is_symlink())
        self.assertFalse((self.root / "missing-target").exists())
        self.assertFalse(any(call[0] == "mknod" for call in self.recorded()))

    def test_storage_device_file_is_not_replaced_by_a_symlink(self):
        self.storage.mkdir()
        existing = self.storage / "Device"
        existing.write_text("existing file")
        result = self.run_session("--prepare-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(existing.is_file())
        self.assertFalse(existing.is_symlink())
        self.assertEqual(existing.read_text(), "existing file")

    def test_malformed_device_numbers_never_reach_mknod(self):
        for value in ("", "29", ":0", "29:", "29:0:1", "-1:0", "29:-1", "29: 0",
                      "abc:0", "29:0;echo injected", "29:0\n7:1", "29:0\r"):
            with self.subTest(value=value):
                self.attribute("class/graphics/fb0/dev", value)
                self.calls.unlink(missing_ok=True)
                result = self.run_session("--prepare-only")
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(any(call[0] == "mknod" for call in self.recorded()))
                self.assertFalse((self.dev / "fb0").exists())

    def test_valid_sysfs_numbers_are_forwarded_without_creating_real_nodes(self):
        self.attribute("class/graphics/fb0/dev", "29:0\n")
        self.attribute("class/input/event5/dev", "13:69\n")
        self.attribute("class/input/event5-extra/dev", "13:70\n")
        result = self.run_session("--prepare-only")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        requests = [call for call in self.recorded() if call[0] == "mknod"]
        self.assertEqual(requests, [["mknod", str(self.dev / "fb0"), "c", "29", "0"],
                                    ["mknod", str(self.dev / "input/event5"), "c", "13", "69"]])
        self.assertFalse((self.dev / "fb0").exists())

    def test_invalid_rotation_and_arguments_fail_before_preparation(self):
        for arguments, environment in ((("--unknown",), {}), (("--prepare-only", "extra"), {}),
                                        (("--prepare-only",), {"DIAMOND_ROTATION": "45"}),
                                        (("--prepare-only",), {"DIAMOND_ROTATION": "90;echo bad"})):
            with self.subTest(arguments=arguments, environment=environment):
                result = self.run_session(*arguments, **environment)
                self.assertEqual(result.returncode, 2)
                self.assertFalse(self.runtime.exists())
                self.assertFalse(self.calls.exists())

    def prepared_data(self, kind="emmc"):
        base = self.runtime / "diamond-data"
        for name in ("native", "apps", "media", "system"):
            (base / name).mkdir(parents=True, exist_ok=True)
        (base / "status.json").write_text(json.dumps({"persistent": kind == "emmc", "kind": "ext4" if kind == "emmc" else kind}, separators=(",", ":")))
        (self.runtime / "diamond-storage-kind").write_text(kind + "\n")
        return base

    def test_prepared_persistent_state_maps_exact_runtime_folders_and_survives_repeat(self):
        base = self.prepared_data()
        (base / "native/diamond").mkdir()
        settings = base / "native/diamond/alcatel-ui.settings"
        settings.write_text("theme=light\nrotation=270\n")
        (base / "media/movie.mkv").write_text("existing media")
        for _ in range(2):
            result = self.run_session("--prepare-only")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.runtime / "diamond-userdata/diamond").resolve(), base / "native/diamond")
        self.assertEqual((self.storage / "Device").resolve(), base / "media")
        self.assertEqual((self.runtime / "diamond-preferences-ready").read_text(), "emmc\n")
        self.assertEqual(settings.read_text(), "theme=light\nrotation=270\n")
        self.assertEqual((base / "media/movie.mkv").read_text(), "existing media")

    def test_native_preference_symlink_is_not_followed_or_chowned(self):
        base = self.prepared_data()
        outside = self.root / "outside"
        outside.mkdir()
        original = outside / "keep.txt"
        original.write_text("preserve outside data")
        (base / "native/diamond").symlink_to(outside)
        result = self.run_session("--prepare-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((base / "native/diamond").is_symlink())
        self.assertEqual(original.read_text(), "preserve outside data")
        self.assertFalse(any(call[0] == "chown" for call in self.recorded()))

    def test_existing_preferences_directory_is_preserved_instead_of_silently_redirected(self):
        self.prepared_data()
        existing = self.runtime / "diamond-userdata/diamond"
        existing.mkdir(parents=True)
        (existing / "settings").write_text("keep old state")
        result = self.run_session("--prepare-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(existing.is_symlink())
        self.assertEqual((existing / "settings").read_text(), "keep old state")

    def test_storage_failure_keeps_recovery_preferences_ram_without_masking_unavailable_marker(self):
        self.prepared_data("unavailable")
        result = self.run_session("--prepare-only")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.runtime / "diamond-storage-kind").read_text(), "unavailable\n")
        self.assertEqual((self.runtime / "diamond-preferences-ready").read_text(), "ram\n")
        self.assertEqual((self.storage / "Device").resolve(), self.runtime / "diamond-userdata/Files")

    def test_default_launch_preserves_saved_orientation_and_explicit_overrides(self):
        for rotation, expected in ((None, []), ("", []), ("0", ["--rotation", "90"]),
                                    ("180", ["--rotation", "270"]), ("90", ["--rotation", "90"])):
            with self.subTest(rotation=rotation):
                self.launches.unlink(missing_ok=True)
                environment = self.env.copy()
                if rotation is not None:
                    environment["DIAMOND_ROTATION"] = rotation
                process = subprocess.Popen(["sh", str(SCRIPT)], env=environment,
                                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, text=True, start_new_session=True)
                try:
                    deadline = time.monotonic() + 4
                    record = None
                    while time.monotonic() < deadline:
                        if self.launches.exists():
                            text = self.launches.read_text()
                            if text.endswith("\n"):
                                record = json.loads(text.splitlines()[0])
                                break
                        if process.poll() is not None:
                            stdout, stderr = process.communicate()
                            self.fail(f"supervisor stopped before fake dashboard launch: {stdout} {stderr}")
                        time.sleep(0.01)
                    self.assertIsNotNone(record, "fake dashboard did not launch")
                    self.assertEqual(record["argv"], expected)
                    process.terminate()
                    stdout, stderr = process.communicate(timeout=3)
                    self.assertEqual(process.returncode, 0, stdout + stderr)
                    # stop() waits for its child, so no sleeping fake dashboard
                    # is left behind after a clean supervisor termination.
                    with self.assertRaises(ProcessLookupError):
                        os.kill(record["pid"], 0)
                finally:
                    if process.poll() is None:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.communicate(timeout=3)


if __name__ == "__main__":
    unittest.main()
