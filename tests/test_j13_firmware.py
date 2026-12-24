# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise the offline J13 builders without a tablet or a vendor binary."""

import gzip
import importlib.util
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import tarfile
import tempfile
import unittest
from unittest import mock


J13 = Path(__file__).resolve().parents[1] / "device/joinet-j13"


def load(name):
    spec = importlib.util.spec_from_file_location(name, J13 / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ramdisk = load("build-initramfs")
kernel = load("build-kernel")


def sealed_apps_image(path, *, tag=b""):
    """Use a synthetic J13 ext4 header with a real two-level verity tree."""
    verity = ramdisk.shared("apps_verity")
    data = bytearray(verity.MIB)
    data[:len(tag)] = tag
    struct.pack_into("<I", data, 1028, len(data) // verity.BLOCK)
    struct.pack_into("<I", data, 1048, 2)
    struct.pack_into("<I", data, 1120, 0x42)
    data[1080:1082] = b"\x53\xef"
    data[1144:1156] = b"DIAMOND_APPS"
    path.write_bytes(data)
    return verity.seal(path, 2 * verity.MIB, salt=bytes(32))


def executable(marker):
    body = bytearray(256)
    body[:7] = b"\x7fELF\x01\x01\x01"
    struct.pack_into("<HHI", body, 16, 2, 40, 1)
    struct.pack_into("<III", body, 24, 0x10001, 52, 0)
    struct.pack_into("<IHHHH", body, 36, 0x05000400, 52, 32, 1, 0)
    struct.pack_into("<8I", body, 52, 1, 0, 0x10000, 0x10000, len(body), len(body), 5, 4096)
    body[100:100+len(marker)] = marker
    return bytes(body)


class BusyBoxTests(unittest.TestCase):
    def test_ci_matches_shared_binary_and_receipt_while_local_builds_keep_the_pin(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "stage"
            stage.mkdir()
            source = Path(tmp) / "busybox"
            binary = executable(b"BusyBox v1.37.0\0") + b"\0".join(
                name.encode() for name in ramdisk.cpio.APPLETS) + b"\0"
            source.write_bytes(binary)
            (stage / "busybox").write_bytes(binary)
            receipt = ramdisk.busybox.validate_binary(binary, "arm")
            receipt.update(schema="diamond-busybox-provenance-v1", origin={"kind": "debian-source-build"})
            provenance = source.with_suffix(".provenance.json")
            provenance.write_text(json.dumps(receipt))
            with mock.patch.dict(os.environ, DIAMOND_CI_BUSYBOX=""):
                with self.assertRaisesRegex(ValueError, "official BusyBox"):
                    ramdisk.read_busybox(stage)
            with mock.patch.dict(os.environ, DIAMOND_CI_BUSYBOX=str(source)):
                self.assertEqual(ramdisk.read_busybox(stage), binary)
                receipt["sha256"] = "0" * 64
                provenance.write_text(json.dumps(receipt))
                with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                    ramdisk.read_busybox(stage)
                (stage / "busybox").write_bytes(binary + b"x")
                with self.assertRaisesRegex(ValueError, "differs from the shared apps"):
                    ramdisk.read_busybox(stage)


class RamdiskTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.stage = self.root / "stage"
        self.stage.mkdir()
        self.out = self.root / "output/initramfs.cpio.gz"
        box = "\0" + "\0".join(ramdisk.APPLETS) + "\0"
        (self.stage / "busybox").write_bytes(executable(box.encode()))
        (self.stage / "diamond-target").write_bytes(executable(
            b"joinet-j13 watch-radio watch-touch mount-apps mount-vault watch-audio volume-set audio-test"))
        app = executable(b"Joinet J13")
        (self.stage / "dashboard").write_bytes(app)
        (self.stage / "dashboard.json").write_text(json.dumps({
            "feature": "joinet-j13", "sha256": ramdisk.digest(app),
        }))
        validate = mock.patch.object(ramdisk.busybox, "validate_binary")
        validate.start()
        self.addCleanup(validate.stop)

    def test_ram_only_deterministic_and_no_implicit_i2c_driver(self):
        first = ramdisk.build(self.stage, self.out)
        self.assertEqual(ramdisk.build(self.stage, self.out), first)
        raw = gzip.decompress(self.out.read_bytes())
        self.assertTrue(raw.startswith(b"070701"))
        self.assertEqual(len(raw), first["expanded_size_bytes"])
        self.assertIn(b"dev/console\0", raw)
        self.assertTrue({"init", "sbin/diamond-target", "opt/diamond/bin/dashboard"} <= first["files"].keys())
        self.assertNotIn("etc/j13-modules", first["files"])
        self.assertNotIn("etc/j13-touch.axes", first["files"])
        self.assertNotIn("sbin/diamond-app", first["files"])
        self.assertFalse(first["flash_enabled"])
        self.assertIsNone(first["stock_boot_sha256"])

    def test_fallback_requires_exclusive_selection_and_matching_helper(self):
        files = {p: b for p, b, _ in ramdisk.entries(self.stage, touch_fallback=True)}
        self.assertEqual(files["etc/j13-touch.axes"], b"0 2048 0 2048\n")
        with self.assertRaisesRegex(ValueError, "native GSLX680"):
            ramdisk.entries(self.stage, self.root, True)
        (self.stage / "diamond-target").write_bytes(executable(b"joinet-j13 watch-radio"))
        with self.assertRaisesRegex(ValueError, "optional GSLX680"):
            ramdisk.entries(self.stage, touch_fallback=True)

    def test_mainline_boot_has_its_own_kernel_dtb_and_module_free_ramdisk(self):
        mainline = load("build-mainline")
        receipt = ramdisk.build(self.stage, self.out)
        raw = mainline.unpack_ramdisk(self.out)
        image = bytearray(128)
        struct.pack_into("<III", image, 0x24, 0x016F2818, 0, len(image))
        dtb = bytearray(40) + b"joinet,j13\0actions,gs702c\0"
        struct.pack_into(">II", dtb, 0, 0xd00dfeed, len(dtb))
        packed = mainline.pack(image, dtb, raw)
        header, kernel_blob, archive = mainline.boot["unpack"](packed)
        self.assertEqual(kernel_blob, image + dtb)
        self.assertEqual(archive, raw)
        self.assertEqual(struct.unpack_from("<III", header, 12), (0x8000, len(raw), 0x1000000))
        with self.assertRaisesRegex(ValueError, "device tree"):
            mainline.pack(image, dtb[:-1], raw)
        receipt["stock_boot_sha256"] = "a" * 64
        manifest = Path(str(self.out) + ".json")
        manifest.write_text(json.dumps(receipt))
        with self.assertRaisesRegex(ValueError, "stock modules"):
            mainline.unpack_ramdisk(self.out)
        receipt["stock_boot_sha256"] = None
        receipt["files"]["etc/j13-drivers.tar.gz"] = "b" * 64
        manifest.write_text(json.dumps(receipt))
        with self.assertRaisesRegex(ValueError, "stock modules"):
            mainline.unpack_ramdisk(self.out)

    def test_other_board_and_unverified_image_rejected(self):
        (self.stage / "dashboard.json").write_text('{"feature":"alcatel-9006w"}')
        with self.assertRaisesRegex(ValueError, "receipt"):
            ramdisk.build(self.stage, self.out)
        self.assertFalse(self.out.exists())
        (self.root / "misc").mkdir()
        (self.root / "misc/boot.img").write_bytes(b"different stock build")
        with self.assertRaisesRegex(ValueError, "stock boot"):
            ramdisk.stock_drivers(self.root)

    def test_optional_apps_image_is_pinned_and_stays_external(self):
        path = self.root / "apps.img"
        sealed_apps_image(path)
        data = path.read_bytes()
        digest = ramdisk.digest(data)
        self.assertEqual(ramdisk.apps_pin(path), (digest, len(data)))
        with self.assertRaisesRegex(ValueError, "requires the verified stock"):
            ramdisk.build(self.stage, self.out, apps=path)
        stock = self.root / "stock"
        (self.stage / "apps").mkdir(exist_ok=True)
        (self.stage / "apps/diamond-update").write_bytes(executable(b"update"))
        (self.stage / "apps/libsodium-copyright").write_bytes(b"fixture license")
        with mock.patch.object(ramdisk, "stock_drivers", return_value={}) as modules:
            receipt = ramdisk.build(self.stage, self.out, stock=stock, apps=path)
            modules.assert_called_once_with(stock, with_apps=True)
            self.assertEqual(receipt["apps_sha256"], digest)
            self.assertEqual(receipt["apps_size_bytes"], len(data))
            self.assertEqual(receipt["apps_path"], "/data/diamond/diamond-apps.img")
            files = receipt["files"]
            self.assertIn("sbin/diamond-app", files)
            self.assertIn("sbin/diamond-update", files)
            self.assertIn("etc/diamond-ctw-version", files)
            self.assertEqual(files["etc/j13-apps"], ramdisk.digest(f"{digest}\n{len(data)}\n".encode()))
            self.assertTrue({"etc/j13-programs.tar.gz", "sbin/diamond-target", "bin/busybox"} <= files.keys())
            self.assertNotIn("opt/diamond/bin/dashboard", files)
            self.assertNotIn("opt/diamond/bin/diamond-vault", files)
            raw = gzip.decompress(self.out.read_bytes())
            offset = raw.index(b"etc/j13-programs.tar.gz\0") + len(b"etc/j13-programs.tar.gz\0")
            with tarfile.open(fileobj=io.BytesIO(raw[(offset+3) & ~3:]), mode="r:gz") as programs:
                self.assertEqual(programs.getnames(), ["dashboard"])
                self.assertTrue(all(f.isfile() and f.mode == 0o755 for f in programs))
                self.assertEqual(programs.extractfile("dashboard").read(), (self.stage / "dashboard").read_bytes())
            self.assertFalse(any(name.endswith(".img") for name in files))
            offline = ramdisk.build(self.stage, self.out, stock=stock)
            modules.assert_called_with(stock, with_apps=False)
            self.assertNotIn("apps_path", offline)
            self.assertNotIn("etc/j13-apps", offline["files"])
            self.assertNotIn("sbin/diamond-update", offline["files"])
            self.assertNotIn("etc/diamond-ctw-version", offline["files"])
            self.assertIn("sbin/diamond-app", offline["files"])
            self.assertIn("opt/diamond/bin/diamond-app-supervisor", offline["files"])
            raw = gzip.decompress(self.out.read_bytes())
            for path in (b"mnt/actd", b"mnt/apps", b"opt/diamond/runtime", b"/run/diamond-data/media"):
                self.assertIn(path, raw)

    def test_preview_uses_installed_receipt_even_with_a_stale_stage(self):
        preview = self.root / "preview"
        preview.mkdir()
        for program in ("supervisor", "diamond-windows"):
            (preview / program).write_bytes(executable(program.encode()))
        staged = self.stage / "apps"
        staged.mkdir(exist_ok=True)
        receipt = dict(board="diamond-tablet", architecture="arm", release_id="a" * 64)
        (staged / "apps-image.json").write_text(json.dumps(receipt))
        def build():
            with mock.patch.object(ramdisk, "stock_drivers", return_value={}):
                ramdisk.build(self.stage, self.out, stock=self.root / "stock", launcher_preview=preview)
        with self.assertRaises(FileNotFoundError):
            build()
        target = preview / "apps-image.json"
        target.write_text(json.dumps(dict(receipt, architecture="arm64")))
        with self.assertRaisesRegex(ValueError, "ARM32"):
            build()
        target.write_text(json.dumps(dict(receipt, release_id="b" * 64)))
        bridge = preview / "diamond-app-input"
        bridge.write_bytes(b"not an ARM executable")
        with self.assertRaisesRegex(ValueError, "ARM32 X11"):
            build()
        bridge.write_bytes(executable(b"X11"))
        build()
        raw = gzip.decompress(self.out.read_bytes())
        name = b"etc/j13-launchers.tar.gz\0"
        offset = raw.index(name) + len(name)
        with tarfile.open(fileobj=io.BytesIO(raw[(offset+3) & ~3:]), mode="r:gz") as archive:
            self.assertEqual(archive.extractfile("release").read(), b"b" * 64 + b"\n")
            self.assertIn("apk_starter/diamond_tiles.py", archive.getnames())
            self.assertIn("apk_starter/diamond_mount.py", archive.getnames())
            self.assertNotIn("scripts-only", archive.getnames())
            self.assertIn("supervisor", archive.getnames())
            self.assertIn("diamond-windows", archive.getnames())
            self.assertEqual(archive.extractfile("diamond-app-input").read(), bridge.read_bytes())

    def test_scripts_only_preview_requires_a_matching_receipt_and_omits_native_programs(self):
        preview = self.root / "preview"
        preview.mkdir()
        (preview / "diamond-app-input").write_bytes(executable(b"X11"))
        with self.assertRaisesRegex(ValueError, "requires --launcher-preview"):
            ramdisk.build(self.stage, self.out, launcher_scripts_only=True)
        with mock.patch.object(ramdisk, "stock_drivers", return_value={}):
            def build():
                ramdisk.build(self.stage, self.out, stock=self.root / "stock", launcher_preview=preview,
                              launcher_scripts_only=True)
            with self.assertRaises(FileNotFoundError):
                build()
            receipt = dict(board="diamond-tablet", architecture="arm", release_id="c" * 64)
            (preview / "apps-image.json").write_text(json.dumps(receipt))
            build()
        raw = gzip.decompress(self.out.read_bytes())
        name = b"etc/j13-launchers.tar.gz\0"
        offset = raw.index(name) + len(name)
        with tarfile.open(fileobj=io.BytesIO(raw[(offset+3) & ~3:]), mode="r:gz") as archive:
            self.assertEqual(archive.extractfile("release").read(), b"c" * 64 + b"\n")
            self.assertIn("scripts-only", archive.getnames())
            self.assertIn("diamond-box86", archive.getnames())
            self.assertIn("apk_starter/diamond_portable.py", archive.getnames())
            self.assertNotIn("supervisor", archive.getnames())
            self.assertNotIn("diamond-windows", archive.getnames())
            self.assertNotIn("diamond-app-input", archive.getnames())

    def test_stock_boot_discovers_apps_without_an_image_pin(self):
        # Run the storage branch in a disposable root. No image, drivers or
        # device mounts are needed to exercise launch ordering and UI states.
        init = (J13 / "runtime/init").read_text()
        branch = init[init.index("if [ -x /sbin/diamond-app ]"):init.index("/sbin/diamond-target watch-radio")]
        branch = branch.replace("/sbin/", "./sbin/").replace("/etc/", "./etc/").replace("/run/", "./run/")
        branch = branch.replace("/opt/diamond/bin/diamond-app-supervisor", "./sbin/test-supervisor")
        (self.root / "run/diagnostics").mkdir(parents=True)
        (self.root / "etc").mkdir()
        (self.root / "etc/j13-storage-modules").touch()
        (self.root / "sbin").mkdir()
        app = self.root / "sbin/diamond-app"
        app.touch(mode=0o755)
        supervisor = self.root / "sbin/test-supervisor"
        supervisor.write_text('#!/bin/sh\necho "$1" >> calls\n')
        supervisor.chmod(0o755)
        target = self.root / "sbin/diamond-target"
        target.write_text('#!/bin/sh\necho "$1" >> calls\nif [ "$1" = mount-apps ]; then exit "$RESULT"; fi\n')
        target.chmod(0o755)
        for result, expected in ((0, "ready"), (3, "missing"), (1, "failed")):
            (self.root / "calls").write_text("")
            subprocess.run(["sh", "-c", "prepare_storage() { return 0; }\n" + branch + "wait\n"],
                           cwd=self.root, check=True, env={**os.environ, "RESULT": str(result)})
            calls = ["mount-vault", "mount-apps"] + (["warm-windows"] if result == 0 else [])
            self.assertEqual((self.root / "calls").read_text().splitlines(), calls)
            self.assertEqual((self.root / "run/diamond-apps-state").read_text().strip(), expected)

    def test_apps_rejects_aliases_and_wrong_format(self):
        image = self.root / "image"
        for data in (b"", b"ANDROID!" + bytes(4088), b"x" * 4095):
            image.write_bytes(data)
            with self.assertRaises(ValueError):
                ramdisk.apps_pin(image)
        link = self.root / "app-link"
        link.symlink_to(image)
        with self.assertRaises(ValueError):
            ramdisk.apps_pin(link)
        with self.assertRaisesRegex(ValueError, "aliases"):
            ramdisk.build(self.stage, image, stock=self.root / "stock", apps=image)

    def test_rejects_unsealed_apps_invalid_padding_and_unsupported_features(self):
        path = self.root / "apps.img"
        sealed_apps_image(path)
        image = path.read_bytes()
        incompatible = bytearray(image)
        struct.pack_into("<I", incompatible, 1120, 0xc2)
        for data in (image[:1024 * 1024], image[:-512], image + bytes(1024 * 1024),
                     image[:-1] + b"\x01", incompatible):
            path.write_bytes(data)
            with self.assertRaises(ValueError):
                ramdisk.apps_pin(path)

    def test_pinned_stock_modules_order_parameters_and_tampering(self):
        stock = self.root / "stock"
        modules = stock / "misc/modules"
        modules.mkdir(parents=True)
        profile_dir = self.root / "board/kernel"
        profile_dir.mkdir(parents=True)
        header = b"\x7fELF\x01\x01\x01".ljust(16, b"\0") + b"\x01\x00\x28\x00"
        profile = {"kernel_version": "Linux test", "vermagic": "test", "modules": [], "resources": {}}
        for filename, dep in (("asoc_de.ko", b""), ("asoc_fb.ko", b"asoc_de"), ("camera_gc0309.ko", b"")):
            data = header + b"\0vermagic=test\0depends=" + dep + b"\0"
            (modules / filename).write_bytes(data)
            profile["modules"].append({"file": filename, "sha256": ramdisk.digest(data)})
        profile["modules"][-1]["parameter"] = "camera_front_back=3"
        (modules / "nanddisk.ko").write_bytes(b"unselected")
        template = b"Android boot image fixture\nLinux test"
        (stock / "misc/boot.img").write_bytes(template)
        manifest = profile_dir / "stock.json"
        manifest.write_text(json.dumps(profile))
        with mock.patch.object(ramdisk, "HERE", profile_dir.parent), mock.patch.dict(
                ramdisk.BOARD["boot"], {"stock_boot_sha256": ramdisk.digest(template)}):
            drivers = ramdisk.stock_drivers(stock)
            self.assertNotIn("misc/modules/nanddisk.ko", drivers)
            self.assertEqual(drivers["etc/j13-modules"].splitlines(), [
                b"/misc/modules/asoc_de.ko", b"/misc/modules/asoc_fb.ko",
                b"/misc/modules/camera_gc0309.ko camera_front_back=3"])
            profile["modules"].reverse()
            manifest.write_text(json.dumps(profile))
            with self.assertRaisesRegex(ValueError, "dependency"):
                ramdisk.stock_drivers(stock)
            (modules / "camera_gc0309.ko").write_bytes(b"damaged")
            with self.assertRaisesRegex(ValueError, "module hash"):
                ramdisk.stock_drivers(stock)

    def test_stock_profile_and_init(self):
        profile = json.loads((J13 / "kernel/stock.json").read_text())
        order = [m["file"] for m in profile["modules"]]
        self.assertLess(order.index("atc260x_audio.ko"), order.index("sndrv.ko"))
        names = {m["file"] for m in profile["modules"]}
        self.assertTrue({"asoc_fb.ko", "ctp_gslX680.ko", "gsensor_mc3230.ko", "atc260x_power.ko",
                         "camera_gc0309.ko", "wlan_8703bs.ko"} <= names)
        self.assertLess(order.index("mmc_core.ko"), order.index("mmc_block.ko"))
        self.assertFalse(names & {"miscinfos.ko", "g_android.ko", "adfu_udc.ko"})
        self.assertFalse(any("nand" in name for name in names))
        self.assertEqual([m["file"] for m in profile["apps_storage"]], [
            "nandcore.ko", "virnand.ko", "nandunit.ko", "nandreq.ko", "nanddisk.ko"])
        init = J13 / "runtime/init"
        subprocess.run(["sh", "-n", init], check=True)
        subprocess.run(["sh", "-n", J13 / "runtime/diamond-app"], check=True)
        text = init.read_text()
        self.assertLess(text.index("/proc/version"), text.index("insmod"))
        self.assertLess(text.index("done < /etc/j13-modules"), text.index("diamond-target watch-audio"))
        self.assertLess(text.index("diamond-target watch-audio"), text.index("diamond-target mount-apps"))
        self.assertLess(text.index("diamond-target mount-vault"), text.index("diamond-target mount-apps"))
        self.assertNotIn("echo ram > /run/diamond-preferences-ready", text)
        self.assertNotIn("/dev/act", text)

    def test_wine_server_directory_is_private_and_in_ram(self):
        init = (J13 / "runtime/init").read_text()
        start = init.index("mkdir -m 0755 /run/user")
        end = init.index("if [ -f /etc/j13-modules ]", start)
        self.assertLess(init.index("tmpfs /run "), start)
        self.assertLess(end, init.index("diamond-target mount-apps"))
        # Exercise the boot umask and mode bits without changing host ownership.
        script = init[start:end].replace("/run/user", "./user").replace("/bin/busybox chown", "echo")
        result = subprocess.run(["sh", "-c", "umask 077\n" + script], cwd=self.root,
                                capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), "65534:65534 ./user/65534")
        self.assertEqual((self.root / "user").stat().st_mode & 0o777, 0o755)
        self.assertEqual((self.root / "user/65534").stat().st_mode & 0o777, 0o700)

    def test_preview_package_access_and_failed_extraction(self):
        init = (J13 / "runtime/init").read_text()
        start = init.index("if [ -f /etc/j13-launchers.tar.gz ]")
        end = init.index("/bin/busybox tar -xzf /etc/j13-programs", start)
        self.assertLess(init.index("tmpfs /run "), start)
        self.assertIn("/run/diamond-launchers.new", init[start:end])
        script = init[start:end].replace("/bin/busybox ", "")
        script = script.replace("/etc/j13-launchers.tar.gz", "./test.tgz").replace("/run/", "./")
        for valid in (True, False):
            root = self.root / str(valid)
            root.mkdir()
            payload = root / "test.tgz"
            if valid:
                with tarfile.open(payload, "w:gz") as archive:
                    entry = tarfile.TarInfo("apk_starter/launcher.py")
                    entry.mode = 0o755
                    archive.addfile(entry)
            else:
                payload.write_bytes(b"incomplete")
            subprocess.run(["sh", "-c", "umask 077\n" + script], cwd=root, capture_output=True, check=True)
            if valid:
                package = root / "diamond-launchers/apk_starter"
                self.assertEqual(package.parent.stat().st_mode & 0o777, 0o700)
                self.assertEqual(package.stat().st_mode & 0o777, 0o755)
                self.assertTrue((package / "launcher.py").stat().st_mode & 0o004)
            else:
                self.assertFalse((root / "diamond-launchers").exists())
                self.assertIn("extraction failed", (root / "diamond-launcher-status").read_text())

    def test_rejects_old_helper_without_actions_audio(self):
        (self.stage / "diamond-target").write_bytes(executable(b"joinet-j13 watch-radio mount-apps"))
        with self.assertRaisesRegex(ValueError, "playback service"):
            ramdisk.entries(self.stage, self.root / "stock")

    def test_pixi_standalone_build_does_not_require_j13_files(self):
        self.assertNotIn(J13 / "tablet.rs", ramdisk.ui.input_files())
        self.assertIn(J13 / "tablet.rs", ramdisk.ui.input_files("joinet-j13"))


class KernelTests(unittest.TestCase):
    base = "CONFIG_ARM=y\nCONFIG_CPU_V7=y\nCONFIG_ARCH_LEOPARD=y\nCONFIG_MACH_LEOPARD_EVB=y\n"

    def test_audit_recognizes_the_stock_module_aliases_without_claiming_a_port(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)
            (source / "Makefile").write_text("VERSION = 3\nPATCHLEVEL = 4\nSUBLEVEL = 0\n")
            configs = source / "arch/arm/configs"
            configs.mkdir(parents=True)
            (configs / "leopard_evb_defconfig").write_text(self.base)
            (source / "drivers").mkdir()
            (source / "drivers/Makefile").write_text("obj-m += asoc_fb.o atc260x_audio.o wlan_8703bs.o\n")
            report = load("kernel-source-audit").audit(source)
            self.assertIn("leopard_evb_defconfig", report["candidate_configs"])
            for name in ("soc_family", "display", "audio", "wifi"):
                self.assertGreater(report["features"][name]["matching_files"], 0)
            self.assertFalse(report["board_boot_verified"])

    def test_preserves_bsp_and_checks_required_symbols(self):
        config, required = kernel.merge(self.base + "CONFIG_LOCALVERSION=\"+\"\n", Path("/tmp/test.cpio"), True)
        self.assertIn('CONFIG_LOCALVERSION="+"', config)
        self.assertIn("CONFIG_INPUT_UINPUT=y", config)
        self.assertIn("CONFIG_INPUT_EVDEV=y", config)
        self.assertIn("CONFIG_MACH_LEOPARD_EVB=y", config)
        kernel.verify_config(config, required)
        with self.assertRaisesRegex(ValueError, "CONFIG_ARM"):
            kernel.verify_config(config.replace("CONFIG_ARM=y", "CONFIG_ARM=n"), required)
        for config in (self.base + "CONFIG_ARM64=y\n", "CONFIG_ARM=y\nCONFIG_CPU_V7=y\n"):
            with self.assertRaises(ValueError):
                kernel.merge(config, Path("/tmp/test.cpio"))

    def test_arm32_zimage_bounds(self):
        image = bytearray(128)
        struct.pack_into("<III", image, 0x24, 0x016F2818, 0, len(image))
        kernel.verify_image(image)
        with self.assertRaisesRegex(ValueError, "header"):
            kernel.verify_image(image[:-1])


if __name__ == "__main__":
    unittest.main()
