# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Private vCard transfer on a physically identified removable SD card only."""
import ctypes
import errno
import os
from pathlib import Path
import re
import stat
import tempfile

from device_api import DeviceError
from sim_records import VCARD_NAME

DIRECTORY = ".Diamond-contacts"
LIMIT = 262144
PARTITION = re.compile(r"(mmcblk[0-9]{1,3})p[0-9]{1,3}")


def sd_identity(name, *, sys=Path("/sys"), dev=Path("/dev")):
    """Require both SD card identity and removable MMC block parentage."""
    match = PARTITION.fullmatch(name)
    if not match:
        raise DeviceError("Contact transfer requires an SD card partition.")
    part, parent = sys / "class/block" / name, sys / "class/block" / match[1]
    try:
        physical, parent_physical = part.resolve(strict=True), parent.resolve(strict=True)
        if physical.parent != parent_physical or "mmc_host" not in parent_physical.parts:
            raise ValueError()
        if (parent / "removable").read_text().strip() != "1" or (parent / "device/type").read_text().strip() != "SD":
            raise ValueError()
        cid = (parent / "device/cid").read_text().strip().lower()
        if not re.fullmatch(r"[0-9a-f]{32}", cid):
            raise ValueError()
        major, minor = map(int, (part / "dev").read_text().strip().split(":"))
        if (sys / "dev/block" / f"{major}:{minor}").resolve(strict=True) != physical:
            raise ValueError()
        node = dev / name
        info = node.lstat()
        if not stat.S_ISBLK(info.st_mode) or os.major(info.st_rdev) != major or os.minor(info.st_rdev) != minor:
            raise ValueError()
        return (str(physical), major, minor, cid)
    except (OSError, ValueError):
        raise DeviceError("The selected card is not a verified removable SD card.") from None


def select_sd(*, sys=Path("/sys"), dev=Path("/dev")):
    candidates = []
    for path in list((sys / "class/block").glob("mmcblk*p*"))[:32]:
        try:
            candidates.append((path.name, sd_identity(path.name, sys=sys, dev=dev)))
        except DeviceError:
            continue
    if len(candidates) != 1:
        raise DeviceError("Insert one SD card with one data partition for contact import/export." if not candidates else
                          "The SD card has multiple partitions; automatic contact-transfer selection is disabled.")
    return candidates[0]


