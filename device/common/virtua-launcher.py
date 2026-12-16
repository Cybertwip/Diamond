#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Virtua collection for native Linux apps, installed packages and legacy games."""
from configparser import ConfigParser, Error as ConfigError
from dataclasses import dataclass
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys
import threading

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "share/apk-starter"))
from apk_starter.diamond_mount import private_mount

# Keep previously installed Linux apps and their HOME in place.
CARD = Path("/tmp/diamond-box86")
BASES = (Path("/tmp/DIAMOND"), Path("/tmp/SD"))
LIBRARY_EXIT = 42  # Return to the board's native game and controller browser.
BOX64 = Path("/usr/bin/box64").is_file()
BOX = "/usr/bin/box64" if BOX64 else "/usr/bin/box86"
NATIVE = (2, 183) if sys.maxsize > 2**32 else (1, 40)


def check_card():
    if not os.getuid() or not private_mount(CARD, "/.diamond-box86", Path("/proc/self/mountinfo").read_text()):
        raise RuntimeError("Virtua requires the private Linux app profile on this SD card.")


def configure():
    check_card()
    for name in ("apps", "lib", "home", "config", "data", "cache", "tmp"):
        path = CARD / name
        path.mkdir(mode=0o700, exist_ok=True)
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise RuntimeError("Invalid Virtua profile folder")
    for key, folder in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"),
                        ("XDG_CACHE_HOME", "cache"), ("TMPDIR", "tmp")):
        os.environ[key] = str(CARD / folder)
    os.environ.update(GDK_BACKEND="x11", PYTHONDONTWRITEBYTECODE="1")


def sources():
    yield CARD / "apps", "Installed"
    for base in BASES:
        yield base / "virtua", "Virtua"
        yield base / "games", "Games"


def regular(path, limit=None):
    try:
        info = path.lstat()
        return (stat.S_ISREG(info.st_mode) and (limit is None or info.st_size <= limit)
                and path.resolve(strict=True) == path)
    except (OSError, RuntimeError):
        return False


def engine(path):
    """Select an engine only for little-endian Linux executables of the right ABI."""
    if path.suffix.lower() in (".exe", ".msi", ".apk", ".so", ".dll") or ".so." in path.name:
        return None
    if not regular(path):
        return None
    try:
        with path.open("rb") as stream:
            data = stream.read(64)
    except OSError:
        return None
    if len(data) < 52 or data[:4] != b"\x7fELF" or data[5:7] != b"\x01\x01":
        return None
    if data[16:18] not in (b"\x02\x00", b"\x03\x00"):
        return None
    if (data[4] == 2 and len(data) < 64) or not any(data[24:32 if data[4] == 2 else 28]):
        return None
    abi = (data[4], int.from_bytes(data[18:20], "little"))
    if abi == NATIVE:
        return "native"
    if abi == (1, 3) or (BOX64 and abi == (2, 62)):
        return BOX
    return None


def relative_path(root, text):
    if not text or any(ord(c) < 32 for c in text):
        return None
    path = Path(text)
    if path.is_absolute() or ".." in path.parts or any(p.startswith(".") for p in path.parts):
        return None
    return root / path


def desktop(directory, names):
    # Desktop entries supply labels and artwork. Never execute their command strings.
    entries = {}
    for name in names:
        if not name.endswith(".desktop") or not regular(directory / name, 65536):
            continue
        try:
            config = ConfigParser(interpolation=None, strict=False)
            config.read(directory / name, encoding="utf-8")
            meta = config["Desktop Entry"]
            command = shlex.split(meta["Exec"])
            path = relative_path(directory, command[0])
            if path:
                entries[path] = (meta.get("Name", ""), meta.get("Icon", ""))
        except (IndexError, KeyError, OSError, UnicodeError, ConfigError, ValueError):
            continue
    return entries


def artwork(program, directory, icon_name):
    # Prefer declared or per-program art so unrelated executables in one
    # folder keep their own identities. Missing art deliberately stays blank.
    candidates = []
    declared = relative_path(directory, icon_name)
    if declared:
        candidates.append(declared)
    for stem in (declared, program, program.with_suffix(""), directory / "icon", directory / directory.name):
        if stem:
            candidates.extend(Path(str(stem) + suffix) for suffix in (".png", ".jpg", ".svg", ".ico"))
    candidates.append(directory / ".DirIcon")
    return next((path for path in candidates if regular(path, 2 * 1024 * 1024)), None)


@dataclass(frozen=True)
class Entry:
    program: Path
    label: str
    source: str
    icon: Path | None

    @property
    def key(self):
        return str(self.program)


