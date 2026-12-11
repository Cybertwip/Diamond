from pathlib import Path
import pytest

from apk_starter import diamond
from apk_starter.errors import StarterError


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
