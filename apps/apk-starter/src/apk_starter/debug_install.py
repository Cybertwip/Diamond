"""Guest-side install policy for APK activation through a paired Diamond device."""
import hashlib
import os
import sys
import stat
import zipfile
from collections.abc import Mapping
from pathlib import Path

from . import apksig, offload, splits
from .apkinfo import ApkInfo
from .errors import ApkError, NoMenuEntry, SignatureConflict, UsageError
from .paths import Paths

APK = Path("/tmp/diamond-debug.apk")
MAX_APK = 512 * 1024 * 1024


def _hash(path: Path) -> bytes:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def check_existing(paths: Paths, info: ApkInfo, signer: apksig.Signer, meta: dict,
                   env: Mapping[str, str], parts: tuple[tuple[str, Path], ...]) -> bool:
    """Called under APK Starter's per-package lock. True if already installed."""
    if not offload.enabled(env):
        raise UsageError("Installing an APK over USB requires the Diamond SD Android profile.")
    apk = paths.apk(info.package)
    if apk.is_symlink():
        raise SignatureConflict("Refusing a linked installed APK.")
    if apk.exists():
        try:
            installed_signer = apksig.verify(apk)
        except ApkError:
            raise SignatureConflict("Cannot authenticate the installed APK; refusing to replace it.") from None
        if signer != installed_signer:
            raise SignatureConflict("Signing certificate does not match the installed APK.")
        directory = paths.splits_dir(info.package)
        if directory.is_symlink():
            raise SignatureConflict("Refusing a linked installed split directory.")
        old = paths.installed_splits(info.package)
        if (meta and offload.KEY not in meta and len(old) == len(parts)
                and apk.stat().st_size == info.path.stat().st_size and _hash(apk) == _hash(info.path)
                and all(file.stem == name and not file.is_symlink() and file.is_file()
                        and _hash(file) == _hash(part) for file, (name, part) in zip(old, parts))):
            return True
    elif offload.KEY not in meta and (paths.data(info.package).exists() or paths.data(info.package).is_symlink()):
        raise SignatureConflict("Retained app data has no verifiable installed APK. Delete it in Android Apps before installing.")
    return False


def _verified_parts(snapshot: Path, staging: Path) -> tuple[list[Path], apksig.Signer]:
    # The supervisor exposes a single pinned file under a fixed name. Identify
    # the outer container by its contents. Never use info.json as app identity.
    try:
        with zipfile.ZipFile(snapshot) as archive:
            names = archive.namelist()
            bundle = "AndroidManifest.xml" not in names
            if bundle:
                members = [m for m in archive.infolist() if m.filename.lower().endswith(".apk")]
                if (names.count("base.apk") != 1 or len(members) > splits.MAX_PARTS
                        or len({m.filename for m in members}) != len(members)
                        or any(m.flag_bits & 1 or m.file_size <= 22 for m in members)
                        or sum(m.file_size for m in members) > MAX_APK):
                    raise ApkError("Invalid or oversized APKM. Select the complete, unencrypted bundle.")
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError) as error:
        raise ApkError("Invalid APK or APKM archive.") from error
    if bundle:
        snapshot = snapshot.rename(staging / "upload.apkm")
    files = splits.expand([snapshot], staging)
    # Verify all parts before selecting the ABI or inspecting app resources.
    signer = None
    for file in files:
        current = apksig.verify(file)
        if apksig.signers(file) != frozenset({current.cert_sha256}):
            raise SignatureConflict("APK signing schemes do not identify the same verified signer.")
        if signer is not None and current != signer:
            raise SignatureConflict("The APKM contains parts signed by different certificates.")
        signer = current
    if signer is None:
        raise ApkError("No APK in the bundle.")
    group = splits.collect(files)
    version = splits.read_manifest(group.base)[0].version_code
    if any(splits.read_manifest(part)[0].version_code != version for _, part in group.splits):
        raise ApkError("The APKM contains different app versions.")
    return files, signer


def install(paths: Paths, env: Mapping[str, str]) -> ApkInfo:
    """Install only the supervisor's mounted APK, not a user-supplied path."""
    from . import cli
    if not offload.enabled(env):
        raise UsageError("Installing an APK over USB requires the Diamond SD Android profile.")
    lang = cli.lang_from_env(env)
    with cli.parts_dir(paths) as directory:
        staging = Path(directory)
        snapshot = staging / "upload.apk"
        fd = os.open(APK, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as source:
            st = os.fstat(source.fileno())
            if (not stat.S_ISREG(st.st_mode) or st.st_mode & 0o022 or
                    not 22 < st.st_size <= MAX_APK):
                raise ApkError("Diamond USB debug payload is not a valid bounded APK file.")
            with snapshot.open("xb") as target:
                # The transport pins the inode; make an SD-local private copy
                # so validation and installation use exactly the same bytes.
                remaining = st.st_size
                while remaining:
                    chunk = source.read(min(remaining, 1 << 20))
                    if not chunk:
                        raise ApkError("The APK changed size while copying.")
                    target.write(chunk)
                    remaining -= len(chunk)
                if source.read(1):
                    raise ApkError("The APK changed size while copying.")
        files, signer = _verified_parts(snapshot, staging)
        info, parts = cli.read_parts(paths, files, lang, staging)
        if info.package in offload.PROTECTED:
            raise UsageError("Diamond USB debug cannot replace a protected Diamond Android app.")
        try:
            return cli.install_parts(paths, info, parts.splits, lang, env, prepare=False, debug_signer=signer)
        except NoMenuEntry as warning:
            print(f"apk-starter: {warning}", file=sys.stderr, flush=True)
            return warning.info
