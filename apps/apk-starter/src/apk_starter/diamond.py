"""Diamond's card-bound Android application environment.

The supervisor must bind a private directory from an explicitly selected,
writable ext4 SD volume at CARD. No falling back to RAM, eMMC or the normal
Linux home. This is storage separation, not a per-APK security sandbox.
"""
import argparse
import errno
import fcntl
import hashlib
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

from . import apksig, aurora
from .apkinfo import PACKAGE_RE, read_manifest
from .diamond_library import folder_ok, visible
from .diamond_mount import private_mount
from .errors import ApkError, StarterError
from .paths import Paths

CARD = Path("/tmp/diamond-android")
USB_APKS = Path("/tmp/DIAMOND/android")
SD_APKS = Path("/tmp/SD/android")
SEED_CODE = 76
SEED_SHA256 = "fd9c75d90d0f4a7c132b9b4a5a2cf1992a45e03b8d8ff988b7dcfbc0db2c4d11"
FLAG = "DIAMOND_APK_ENVIRONMENT"


def prefetch_runtime(paths: Paths) -> None:
    """Warm shared ART pages from the read-only image while browsing Android."""
    if not hasattr(os, "posix_fadvise"):
        return
    # A single WILLNEED request can be capped at the backing device's
    # readahead window. Bound both the individual hints and total cache use.
    budget = 24 << 20
    # Runtime JARs have DEX first. Read the core class tables before ATL
    # and leave the large ICU dictionaries in core-libart demand-paged.
    for name, limit in (("art/libart.so", budget), ("art/libdexfile.so", budget),
                        ("art/libandroidfw.so", budget),
                        ("java/dex/android_translation_layer/natives/libtranslation_layer_main.so", budget),
                        ("java/dex/art/core-oj-hostdex.jar", 6 << 20),
                        ("java/dex/art/core-libart-hostdex.jar", 4 << 20),
                        ("java/dex/android_translation_layer/api-impl.jar", budget)):
        try:
            with (paths.prefix / "lib" / name).open("rb") as stream:
                fd = stream.fileno()
                length = min(os.fstat(fd).st_size, limit, budget)
                step = 256 << 10
                for offset in range(0, length, step):
                    chunk = min(step, length - offset)
                    os.posix_fadvise(fd, offset, chunk, os.POSIX_FADV_WILLNEED)
                    budget -= chunk
                if not budget:
                    break
        except OSError:
            continue  # Optional hint. Loading the app remains independent of it.


# Only these fixed tokens go to the device diagnostics channel.
AURORA_ERRORS = {
    "profile": "The private Android profile cannot be opened or locked. Check the SD card.",
    "seed-missing": "The bundled Aurora Store APK is missing from this apps image.",
    "seed-checksum": "The bundled Aurora Store APK failed its SHA-256 check.",
    "signature": "Aurora Store failed APK signature or content verification.",
    "signer": "Aurora Store is signed by a different publisher.",
    "manifest": "The signed APK does not contain a valid Aurora Store manifest.",
    "version": "The bundled Aurora Store version is incorrect.",
    "storage-full": "The Android profile is out of space. Free space on the SD card.",
    "storage-io": "The Android profile could not read or write its files. Check the SD card.",
    "install": "The verified Aurora Store app could not be registered in the Android profile.",
    "memory": "There is not enough free memory to check Aurora Store. Close other apps and try again.",
    "error": "Aurora Store setup stopped unexpectedly.",
}


class AuroraError(StarterError):
    def __init__(self, category):
        super().__init__(AURORA_ERRORS[category])
        self.category = category


def _check_seed_digest(path):
    try:
        with path.open("rb") as stream:
            digest = hashlib.sha256()
            for data in iter(lambda: stream.read(256 * 1024), b""):
                digest.update(data)
            if digest.hexdigest() != SEED_SHA256:
                raise AuroraError("seed-checksum")
    except FileNotFoundError as error:
        raise AuroraError("seed-missing") from error


def verify_seed(path: Path, pinned: bool = False):
    if pinned:
        _check_seed_digest(path)
    try:
        signer = apksig.verify(path)
    except ApkError as error:
        raise AuroraError("signature") from error
    if signer.cert_sha256 != aurora.SIGNER:
        raise AuroraError("signer")
    try:
        info = read_manifest(path)
    except ApkError as error:
        raise AuroraError("manifest") from error
    if info.package != aurora.PACKAGE:
        raise AuroraError("manifest")
    if pinned and info.version_code != SEED_CODE:
        raise AuroraError("version")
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
    if not private_mount(card, "/.diamond-android", mountinfo):
        raise StarterError("Android requires a private writable ext4 SD mount.")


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
    # The compact runtime ships one PEM bundle. Its OpenSSL default
    # cert.pem symlink and hashed certificate directory are not installed.
    env["SSL_CERT_FILE"] = "/etc/ssl/certs/ca-certificates.crt"


