# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""J13 release checks use synthetic files and a scripted USB peer."""
import contextlib
import gzip
import hashlib
import io
import json
from pathlib import Path
import runpy
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_j13_adfu_probe import device
from test_j13_firmware import sealed_apps_image

ROOT = Path(__file__).resolve().parents[1]
J13 = ROOT / "device/joinet-j13"
with patch.object(sys, "path", [str(J13), *sys.path]):
    import adfu
    cli = runpy.run_path(str(J13 / "flash.py"))
    apps = runpy.run_path(str(J13 / "build-apps.py"))
    cpio = runpy.run_path(str(ROOT / "device/alcatel-9006w/build-initramfs.py"))

recovery, package = cli["recovery"], cli["package"]
REPLY = bytes.fromhex("004341444655445202450000000000000000")
OK = struct.pack("<4sIIB", b"USBS", 0, 0, 0)


class InquiryTests(unittest.TestCase):
    def usb(self, data=REPLY, status=OK, **kwargs):
        usb = device(**kwargs)
        usb.get_active_configuration = lambda: usb[0]
        usb.write = Mock(return_value=31)
        usb.read = Mock(side_effect=(data, status))
        return usb

    def test_observed_inquiry_only(self):
        usb = self.usb()
        answer = adfu.inquiry(usb)
        expected = bytes.fromhex("55534243 00000000 12000000 800010 cc00000000000012 0000000000000000")
        usb.write.assert_called_once_with(1, expected, adfu.TIMEOUT)
        self.assertEqual(usb.read.call_count, 2)
        self.assertTrue(answer["matches_observed_inquiry"])
        self.assertFalse(answer["flash_enabled"])
        self.assertFalse(answer["board_identity_verified"])
        self.assertEqual(answer["product_code"], "5202")
        self.assertFalse(adfu.inquiry(self.usb(bytes(18)))["matches_observed_inquiry"])

    def test_storage_inquiry_stops_on_observed_rejection(self):
        usb = self.usb()
        usb.read.side_effect = (REPLY, OK, OK[:-1] + b"\1")
        report = adfu.storage_info(usb)
        self.assertEqual(report["stopped_at"], "SCSI inquiry")
        self.assertFalse(report["direct_access"])
        self.assertIsNone(report["capacity_bytes"])
        self.assertEqual([call.args[1][15] for call in usb.write.call_args_list], [0xcc, 0x12])
        usb = self.usb(bytes(18))
        with self.assertRaisesRegex(ValueError, "unexpected J13"):
            adfu.storage_info(usb)
        usb.write.assert_called_once()

    def test_storage_probe_reports_only_valid_geometry(self):
        ident = bytes(4) + bytes([31]) + bytes(3) + b"TEST    " + bytes(20)
        for last, sector, valid in ((1023, 512, True), (0xffffffff, 512, False), (7, 9, False)):
            usb = self.usb()
            usb.read.side_effect = (REPLY, OK, ident, OK, struct.pack(">II", last, sector), OK)
            report = adfu.storage_info(usb)
            self.assertEqual(report["direct_access"], valid)
            self.assertEqual(report["capacity_bytes"], (last + 1) * sector if valid else None)
            packets = [adfu.CBW.unpack(call.args[1]) for call in usb.write.call_args_list]
            self.assertEqual([(p[3], p[-1][0]) for p in packets], [(128, 0xcc), (128, 0x12), (128, 0x25)])
            self.assertFalse(report["flash_enabled"])

    def test_short_or_failed_reply_stops_without_retries(self):
        for data, status in ((b"x", OK), (REPLY, b"bad"), (REPLY, OK[:-1] + b"\x01"),
                             (REPLY, b"USBS\x01" + bytes(8)), (OK, b"")):
            usb = self.usb(data, status)
            with self.assertRaises(ValueError):
                adfu.inquiry(usb)
            usb.write.assert_called_once()
        usb = self.usb(extra=True)
        with self.assertRaises(ValueError):
            adfu.inquiry(usb)
        usb.write.assert_not_called()


