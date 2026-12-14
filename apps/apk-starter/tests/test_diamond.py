from pathlib import Path
import pytest

from apk_starter import dexopt, diamond
from apk_starter.errors import StarterError
from apk_starter.paths import Paths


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
