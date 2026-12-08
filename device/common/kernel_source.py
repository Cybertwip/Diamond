#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Resolve a moving Linux branch into isolated, non-destructive board worktrees.

The shared cache contains upstream Git objects only. Each board owns a separate
work-source container, with one checkout per resolved commit. Updating the branch
creates another checkout; it never resets or cleans an existing board tree.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


DEFAULT_URL = "https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git"
DEFAULT_BRANCH = "linux-6.12.y"
SCHEMA = "diamond.kernel-source.v1"


def _git(*args: str | Path) -> str:
    result = subprocess.run(["git", *map(str, args)], text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise ValueError(f"git {args[0] if args else ''} failed: {detail}")
    return result.stdout.strip()


def _atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=path.name + ".", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(data, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def _lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def _validate_selection(url: str, branch: str) -> None:
    if not isinstance(url, str) or not url or url.startswith("-") or "\0" in url:
        raise ValueError("kernel URL must be a nonempty Git URL or local repository path")
    if not isinstance(branch, str) or not branch:
        raise ValueError("kernel branch must be a nonempty branch name")
    # Validate a literal branch, without Git's @{-1} expansion or option parsing.
    _git("check-ref-format", "refs/heads/" + branch)


def _cache_paths(cache: Path, url: str) -> tuple[Path, Path, str]:
    cache = cache.expanduser().resolve()
    identity = hashlib.sha256(url.encode("utf-8")).hexdigest()[:20]
    return cache, cache / ("linux-" + identity + ".git"), identity


def _ensure_cache(repository: Path, url: str) -> None:
    marker = repository / "diamond-cache.json"
    if repository.exists():
        try:
            ownership = json.loads(marker.read_text())
        except (OSError, ValueError) as exc:
            raise ValueError(f"existing kernel cache is unrecognized and was preserved: {repository}") from exc
        if ownership != {"schema": SCHEMA, "url": url}:
            raise ValueError(f"kernel cache identity differs; existing files were preserved: {repository}")
        if _git("--git-dir", repository, "rev-parse", "--is-bare-repository") != "true":
            raise ValueError(f"shared kernel cache is not bare: {repository}")
        if _git("--git-dir", repository, "remote", "get-url", "origin") != url:
            raise ValueError(f"kernel cache origin was changed; existing files were preserved: {repository}")
        return
    repository.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="kernel-cache-init-", dir=repository.parent) as temporary:
        prepared = Path(temporary) / "linux.git"
        _git("init", "--bare", prepared)
        _git("--git-dir", prepared, "remote", "add", "origin", url)
        # Worktree commit refs are kept below refs/diamond, so old board trees
        # remain reachable even after the moving branch advances or is rebased.
        _atomic_json(prepared / "diamond-cache.json", {"schema": SCHEMA, "url": url})
        prepared.rename(repository)


def _has_branch(repository: Path, branch: str) -> bool:
    result = subprocess.run(["git", "--git-dir", str(repository), "show-ref", "--verify",
                             "--quiet", "refs/heads/" + branch],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode not in (0, 1):
        raise ValueError(f"cannot inspect branch in shared kernel cache: {repository}")
    return result.returncode == 0


def _version(repository: Path, commit: str) -> str:
    makefile = _git("--git-dir", repository, "show", commit + ":Makefile")
    values = dict(re.findall(r"^(VERSION|PATCHLEVEL|SUBLEVEL|EXTRAVERSION)[ \t]*=[ \t]*(.*?)[ \t]*$",
                             makefile, re.MULTILINE))
    if any(not values.get(key, "").isdigit() for key in ("VERSION", "PATCHLEVEL", "SUBLEVEL")):
        raise ValueError(f"selected source does not contain a Linux version Makefile: {commit}")
    return ".".join(values[key] for key in ("VERSION", "PATCHLEVEL", "SUBLEVEL")) + values.get("EXTRAVERSION", "")


def _resolve(repository: Path, url: str, branch: str, update: bool) -> dict:
    _ensure_cache(repository, url)
    fetched = update or not _has_branch(repository, branch)
    if fetched:
        _git("--git-dir", repository, "fetch", "--depth=1", "--no-tags", "origin",
             "+refs/heads/" + branch + ":refs/heads/" + branch)
    commit = _git("--git-dir", repository, "rev-parse", "--verify", "refs/heads/" + branch + "^{commit}")
    version = _version(repository, commit)
    return {"schema": SCHEMA, "url": url, "branch": branch, "commit": commit,
            "version": version, "cache_directory": str(repository),
            "fetched": fetched, "selection": "moving-branch", "source_snapshot_bundled": False}


def refresh(cache: Path, url: str = DEFAULT_URL, branch: str = DEFAULT_BRANCH) -> dict:
    """Fetch a branch once; later prepare(update=False) calls select this commit."""
    _validate_selection(url, branch)
    cache, repository, identity = _cache_paths(Path(cache), url)
    with _lock(cache / (identity + ".lock")):
        report = _resolve(repository, url, branch, update=True)
        _atomic_json(cache / (identity + "-latest.json"), report)
        return report


def _existing_source(source: Path, repository: Path, commit: str) -> None:
    if source.is_symlink():
        raise ValueError(f"existing source is a symlink and was preserved: {source}")
    if not source.is_dir() or not (source / ".git").is_file():
        raise ValueError(f"existing source is not a managed board worktree and was preserved: {source}")
    common = Path(_git("-C", source, "rev-parse", "--git-common-dir"))
    if not common.is_absolute():
        common = source / common
    if common.resolve() != repository:
        raise ValueError(f"existing source belongs to a different Git cache and was preserved: {source}")
    head = _git("-C", source, "rev-parse", "HEAD")
    if head != commit:
        raise ValueError(f"existing board checkout HEAD was changed; no reset performed: {source}")


def prepare(cache: Path, work_source: Path, url: str = DEFAULT_URL,
            branch: str = DEFAULT_BRANCH, update: bool = False) -> dict:
    """Select current cached branch (fetching first use) and a board-local tree.

    Pass update=True to fetch the branch first. work_source is a board-specific
    parent directory, not an exact checkout path. A successful return provides
    the actual path in source_directory. Existing dirty trees are never reset,
    cleaned, deleted, or silently reused as another upstream revision.
    """
    _validate_selection(url, branch)
    cache, repository, identity = _cache_paths(Path(cache), url)
    work_source = Path(work_source).expanduser().resolve()
    if cache == work_source or cache in work_source.parents or work_source in cache.parents:
        raise ValueError("shared cache and board source container must be separate directories")
    with _lock(cache / (identity + ".lock")), _lock(work_source / ".selection.lock"):
        report = _resolve(repository, url, branch, update=update)
        source = work_source / (identity + "-" + report["commit"])
        selection = work_source / "kernel-source.json"
        previous = {}
        if selection.exists():
            try:
                previous = json.loads(selection.read_text())
            except (OSError, ValueError) as exc:
                raise ValueError(f"existing source receipt is unreadable and was preserved: {selection}") from exc
        # A dedicated reference prevents GC from removing an older worktree's
        # base even if the selected upstream branch later changes history.
        _git("--git-dir", repository, "update-ref", "refs/diamond/commits/" + report["commit"], report["commit"])
        if source.exists() or source.is_symlink():
            _existing_source(source, repository, report["commit"])
        else:
            _git("--git-dir", repository, "worktree", "add", "--detach", source, report["commit"])
        report["source_directory"] = str(source)
        report["work_source_directory"] = str(work_source)
        report["source_dirty"] = bool(_git("-C", source, "status", "--porcelain", "--untracked-files=normal"))
        old_source = previous.get("source_directory")
        if old_source and old_source != str(source):
            report["preserved_source_directory"] = old_source
            old_path = Path(old_source)
            if old_path.parent == work_source and old_path.is_dir():
                report["preserved_source_dirty"] = bool(_git("-C", old_path, "status", "--porcelain", "--untracked-files=normal"))
        _atomic_json(selection, report)
        _atomic_json(cache / (identity + "-latest.json"), {key: value for key, value in report.items()
                     if key not in {"source_directory", "work_source_directory", "source_dirty",
                                    "preserved_source_directory", "preserved_source_dirty"}})
        return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--work-source", type=Path)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--branch", default=DEFAULT_BRANCH)
    parser.add_argument("--update", action="store_true")
    parser.add_argument("--refresh-only", action="store_true")
    args = parser.parse_args()
    if args.refresh_only and args.work_source is not None:
        parser.error("--refresh-only does not use --work-source")
    if not args.refresh_only and args.work_source is None:
        parser.error("--work-source is required unless --refresh-only is selected")
    try:
        report = (refresh(args.cache, args.url, args.branch) if args.refresh_only else
                  prepare(args.cache, args.work_source, args.url, args.branch, args.update))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"kernel source preparation failed: {exc}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
