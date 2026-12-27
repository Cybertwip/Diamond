import errno
import json
import os
from pathlib import Path
import shutil
from types import SimpleNamespace
import pytest

from apk_starter import dexopt, diamond, diamond_mount
from apk_starter.errors import StarterError
from apk_starter.paths import Paths


def test_prefetch_skips_missing_libraries_and_bounds_cache_hints(tmp_path, monkeypatch):
    paths = Paths(tmp_path / "data", tmp_path / "cache", tmp_path / "prefix")
    lib = paths.prefix / "lib/art"
    lib.mkdir(parents=True)
    for name in ("libdexfile.so", "libandroidfw.so"):
        with (lib / name).open("wb") as out:
            out.truncate(15 << 20)
    calls = []
    monkeypatch.setattr(os, "POSIX_FADV_WILLNEED", 3, raising=False)
    monkeypatch.setattr(os, "posix_fadvise", lambda *args: calls.append(args), raising=False)
    diamond.prefetch_runtime(paths)
    assert sum(length for _, _, length, _ in calls) == 24 << 20
    assert all(0 < length <= 256 << 10 and hint == 3 for _, _, length, hint in calls)


def test_prefetch_reserves_space_for_each_runtime_dex(tmp_path, monkeypatch):
    paths = Paths(tmp_path / "data", tmp_path / "cache", tmp_path / "prefix")
    root = paths.prefix / "lib/java/dex"
    hints = {}
    for name in ("art/core-oj-hostdex.jar", "art/core-libart-hostdex.jar", "android_translation_layer/api-impl.jar"):
        jar = root / name
        jar.parent.mkdir(parents=True, exist_ok=True)
        with jar.open("wb") as out:
            out.truncate(16 << 20)
        hints[jar.stat().st_ino] = 0

    def record(fd, offset, length, hint):
        ino = os.fstat(fd).st_ino
        assert hints[ino] == offset
        hints[ino] += length

    monkeypatch.setattr(os, "POSIX_FADV_WILLNEED", 3, raising=False)
    monkeypatch.setattr(os, "posix_fadvise", record, raising=False)
    diamond.prefetch_runtime(paths)
    assert list(hints.values()) == [6 << 20, 4 << 20, 14 << 20]


def test_apk_picker_uses_public_folders_only_on_diamond(tmp_path, monkeypatch):
    usb, sd = (tmp_path / drive / "android" for drive in ("DIAMOND", "SD"))
    monkeypatch.setattr(diamond, "USB_APKS", usb)
    monkeypatch.setattr(diamond, "SD_APKS", sd)
    env = {diamond.FLAG: "1"}
    assert not diamond.apk_folders(env)
    sd.mkdir(parents=True)
    assert diamond.apk_folders(env) == [sd]
    usb.mkdir(parents=True)
    assert diamond.apk_folders(env) == [usb, sd]
    assert not diamond.apk_folders({})
    usb.rmdir()
    usb.symlink_to(sd)
    assert diamond.apk_folders(env) == [sd]


@pytest.mark.parametrize("machine", ["armv7l", "armv8l"])
def test_pixi_uses_standalone_art_cache(tmp_path, monkeypatch, machine):
    monkeypatch.setattr(dexopt.platform, "machine", lambda: machine)
    card = tmp_path / "android"
    info = f"41 32 179:1 /.diamond-android {card} rw,nosuid,nodev - ext4 /dev/mmcblk1p1 rw"
    env = {"ANDROID_DATA": "/data", "DIAMOND_APK_ENVIRONMENT": "1"}
    diamond.configure(env, Path("/opt/diamond-apk"), card, info)
    paths = Paths.from_env(env)
    assert env["SSL_CERT_FILE"] == "/etc/ssl/certs/ca-certificates.crt"
    assert "ANDROID_DATA" not in env
    assert dexopt.dalvik_cache(paths, env) == card / "cache/art/arm"
    assert dexopt.cache_file(paths, dexopt.boot_image(paths), env).parent == card / "cache/art/arm"


def test_card_mount_requires_real_writable_private_mmc():
    card = Path("/tmp/diamond-android")
    good = "41 32 179:1 /.diamond-android /tmp/diamond-android rw,nosuid,nodev - ext4 /dev/mmcblk1p1 rw"
    diamond.check_mount(card, good)
    for bad in ("", good.replace("/.diamond-android", "/.diamond-box86"), good.replace("ext4", "vfat"), good.replace("rw,nosuid", "ro,nosuid"),
                good.replace("nodev", "dev"), good.replace("/dev/mmcblk1p1", "tmpfs"),
                good.replace("/tmp/diamond-android", "/tmp"), good + "\n" + good):
        with pytest.raises(StarterError):
            diamond.check_mount(card, bad)