def catalog():
    seen = set()
    for root, source in sources():
        if root.is_symlink() or not root.is_dir():
            continue
        budget = 10000
        for directory, dirs, names in os.walk(root, followlinks=False):
            directory = Path(directory)
            budget -= 1 + len(names) + len(dirs)
            if budget < 0:
                break
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__MACOSX"
                             and len(directory.relative_to(root).parts) < 12 and not (directory / d).is_symlink())
            published = directory / ".diamond-package-owner"
            origin = "Installed" if regular(published, 64) else source
            marker = directory / ".mixdbg-entry"
            if marker.name in names:
                # An installed bundle owns its entry point. Do not list helper
                # binaries or treat a package for another platform as Linux.
                dirs.clear()
                if not regular(marker, 1024) or ".mixdbg-kind" in names:
                    continue
                try:
                    programs = [relative_path(directory, marker.read_text().strip())]
                except (OSError, UnicodeError):
                    continue
            else:
                programs = [directory / name for name in sorted(names) if not name.startswith(".")]
            metadata = desktop(directory, names)
            if metadata and marker.name not in names:
                # Include nested launchers referenced by desktop files first.
                # A launcher without a desktop file is still a valid Linux app.
                programs = [*metadata, *programs]
            for path in programs:
                if not path or path in seen or not engine(path):
                    continue
                seen.add(path)
                name, icon = metadata.get(path, ("", ""))
                if not name:
                    name = directory.name if directory != root and path.stem.lower() in (
                        "launch", "launcher", "start", "game", "main", "run") else path.stem
                yield Entry(path, name.replace("_", " ")[:128], origin, artwork(path, directory, icon))


def start_program(program):
    check_card()
    if ".." in program.parts or not any(program.is_relative_to(root) for root, _ in sources()):
        raise RuntimeError("This app is outside the Virtua library.")
    runtime = engine(program)
    if not runtime:
        raise RuntimeError("This program is no longer available.")
    env = dict(os.environ)
    command = [str(program)]
    if runtime != "native":
        command.insert(0, runtime)
        prefix = Path(runtime).name.upper()
        env[prefix + "_PATH"] = str(program.parent)
        env[prefix + "_LD_LIBRARY_PATH"] = ":".join(map(str, (program.parent, program.parent / "lib", CARD / "lib")))
    return subprocess.Popen(command, cwd=program.parent, env=env)


def main():
    configure()
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gio, GLib, Gtk
    from apk_starter.diamond_tiles import Collection, Tile

    app = Gtk.Application(application_id="org.diamond.Virtua", flags=Gio.ApplicationFlags.NON_UNIQUE)
    result = 0

    def activate(application):
        window = Gtk.ApplicationWindow(application=application, title="Virtua", default_width=760, default_height=480)
        generation = 0
        child = None

        def refresh():
            nonlocal generation
            generation += 1
            panel.show_tiles([], "", "Reading SD card…")
            threading.Thread(target=scan, args=(generation,), daemon=True).start()

        def scan(sequence):
            try:
                entries = sorted(catalog(), key=lambda e: e.label.casefold())
                GLib.idle_add(display, sequence, entries, "")
            except (RuntimeError, OSError) as error:
                GLib.idle_add(display, sequence, [], str(error))

        def add():
            panel.message("Copy Linux apps and their files to virtua/ on the public SD volume. Return to Standard mode and reopen Virtua.")

        def library():
            nonlocal result
            result = LIBRARY_EXIT
            window.close()

        def display(sequence, entries, notice):
            if sequence != generation:
                return False
            tiles = [Tile(item.label, item.source, item.key, lambda path=item.program: launch(path),
                          icon=item.icon, blank=True) for item in entries]
            tiles += [Tile("Game library", "Games and NeoGeo", "library", library, symbol="▦"),
                      Tile("Add apps", "SD card", "inbox", add, symbol="+")]
            panel.show_tiles(tiles, f"{len(entries)} apps", notice, order_path=CARD / "config/virtua-tiles.json")
            return False

        def finished():
            nonlocal child
            if child is not None and child.poll() is None:
                return True
            if child and child.returncode:
                panel.message(f"Program exited with status {child.returncode}")
            child = None
            panel.set_sensitive(True)
            window.present()
            return False

        def launch(program):
            nonlocal child
            if child is not None:
                return
            try:
                child = start_program(program)
            except (OSError, RuntimeError) as error:
                panel.message(str(error))
                return
            panel.set_sensitive(False)
            GLib.timeout_add(250, finished)

        def closing(*_):
            nonlocal generation
            generation += 1
            if child is not None and child.poll() is None:
                child.terminate()
            return False

        panel = Collection("Virtua", [("Refresh", refresh), ("Close", window.close)])
        window.set_child(panel)
        window.connect("close-request", closing)
        refresh()
        window.present()

    app.connect("activate", activate)
    return app.run([sys.argv[0]]) or result


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError) as error:
        print(f"Virtua: {error}", file=sys.stderr)
        sys.exit(1)
