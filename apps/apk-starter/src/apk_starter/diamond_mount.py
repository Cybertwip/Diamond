# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Shared setup for the three Diamond launchers."""
import os
from pathlib import Path
import re
import stat


MARKER = Path("/run/diamond-sd-profiles")
FUSE2FS_OPTIONS = {"user_id=0", "group_id=0", "default_permissions", "allow_other"}


def catalog_renderer():
    """Set up the tile window before GTK opens X11. Keep guest settings intact."""
    settings = dict(GSK_RENDERER="cairo", GDK_DISABLE="vulkan,gl", GTK_A11Y="none",
                    GSETTINGS_BACKEND="memory", PYTHONDONTWRITEBYTECODE="1")
    original = {key: os.environ.get(key) for key in settings}
    os.environ.update(settings)
    return original


def approved_device(device: str) -> bool:
    """The SD owner attests one specific mount inside this app namespace."""
    if not re.fullmatch(r"[0-9]+:[0-9]+", device):
        return False
    expected = (device + "\n").encode("ascii")
    try:
        fd = os.open(MARKER, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            info = os.fstat(fd)
            return (stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022
                    and os.read(fd, len(expected) + 1) == expected)
        finally:
            os.close(fd)
    except OSError:
        return False


def private_mount(card: Path, profile: str, mountinfo: str) -> bool:
    # The fixed guest paths contain no characters escaped by mountinfo.
    rows = []
    for line in mountinfo.splitlines():
        left, sep, right = line.partition(" - ")
        fields, fs = left.split(), right.split()
        if sep and len(fields) >= 6 and len(fs) >= 3 and fields[4] == str(card):
            rows.append((fields, fs))
    if len(rows) != 1:
        return False
    fields, fs = rows[0]
    if (fields[3] != profile or not {"rw", "nodev", "nosuid"} <= set(fields[5].split(","))
            or "rw" not in fs[2].split(",")):
        return False
    # Physical SD identity is checked by the supervisor before binding.
    if fs[0] == "ext4":
        return fs[1].startswith("/dev/mmcblk")
    # Older kernels need fuse2fs for ext4 card features. Never trust an
    # arbitrary FUSE mount just because it uses the same profile name.
    return (fs[0] == "fuse.ext4" and re.fullmatch(r"/dev/(?:block/)?mmcblk[0-9]+", fs[1]) is not None
            and FUSE2FS_OPTIONS <= set(fs[2].split(",")) and approved_device(fields[2]))