class AppsStagingTests(unittest.TestCase):
    def test_single_link_runtime_restored_even_if_packaging_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            source = stage / "root"
            source.mkdir()
            (source / "app").write_bytes(b"sample runtime")
            with self.assertRaisesRegex(ValueError, "test failure"):
                with apps["tablet_apps"].image_tree(source) as tree:
                    binary = tree / "opt/diamond/bin/diamond-app-supervisor"
                    binary.parent.mkdir()
                    binary.write_bytes(b"test")
                    binary.chmod(0o755)
                    apps["tablet_apps"].apps_verity.validate_tree_policy(tree)
                    self.assertFalse(source.exists())
                    raise ValueError("test failure")
            self.assertEqual((source / "app").read_bytes(), b"sample runtime")
            self.assertEqual(list(stage.iterdir()), [source])


class IndependentAppsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "arm"
        self.root.mkdir()
        self.image = self.root / "apps.img"
        sealed_apps_image(self.image, tag=struct.pack("<8sBQ", b"DMAPP003", 32, 101))
        self.board = self.root / "joinet-j13"
        self.sha = package.release_package.sha256(self.image)
        self.sidecar = self.root / "apps.img.sha256"
        self.index = self.root / "update/full/apps.ctw"
        self.index.parent.mkdir(parents=True)
        self.legacy_index = self.root / "update/apps.ctw"
        self.header = struct.pack("<8sBBHQQI32s", b"DMCTW003", 1, 32, 0, 101,
                                  self.image.stat().st_size, 4 << 20, bytes.fromhex(self.sha))
        self.manifest = self.header + bytes.fromhex(self.sha) + bytes(64)

    def test_default_apps_without_board_or_with_stale_board(self):
        self.index.write_bytes(self.manifest)
        with patch.object(package, "PACKAGE", self.board), patch.object(recovery, "Recovery") as device, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli["main"](["apps", "--yes"]), 0)
            device.return_value.install.assert_called_once_with(
                "apps", self.image, self.sha, backup_dir=recovery.STOCK, restore=False, yes=True, verify=False)
            self.board.mkdir()
            (self.board / "release.json").write_text("{}")
            device.reset_mock()
            for source in ([], ["--package", self.root], ["--image", self.image]):
                with self.subTest(source=source):
                    self.assertEqual(cli["main"](["apps", "--dry-run", *map(str, source)]), 0)
            device.assert_not_called()

    def test_sidecar_and_ci_bundle_checksums(self):
        line = f"{self.sha}  apps.img\n"
        with self.assertRaisesRegex(ValueError, "make apps"):
            package.apps_for_flash(self.board)
        sums = self.root / "SHA256SUMS"
        sums.write_text("a" * 64 + "  busybox/busybox\n" + line)
        self.assertEqual(package.apps_for_flash(self.board), (self.image, self.sha))
        sums.write_text(line * 2)
        with self.assertRaisesRegex(ValueError, "one SHA-256"):
            package.apps_for_flash(self.board)
        self.index.write_bytes(b"stale CTW")
        self.sidecar.write_text(line)
        self.assertEqual(package.apps_for_flash(self.board), (self.image, self.sha))
        self.sidecar.write_text("0" * 64 + "  apps.img\n")
        self.index.write_bytes(self.manifest)
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            package.apps_for_flash(self.board)

    def test_prefers_full_index_and_accepts_legacy_only_when_absent(self):
        self.legacy_index.write_bytes(b"stale")
        self.index.write_bytes(self.manifest)
        self.assertEqual(package.apps_for_flash(self.board), (self.image, self.sha))
        self.legacy_index.write_bytes(self.manifest)
        self.index.write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "apps.ctw"):
            package.apps_for_flash(self.board)
        self.index.unlink()
        self.index.parent.rmdir()
        self.assertEqual(package.apps_for_flash(self.board), (self.image, self.sha))

    def test_rejects_symlinked_index_or_parent_even_with_valid_fallback(self):
        self.legacy_index.write_bytes(self.manifest)
        self.index.write_bytes(self.manifest)
        for path in (self.index, self.index.parent, self.legacy_index.parent):
            with self.subTest(path=path):
                target = path.with_suffix(".real")
                path.rename(target)
                path.symlink_to(target)
                with self.assertRaisesRegex(ValueError, "apps.ctw"):
                    package.apps_for_flash(self.board)
                path.unlink()
                target.rename(path)

    def test_rejects_bad_index_before_usb(self):
        with patch.object(package, "PACKAGE", self.board), patch.object(recovery, "Recovery") as device, \
                contextlib.redirect_stderr(io.StringIO()):
            for offset in (0, 8, 9, 10, 12, 20, 28, 32):
                with self.subTest(offset=offset):
                    damaged = bytearray(self.manifest)
                    damaged[offset] ^= 1
                    self.index.write_bytes(damaged)
                    self.assertEqual(cli["main"](["apps", "--yes"]), 1)
            self.index.write_bytes(self.header)
            self.assertEqual(cli["main"](["apps", "--yes"]), 1)
            device.assert_not_called()

    def test_rejects_wrong_architecture_unversioned_pending_or_linked_apps(self):
        for offset, data in ((8, b"@"), (9, bytes(8)), (512, b"DMPEND03"), (1144, b"X")):
            with self.subTest(offset=offset):
                sealed_apps_image(self.image, tag=struct.pack("<8sBQ", b"DMAPP003", 32, 101))
                with self.image.open("r+b") as stream:
                    stream.seek(offset)
                    stream.write(data)
                self.sidecar.write_text(package.release_package.sha256(self.image) + "  apps.img\n")
                with self.assertRaises(ValueError):
                    package.apps_for_flash(self.board)
        path = self.root / "link"
        path.symlink_to(self.image)
        with self.assertRaisesRegex(ValueError, "regular"):
            package.apps_for_flash(self.board, path)


class PackageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.profile = patch.dict(package.BOARD["boot"], {
            "stock_kernel_sha256": hashlib.sha256(b"ARM").hexdigest()})
        self.profile.start()
        self.addCleanup(self.profile.stop)
        self.splash = package.make_splash()
        (self.directory / "splash.img").write_bytes(self.splash)
        (self.directory / "firmware-version.txt").write_text("Diamond joinet-j13 arm 3.4.0+\n")

    def image(self, pin=None):
        files = [("init", b"test", stat.S_IFREG | 0o755)]
        if pin:
            files.append(("etc/j13-apps", pin, stat.S_IFREG | 0o600))
        ramdisk = gzip.decompress(cpio["pack_initramfs"](files))
        page = bytearray(2048)
        struct.pack_into("<8s10I", page, 0, b"ANDROID!", 3, 0x8000, len(ramdisk), 0x1000000,
                         0, 0xf00000, 0x100, 2048, 0, 0)
        page[576:608] = package.BOOT["android_id"](b"ARM", ramdisk)
        (self.directory / "boot.img").write_bytes(page + b"ARM".ljust(2048, b"\0") +
                                                  ramdisk.ljust(2048, b"\0"))

    def release(self, with_apps=False):
        release = package.describe(self.directory, with_apps)
        (self.directory / "release.json").write_text(json.dumps(release))
        package.release_package.write_checksums(self.directory)
        self.assertEqual(package.verify(self.directory), release)
        return release

    def test_splash_matches_dashboard_landscape_down(self):
        from PIL import Image

        with Image.open(ROOT / "device/common/splash/alcatel-landscape.png") as artwork:
            rgba = artwork.convert("RGBA").tobytes()
        # A half-turn reverses the pixel order while preserving all four channels.
        expected = memoryview(rgba).cast("I")[::-1].tobytes()
        self.assertEqual(self.splash[32:32 + len(rgba)], expected)

    def test_splash_and_corrupt_release(self):
        self.image()
        self.release()
        self.assertEqual(len(self.splash), 2458112)
        self.splash[32] ^= 1
        (self.directory / "splash.img").write_bytes(self.splash)
        with self.assertRaisesRegex(ValueError, "checksum"):
            package.verify(self.directory)
        package.release_package.write_checksums(self.directory)
        with self.assertRaisesRegex(ValueError, "splash"):
            package.verify(self.directory)

    def test_verify_flag_applies_only_to_file_updates(self):
        self.image()
        self.release()
        with patch.object(recovery, "Recovery") as device, contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            for component in ("verify", "recovery"):
                with self.assertRaises(SystemExit):
                    cli["main"]([component, "--verify"])
            device.assert_not_called()
            for component in ("diamond", "splash"):
                for flags in ([], ["--verify"]):
                    command = [component, "--package", str(self.directory), "--yes", *flags]
                    self.assertEqual(cli["main"](command), 0)
                    self.assertEqual(device.return_value.install.call_args.kwargs["verify"], bool(flags))

    def test_shared_apps_pin_and_host_resolution(self):
        stage = self.directory
        self.directory = stage / "arm/joinet-j13"
        self.directory.mkdir(parents=True)
        for name in ("firmware-version.txt", "splash.img"):
            (stage / name).rename(self.directory / name)
        path = stage / "arm/apps.img"
        sealed_apps_image(path)
        self.image(f"{package.release_package.sha256(path)}\n{path.stat().st_size}\n".encode())
        release = package.describe(self.directory, True, shared_apps=path)
        (self.directory / "release.json").write_text(json.dumps(release))
        package.release_package.write_checksums(self.directory)
        self.assertEqual(package.verify(self.directory), release)
        with patch.object(recovery, "Recovery") as device, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli["main"](["apps", "--package", str(self.directory), "--yes", "--verify"]), 0)
            self.assertEqual(device.return_value.install.call_args.args[1], path)
            self.assertTrue(device.return_value.install.call_args.kwargs["verify"])
        path.write_bytes(b"other release")
        with self.assertRaisesRegex(ValueError, "pin"):
            package.verify(self.directory)
        self.assertEqual(package.verify(self.directory, board_only=True), release)
        path.unlink()
        with patch.object(recovery, "Recovery") as device, contextlib.redirect_stdout(io.StringIO()):
            for name in ("diamond", "splash"):
                self.assertEqual(cli["main"]([name, "--package", str(self.directory), "--dry-run"]), 0)
            device.assert_not_called()
        release["images"]["apps"]["sha256"] = "0" * 64
        (self.directory / "release.json").write_text(json.dumps(release))
        package.release_package.write_checksums(self.directory)
        with self.assertRaisesRegex(ValueError, "does not match"):
            package.verify(self.directory, board_only=True)

    def test_full_install_order_preview_and_reboot(self):
        path = self.directory / "diamond-apps.img"
        sealed_apps_image(path)
        self.image(f"{package.release_package.sha256(path)}\n{path.stat().st_size}\n".encode())
        self.release(True)
        args = ["--package", str(self.directory), "--verify", "--yes", "--reboot"]
        with patch.object(recovery, "Recovery") as device, contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli["main"]([*args, "--dry-run"]), 0)
            device.assert_not_called()
            self.assertEqual(cli["main"](args), 0)
            device.assert_called_once_with(None)
            call = device.return_value.install_many.call_args
            self.assertEqual([name for name, _, _ in call.args[0]], ["splash", "apps", "diamond"])
            self.assertEqual(call.kwargs, dict(backup_dir=recovery.STOCK, yes=True, verify=True))
            device.return_value.adb.assert_called_once_with("reboot")
            device.reset_mock()
            device.return_value.install_many.side_effect = RuntimeError("lost connection")
            self.assertEqual(cli["main"](["all", *args]), 1)
            device.return_value.adb.assert_not_called()
            device.reset_mock()
            path.unlink()
            self.assertEqual(cli["main"](args), 1)
            device.assert_not_called()

    def test_pinned_apps_and_offline_commands(self):
        path = self.directory / "diamond-apps.img"
        sealed_apps_image(path)
        img = bytearray(path.read_bytes())
        self.image(f"{hashlib.sha256(img).hexdigest()}\n{len(img)}\n".encode())
        release = self.release(True)
        self.assertEqual(release["images"]["apps"]["target_path"], "/data/diamond/diamond-apps.img")
        with patch.object(recovery, "Recovery") as device, contextlib.redirect_stdout(io.StringIO()):
            for name in (*package.FILES, "verify"):
                self.assertEqual(cli["main"]([name, "--package", str(self.directory), "--dry-run"]), 0)
            device.assert_not_called()
            self.assertEqual(cli["main"](["diamond", "--yes", "--package", str(self.directory)]), 0)
            device.return_value.install.assert_called_once_with(
                "diamond", self.directory / "boot.img", release["images"]["diamond"]["sha256"],
                backup_dir=recovery.STOCK, restore=False, yes=True, verify=False)
        img[1024 * 1024] ^= 1  # First hash block, beyond the mounted ext4 prefix.
        path.write_bytes(img)
        with self.assertRaisesRegex(ValueError, "pin"):
            package.describe(self.directory, True)
        path.unlink()
        with self.assertRaisesRegex(ValueError, "missing pinned"):
            package.describe(self.directory, False)

    def test_apps_receipt_binds_j13_kernel_and_shared_verity_tree(self):
        path = self.directory / "diamond-apps.img"
        fields = sealed_apps_image(path)
        digest = package.release_package.sha256(path)
        self.image(f"{digest}\n{path.stat().st_size}\n".encode())
        receipt = dict(board="joinet-j13", architecture="arm", release_id="a" * 64, e2fsck="passed",
                       kernel_sha256=package.BOARD["boot"]["stock_kernel_sha256"], image_sha256=digest,
                       verity=fields)
        release = package.describe(self.directory, True, apps_receipt=receipt)
        self.assertEqual(release, package.describe(self.directory, True))
        for bad in (dict(architecture="arm64"), dict(kernel_sha256="0" * 64), dict(release_id=None),
                    dict(verity={}),
                    dict(verity={**fields, "verity_data_blocks": "255"}),
                    dict(verity={**fields, "verity_root_hash": "0" * 64})):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                package.describe(self.directory, True, apps_receipt={**receipt, **bad})

    @unittest.skipUnless(shutil.which("mformat") and shutil.which("mcopy"), "requires mtools")
    def test_local_misc_preserves_stock_and_siblings(self):
        self.image()
        release = self.release()
        stock = self.directory / "original.img"
        updated = self.directory / "new.img"
        subprocess.run(["mformat", "-i", stock, "-C", "-T", "98304", "-c", "4", "::"], check=True)
        for file in ("boot.img", "boot_pic.bin", "config.xml"):
            subprocess.run(["mcopy", "-i", stock, "-", "::/" + file], input=file.encode(), check=True)
        before = package.release_package.sha256(stock)
        release.update(stock_boot_sha256=hashlib.sha256(b"boot.img").hexdigest(),
                       stock_splash_sha256=hashlib.sha256(b"boot_pic.bin").hexdigest())
        cli["misc_copy"](self.directory, "splash", release, stock, updated)
        self.assertEqual(package.release_package.sha256(stock), before)
        self.assertEqual(subprocess.check_output(["mcopy", "-i", updated, "::/config.xml", "-"]), b"config.xml")
        self.assertEqual(subprocess.check_output(["mcopy", "-i", updated, "::/boot_pic.bin", "-"]), self.splash)
        with self.assertRaisesRegex(ValueError, "new output"):
            cli["misc_copy"](self.directory, "diamond", release, stock, stock)
