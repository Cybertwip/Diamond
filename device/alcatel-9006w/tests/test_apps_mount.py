# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Alcatel apps mounting against fixture files and a recording command shim.

No test opens a block device, performs a mount, requests USB or reboots. Optional
DIAMOND_TEST_ARM_BUSYBOX + QEMU_ARM run read-only applets in the actual ARM runtime.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


BOARD = Path(__file__).resolve().parents[1]
SCRIPT = BOARD / "runtime/apps-mount.sh"


class AppsMountTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="diamond-apps-fixture-")
        self.root = Path(self.temporary.name)
        for name in ("etc", "dev", "proc", "run", "sbin", "opt/diamond/bin", "sys/class/block"):
            (self.root / name).mkdir(parents=True)
        (self.root / "diamond-apps-mount-fixture-v1").touch()
        (self.root / "proc/mounts").write_text("")
        self.fallback = self.root / "opt/diamond/bin/dashboard"
        self.fallback.write_text("embedded fallback remains available\n")
        self.calls = self.root / "calls.jsonl"
        helper = self.root / "sbin/diamond-target"
        helper.write_text(f"""#!{sys.executable}
import json, os, sys
with open({str(self.calls)!r}, 'a') as stream:
    stream.write(json.dumps(sys.argv[1:]) + '\\n')
raise SystemExit('Unexpected boot helper: ' + sys.argv[1])
""")
        helper.chmod(0o755)
        self.image = self.root / "image-content"
        for name in ("etc", "opt/diamond/bin", "opt/diamond/share", "opt/diamond/runtime"):
            (self.image / name).mkdir(parents=True)
        self.release_id = "a" * 64
        self.uuid = "12345678-90ab-cdef-1234-567890abcdef"
        for name, data in {
            "etc/diamond-apps-release": self.release_id + "\n",
            "etc/diamond-apps-board": "diamond-tablet\narm\n",
            "opt/diamond/bin/diamond-app-supervisor": "generic supervisor\n",
            "opt/diamond/share/ordinary file.txt": "a normal filename may contain a space\n",
        }.items():
            (self.image / name).write_text(data)
        (self.image / "opt/diamond/bin/diamond-app-supervisor").chmod(0o755)
        self.config = {
            "board": "alcatel-pixi7", "architecture": "arm", "start_sector": "1048576",
            "num_sectors": "2097152", "filesystem_uuid": self.uuid,
            "release_id": self.release_id,
        }
        self.rebuild_manifest()
        self.add_partition("mmcblk0", 25)
        commands = {name: shutil.which(name) for name in (
            "cat", "grep", "ln", "readlink", "stat", "awk", "mkdir", "mktemp", "find",
            "sort", "cmp", "sha256sum", "rm", "sh", "test", "timeout",
        )}
        self.mock = self.root / "mock-busybox"
        self.mock.write_text(f'''#!{sys.executable}
import json, os, pathlib, shutil, subprocess, sys
root = pathlib.Path(os.environ['APPS_FIXTURE_ROOT'])
applet, args = sys.argv[1], sys.argv[2:]
with open(root / 'calls.jsonl', 'a') as stream:
    stream.write(json.dumps([applet, *args]) + '\\n')
mounts = root / 'proc/mounts'
device = root / 'dev/mmcblk0p25'
staging = root / 'run/diamond-apps'
target = root / 'opt/diamond/runtime'
def add_mount(path, options):
    mounts.write_text(mounts.read_text() + f'{{device}} {{path}} ext4 {{options}} 0 0\\n')
def remove_mount(path):
    mounts.write_text(''.join(line for line in mounts.read_text().splitlines(True)
                            if line.split()[1] != str(path)))
if applet == 'mount':
    if args == ['-t', 'ext4', '-o', 'ro,noload,nodev,nosuid', str(device), str(staging)]:
        if os.environ.get('FAKE_VERITY_MOUNT_FAIL'): sys.exit(47)
        shutil.copytree(root / 'image-content', staging, symlinks=True, dirs_exist_ok=True)
        add_mount(staging, os.environ.get('FAKE_INITIAL_OPTIONS', 'ro,noload,nodev,nosuid'))
        sys.exit(0)
    if args == ['-o', 'bind', str(staging / 'opt/diamond/runtime'), str(target)]:
        if os.environ.get('FAKE_FAIL_BIND'):
            sys.exit(47)
        add_mount(target, 'ro,nodev,nosuid')
        sys.exit(0)
    if args == ['-o', 'remount,bind,ro,nodev,nosuid', str(staging / 'opt/diamond/runtime'), str(target)]:
        if os.environ.get('FAKE_FAIL_REMOUNT'):
            sys.exit(47)
        remove_mount(target)
        add_mount(target, os.environ.get('FAKE_BIND_OPTIONS', 'ro,nodev,nosuid'))
        sys.exit(0)
    raise SystemExit('Unexpected mount request in fixture: ' + repr(args))
if applet == 'umount':
    assert args in ([str(target)], [str(staging)]), args
    remove_mount(pathlib.Path(args[0]))
    if args == [str(staging)]:
        shutil.rmtree(staging)
        staging.mkdir()
    sys.exit(0)
if applet == 'blkid':
    assert args == [str(device)], args
    print(os.environ.get('FAKE_BLKID',
          f'{{device}}: LABEL="DiamondApps" UUID="12345678-90ab-cdef-1234-567890abcdef" TYPE="ext4"'))
    sys.exit(0)
if applet == 'test' and args[:1] == ['-b']:
    assert pathlib.Path(args[1]).parent == root / 'dev', args
    sys.exit(0 if pathlib.Path(args[1]).is_file() and not os.environ.get('FAKE_NOT_BLOCK') else 1)
if applet == 'stat' and args[:2] == ['-c', '%t:%T']:
    assert pathlib.Path(args[2]).parent == root / 'dev', args
    print(os.environ.get('FAKE_DEVICE_NUMBERS', 'b3:19'))
    sys.exit(0)
if applet == 'sleep':
    assert args == ['1'], args
    sys.exit(0)
if applet == 'rm':
    assert args[0] == '-rf' and len(args) == 2, args
    assert pathlib.Path(args[1]).parent == root / 'run', args
    assert pathlib.Path(args[1]).name.startswith('diamond-apps-check.'), args
commands = {commands!r}
if applet not in commands or commands[applet] is None:
    raise SystemExit('Unexpected applet in fixture: ' + applet)
arm = os.environ.get('APPS_FIXTURE_ARM_BUSYBOX')
if arm:
    command = [os.environ['QEMU_ARM'], arm, applet, *args]
else:
    if applet == 'sha256sum':
        args = ['--status' if item == '-s' else item for item in args]
    command = [commands[applet], *args]
os.execv(command[0], command)
''')
        self.mock.chmod(0o755)
        self.env = {**os.environ, "APPS_FIXTURE_ROOT": str(self.root)}

    def tearDown(self):
        self.temporary.cleanup()

    def write_config(self):
        (self.root / "etc/diamond-apps.conf").write_text(
            "".join(f"{key}={value}\n" for key, value in self.config.items()))

    def rebuild_manifest(self, text=None):
        manifest = self.image / "etc/diamond-apps.sha256"
        if text is None:
            paths = sorted(path for path in self.image.rglob("*")
                           if path.is_file() and path != manifest)
            text = "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  "
                           f"{path.relative_to(self.image)}\n" for path in paths)
        manifest.write_text(text)
        self.config["manifest_sha256"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
        self.write_config()

    def add_partition(self, disk, number):
        parent = self.root / f"sys/devices/platform/soc/mmc_host/{disk}/block/{disk}"
        partition = parent / f"{disk}p{number}"
        partition.mkdir(parents=True)
        (parent / "device").mkdir()
        (parent / "device/type").write_text("MMC\n")
        (parent / "removable").write_text("0\n")
        for name, value in {"uevent": "MAJOR=179\nMINOR=25\nPARTNAME=system\n",
                            "start": self.config["start_sector"] + "\n",
                            "size": self.config["num_sectors"] + "\n",
                            "partition": str(number) + "\n", "dev": "179:25\n"}.items():
            (partition / name).write_text(value)
        (self.root / "sys/class/block" / disk).symlink_to(parent)
        (self.root / "sys/class/block" / partition.name).symlink_to(partition)
        (self.root / "dev" / partition.name).write_text("fixture block node\n")

    def run_helper(self, shell=None, **environment):
        return subprocess.run([*(shell or ["sh"]), str(SCRIPT), "--test-root", str(self.root)],
                              env={**self.env, **environment}, text=True,
                              capture_output=True, timeout=120)

    def read_calls(self):
        if not self.calls.exists():
            return []
        return [json.loads(line) for line in self.calls.read_text().splitlines()]

    def mounts(self):
        return [call for call in self.read_calls() if call[0] == "mount"]

    def assert_failed_without_mount(self, result):
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.mounts(), [], self.read_calls())
        self.assertEqual(self.fallback.read_text(), "embedded fallback remains available\n")

    def assert_failed_after_readonly_mount(self, result):
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.mounts()), 1, self.read_calls())
        self.assertEqual((self.root / "proc/mounts").read_text(), "")
        self.assertEqual(self.fallback.read_text(), "embedded fallback remains available\n")

    def test_portable_layout_gate_runs_before_any_mount_and_failure_keeps_fallback(self):
        (self.root / "etc/diamond").mkdir()
        (self.root / "etc/diamond/device-layout.json").write_text("layout checked by the helper fixture\n")
        (self.root / "sbin").mkdir(exist_ok=True)
        helper = self.root / "sbin/diamond-target"
        helper.write_text("#!/bin/sh\n[ \"$1\" = layout-check ] || exit 91\nexit 73\n")
        helper.chmod(0o755)
        result = self.run_helper()
        self.assert_failed_without_mount(result)
        self.assertIn(["timeout", "15", str(helper), "layout-check"], self.read_calls())

    def test_mounts_only_runtime_from_captured_device_readonly(self):
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Activated read-only apps release", result.stdout)
        calls = self.read_calls()
        mounts = self.mounts()
        self.assertEqual(len(mounts), 3, calls)
        self.assertEqual(mounts[0][1:5], ["-t", "ext4", "-o", "ro,noload,nodev,nosuid"])
        self.assertEqual(mounts[1][1:3], ["-o", "bind"])
        self.assertFalse(any(c[0] in ("apps-verify", "apps-verity-open", "sha256sum") for c in calls))
        self.assertFalse(any(call[0] == "umount" for call in calls))
        self.assertEqual(len((self.root / "proc/mounts").read_text().splitlines()), 2)
        self.assertEqual(list((self.root / "run").glob("diamond-apps-check.*")), [])

    def enable_verity(self):
        self.config.update(verity_data_blocks="129", verity_root_hash="c"*64, verity_salt="d"*64)
        self.write_config()

    def test_sealed_image_does_not_rescan_or_map_the_payload(self):
        self.enable_verity()
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = self.read_calls()
        self.assertEqual(self.mounts()[0][5], str(self.root / "dev/mmcblk0p25"))
        self.assertFalse(any(c[0] == "apps-verify" for c in calls))
        self.assertEqual([c[1] for c in calls if c[0] == "blkid"], [str(self.root/"dev/mmcblk0p25")])
        self.assertFalse(any(c[0] in ("sha256sum", "apps-verity-open", "apps-verity-close") for c in calls))
        self.assertEqual(self.mounts()[1][-1], str(self.root / "opt/diamond/runtime"))
        self.assertEqual(self.fallback.read_text(), "embedded fallback remains available\n")
        self.assertEqual((self.fallback.parent / "diamond-app-supervisor").read_text(), "generic supervisor\n")
        second = self.run_helper()
        self.assertNotEqual(second.returncode, 0)
        self.assertFalse((self.root/"dev/dm-0").exists())

    def test_verity_foreign_architecture_is_rejected_before_bind(self):
        self.enable_verity()
        (self.image / "etc/diamond-apps-board").write_text("diamond-tablet\narm64\n")
        self.assert_failed_after_readonly_mount(self.run_helper())
        self.assertFalse((self.fallback.parent / "diamond-app-supervisor").is_symlink())

    def test_partial_verity_config_never_falls_back(self):
        self.enable_verity()
        del self.config["verity_salt"]
        self.write_config()
        result = self.run_helper()
        self.assert_failed_without_mount(result)
        self.assertFalse(any(c[0]=="apps-verity-open" for c in self.read_calls()))

    def test_sealed_image_uuid_failure_before_mount(self):
        self.enable_verity()
        result = self.run_helper(FAKE_BLKID="incorrect")
        self.assert_failed_without_mount(result)
        self.assertFalse(any(c[0].startswith("apps-verity-") for c in self.read_calls()))
        self.assertFalse((self.root/"dev/dm-0").exists())

    def test_verity_mount_failure_does_not_fall_back(self):
        self.enable_verity()
        result = self.run_helper(FAKE_VERITY_MOUNT_FAIL="1")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.mounts()), 1)
        self.assertEqual(self.mounts()[0][5], str(self.root / "dev/mmcblk0p25"))
        self.assertFalse(any(c[0].startswith("apps-verity-") for c in self.read_calls()))
        self.assertFalse((self.root/"dev/dm-0").exists())
        self.assertEqual(self.fallback.read_text(), "embedded fallback remains available\n")

    def test_sealed_image_wrong_release_marker_is_not_bound(self):
        self.enable_verity()
        (self.image/"etc/diamond-apps-release").write_text("f"*64+"\n")
        result = self.run_helper()
        self.assert_failed_after_readonly_mount(result)
        self.assertFalse(any(c[0].startswith("apps-verity-") for c in self.read_calls()))

    def test_supplied_arm_busybox_executes_mount_applets(self):
        busybox = os.environ.get("DIAMOND_TEST_ARM_BUSYBOX")
        qemu = os.environ.get("QEMU_ARM")
        if not busybox or not qemu:
            self.skipTest("Set DIAMOND_TEST_ARM_BUSYBOX and QEMU_ARM for actual ARM applets")
        # Captured/uploaded binaries can have mode 0644. QEMU requires the
        # emulated executable bit; fix only our disposable fixture copy.
        runtime_busybox = self.root / "busybox-arm"
        shutil.copyfile(busybox, runtime_busybox)
        runtime_busybox.chmod(0o755)
        busybox = str(runtime_busybox)
        result = self.run_helper(shell=[qemu, busybox, "sh"],
                                 APPS_FIXTURE_ARM_BUSYBOX=busybox, QEMU_ARM=qemu)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.mounts()), 3)

    def test_invalid_config_is_data_and_never_sourced(self):
        original = (self.root / "etc/diamond-apps.conf").read_text()
        variants = [original.replace("architecture=arm", "architecture=arm64"),
                    original.replace("board=alcatel-pixi7", "board=j36-ultra"),
                    original.replace("start_sector=1048576", "start_sector=01048576"),
                    original.replace("num_sectors=2097152", "num_sectors=-1"),
                    original + "board=alcatel-pixi7\n", original + "unknown=value\n",
                    original + f"$(touch {self.root}/should-not-exist)=value\n"]
        for text in variants:
            with self.subTest(text=text):
                (self.root / "etc/diamond-apps.conf").write_text(text)
                self.assert_failed_without_mount(self.run_helper())
        self.assertFalse((self.root / "should-not-exist").exists())

    def test_partition_name_geometry_parent_and_removability_are_required(self):
        parent = (self.root / "sys/class/block/mmcblk0").resolve()
        partition = parent / "mmcblk0p25"
        variants = [(partition / "uevent", "PARTNAME=userdata\n"),
                    (partition / "uevent", "PARTNAME=system\nPARTNAME=system\n"),
                    (partition / "start", "1048577\n"),
                    (partition / "size", "2097153\n"),
                    (parent / "removable", "1\n"), (parent / "device/type", "SD\n")]
        for path, text in variants:
            with self.subTest(path=path, text=text):
                original = path.read_text()
                path.write_text(text)
                self.assert_failed_without_mount(self.run_helper())
                path.write_text(original)

    def test_multiple_matching_emmc_partitions_are_not_chosen(self):
        self.add_partition("mmcblk1", 25)
        result = self.run_helper()
        self.assert_failed_without_mount(result)
        self.assertIn("Multiple eMMC system partitions", result.stdout)

    def test_device_wait_is_bounded_to_five_seconds(self):
        (self.root / "sys/class/block/mmcblk0p25").unlink()
        result = self.run_helper(DIAMOND_APPS_TEST_WAIT="5")
        self.assert_failed_without_mount(result)
        self.assertEqual(sum(call[0] == "sleep" for call in self.read_calls()), 5)

    def test_block_node_identity_and_uuid_must_match(self):
        device = self.root / "dev/mmcblk0p25"
        variants = [{"FAKE_NOT_BLOCK": "1"}, {"FAKE_DEVICE_NUMBERS": "b3:1a"},
                    {"FAKE_BLKID": f'{device}: UUID="00000000-0000-0000-0000-000000000000" TYPE="ext4"'},
                    {"FAKE_BLKID": f'{device}: UUID="{self.uuid}" TYPE="vfat"'},
                    {"FAKE_BLKID": f'{device}: UUID="{self.uuid}" UUID="{self.uuid}" TYPE="ext4"'}]
        for environment in variants:
            with self.subTest(environment=environment):
                self.assert_failed_without_mount(self.run_helper(**environment))

    def test_wrong_release_fails_before_bind(self):
        release = self.image / "etc/diamond-apps-release"
        release.write_text("c" * 64 + "\n")
        self.assert_failed_after_readonly_mount(self.run_helper())

    def test_boot_does_not_verify_the_apps_manifest_or_inventory(self):
        (self.image / "etc/diamond-apps.sha256").unlink()
        (self.image / "opt/diamond/runtime/extra").write_text("not in inventory")
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(any(call[0] in ("apps-verify", "sha256sum") for call in self.read_calls()))

    def test_linked_supervisor_is_not_activated(self):
        supervisor = self.image / "opt/diamond/bin/diamond-app-supervisor"
        supervisor.unlink()
        supervisor.symlink_to(self.fallback)
        self.assert_failed_after_readonly_mount(self.run_helper())

    def test_linked_identity_marker_is_not_followed(self):
        marker = self.image / "etc/diamond-apps-board"
        marker.rename(self.root / "marker")
        marker.symlink_to(self.root / "marker")
        self.assert_failed_after_readonly_mount(self.run_helper())

    def test_initial_mount_must_actually_be_readonly(self):
        result = self.run_helper(FAKE_INITIAL_OPTIONS="rw,nodev,nosuid")
        self.assert_failed_after_readonly_mount(result)
        self.assertIn("read-only mount restrictions", result.stdout)

    def test_bind_remount_failure_detaches_only_new_mounts(self):
        result = self.run_helper(FAKE_FAIL_REMOUNT="1")
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(self.mounts()), 3)
        unmounts = [call for call in self.read_calls() if call[0] == "umount"]
        self.assertEqual(unmounts, [["umount", str(self.root / "opt/diamond/runtime")],
                                   ["umount", str(self.root / "run/diamond-apps")]])
        self.assertEqual((self.root / "proc/mounts").read_text(), "")
        self.assertEqual(self.fallback.read_text(), "embedded fallback remains available\n")

    def test_repeated_call_leaves_existing_readonly_mounts_in_place(self):
        first = self.run_helper()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        mounts_before = (self.root / "proc/mounts").read_text()
        second = self.run_helper()
        self.assertNotEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertIn("already mounted", second.stdout)
        self.assertEqual(len(self.mounts()), 3)
        self.assertEqual((self.root / "proc/mounts").read_text(), mounts_before)
        self.assertFalse(any(call[0] == "umount" for call in self.read_calls()))


if __name__ == "__main__":
    unittest.main()
