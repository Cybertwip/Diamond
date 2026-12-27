# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Run the recovery installer against disposable directories, without USB."""
from contextlib import contextmanager, redirect_stdout
import hashlib
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "device/joinet-j13"), *sys.path]):
    import recovery


def digest(data):
    return hashlib.sha256(data).hexdigest()


USB = "List of devices attached\nTEST recovery usb:1 product:Demo_7051H transport_id:12\n"


class TransportTests(unittest.TestCase):
    def test_mixed_adb_transports(self):
        others = ("adb-other._adb-tls-connect._tcp device transport_id:312\n"
                  "OTHER device usb:2 transport_id:313\n"
                  "192.0.2.5:5555 recovery transport_id:314\n")
        self.assertEqual(recovery.select_transport(USB + others, None), "12")
        with self.assertRaises(ValueError):
            recovery.select_transport(USB + others, "OTHER")
        two = USB + "SECOND recovery usb:3 transport_id:13\n"
        with self.assertRaises(ValueError):
            recovery.select_transport(two, None)
        self.assertEqual(recovery.select_transport(two, "SECOND"), "13")

    def test_only_a_single_recovery_over_usb(self):
        self.assertEqual(recovery.select_transport(USB, None), "12")
        for bad in (USB.replace("recovery", "device"), USB.replace("usb:", "tcp:"),
                    USB.replace("transport_id:", "id:"), USB + USB, ""):
            with self.assertRaises(ValueError):
                recovery.select_transport(bad, None)
        with self.assertRaises(ValueError):
            recovery.select_transport(USB, "OTHER")

    def test_legacy_adb_shell_requires_success_marker(self):
        with patch.object(recovery, "run_adb", side_effect=[USB, "permission denied", "0\nJ13_OK_abc"]) as adb:
            peer = recovery.Recovery()
            with patch.object(recovery.secrets, "token_hex", return_value="abc"):
                with self.assertRaisesRegex(RuntimeError, "permission denied"):
                    peer.shell("busybox id -u")
                self.assertEqual(peer.shell("busybox id -u"), "0")
            self.assertEqual(adb.call_args.args[:3], ("-t", "12", "shell"))

    def test_wrong_build_or_unprivileged_recovery_stops(self):
        peer = object.__new__(recovery.Recovery)
        peer.shell = Mock(return_value="ro.product.board=other")
        with self.assertRaisesRegex(ValueError, "build"):
            peer.identify()
        peer.shell.side_effect = [
            "ro.product.model=GS705B\nro.product.board=atm7051H_demo_q88_hd\n"
            "ro.product.device=q88_hd\nro.board.platform=ATM702X\nro.build.type=userdebug\n"
            "ro.build.version.incremental=eng.root.20170802.181907", "2000"]
        with self.assertRaisesRegex(ValueError, "adb root"):
            peer.identify()

    def test_mounted_alias_and_unexpected_device_rejected(self):
        peer = object.__new__(recovery.Recovery)
        peer.shell = Mock(return_value="14 1 93:8 / /other rw - vfat /dev/alias rw")
        with self.assertRaisesRegex(ValueError, "unmounted"):
            peer.unmounted()
        for vol in ("acta", "actc", "acte"):
            with self.assertRaisesRegex(ValueError, "unexpected installation volume"):
                with peer.mount(vol, writable=True):
                    self.fail("unexpected writable mount")

    def test_read_only_ext4_never_replays_journal_and_always_unmounts(self):
        peer = object.__new__(recovery.Recovery)
        peer.unmounted = Mock()
        peer.shell = Mock(side_effect=["", "", "/dev/block/actd /tmp/j13-abc ext4 ro,noload 0 0", "", ""])
        with patch.object(recovery.secrets, "token_hex", return_value="abc"):
            with self.assertRaisesRegex(ValueError, "simulate"):
                with peer.mount("actd"):
                    raise ValueError("simulate read error")
        self.assertIn("ro,nodev,nosuid,noexec,noload", peer.shell.call_args_list[1].args[0])
        self.assertEqual(peer.shell.call_args_list[-2].args[0], "busybox umount /tmp/j13-abc")


