# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Reuse authenticated Debian package selections and the files staged from them."""
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from build_cache import digest_file, fingerprint_tree, identity, lock, write_marker


def refresh_label():
    label = os.environ.get("DIAMOND_RUNTIME_REFRESH", "default")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", label):
        raise ValueError("DIAMOND_RUNTIME_REFRESH must be a short ASCII label")
    return label


def resolve(work, archives, *, arch, packages, sources, keyring_sha256, fetch, force=False):
    """Called under the archive lock. Only the authenticated resolver can publish a selection."""
    request = {"schema": 1, "arch": arch, "packages": sorted(set(packages)), "sources": sources,
               "keyring_sha256": keyring_sha256, "refresh": refresh_label()}
    receipt = work / "selections" / (identity(request) + ".json")
    if not force and receipt.is_file() and not receipt.is_symlink():
        try:
            entry = json.loads(receipt.read_text())
            records = entry["archives"]
            if entry["request"] != request or entry["digest"] != identity(records) or not records:
                raise ValueError("invalid package receipt")
            result = []
            for filename, record in records:
                if (Path(filename).name != filename or not filename.endswith(".deb")
                        or record.get("file", filename) != filename or record["architecture"] not in (arch, "all")
                        or not record["package"] or not record["version"]):
                    raise ValueError("invalid package record")
                path = archives / filename
                if path.is_symlink() or not path.is_file():
                    raise ValueError("missing package")
                if digest_file(path) != record["sha256"]:
                    raise RuntimeError(f"Cached package does not match its authenticated Debian index: {filename}")
                result.append((path, record))
        except (OSError, AttributeError, ValueError, KeyError, TypeError):
            print(f"Refreshing incomplete {arch} package selection", flush=True)
        else:
            print(f"Reusing {len(result)} verified Debian {arch} packages ({work.name})", flush=True)
            return result

    result = list(fetch())
    records = [(path.name, record) for path, record in result]
    receipt.parent.mkdir(parents=True, exist_ok=True)
    write_marker(receipt, json.dumps({"request": request, "archives": records, "digest": identity(records)}))
    return result


def _merge(source, destination, replace):
    # Keep shared parent modes and never follow an existing output link.
    destination.mkdir(parents=True, exist_ok=True)
    for path in source.iterdir():
        target = destination / path.name
        if target.is_symlink():
            raise FileExistsError(target)
        if path.is_symlink():
            target.symlink_to(os.readlink(path))
        elif path.is_dir():
            if target.is_dir():
                _merge(path, target, replace)
            else:
                shutil.copytree(path, target, symlinks=True)
        elif target.exists() and not (replace and target.is_file() and target.stat().st_nlink == 1):
            raise FileExistsError(target)
        else:
            shutil.copy2(path, target)


def stage_payload(cache, inputs, populate, destination, *, replace=False):
    """Publish only completed overlays. Each build gets a separate writable copy."""
    key = identity(inputs)
    entry = cache / key
    with lock(cache / ".stage.lock"):
        payload = entry / "payload"
        marker = entry / "sha256"
        if entry.exists():
            if (entry.is_symlink() or payload.is_symlink() or not payload.is_dir() or marker.is_symlink()
                    or not marker.is_file() or marker.read_text().strip() != fingerprint_tree(payload, lambda _: True)):
                raise RuntimeError(f"Damaged staged payload preserved at {entry}")
            print(f"Reusing verified {cache.name} payload: {key[:12]}", flush=True)
        else:
            with tempfile.TemporaryDirectory(prefix=".stage-", dir=cache) as tmp:
                bundle = Path(tmp) / "entry"
                tree = bundle / "payload"
                tree.mkdir(parents=True)
                scratch = Path(tmp) / "unpack"
                scratch.mkdir()
                populate(tree, scratch)
                (bundle / "sha256").write_text(fingerprint_tree(tree, lambda _: True))
                bundle.rename(entry)
        _merge(payload, destination, replace)