def test_card_mount_requires_root_attestation_for_fuse2fs(tmp_path, monkeypatch):
    marker = tmp_path / "profiles"
    monkeypatch.setattr(diamond_mount, "MARKER", marker)
    card = diamond.CARD
    good = (f"41 32 0:19 /.diamond-android {card} rw,nosuid,nodev,noatime - fuse.ext4 "
            "/dev/block/mmcblk1 rw,user_id=0,group_id=0,default_permissions,allow_other")

    def rejected(line=good):
        with pytest.raises(StarterError):
            diamond.check_mount(card, line)

    rejected()
    marker.write_text("0:19\n")
    marker.chmod(0o644)
    fstat = os.fstat
    uid = 65534
    # Check the actual open/read/permissions while simulating root ownership
    # on developer machines and unprivileged CI workers.
    monkeypatch.setattr(diamond_mount.os, "fstat",
                        lambda fd: SimpleNamespace(st_mode=fstat(fd).st_mode, st_uid=uid))
    rejected()
    uid = 0
    diamond.check_mount(card, good)
    diamond.check_mount(card, good.replace("/dev/block/", "/dev/"))
    for option in diamond_mount.FUSE2FS_OPTIONS:
        rejected(good.replace("," + option, ""))
    for old, new in (("0:19", "0:1"), ("rw,nosuid", "ro,nosuid"), ("nodev", "dev"),
                     ("nosuid", "suid"), ("mmcblk1 rw", "mmcblk1 ro"), ("android ", "box86 "),
                     ("fuse.ext4", "fuse"), ("fuse.ext4", "fuse.fuse2fs"),
                     ("mmcblk1", "loop0"), ("mmcblk1", "mmcblk1p1")):
        rejected(good.replace(old, new))
    for value in ("0:190\n", "0:19", "0:19\n0:21\n"):
        marker.write_text(value)
        rejected()
    marker.write_text("0:19\n")
    marker.chmod(0o664)
    rejected()
    marker.chmod(0o644)
    target = marker.rename(tmp_path / "other")
    marker.symlink_to(target)
    rejected()
    marker.unlink()
    marker.mkdir()
    rejected()


def test_card_private_dir_rejects_symlinks_and_public_modes(tmp_path):
    private = tmp_path / "private"
    diamond.private_dir(private)
    private.chmod(0o755)
    with pytest.raises(StarterError):
        diamond.private_dir(private)
    link = tmp_path / "link"
    link.symlink_to(private)
    with pytest.raises(StarterError):
        diamond.private_dir(link)


def test_sd_library_omits_hidden_folders_links_and_unrelated_files(tmp_path, monkeypatch):
    from apk_starter import gui_model
    sd = tmp_path / "android"
    (sd / "Reader").mkdir(parents=True)
    (sd / ".private").mkdir()
    (sd / ".private/private.apk").touch()
    (sd / "link").symlink_to(sd / ".private")
    (sd / "link.apk").symlink_to(sd / ".private/private.apk")
    (sd / "README.txt").touch()
    parts = [sd / "Reader/base.apk", sd / "Reader/config.apk"]
    for path in parts:
        path.touch()
    monkeypatch.setattr(diamond, "SD_APKS", sd)
    monkeypatch.setattr(diamond, "USB_APKS", tmp_path / "missing")
    monkeypatch.setattr(gui_model, "group_parts", lambda files: [files])
    assert diamond.catalog({diamond.FLAG: "1"}) == [parts]
    assert diamond.catalog({}) == []


def test_open_folder_preserves_split_groups_and_rechecks_selection(tmp_path, monkeypatch):
    from apk_starter import gui_model
    from apk_starter.diamond_library import Watch, read_folder
    usb = tmp_path / "DIAMOND/android"
    sd = tmp_path / "SD/android"
    root = usb / "Downloads/Reader"
    root.mkdir(parents=True)
    parts = [root / "base.apk", root / "config.arm.apk"]
    for f in parts + [root / "Notes.txt", root / ".other.apk"]:
        f.touch()
    monkeypatch.setattr(diamond, "USB_APKS", usb)
    monkeypatch.setattr(diamond, "SD_APKS", sd)
    monkeypatch.setattr(gui_model, "group_parts", lambda files: [files])
    env = {diamond.FLAG: "1"}
    watch = Watch()
    folder, folders, files = read_folder((usb, sd), root, watch)
    assert (folder, folders, diamond.packages(files)) == (root, [], [parts])
    diamond.check_selection(parts, env)
    assert not watch.changed()
    sd.mkdir(parents=True)
    assert watch.changed()
    with pytest.raises(StarterError):
        diamond.check_selection([parts[0], sd / "config.apk"], env)
    parts[1].unlink()
    parts[1].symlink_to(parts[0])
    with pytest.raises(StarterError):
        diamond.check_selection(parts, env)
    moved = root.rename(root.parent / "moved")
    root.symlink_to(moved)
    with pytest.raises(StarterError):
        diamond.check_selection(parts[:1], env)
    with pytest.raises(OSError):
        read_folder((usb, sd), root, Watch())