class FilePeer(recovery.Recovery):
    """Use the actual installer shell expressions with a private test directory."""
    def __init__(self, root):
        self.root = root
        self.space = 1 << 25
        self.mounts = []
        self.fail = None

    def identify(self):
        pass

    def unmounted(self):
        pass

    def board_files(self, point):
        if Path(point) != self.root / "actb":
            raise AssertionError(point)

    @contextmanager
    def mount(self, vol, *, writable=False):
        self.mounts.append((vol, writable))
        yield str(self.root / vol)

    def available(self, point):
        return self.space

    def sha(self, path):
        return digest(Path(path).read_bytes())

    def shell(self, command, timeout=60):
        # Only file operations on our temporary tree. Mount and ADB are never invoked.
        command = command.replace(str(self.root), ".")
        script = """
        busybox() {
            case "$1" in
                sync) return 0 ;;
                stat) if [ "$3" = %s ]; then wc -c < "$4" | tr -d ' '; else echo '0 700'; fi ;;
                mkdir|chmod|mv|rm) command "$@" ;;
                *) exit 42 ;;
            esac
        }
        """
        result = subprocess.run(["sh", "-c", script + command], cwd=self.root, text=True, capture_output=True)
        if result.returncode:
            raise RuntimeError("failed expression: " + command)
        return result.stdout.strip()

    def adb(self, action, source, staging, **kwargs):
        if action != "push" or not Path(staging).is_relative_to(self.root):
            raise AssertionError(staging)
        shutil.copyfile(source, staging)
        if self.fail == "disconnect":
            raise RuntimeError("disconnected")
        if self.fail == "short":
            Path(staging).write_bytes(b"short")
        if self.fail == "corrupt":
            Path(staging).write_bytes(b"x" * Path(source).stat().st_size)


class FileUpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for volume in ["actb", "actd"]:
            (self.root / volume).mkdir()
        self.originals = {}
        for key, contents in (("diamond", b"factory boot"), ("splash", b"factory splash")):
            filename = recovery.TARGETS[key][1]
            (self.root / "actb" / filename).write_bytes(contents)
            self.originals[key] = ("stock-" + filename, digest(contents))
            (self.root / ("stock-" + filename)).write_bytes(contents)
        for vol in ["acta", "actb"]:
            (self.root / (vol + ".img")).write_bytes(vol.encode())
        for mapping, values in [(recovery.ORIGINALS, self.originals),
                                (recovery.BOOT, {"stock_boot_sha256": digest(b"factory boot")}),
                                (recovery.PROFILE, {"acta_sha256": digest(b"acta"), "actb_sha256": digest(b"actb")})]:
            p = patch.dict(mapping, values)
            p.start()
            self.addCleanup(p.stop)
        self.device = FilePeer(self.root)
        self.source = self.root / "release"
        self.source.write_bytes(b"new firmware")
        self.boot = self.root / "actb/boot.img"

    def install(self, name="diamond", yes=True, restore=False, verify=False):
        source = self.root / self.originals[name][0] if restore else self.source
        with redirect_stdout(io.StringIO()) as output:
            self.device.install(name, source, digest(source.read_bytes()), backup_dir=self.root,
                                restore=restore, yes=yes, verify=verify)
        return output.getvalue()

    def test_full_install_preflights_all_destinations_and_prompts_once(self):
        updates = [(name, self.source, digest(self.source.read_bytes())) for name in ("splash", "apps", "diamond")]
        with redirect_stdout(io.StringIO()), patch("builtins.input", return_value="yes") as prompt:
            self.boot.unlink()
            with self.assertRaisesRegex(ValueError, "missing boot"):
                self.device.install_many(updates, backup_dir=self.root)
            self.assertFalse(any(write for _, write in self.device.mounts))
            prompt.assert_not_called()
            self.boot.write_bytes(b"factory boot")
            self.device.install_many(updates, backup_dir=self.root, verify=True)
            prompt.assert_called_once()
        self.assertEqual([vol for vol, write in self.device.mounts if write], ["actb", "actd", "actb"])
        for vol, name in recovery.TARGETS.values():
            self.assertEqual((self.root / vol / name).read_bytes(), self.source.read_bytes())

    def test_default_skips_upload_hash_and_post_write_remount(self):
        for component, (vol, name) in recovery.TARGETS.items():
            with self.subTest(component), patch.object(self.device, "matches", wraps=self.device.matches) as check:
                output = self.install(component)
                self.assertIn("Post-write verification skipped", output)
                self.assertEqual((self.root / vol / name).read_bytes(), self.source.read_bytes())
                self.assertEqual(self.device.mounts[-1], (vol, True))
                check.assert_not_called()

    def test_boot_splash_apps_readback_and_stock_restore(self):
        for component, (vol, name) in recovery.TARGETS.items():
            with self.subTest(component):
                output = self.install(component, verify=True)
                self.assertIn(f"Verified {vol}/{name} after remount", output)
                self.assertEqual((self.root / vol / name).read_bytes(), self.source.read_bytes())
                self.assertEqual(self.device.mounts[-2:], [(vol, True), (vol, False)])
                self.device.mounts.clear()
                self.install(component)
                self.assertFalse(any(write for _, write in self.device.mounts))
        self.install("diamond", restore=True)
        self.assertEqual(self.boot.read_bytes(), b"factory boot")
        self.boot.unlink()
        self.install("diamond", restore=True)
        self.assertEqual(self.boot.read_bytes(), b"factory boot")

    def test_mismatched_backup_and_insufficient_room_stop_before_write(self):
        self.device.space = 1
        with self.assertRaisesRegex(ValueError, "not enough"):
            self.install()
        (self.root / "acta.img").write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "mismatched"):
            self.install()
        self.assertFalse(any(write for _, write in self.device.mounts))

    def test_two_boot_files_do_not_fit_together(self):
        self.boot.write_bytes(b"previous Diamond boot")
        self.source.write_bytes(b"new Diamond firmware")
        self.device.check_previous_boot = Mock(return_value=self.boot.stat().st_size)
        self.device.available = lambda _: recovery.RESERVE + 34 - self.boot.stat().st_size
        self.install(verify=True)
        self.assertEqual(self.boot.read_bytes(), self.source.read_bytes())
        self.assertEqual(self.device.mounts[-4:], [("actb", True), ("actb", False)] * 2)

    def test_second_upload_failure_leaves_verified_stock_boot(self):
        self.boot.write_bytes(b"previous Diamond boot")
        self.source.write_bytes(b"new Diamond firmware")
        self.device.check_previous_boot = Mock(return_value=self.boot.stat().st_size)
        self.device.available = lambda _: recovery.RESERVE + 34 - self.boot.stat().st_size
        upload = self.device.adb
        def interrupt_new_boot(action, source, *args, **kwargs):
            if source == str(self.source):
                self.device.fail = "disconnect"
            return upload(action, source, *args, **kwargs)
        self.device.adb = interrupt_new_boot
        with self.assertRaisesRegex(RuntimeError, "disconnected"):
            self.install()
        self.assertEqual(self.boot.read_bytes(), b"factory boot")

    def test_cancel_before_writable_mount(self):
        with patch("builtins.input", return_value="n"), self.assertRaisesRegex(ValueError, "cancelled"):
            self.install(yes=False)
        self.assertFalse(any(write for _, write in self.device.mounts))

    def test_unsafe_apps_directory(self):
        (self.root / "actd/diamond").symlink_to(self.root / "actb")
        with self.assertRaises(RuntimeError):
            self.install("apps")
        self.assertFalse(any(write for _, write in self.device.mounts))

    def test_transfer_error_or_bad_hash_preserves_original(self):
        for mode in ("short", "disconnect", "corrupt"):
            self.device.fail = mode
            with self.assertRaises((ValueError, RuntimeError)):
                self.install(verify=mode == "corrupt")
            self.assertEqual(self.boot.read_bytes(), b"factory boot")
            self.assertEqual(list(self.boot.parent.glob("*.new-*")), [])

    def test_verify_detects_corruption_on_read_only_remount(self):
        sha = self.device.sha
        def readback(path):
            if Path(path) == self.boot and self.device.mounts[-2:] == [("actb", True), ("actb", False)]:
                return digest(b"corrupt")
            return sha(path)
        with patch.object(self.device, "sha", side_effect=readback), self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            self.install(verify=True)
