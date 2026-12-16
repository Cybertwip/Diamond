#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Launch Windows packages from the DIAMOND SD library and keep runtime state on SD."""
import hashlib
import os
from pathlib import Path
import re
import select
import stat
import subprocess
import sys
import threading

# APK Starter and the compatibility engines ship in the same read-only
# prefix. Never import launcher modules from an SD app directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "share/apk-starter"))
from apk_starter.diamond_mount import private_mount
from apk_starter.diamond_library import visible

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


def catalog(root, installed=False, watch=lambda p: None):
    result = []
    if root.is_symlink():
        return result
    scanned = 0
    for directory, dirs, files in os.walk(root, followlinks=False):
        base = Path(directory)
        watch(base)
        dirs[:] = sorted(d for d in dirs if visible(d) and not (base / d).is_symlink())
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
            if visible(name) and path.suffix.lower() in (".exe", ".msi"):
                watch(path)
                if is_windows_package(path):
                    result.append(path)
    return result


def real_directory(path):
    try:
        return path.is_dir() and path.resolve(strict=True) == path
    except (OSError, RuntimeError):
        return False


def windows_sources(watch=lambda p: None):
    """An installer and its installed programs must use the same Wine prefix."""
    prefix = "prefix64" if BOX64 else "prefix"
    watch(WINDOWS_CARD)
    for profile in sorted(WINDOWS_CARD.iterdir()):
        if not re.fullmatch(r"(?:msi|sd)-[0-9a-f]{32}", profile.name) or not real_directory(profile):
            continue
        drive = profile / prefix / "drive_c"
        watch(drive)
        if not real_directory(drive):
            continue
        roots = [drive / "Program Files", drive / "Program Files (x86)"]
        users = drive / "users"
        watch(users)
        if real_directory(users) and os.access(users, os.R_OK | os.X_OK):
            roots.extend(user / "AppData/Local/Programs" for user in sorted(users.iterdir()))
        for root in roots:
            watch(root)
            if real_directory(root):
                yield root, profile.name
    for root in WINDOWS_FOLDERS:
        watch(root)
        if real_directory(root):
            yield root, None


def windows_catalog(watch=lambda p: None):
    for root, installed_id in windows_sources(watch):
        for path in catalog(root, installed=bool(installed_id), watch=watch):
            title = path.stem.replace("_", " ")
            if title.casefold() in ("start", "launcher", "game", "setup") and path.parent != root:
                title = path.parent.name
            kind = "Installed" if installed_id else "Installer" if path.suffix.lower() == ".msi" else "Portable"
            yield path, f"{title}   ·   {kind}"


def start_program(program, env):
    card = WINDOWS_CARD
    check_mount(card, Path("/proc/self/mountinfo").read_text())
    guest = dict(env)
    if ".." in program.parts or program.resolve(strict=True) != program:
        raise RuntimeError("The selected executable is no longer available.")
    for root, profile in windows_sources():
        if program.is_relative_to(root):
            break
    else:
        raise RuntimeError("The Windows folder is no longer available.")
    installer = program.suffix.lower() == ".msi"
    if (installer and profile) or not is_windows_package(program):
        bits = "32-bit or 64-bit" if BOX64 else "32-bit"
        raise RuntimeError(f"Cannot open {program.name}. Choose a compatible {bits} Windows EXE or MSI.")
    if not profile:
        key = hashlib.sha256(os.fsencode(program.relative_to(root.parent.parent))).hexdigest()
        profile = ("msi-" if installer else "sd-") + key[:32]
    guest["DIAMOND_DEBUG_APP_ID"] = profile
    command = [WINDOWS_LAUNCHER, "--install" if installer else "--run", program.name]
    return subprocess.Popen(command, cwd=program.parent, env=guest, stderr=subprocess.PIPE)


def windows_failure(code, output, installer=False):
    """Translate known runtime failures without showing guest output or paths."""
    text = output.lower()
    if b"no space left" in text or b"disk full" in text:
        return "The SD card is full. Free space before starting this app again."
    if b"wine client error" in text and b"connection reset" in text:
        return "Windows lost its connection to the Wine server. Wait a few seconds and open the app again."
    if any(msg in text for msg in (b"permission denied", b"read-only file system", b"access denied")):
        return "Windows could not access its files. Check the SD card and its writable Windows profile."
    if any(msg in text for msg in (b"bad exe format", b"wrong elf class", b"exec format error",
                                   b"unsupported machine", b"c000007b", b"not a valid win32")):
        return ("Incompatible application or DLL. This device supports " +
                ("32-bit and 64-bit" if BOX64 else "32-bit") + " Windows programs.")
    if any(msg in text for msg in (b"c0000135", b"err:module:import_dll", b"error loading needed lib",
                                   b"error while loading shared libraries", b"library not found")):
        return "Windows could not load a required library. Keep the app, its DLLs and installer files together."
    if code in (-11, 139) or b"segmentation fault" in text or b"sigsegv" in text:
        return "The Windows runtime crashed. This program may be incompatible with this device."
    label = "Installer" if installer else "Program"
    return (f"{label} stopped by signal {-code}." if code < 0 else
            f"{label} exited with status {code}. Check that all companion files are in the app folder.")