def test_gui_defers_seed_but_all_store_launch_paths_still_verify():
    app = "org.example.reader"
    env = {"APK_STARTER_FROM_WINDOW": "1"}
    assert not diamond.verify_before_start([], {})
    assert not diamond.verify_before_start([app], env)
    assert not diamond.verify_before_start(["--debug", "--", app], env)
    assert diamond.verify_before_start([app], {})
    for args in ([diamond.aurora.PACKAGE], ["--debug-full", "--", diamond.aurora.PACKAGE],
                 [diamond.aurora.PACKAGE, app], ["/tmp/store.apk"], ["--list"]):
        assert diamond.verify_before_start(args, env)
        assert diamond.verify_before_start(args, {})


@pytest.mark.parametrize("error,category", [
    (PermissionError(errno.EACCES, "personal-path-on-SD"), "profile"),
    (FileNotFoundError(errno.ENOENT, "personal-path-on-SD"), "storage-io"),
    (OSError(errno.ENOSPC, "personal-path-on-SD"), "storage-full"),
    (MemoryError(), "memory"),
    (StarterError("personal-path-on-SD"), "install"),
    (ValueError("personal-path-on-SD"), "error"),
])
def test_store_diagnostics_only_emit_fixed_results(error, category, monkeypatch, capsys):
    def fail(*args):
        raise error

    monkeypatch.setattr(diamond, "_ensure_aurora", fail)
    with pytest.raises(diamond.AuroraError) as result:
        diamond.ensure_aurora(None, {})
    assert result.value.category == category
    assert "personal-path-on-SD" not in str(result.value)
    assert capsys.readouterr().err == f"diamond-aurora: {category}\n"


def test_store_missing_and_untrusted_seed_refused_before_install(tmp_path, capsys):
    paths = Paths(tmp_path / "data", tmp_path / "cache", tmp_path / "prefix")
    seed = paths.prefix / "share/apk-starter/aurora.apk"
    seed.parent.mkdir(parents=True)
    for category in ("seed-missing", "seed-checksum"):
        with pytest.raises(diamond.AuroraError):
            diamond.ensure_aurora(paths, {})
        assert capsys.readouterr().err == f"diamond-aurora: {category}\n"
        assert not paths.apk(diamond.aurora.PACKAGE).exists()
        seed.write_bytes(b"incomplete")


@pytest.mark.skipif(not os.path.isfile(os.environ.get("APK_STARTER_SIGNED_APK", "")),
                    reason="requires the signed Aurora APK")
def test_signed_store_verification_and_metadata_repair(tmp_path, monkeypatch, capsys):
    from apk_starter import apkinfo, splits

    paths = Paths(tmp_path / "data", tmp_path / "cache", tmp_path / "prefix")
    env = {diamond.FLAG: "1", "APK_STARTER_NATIVE": "1", "APK_STARTER_PREFIX": str(paths.prefix),
           "XDG_DATA_HOME": str(paths.data_home), "XDG_CACHE_HOME": str(paths.cache_home),
           "APK_STARTER_MENU_DIR": str(tmp_path / "menu")}
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(splits.platform, "machine", lambda: "armv7l")
    pkg = diamond.aurora.PACKAGE
    seed = paths.prefix / "share/apk-starter/aurora.apk"
    seed.parent.mkdir(parents=True)
    shutil.copyfile(os.environ["APK_STARTER_SIGNED_APK"], seed)
    assert diamond.verify_seed(seed, pinned=True).version_code == diamond.SEED_CODE
    diamond.ensure_aurora(paths, env)
    assert capsys.readouterr().err == "diamond-aurora: installed\n"
    assert paths.apk(pkg).read_bytes() == seed.read_bytes()
    paths.meta(pkg).write_text("[]")
    diamond.ensure_aurora(paths, env)
    assert capsys.readouterr().err == "diamond-aurora: repaired\n"
    assert json.loads(paths.meta(pkg).read_text())["package"] == pkg
    monkeypatch.setattr(apkinfo, "parse_table", lambda data: pytest.fail("decoded installed resources"))
    diamond.ensure_aurora(paths, env)
    assert capsys.readouterr().err == "diamond-aurora: ready\n"
    for attr, value, category in (("SIGNER", "00" * 32, "signer"), ("PACKAGE", "wrong.package", "manifest")):
        with monkeypatch.context() as m:
            m.setattr(diamond.aurora, attr, value)
            with pytest.raises(diamond.AuroraError) as error:
                diamond.verify_seed(seed)
            assert error.value.category == category
    with monkeypatch.context() as m:
        m.setattr(diamond, "SEED_CODE", 0)
        with pytest.raises(diamond.AuroraError) as error:
            diamond.verify_seed(seed, pinned=True)
        assert error.value.category == "version"
    installed = paths.apk(pkg)
    data = bytearray(installed.read_bytes())
    data[5000] ^= 1
    installed.write_bytes(data)
    with pytest.raises(diamond.AuroraError):
        diamond.ensure_aurora(paths, env)
    assert capsys.readouterr().err == "diamond-aurora: signature\n"
    assert installed.read_bytes() == data