def apk_folders(env) -> list[Path]:
    """Public input folders bound read-only by the dashboard supervisor."""
    if env.get(FLAG) != "1":
        return []
    return [path for path in (USB_APKS, SD_APKS)
            if not path.is_symlink() and path.is_dir() and os.access(path, os.R_OK | os.X_OK)]


def packages(files):
    from .gui_model import group_parts
    candidates = [path for path in files if visible(path.name) and
                  path.suffix.lower() in (".apk", ".apks", ".xapk")]
    return group_parts(candidates) if candidates else []


def check_selection(files, env):
    """An in-progress selection can outlive a USB transfer or card removal."""
    if not files or not folder_ok(files[0].parent, apk_folders(env)):
        raise StarterError("The selected Android folder is no longer available.")
    for path in files:
        if (path.parent != files[0].parent or not visible(path.name)
                or path.suffix.lower() not in (".apk", ".apks", ".xapk")
                or not stat.S_ISREG(path.lstat().st_mode)):
            raise StarterError("The Android package changed. Select it again.")


def catalog(env, watch=lambda p: None) -> list[list[Path]]:
    """Group split APKs only with siblings from the same app directory."""
    groups = []
    remaining = 10000
    watch(USB_APKS)
    watch(SD_APKS)
    for root in apk_folders(env):
        for directory, dirs, files in os.walk(root, followlinks=False):
            base = Path(directory)
            watch(base)
            dirs[:] = sorted(d for d in dirs if visible(d) and not (base / d).is_symlink())
            if len(base.relative_to(root).parts) >= 8:
                dirs.clear()
            candidates = []
            for name in sorted(files):
                remaining -= 1
                if remaining < 0:
                    break
                path = base / name
                if not path.is_symlink() and path.is_file():
                    candidates.append(path)
            if candidates:
                for parts in packages(candidates):
                    for path in parts:
                        watch(path)
                    groups.append(parts)
            if remaining <= 0 or len(groups) >= 512:
                return groups[:512]
    return groups


def verify_before_start(argv, env):
    """Only the GUI and its ordinary app launches can defer the store check."""
    if not argv:
        return False
    from_window = env.get("APK_STARTER_FROM_WINDOW") == "1"
    window_args = len(argv) == 1 or argv[:-1] in (["--debug", "--"], ["--debug-full", "--"])
    return not (from_window and window_args and PACKAGE_RE.fullmatch(argv[-1]) and
                argv[-1] != aurora.PACKAGE)


def _failure(error):
    if isinstance(error, AuroraError):
        return error.category
    if isinstance(error, MemoryError):
        return "memory"
    if isinstance(error, OSError):
        if error.errno in (errno.ENOSPC, errno.EDQUOT):
            return "storage-full"
        if error.errno == errno.ENOMEM:
            return "memory"
        if error.errno in (errno.EPERM, errno.EACCES, errno.ELOOP, errno.ENOLCK):
            return "profile"
        return "storage-io"
    if isinstance(error, StarterError):
        return "install"
    return "error"


def ensure_aurora(paths: Paths, env) -> None:
    result = "error"
    try:
        result = _ensure_aurora(paths, env)
    except Exception as error:
        result = _failure(error)
        if isinstance(error, AuroraError):
            raise
        raise AuroraError(result) from error
    finally:
        try:
            print(f"diamond-aurora: {result}", file=sys.stderr, flush=True)
        except (OSError, ValueError):
            pass  # A closed diagnostics pipe must not change the verification outcome.


def _ensure_aurora(paths: Paths, env):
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
        try:
            existing = installed.lstat()
        except FileNotFoundError:
            existing = None
        if existing:
            if not stat.S_ISREG(existing.st_mode):
                raise AuroraError("profile")
            info = verify_seed(installed)
            # Only repair incomplete metadata for an independently verified APK.
            try:
                metadata = json.loads(paths.meta(aurora.PACKAGE).read_text())
            except (FileNotFoundError, ValueError):
                metadata = {}
            if (isinstance(metadata, dict) and metadata.get("package") == aurora.PACKAGE
                    and metadata.get("version_code") == info.version_code):
                return "ready"
            source = installed
        else:
            source = paths.prefix / "share/apk-starter/aurora.apk"
            _check_seed_digest(source)

        # install_parts checks the publisher, signature, contents and package
        # before writing. Do not decode the entire resource table a second time.
        install_files(paths, [source], lang_from_env(env), {**env, FLAG: "1"}, _stderr, _stderr,
                      flt=QUICK, prepare=False, expected_package=aurora.PACKAGE)
        if existing:
            return "repaired"
        if verify_seed(installed).version_code != SEED_CODE:
            raise AuroraError("version")
        return "installed"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch-seed", type=Path, required=True)
    fetch_seed(parser.parse_args().fetch_seed)
