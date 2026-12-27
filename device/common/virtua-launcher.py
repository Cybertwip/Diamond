#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Virtua collection for native Linux apps, installed packages and legacy games."""
from configparser import ConfigParser, Error as ConfigError
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "share/apk-starter"))
from apk_starter.diamond_catalog import catalog_renderer, LauncherInput
from apk_starter.diamond_icons import VIRTUA_ICON_BYTES, player_icon
from apk_starter.diamond_library import ProgramFile, RemovedPrograms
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


def prepare_profile():
    check_card()
    for name in ("apps", "lib", "home", "config", "data", "cache", "tmp"):
        path = CARD / name
        path.mkdir(mode=0o700, exist_ok=True)
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise RuntimeError("Invalid Virtua profile folder")


def configure():
    prepare_profile()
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


def package_title(directory, watch, *, deployed=False):
    # USB deployments expose just the JSON title literal. Local folders may
    # use a Virtua manifest or the settings exported with a Power Engine game.
    sources = ((".mixdbg-title", None),) if deployed else (
        ("manifest.json", "title"), ("Content/game.settings", "gameName"), ("game.settings", "gameName"))
    for relative, key in sources:
        path = directory / relative
        watch(path)
        limit = 2048 if deployed else 65536
        if not regular(path, limit):
            continue
        try:
            with path.open("rb") as stream:
                data = stream.read(limit + 1)
            if len(data) > limit:
                continue
            value = json.loads(data.decode("utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        if key is not None:
            value = value.get(key) if isinstance(value, dict) else None
        if isinstance(value, str) and value.strip() and value.strip().isprintable():
            return value.strip()[:128]
    return ""


def managed_game(path):
    """Only the dashboard can verify and launch an installed game's private package."""
    for base in BASES:
        games = base / "games"
        if not path.is_relative_to(games):
            continue
        parts = path.relative_to(games).parts
        if not parts:
            return False
        package = parts[0]
        if (len(package) > 64 or package.startswith(".") or not package.isascii()
                or not all(c.isalnum() or c in "._-" for c in package)):
            return False
        owner = games / package / ".diamond-package-owner"
        if not regular(owner, 64):
            return False
        try:
            with owner.open("rb") as record:
                return record.read(65) == package.encode("ascii")
        except OSError:
            # The card changed while verifying a potential mirror.
            raise RuntimeError("Open Game library to refresh installed games.") from None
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
    candidates.extend((program.parent / "icon.png", directory / "Content/PowerGameIcon.png",
                       directory / "Content/icon.png", directory / ".DirIcon"))
    return next((path for path in dict.fromkeys(candidates)
                 if regular(path, VIRTUA_ICON_BYTES if path.suffix.lower() == ".png" else 2 * 1024 * 1024)), None)


@dataclass(frozen=True)
class Entry:
    program: Path
    label: str
    source: str
    icon: Path | None
    revision: tuple | None = None

    @property
    def key(self):
        return str(self.program)


def catalog(watch=lambda p: None):
    seen = set()
    for root, source in sources():
        watch(root)
        if root.is_symlink() or not root.is_dir():
            continue
        budget = 10000
        for directory, dirs, names in os.walk(root, followlinks=False):
            directory = Path(directory)
            watch(directory)
            if directory.parent == root and managed_game(directory):
                # A public copy may be an older generation, including helpers
                # and obsolete executables. Leave it to Game library.
                dirs.clear()
                continue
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
            title = None
            for path in programs:
                if not path or path in seen:
                    continue
                # A desktop file at the library root can also name a nested
                # executable without traversing the package directory.
                if directory == root and path.parent != root and managed_game(path):
                    continue
                if not engine(path):
                    continue
                seen.add(path)
                watch(path)
                if title is None:
                    title = package_title(directory, watch)
                name, icon = metadata.get(path, ("", ""))
                if not name:
                    name = directory.name if directory != root and path.stem.lower() in (
                        "launch", "launcher", "start", "game", "main", "run") else path.stem
                image = artwork(path, directory, icon)
                if image:
                    watch(image)
                revision = watch.stamp(image or path) if hasattr(watch, "stamp") else None
                yield Entry(path, title or name.replace("_", " ")[:128], origin, image, revision)


def removal_target(program):
    check_card()
    root = next((base for base, _ in sources() if program.is_relative_to(base)), None)
    if root is None or managed_game(program) or not engine(program):
        raise RuntimeError("This app is no longer available in Virtua.")
    return ProgramFile(root, program)


def start_program(program, guest_env=None):
    check_card()
    if ".." in program.parts or not any(program.is_relative_to(root) for root, _ in sources()):
        raise RuntimeError("This app is outside the Virtua library.")
    if managed_game(program):
        raise RuntimeError("Open installed games from Game library.")
    runtime = engine(program)
    if not runtime:
        raise RuntimeError("This program is no longer available.")
    env = dict(os.environ if guest_env is None else guest_env)
    command = [str(program)]
    if runtime != "native":
        command.insert(0, runtime)
        prefix = Path(runtime).name.upper()
        env[prefix + "_PATH"] = str(program.parent)
        env[prefix + "_LD_LIBRARY_PATH"] = ":".join(map(str, (program.parent, program.parent / "lib", CARD / "lib")))
    return subprocess.Popen(command, cwd=program.parent, env=env)


def uninstall(program, panel, removed):
    item = removal_target(program)
    installed = item.root == CARD / "apps"
    relative = program.relative_to(item.root)
    detail = ("Remove the executable and keep other files and saves." if installed else
              "Keep the original files on the SD card. Use Restore hidden apps to show it again.")

    def remove():
        removal_target(program)
        if installed:
            item.unlink()
        else:
            removed.remove(item)

    panel.confirm_removal(str(program), f"{item.root.name}/{relative}\n{detail}",
                          lambda: panel.remove_program(remove), installed=installed)

def main():
    control = LauncherInput.take("DIAMOND_VIRTUA_CONTROL_FD")
    if control is None:
        return run()
    try:
        return run(control)
    finally:
        control.close()


def run(guest_input=None):
    entry = os.environ.pop("DIAMOND_LAUNCH_ENTRY", "")
    configure()
    if entry:
        if managed_game(Path(entry)):
            return LIBRARY_EXIT
        process = start_program(Path(entry))
        if guest_input:
            guest_input(True)
        try:
            return process.wait()
        finally:
            if guest_input:
                guest_input(False)
    guest_env = dict(os.environ)
    guest_env.pop("DIAMOND_LAUNCHER_BUTTON_FD", None)
    catalog_renderer()
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gio, Gtk
    from apk_starter.diamond_tiles import Launcher, Tile

    app = Gtk.Application(application_id="org.diamond.Virtua", flags=Gio.ApplicationFlags.NON_UNIQUE)
    result = 0

    def activate(application):
        window = Gtk.ApplicationWindow(application=application, title="Virtua", default_width=760, default_height=480)
        removed = RemovedPrograms(CARD / "config/virtua-removed.json")

        def scan(watch):
            return sorted((e for e in catalog(watch) if not removed.contains(e.program)),
                          key=lambda e: e.label.casefold())

        def library():
            nonlocal result
            result = LIBRARY_EXIT
            window.close()

        def display(entries, notice):
            entries = entries or []
            tiles = [Tile(item.label, item.source, item.key, lambda path=item.program: launch(path),
                          icon=item.icon, blank=True, revision=item.revision,
                          load_icon=None if item.icon else lambda path=item.program: player_icon(path),
                          uninstall=lambda path=item.program: uninstall(path, panel, removed))
                     for item in entries]
            tiles.append(Tile("Game library", "Games and NeoGeo", "library", library, symbol="▦"))
            panel.populate(tiles, len(entries), notice)

        def launch(program):
            if managed_game(program):
                # A cached tile may have become managed since discovery.
                return library()
            if program in removed.entries:
                try:
                    removal_target(program)
                    removed.restore(program)
                except (OSError, ValueError, RuntimeError) as error:
                    panel.message(str(error))
                    return
                panel.reload()
            panel.start(program, lambda item, progress: start_program(item, guest_env), lambda child: child.wait() and "")

        stack = Gtk.Stack(hhomogeneous=False, vhomogeneous=False)
        panel = Launcher(window, stack, "Virtua", CARD / "config/virtua-tiles.json", guest_input=guest_input)
        window.set_child(stack)
        panel.discover(scan, display)

    app.connect("activate", activate)
    return app.run([sys.argv[0]]) or result


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError) as error:
        print(f"Virtua: {error}", file=sys.stderr)
        sys.exit(1)
