#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Launch Windows packages from the DIAMOND SD library and keep runtime state on SD."""
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import threading

# APK Starter and the compatibility engines ship in the same read-only
# prefix. Never import launcher modules from an SD app directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "share/apk-starter"))
from apk_starter.diamond_mount import private_mount

WINDOWS_CARD = Path("/tmp/diamond-windows")
WINDOWS_FOLDERS = (Path("/tmp/SD/windows"), Path("/tmp/DIAMOND/windows"))
WINDOWS_LAUNCHER = "/usr/bin/diamond-windows"
# Keep the existing app ID and SD layout when moving between images.
BOX64 = Path("/usr/bin/box64").is_file()
NAME = "Box64" if BOX64 else "Box86"


def check_mount(card, mountinfo):
    if not private_mount(card, "/.diamond-windows", mountinfo):
        raise RuntimeError("Windows requires its private writable ext4 SD environment.")


def private_dir(path):
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077):
        raise RuntimeError(f"Unsafe Windows profile directory: {path}")


def configure():
    card = WINDOWS_CARD
    if os.getuid() == 0:
        raise RuntimeError("Windows must run without root privileges.")
    check_mount(card, Path("/proc/self/mountinfo").read_text())
    private_dir(card)
    for name in ("home", "config", "data", "cache", "tmp"):
        private_dir(card / name)
    env = dict(os.environ)
    for key, folder in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"),
                        ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"),
                        ("TMPDIR", "tmp")):
        env[key] = str(card / folder)
    env["GDK_BACKEND"] = "x11"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ.update(env)
    return env


def is_windows_package(path):
    if path.suffix.lower() not in (".exe", ".msi") or any(c in path.name for c in ":\\"):
        return False
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return False
        # The native launcher validates the PE or MSI again at launch.
        return subprocess.run([WINDOWS_LAUNCHER, "--check", path.name], cwd=path.parent).returncode == 0
    except OSError:
        return False


def catalog(root, installed=False):
    result = []
    if root.is_symlink():
        return result
    scanned = 0
    for directory, dirs, files in os.walk(root, followlinks=False):
        base = Path(directory)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".")
                         and not (base / d).is_symlink()
                         and ":" not in d and "\\" not in d)
        if installed and base == root:
            # Wine creates these directories before the installer has even run.
            dirs[:] = [d for d in dirs if d.casefold() not in
                       {"common files", "internet explorer", "windows media player", "windows nt"}]
        if len(base.relative_to(root).parts) >= 8:
            dirs[:] = []
        for name in sorted(files):
            scanned += 1
            if scanned > 10000 or len(result) >= 512:
                return result
            path = base / name
            if installed and (path.suffix.lower() != ".exe" or name.lower().startswith("unins")):
                continue
            if not name.startswith(".") and is_windows_package(path):
                result.append(path)
    return result


def real_directory(path):
    try:
        return path.is_dir() and path.resolve(strict=True) == path
    except (OSError, RuntimeError):
        return False


def windows_sources():
    """An installer and its installed programs must use the same Wine prefix."""
    prefix = "prefix64" if BOX64 else "prefix"
    for profile in sorted(WINDOWS_CARD.glob("msi-*")):
        if not re.fullmatch(r"msi-[0-9a-f]{32}", profile.name):
            continue
        drive = profile / prefix / "drive_c"
        if not real_directory(drive):
            continue
        roots = [drive / "Program Files", drive / "Program Files (x86)"]
        users = drive / "users"
        if real_directory(users) and os.access(users, os.R_OK | os.X_OK):
            roots.extend(user / "AppData/Local/Programs" for user in sorted(users.iterdir()))
        for root in roots:
            if real_directory(root):
                yield root, profile.name
    for root in WINDOWS_FOLDERS:
        if real_directory(root):
            yield root, None


def windows_catalog():
    for root, installed_id in windows_sources():
        for path in catalog(root, installed=bool(installed_id)):
            title = path.stem.replace("_", " ")
            if title.casefold() in ("start", "launcher", "game", "setup") and path.parent != root:
                title = path.parent.name
            kind = "Installed" if installed_id else "Installer" if path.suffix.lower() == ".msi" else "Portable"
            yield path, f"{title}   ·   {kind}"


def start_program(program, env):
    card = WINDOWS_CARD
    check_mount(card, Path("/proc/self/mountinfo").read_text())
    guest = dict(env)
    if program.resolve(strict=True) != program:
        raise RuntimeError("The selected executable is no longer available.")
    for root, profile in windows_sources():
        if program.is_relative_to(root):
            break
    else:
        raise RuntimeError("The Windows folder is no longer available.")
    installer = program.suffix.lower() == ".msi"
    if (installer and profile) or not is_windows_package(program):
        raise RuntimeError("The selected Windows package is no longer available.")
    if not profile:
        key = hashlib.sha256(os.fsencode(program.relative_to(root.parent.parent))).hexdigest()
        profile = ("msi-" if installer else "sd-") + key[:32]
    guest["DIAMOND_DEBUG_APP_ID"] = profile
    command = [WINDOWS_LAUNCHER, "--install" if installer else "--run", program.name]
    return subprocess.Popen(command, cwd=program.parent, env=guest)