class SDTransfer:
    """Short-lived private mount; no internal contact file or fallback copy."""
    def __init__(self, *, writable=False, sys=Path("/sys"), dev=Path("/dev"), base=Path("/run/diamond-services")):
        self.sys, self.dev, self.base, self.writable = sys, dev, base, writable
        self.name = self.identity = self.point = None
        self.fd = self.rootfd = self.folderfd = None
        self.mounted = False

    def verify(self):
        if sd_identity(self.name, sys=self.sys, dev=self.dev) != self.identity:
            raise DeviceError("The SD card changed or was removed; no internal copy is used.")
        actual = os.fstat(self.fd)
        if not stat.S_ISBLK(actual.st_mode) or (os.major(actual.st_rdev), os.minor(actual.st_rdev)) != self.identity[1:3]:
            raise DeviceError("The SD block identity changed.")

    def __enter__(self):
        try:
            self.name, self.identity = select_sd(sys=self.sys, dev=self.dev)
            self.fd = os.open(self.dev / self.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            self.verify()
            boot = os.pread(self.fd, 512, 0)
            if len(boot) != 512 or boot[510:512] != b"\x55\xaa":
                raise DeviceError("Contact transfer supports a FAT-formatted SD data partition.")
            if boot[3:11] == b"EXFAT   ":
                filesystem, options = b"exfat", b"fmask=0177,dmask=0077"
            elif boot[54:62].startswith(b"FAT") or boot[82:90].startswith(b"FAT"):
                filesystem, options = b"vfat", b"fmask=0177,dmask=0077,utf8=1"
            else:
                raise DeviceError("Contact transfer supports FAT/FAT32/exFAT SD cards; this filesystem is unsupported.")
            self.base.mkdir(mode=0o755, parents=True, exist_ok=True)
            self.point = Path(tempfile.mkdtemp(prefix="contacts-sd-", dir=self.base))
            os.chmod(self.point, 0o700)
            libc = ctypes.CDLL(None, use_errno=True)
            mount = libc.mount
            mount.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_ulong, ctypes.c_char_p]
            mount.restype = ctypes.c_int
            flags = 2 | 4 | 8 | (0 if self.writable else 1)  # NOSUID NODEV NOEXEC [RDONLY]
            source = f"/proc/self/fd/{self.fd}".encode("ascii")
            if mount(source, os.fsencode(self.point), filesystem, flags, options) != 0:
                raise DeviceError("The SD filesystem cannot be mounted for contact transfer.")
            self.mounted = True
            self.verify()
            self.rootfd = os.open(self.point, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
            if self.writable:
                try:
                    os.mkdir(DIRECTORY, 0o700, dir_fd=self.rootfd)
                except FileExistsError:
                    pass
            try:
                self.folderfd = os.open(DIRECTORY, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                                        dir_fd=self.rootfd)
            except FileNotFoundError:
                if self.writable:
                    raise
            return self
        except Exception:
            self.close()
            raise

    def files(self):
        self.verify()
        if self.folderfd is None:
            return []
        result = []
        with os.scandir(self.folderfd) as entries:
            for index, entry in enumerate(entries):
                if index >= 512:
                    raise DeviceError("The SD contact-transfer folder contains too many files.")
                if not VCARD_NAME.fullmatch(entry.name):
                    continue
                item = entry.stat(follow_symlinks=False)
                if stat.S_ISREG(item.st_mode) and 0 < item.st_size <= LIMIT:
                    result.append(entry.name)
                if len(result) > 64:
                    raise DeviceError("Keep at most 64 vCard files in the SD contact-transfer folder.")
        return sorted(result, key=str.casefold)

    def read(self, name):
        if not isinstance(name, str) or not VCARD_NAME.fullmatch(name) or self.folderfd is None:
            raise DeviceError("Select a vCard from the SD contact-transfer folder.")
        self.verify()
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=self.folderfd)
        try:
            value = os.fstat(fd)
            if not stat.S_ISREG(value.st_mode) or not 1 <= value.st_size <= LIMIT:
                raise DeviceError("The selected SD vCard is not a bounded regular file.")
            with os.fdopen(fd, "rb", closefd=False) as stream:
                result = stream.read(LIMIT + 1)
            if len(result) > LIMIT or len(result) != value.st_size:
                raise DeviceError("The SD vCard changed while it was being read.")
            self.verify()
            return result
        finally:
            os.close(fd)

    def write(self, name, data):
        if not self.writable or not VCARD_NAME.fullmatch(name) or not 1 <= len(data) <= LIMIT:
            raise DeviceError("Invalid SD contact export.")
        self.verify()
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                     0o600, dir_fd=self.folderfd)
        try:
            view = memoryview(data)
            while view:
                amount = os.write(fd, view)
                if amount <= 0:
                    raise OSError(errno.EIO, "SD write failed")
                view = view[amount:]
            os.fsync(fd)
            self.verify()
            os.fsync(self.folderfd)
        finally:
            os.close(fd)

    def close(self):
        for field in ("folderfd", "rootfd"):
            fd = getattr(self, field)
            if fd is not None:
                os.close(fd); setattr(self, field, None)
        if self.mounted:
            libc = ctypes.CDLL(None, use_errno=True)
            unmount = libc.umount2
            unmount.argtypes, unmount.restype = [ctypes.c_char_p, ctypes.c_int], ctypes.c_int
            if unmount(os.fsencode(self.point), 0) != 0:
                # Private, no executable or device content, and no app has an
                # fd into this mount. Detach only our unique temporary mount.
                unmount(os.fsencode(self.point), 2)
            self.mounted = False
        if self.fd is not None:
            os.close(self.fd); self.fd = None
        if self.point:
            try:
                self.point.rmdir()
            except OSError:
                pass
            self.point = None

    def __exit__(self, *_exc):
        self.close()
