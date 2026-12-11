"""Diamond APK offload. Keep app data/identity and restore only the original APK set."""

import contextlib
import fcntl
import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import Iterator, Mapping
from pathlib import Path

from .errors import SignatureConflict, UsageError
from .i18n import _
from .paths import Paths

KEY = "diamond_offloaded_v1"
PROTECTED = frozenset({"com.aurora.store", "com.google.android.gms", "com.android.vending",
                       "com.google.android.gsf"})


def enabled(env: Mapping[str, str] = os.environ) -> bool:
    return env.get("DIAMOND_APK_ENVIRONMENT") == "1"


def metadata(paths: Paths, pkg: str) -> dict:
    try:
        data = json.loads(paths.meta(pkg).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (ValueError, UnicodeError):
        raise UsageError(_("App metadata is damaged; no changes were made.")) from None
    if not isinstance(data, dict) or data.get("package") != pkg:
        raise UsageError(_("App metadata is damaged; no changes were made."))
    return data


def refuse_launch(paths: Paths, pkg: str) -> None:
    if KEY in metadata(paths, pkg):
        raise UsageError(_("This app is offloaded. Restore its original APK files in Android Apps."))


@contextlib.contextmanager
def lifetime(paths: Paths, pkg: str, *, editing: bool, env: Mapping[str, str] = os.environ) -> Iterator[None]:
    """The launcher holds a shared lease until its app exits. Offload and delete
    require an exclusive lease. Use a separate lock from install serialization:
    an app store must still be able to install packages while it is running."""
    if not enabled(env):
        yield
        return
    lock = paths.lock(pkg).with_suffix(".running.lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "a") as handle:
        try:
            fcntl.flock(handle, (fcntl.LOCK_EX if editing else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise UsageError(_("Close this app before managing its storage.")) from None
        yield


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _record(base: Path, splits: tuple[tuple[str, Path], ...]) -> dict:
    return {"base": _digest(base), "splits": {name: _digest(path) for name, path in splits}}


def _persist(path: Path, meta: dict) -> None:
    # Publish and sync the recovery identity before removing any APK bytes.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
        try:
            tmp.write(json.dumps(meta).encode("utf-8"))
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(temp, path)
            fd = os.open(path.parent, os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            temp.unlink(missing_ok=True)


def remove_code(paths: Paths, pkg: str, env: Mapping[str, str]) -> None:
    """Called under both the package and the exclusive app-lifetime lock."""
    from . import dexopt
    meta = metadata(paths, pkg)
    base = paths.apk(pkg)
    if not meta:
        raise UsageError(_("App not found."))
    if KEY not in meta:
        split_root = paths.splits_dir(pkg)
        if base.is_symlink() or split_root.is_symlink():
            raise UsageError(_("Unexpected app-package link; no changes were made."))
        parts = paths.installed_splits(pkg)
        if any(path.is_symlink() or not path.is_file() for path in parts):
            raise UsageError(_("Unexpected split APK file; no changes were made."))
        meta[KEY] = _record(base, tuple((path.stem, path) for path in parts))
        _persist(paths.meta(pkg), meta)
    base.unlink(missing_ok=True)
    split_dir = paths.splits_dir(pkg)
    try:
        shutil.rmtree(split_dir)
    except FileNotFoundError:
        pass
    # The launch helper is generated, never a user document.
    launch = paths.launch_dir() / f"{pkg}.apk"
    launch.unlink(missing_ok=True)
    for location in (base, launch):
        dexopt.discard_app_code(paths, env, str(location))


@contextlib.contextmanager
def restore_sources(paths: Paths, meta: dict, base: Path,
                    splits: tuple[tuple[str, Path], ...]) -> Iterator[tuple[Path, tuple[tuple[str, Path], ...]]]:
    """Compare a private copy of the exact bytes being installed. An APK from a
    different publisher/version must never inherit the retained app data.
    No network lookups and no trust in a certificate claim read from an APK."""
    if KEY not in meta:
        yield base, splits
        return
    with tempfile.TemporaryDirectory(prefix=".restore-", dir=paths.apps_dir()) as directory:
        folder = Path(directory)
        staged_base = folder / "base.apk"
        shutil.copyfile(base, staged_base)
        staged = tuple((name, folder / f"part-{i}.apk") for i, (name, _path) in enumerate(splits))
        for (_source_name, source), (_dest_name, dest) in zip(splits, staged):
            shutil.copyfile(source, dest)
        if _record(staged_base, staged) != meta[KEY]:
            raise SignatureConflict(_("Restore requires the exact original APK and all its installed splits. "
                                      "Nothing was changed."))
        yield staged_base, staged
