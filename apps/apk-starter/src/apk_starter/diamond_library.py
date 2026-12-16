# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""The public SD browser is restricted to the launcher's bound folders."""
from pathlib import Path
import stat


def _stamp(path):
    try:
        info = path.lstat()
        return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size
    except OSError:
        return None


class Watch:
    """Only inspect metadata between scans. FUSE and USB imports may bypass inotify."""

    def __init__(self):
        self.paths = {}

    def __call__(self, path):
        if path not in self.paths:
            self.paths[path] = _stamp(path)

    def changed(self):
        return any(_stamp(path) != stamp for path, stamp in self.paths.items())


def visible(name):
    return (not name.startswith(".") and name != "__MACOSX" and not any(
        ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF or c in ":\\" for c in name))


def folder_ok(path, roots):
    """Recheck each component, including when returning to a previously open folder."""
    for root in roots:
        if not path.is_relative_to(root):
            continue
        try:
            parts = path.relative_to(root).parts
            if any(not visible(name) for name in parts):
                continue
            if not stat.S_ISDIR(root.lstat().st_mode):
                continue
            if all(stat.S_ISDIR(root.joinpath(*parts[:i + 1]).lstat().st_mode)
                   for i in range(len(parts))):
                return True
        except OSError:
            pass
    return False


def read_folder(roots, current, watch):
    """Return the current folder, its subfolders and regular files, without descending."""
    for root in roots:
        watch(root)
    available = [root for root in roots if folder_ok(root, [root])]
    if current is None:
        if len(available) != 1:
            return None, available, []
        current = available[0]
    if not folder_ok(current, available):
        raise OSError("This SD folder is no longer available.")
    watch(current)
    folders, files = [], []
    for path in current.iterdir():
        if not visible(path.name):
            continue
        try:
            mode = path.lstat().st_mode
        except OSError:
            continue
        if stat.S_ISDIR(mode):
            folders.append(path)
        elif stat.S_ISREG(mode):
            files.append(path)
    return current, sorted(folders, key=lambda p: p.name.casefold()), sorted(files, key=lambda p: p.name.casefold())