class Diagnostics:
    """Continuously drain the pipe and keep only a bounded tail in memory.

    A Wine helper can inherit stderr and outlive the original process. Never
    wait for EOF, or read or join the worker from the GTK event loop.
    """
    def __init__(self, pipe):
        self.tail = b""
        self.finished = threading.Event()
        if pipe is not None:
            threading.Thread(target=self._drain, args=(pipe,), daemon=True).start()

    def _drain(self, pipe):
        try:
            with pipe:
                fd = pipe.fileno()
                while not self.finished.is_set():
                    if not select.select([fd], [], [], 0.1)[0]:
                        continue
                    chunk = os.read(fd, 8192)
                    if not chunk:
                        break
                    self.tail = (self.tail + chunk)[-16384:]
        except (OSError, ValueError):
            pass


def main():
    if not os.access(WINDOWS_LAUNCHER, os.X_OK):
        raise RuntimeError("The Windows runtime is missing from this apps image.")
    env = configure()
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gio, GLib, Gtk

    from apk_starter.diamond_icons import windows_icon
    from apk_starter.diamond_tiles import Collection, Discovery, Tile, browse

    app = Gtk.Application(application_id="org.diamond." + NAME,
                          flags=Gio.ApplicationFlags.NON_UNIQUE)

    def activate(application):
        window = Gtk.ApplicationWindow(application=application, default_width=760, default_height=480)
        window.set_title("Windows")
        child = None
        installing = False
        diagnostics = None

        def scan(watch):
            results = sorted(windows_catalog(watch), key=lambda item: item[1].casefold())
            return [(path, text, windows_icon(path)) for path, text in results]

        def packages(folder, files, watch, select):
            for path in files:
                if path.suffix.lower() not in (".exe", ".msi"):
                    continue
                watch(path)
                installer = path.suffix.lower() == ".msi"
                yield Tile(path.name, "Install MSI" if installer else "Run EXE", str(path),
                           lambda path=path: select(path), icon=windows_icon(path),
                           platform="installer" if installer else "windows")

        def add_apps():
            browse(stack, WINDOWS_FOLDERS, packages, choose,
                   "Copy an EXE or MSI with its companion files to windows/ on the SD card.")

        def show_catalog(entries, notice):
            tiles = []
            for path, text, icon in entries or ():
                label, _, kind = text.rpartition("   ·   ")
                verb = "Install MSI" if kind == "Installer" else kind
                tiles.append(Tile(label, verb, str(path), lambda path=path: choose(path),
                                  icon=icon, platform="installer" if kind == "Installer" else "windows"))
            bits = "32/64-bit" if BOX64 else "32-bit"
            count = len(tiles)
            tiles.append(Tile("Add apps", "SD card", "inbox", add_apps, symbol="+"))
            collection.show_tiles(tiles, f"{count} {'app' if count == 1 else 'apps'} · {bits}", notice,
                                  order_path=WINDOWS_CARD / "tiles.json")

        def done():
            nonlocal child, diagnostics
            if child is None or child.poll() is None:
                return True
            code = child.returncode
            # A second launch can reuse the server for eight seconds. Drain
            # its inherited stderr until it closes, with a bounded grace time.
            GLib.timeout_add_seconds(10, diagnostics.finished.set)
            message = (windows_failure(code, diagnostics.tail, installing) if code else
                       "Installer closed" if installing else "Application closed")
            child = diagnostics = None
            collection.set_sensitive(True)
            # An EXE may itself be an installer. Recheck its profile too.
            collection.message(message)
            discovery.refresh(message)
            window.present()
            return False

        def start(program):
            nonlocal child, installing, diagnostics
            if child is not None:
                return
            try:
                child = start_program(program, env)
                diagnostics = Diagnostics(child.stderr)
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
            discovery.stop()
            if diagnostics:
                diagnostics.finished.set()
            if child is not None and child.poll() is None:
                child.terminate()
            return False

        stack = Gtk.Stack(hhomogeneous=False, vhomogeneous=False)
        collection = Collection("Windows", [("Refresh", lambda: discovery.refresh()), ("Close", window.close)])
        stack.add_named(collection, "collection")
        window.set_child(stack)
        window.connect("close-request", closing)
        discovery = Discovery(collection, scan, show_catalog)
        show_catalog([], "Reading SD card…")
        discovery.refresh()
        window.present()

    app.connect("activate", activate)
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError) as exc:
        print(f"Diamond Windows: {exc}", file=sys.stderr)
        sys.exit(1)
