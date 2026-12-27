# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""The public SD browser is restricted to the launcher's bound folders."""
import os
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

    def stamp(self, path):
        self(path)
        return self.paths[path]

    def changed(self):
        return any(_stamp(path) != stamp for path, stamp in self.paths.items())


def visible(name):
    return (not name.startswith(".") and name != "__MACOSX" and not any(
        ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF or c in ":\\" for c in name))


class ProgramFile:
    """Bind a confirmation to one regular file, never its shared parent folder."""

    def __init__(self, root, path):
        self.root, self.path = root, path
        if (not root.is_absolute() or not path.is_relative_to(root) or path == root
                or not all(visible(part) for part in path.relative_to(root).parts)
                or path.resolve(strict=True) != path):
            raise ValueError("Invalid program location.")
        self.stamp = _stamp(path)
        if self.stamp is None or not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("This app is no longer available.")

    def validate(self):
        if self.path.resolve(strict=True) != self.path or _stamp(self.path) != self.stamp:
            raise ValueError("The app changed. Select it again.")

    def unlink(self):
        self.validate()
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        fd = os.open(self.root, flags)
        try:
            device = os.fstat(fd).st_dev
            for name in self.path.parent.relative_to(self.root).parts:
                child = os.open(name, flags, dir_fd=fd)
                os.close(fd)
                fd = child
                if os.fstat(fd).st_dev != device:
                    raise ValueError("This app is outside its profile.")
            info = os.stat(self.path.name, dir_fd=fd, follow_symlinks=False)
            if (not stat.S_ISREG(info.st_mode) or info.st_dev != device or
                    (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size) != self.stamp):
                raise ValueError("The app changed. Select it again.")
            os.unlink(self.path.name, dir_fd=fd)
        finally:
            os.close(fd)


class RemovedPrograms:
    """Loose SD programs have no installed copy. Leave originals intact and hide only this file revision."""

    def __init__(self, file):
        # Direct guest launches use the file checks without reading a catalog.
        from .diamond_layout import load_order

        self.file = file
        self.entries = {}
        for entry in load_order(file):
            name, sep, version = entry.partition("\0")
            if sep:
                self.entries[Path(name)] = version

    def contains(self, program):
        if program not in self.entries:
            return False
        stamp = _stamp(program)
        # FAT inode numbers can change after reconnecting the same SD card.
        return stamp is not None and self.entries[program] == f"{stamp[2]}:{stamp[3]}"

    def _save(self, entries):
        from .diamond_layout import save_order

        save_order(self.file, [f"{path}\0{version}" for path, version in entries.items()])
        self.entries = entries

    def remove(self, item):
        item.validate()
        self._save({**self.entries, item.path: f"{item.stamp[2]}:{item.stamp[3]}"})

    def restore_all(self):
        if self.entries:
            self._save({})

    def restore(self, program):
        if program in self.entries:
            self._save({p: v for p, v in self.entries.items() if p != program})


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