def main():
    if not os.access(WINDOWS_LAUNCHER, os.X_OK):
        raise RuntimeError("The Windows runtime is missing from this apps image.")
    env = configure()
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gio, GLib, Gtk

    from apk_starter.diamond_icons import windows_icon
    from apk_starter.diamond_tiles import Collection, Tile

    app = Gtk.Application(application_id="org.diamond." + NAME,
                          flags=Gio.ApplicationFlags.NON_UNIQUE)

    def activate(application):
        window = Gtk.ApplicationWindow(application=application, default_width=760, default_height=480)
        window.set_title("Windows")
        child = None
        installing = False
        generation = 0

        def reload(notice=""):
            nonlocal generation
            generation += 1
            collection.commands[0].set_sensitive(False)
            collection.show_tiles([], "Reading SD card…", notice or "Reading SD card…")
            threading.Thread(target=scan, args=(generation, notice), daemon=True).start()

        def scan(sequence, notice):
            try:
                results = sorted(windows_catalog(), key=lambda item: item[1].casefold())
                artwork = [(path, text, windows_icon(path)) for path, text in results]
                GLib.idle_add(show_catalog, sequence, artwork, notice)
            except (OSError, RuntimeError) as exc:
                GLib.idle_add(show_catalog, sequence, [], str(exc))

        def add_apps():
            collection.message(
                "Copy an EXE or MSI and its companion files to windows/ on the SD card. "
                "Return to Standard mode and open Windows again.")

        def show_catalog(sequence, entries, notice):
            if sequence != generation:
                return False
            collection.commands[0].set_sensitive(True)
            tiles = []
            for path, text, icon in entries:
                label, _, kind = text.rpartition("   ·   ")
                verb = "Install MSI" if kind == "Installer" else kind
                tiles.append(Tile(label, verb, str(path), lambda path=path: choose(path),
                                  icon=icon, platform="installer" if kind == "Installer" else "windows"))
            tiles.append(Tile("Add apps", "SD card", "inbox", add_apps, symbol="+"))
            if not entries:
                tiles.append(Tile("Scan again", "SD card", "refresh", reload, symbol="↻"))
            bits = "32/64-bit" if BOX64 else "32-bit"
            count = len(entries)
            collection.show_tiles(tiles, f"{count} {'app' if count == 1 else 'apps'} · {bits}", notice,
                                  order_path=WINDOWS_CARD / "tiles.json")
            if not entries and not notice:
                add_apps()
            return False

        def done():
            nonlocal child, installing
            if child is None or child.poll() is None:
                return True
            code = child.returncode
            child = None
            collection.set_sensitive(True)
            if installing:
                installing = False
                reload("Installer closed" if code == 0 else f"Installer exited with status {code}")
            else:
                collection.message("Application closed" if code == 0 else f"Application exited with status {code}")
            window.present()
            return False

        def start(program):
            nonlocal child, installing
            if child is not None:
                return
            try:
                child = start_program(program, env)
                installing = program.suffix.lower() == ".msi"
            except (OSError, RuntimeError) as exc:
                collection.message(str(exc))
                return
            collection.set_sensitive(False)
            window.set_visible(False)
            GLib.timeout_add(250, done)

        def choose(program):
            if program.suffix.lower() != ".msi":
                start(program)
                return
            confirm = Gtk.MessageDialog(transient_for=window, modal=True, text="Install this package?",
                                        secondary_text=f"{program.name}\nOnly install software you trust.")
            confirm.add_button("Cancel", Gtk.ResponseType.CANCEL)
            confirm.add_button("Install", Gtk.ResponseType.ACCEPT)

            def respond(dialog, response):
                dialog.destroy()
                if response == Gtk.ResponseType.ACCEPT:
                    start(program)

            confirm.connect("response", respond)
            confirm.present()

        def closing(*_):
            nonlocal generation
            generation += 1
            if child is not None and child.poll() is None:
                child.terminate()
            return False

        collection = Collection("Windows", [("Refresh", reload), ("Close", window.close)])
        window.set_child(collection)
        window.connect("close-request", closing)
        reload()
        window.present()

    app.connect("activate", activate)
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError) as exc:
        print(f"Diamond Windows: {exc}", file=sys.stderr)
        sys.exit(1)
