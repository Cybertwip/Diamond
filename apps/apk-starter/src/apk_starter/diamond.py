"""Diamond's card-bound Android application environment.

The supervisor must bind a private directory from an explicitly selected,
writable ext4 SD volume at CARD. No falling back to RAM, eMMC or the normal
Linux home. This is storage separation, not a per-APK security sandbox.
"""
import argparse
import fcntl
import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path

from . import apksig, aurora
from .apkinfo import read_apk_info
from .errors import StarterError
from .paths import Paths

CARD = Path("/tmp/diamond-android")
USB_APKS = Path("/tmp/DIAMOND/android")
SD_APKS = Path("/tmp/SD/android")
SEED_CODE = 76
SEED_SHA256 = "fd9c75d90d0f4a7c132b9b4a5a2cf1992a45e03b8d8ff988b7dcfbc0db2c4d11"
FLAG = "DIAMOND_APK_ENVIRONMENT"


def verify_seed(path: Path, pinned: bool = False):
    if pinned:
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != SEED_SHA256:
                raise StarterError("Aurora Store seed SHA-256 mismatch")
    if apksig.verify(path).cert_sha256 != aurora.SIGNER:
        raise StarterError("Aurora Store signature does not match Aurora OSS")
    info = read_apk_info(path)
    if info.package != aurora.PACKAGE or (pinned and info.version_code != SEED_CODE):
        raise StarterError("Aurora Store seed package or version mismatch")
    return info


def fetch_seed(destination: Path):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file():
        try:
            verify_seed(destination, pinned=True)
            return
        except (StarterError, OSError):
            pass
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        tmp = Path(directory) / "aurora.apk"
        with tmp.open("wb") as stream:
            aurora._get(aurora.APK_URL.format(package=aurora.PACKAGE, code=SEED_CODE),
                        aurora.MAX_SIZE, stream.write)
        verify_seed(tmp, pinned=True)
        os.replace(tmp, destination)


def check_mount(card: Path, mountinfo: str) -> None:
    # mountinfo paths are octal-escaped; CARD deliberately contains no spaces.
    # A bind mounted subdirectory still reports the original block device.
    matches = []
    for line in mountinfo.splitlines():
        before, sep, after = line.partition(" - ")
        fields, fs = before.split(), after.split()
        if sep and len(fields) >= 6 and len(fs) >= 3 and fields[4] == str(card):
            matches.append((fields, fs))
    if len(matches) != 1:
        raise StarterError("Insert an SD card and select its Android environment.")
    fields, fs = matches[0]
    if (fields[3] != "/.diamond-android" or fs[0] != "ext4" or not fs[1].startswith("/dev/mmcblk")
            or not {"rw", "nodev", "nosuid"} <= set(fields[5].split(","))
            or "rw" not in fs[2].split(",")):
        raise StarterError("Android environment requires a private writable ext4 SD mount")
    # The privileged supervisor must separately authenticate that this is
    # removable SD storage, not an eMMC partition. This check is defense in depth.


def private_dir(path: Path) -> None:
    path.mkdir(mode=0o700, exist_ok=True)
    st = path.lstat()
    if (not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid()
            or stat.S_IMODE(st.st_mode) & 0o077):
        raise StarterError(f"Unsafe Android environment directory: {path}")


def configure(env, prefix: Path, card: Path = CARD, mountinfo: str | None = None) -> None:
    if os.getuid() == 0:
        raise StarterError("APK Starter cannot run as root on Diamond")
    check_mount(card, Path("/proc/self/mountinfo").read_text() if mountinfo is None else mountinfo)
    private_dir(card)
    directories = {"HOME": "home", "XDG_DATA_HOME": "data",
                   "XDG_CACHE_HOME": "cache", "XDG_CONFIG_HOME": "config",
                   "APK_STARTER_MENU_DIR": "launchers", "TMPDIR": "tmp"}
    for key, name in directories.items():
        path = card / name
        private_dir(path)
        env[key] = str(path)
    # Diamond's standalone ART ignores ANDROID_DATA and always writes to
    # XDG_CACHE_HOME/art. Keep the starter's dexopt probes on that same path.
    env.pop("ANDROID_DATA", None)
    for key in ("APK_STARTER_PROFILE", "APK_STARTER_PROFILE_APPLIED", "APK_STARTER_PROGRAM"):
        env.pop(key, None)
    env["APK_STARTER_NATIVE"] = "1"
    env["APK_STARTER_PREFIX"] = str(prefix)
    env["PATH"] = f"{prefix}/bin:/usr/bin:/bin"
    env["LD_LIBRARY_PATH"] = f"{prefix}/lib:{prefix}/lib/art"
    env["GDK_BACKEND"] = "x11"


def apk_folders(env) -> list[Path]:
    """Public input folders bound read-only by the dashboard supervisor."""
    if env.get(FLAG) != "1":
        return []
    return [path for path in (USB_APKS, SD_APKS)
            if not path.is_symlink() and path.is_dir() and os.access(path, os.R_OK | os.X_OK)]


def catalog(env) -> list[list[Path]]:
    """Group split APKs only with siblings from the same app directory."""
    from .gui_model import group_parts
    groups = []
    remaining = 10000
    for root in apk_folders(env):
        for directory, dirs, files in os.walk(root, followlinks=False):
            base = Path(directory)
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not (base / d).is_symlink())
            if len(base.relative_to(root).parts) >= 8:
                dirs.clear()
            packages = []
            for name in sorted(files):
                remaining -= 1
                if remaining < 0:
                    break
                path = base / name
                if (not name.startswith(".") and path.suffix.lower() in (".apk", ".apks", ".xapk")
                        and not path.is_symlink() and path.is_file()):
                    packages.append(path)
            if packages:
                groups.extend(group_parts(packages))
            if remaining <= 0 or len(groups) >= 512:
                return groups[:512]
    return groups


def ensure_aurora(paths: Paths, env) -> None:
    from .cli import install_files, lang_from_env, _stderr
    from .dexopt import QUICK
    # A card-local lock makes simultaneous GUI/CLI starts idempotent. Do not
    # nest the package lock used by install_files.
    paths.cache_home.mkdir(parents=True, exist_ok=True)
    fd = os.open(paths.cache_home / "diamond-aurora.lock",
                 os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "rb+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        installed = paths.apk(aurora.PACKAGE)
        if installed.exists() or installed.is_symlink():
            if installed.is_symlink():
                raise StarterError("Aurora Store APK must not be a symlink")
            info = verify_seed(installed)
            # Recover only an interrupted metadata write; never delete an
            # untrusted APK or silently overwrite a different signing identity.
            try:
                metadata = json.loads(paths.meta(aurora.PACKAGE).read_text())
            except (OSError, ValueError):
                metadata = {}
            if (metadata.get("package") == aurora.PACKAGE
                    and metadata.get("version_code") == info.version_code):
                return
            install_files(paths, [installed], lang_from_env(env), env, _stderr, _stderr, flt=QUICK, prepare=False)
            return
        seed = paths.prefix / "share/apk-starter/aurora.apk"
        verify_seed(seed, pinned=True)
        # Register the verified APK before showing the catalog. Full ART boot-image
        # generation belongs to the ordinary app-launch worker, not the dashboard
        # startup watchdog, particularly on the 512 MiB ARM32 handheld.
        _stderr("Installing mandatory Aurora Store into this SD card environment")
        install_files(paths, [seed], lang_from_env(env), env, _stderr, _stderr, flt=QUICK, prepare=False)
        verify_seed(installed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch-seed", type=Path, required=True)
    fetch_seed(parser.parse_args().fetch_seed)
