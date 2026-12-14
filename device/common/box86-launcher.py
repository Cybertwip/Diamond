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

CARD = Path("/tmp/diamond-box86")
WINDOWS_CARD = Path("/tmp/diamond-windows")
WINDOWS_FOLDERS = (Path("/tmp/SD/windows"), Path("/tmp/DIAMOND/windows"))
WINDOWS_LAUNCHER = "/usr/bin/diamond-windows"
# Keep the existing app ID and SD layout when moving between images.
BOX64 = Path("/usr/bin/box64").is_file()
NAME = "Box64" if BOX64 else "Box86"
EMULATOR = "/usr/bin/" + NAME.lower()


def check_mount(card, mountinfo):
    rows = []
    for line in mountinfo.splitlines():
        left, sep, right = line.partition(" - ")
        fields, fs = left.split(), right.split()
        if sep and len(fields) >= 6 and len(fs) >= 3 and fields[4] == str(card):
            rows.append((fields, fs))
    if len(rows) != 1:
        raise RuntimeError("Insert a writable ext4 SD card; no internal-storage fallback.")
    fields, fs = rows[0]
    profile = "/.diamond-windows" if card == WINDOWS_CARD else "/.diamond-box86"
    if (fields[3] != profile or fs[0] != "ext4"
            or not fs[1].startswith("/dev/mmcblk")
            or not {"rw", "nodev", "nosuid"} <= set(fields[5].split(","))
            or "rw" not in fs[2].split(",")):
        raise RuntimeError(f"{NAME} requires its private writable SD environment.")


def private_dir(path):
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077):
        raise RuntimeError(f"Unsafe {NAME} profile directory: {path}")


def configure(card=CARD):
    if os.getuid() == 0:
        raise RuntimeError(f"{NAME} must run without root privileges.")
    check_mount(card, Path("/proc/self/mountinfo").read_text())
    private_dir(card)
    for name in ("apps", "lib", "home", "config", "data", "cache", "tmp"):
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


def is_x86_elf(path):
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return False
        with path.open("rb") as fp:
            head = fp.read(64)
        if (len(head) < 52 or head[:4] != b"\x7fELF" or head[5:7] != b"\x01\x01"
                or head[16:18] not in (b"\x02\x00", b"\x03\x00")):
            return False
        if head[4] == 1 and head[18:20] == b"\x03\x00":
            return any(head[24:28])
        return (BOX64 and len(head) == 64 and head[4] == 2
                and head[18:20] == b"\x3e\x00" and any(head[24:32]))
    except OSError:
        return False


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


def catalog(root, windows=False, installed=False):
    result = []
    if root.is_symlink():
        return result
    supported = is_windows_package if windows else is_x86_elf
    scanned = 0
    for directory, dirs, files in os.walk(root, followlinks=False):
        base = Path(directory)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".")
                         and not (base / d).is_symlink()
                         and not (windows and (":" in d or "\\" in d)))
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
            if windows:
                if installed and (path.suffix.lower() != ".exe" or name.lower().startswith("unins")):
                    continue
            if not name.startswith(".") and supported(path):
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
        for path in catalog(root, windows=True, installed=bool(installed_id)):
            title = path.stem.replace("_", " ")
            if title.casefold() in ("start", "launcher", "game", "setup") and path.parent != root:
                title = path.parent.name
            kind = "Installed" if installed_id else "Installer" if path.suffix.lower() == ".msi" else "Portable"
            yield path, f"{title}   ·   {kind}"


def start_program(program, env, windows):
    card = WINDOWS_CARD if windows else CARD
    check_mount(card, Path("/proc/self/mountinfo").read_text())
    guest = dict(env)
    if program.resolve(strict=True) != program:
        raise RuntimeError("The selected executable is no longer available.")
    if windows:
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
    else:
        if not program.is_relative_to(card / "apps") or not is_x86_elf(program):
            raise RuntimeError("The selected executable is no longer available.")
        guest[NAME.upper() + "_PATH"] = str(program.parent)
        guest[NAME.upper() + "_LD_LIBRARY_PATH"] = ":".join(
            str(p) for p in (program.parent, program.parent / "lib", CARD / "lib"))
        command = [EMULATOR, str(program)]
    return subprocess.Popen(command, cwd=program.parent, env=guest)


def main():
    env = configure()
    has_windows = os.access(WINDOWS_LAUNCHER, os.X_OK) and WINDOWS_CARD.is_dir()
    if has_windows:
        check_mount(WINDOWS_CARD, Path("/proc/self/mountinfo").read_text())
        private_dir(WINDOWS_CARD)
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gio, GLib, Gtk

    app = Gtk.Application(application_id="org.diamond." + NAME,
                          flags=Gio.ApplicationFlags.NON_UNIQUE)

    def activate(application):
        window = Gtk.ApplicationWindow(application=application)
        windows = has_windows
        window.set_default_size(580, 360)
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for side in ("top", "bottom", "start", "end"):
            getattr(panel, f"set_margin_{side}")(12)
        window.set_child(panel)
        platforms = Gtk.Box(spacing=8)
        win = Gtk.ToggleButton(label="Windows")
        linux = Gtk.ToggleButton(label="Linux")
        linux.set_group(win)
        win.set_sensitive(has_windows)
        (win if windows else linux).set_active(True)
        platforms.append(win)
        platforms.append(linux)
        panel.append(platforms)
        description = Gtk.Label(xalign=0)
        description.set_wrap(True)
        panel.append(description)
        listing = Gtk.ListBox()
        listing.set_activate_on_single_click(False)
        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        scroll.set_child(listing)
        panel.append(scroll)
        status = Gtk.Label()
        status.set_wrap(True)
        panel.append(status)
        controls = Gtk.Box(spacing=8)
        refresh = Gtk.Button(label="Refresh")
        launch = Gtk.Button(label="Launch")
        close = Gtk.Button(label="Close")
        for button in (refresh, launch, close):
            controls.append(button)
        panel.append(controls)
        paths = []
        child = None
        installing = False
        generation = 0

        def selected(_listing, row):
            msi = row is not None and windows and paths[row.get_index()].suffix.lower() == ".msi"
            launch.set_label("Install" if msi else "Launch")
            launch.set_sensitive(row is not None and child is None)

        def reload(*_):
            nonlocal windows, generation
            generation += 1
            windows = win.get_active()
            title = "Windows" if windows else "Linux"
            bits = "32/64-bit" if BOX64 else "32-bit"
            window.set_title(f"{title} library")
            description.set_text(f"{title} x86 ({bits}) · DIAMOND library")
            while listing.get_first_child() is not None:
                listing.remove(listing.get_first_child())
            paths.clear()
            launch.set_sensitive(False)
            refresh.set_sensitive(False)
            status.set_text("Reading library…")
            threading.Thread(target=scan, args=(generation, windows), daemon=True).start()

        def scan(sequence, use_windows):
            try:
                if use_windows:
                    entries = sorted(windows_catalog(), key=lambda item: item[1].casefold())
                else:
                    entries = [(p, p.stem) for p in catalog(CARD / "apps")]
                GLib.idle_add(show_catalog, sequence, entries, None)
            except (OSError, RuntimeError) as exc:
                GLib.idle_add(show_catalog, sequence, [], str(exc))

        def show_catalog(sequence, entries, error):
            if sequence != generation:
                return False
            refresh.set_sensitive(True)
            paths[:] = [p for p, _ in entries]
            for _, text in entries:
                row = Gtk.ListBoxRow()
                label = Gtk.Label(label=text, xalign=0)
                label.set_wrap(True)
                label.set_margin_top(8)
                label.set_margin_bottom(8)
                row.set_child(label)
                listing.append(row)
            if paths:
                listing.select_row(listing.get_row_at_index(0))
            launch.set_sensitive(bool(paths))
            empty = ("Add EXE or MSI files to windows on the SD card." if windows else
                     "Add Linux programs to .diamond-box86/apps on the SD card.")
            status.set_text(error or (f"{len(paths)} apps" if paths else empty))
            return False

        def done():
            nonlocal child, installing
            if child is None or child.poll() is None:
                return True
            code = child.returncode
            child = None
            if installing:
                installing = False
                reload()
                status.set_text("Installer closed" if code == 0 else f"Installer exited with status {code}")
            else:
                status.set_text("Application closed" if code == 0 else f"Application exited with status {code}")
            launch.set_sensitive(bool(paths))
            window.present()
            return False

        def start(*_):
            nonlocal child, installing
            row = listing.get_selected_row()
            if child is not None or row is None:
                return
            try:
                program = paths[row.get_index()]
                child = start_program(program, env, windows)
                installing = windows and program.suffix.lower() == ".msi"
            except (OSError, RuntimeError) as exc:
                status.set_text(str(exc))
                return
            launch.set_sensitive(False)
            window.hide()
            GLib.timeout_add(250, done)

        def closing(*_):
            nonlocal generation
            generation += 1
            if child is not None and child.poll() is None:
                child.terminate()
            return False

        for tab in (win, linux):
            tab.connect("toggled", lambda button: reload() if button.get_active() else None)
        refresh.connect("clicked", reload)
        listing.connect("row-selected", selected)
        launch.connect("clicked", start)
        listing.connect("row-activated", start)
        close.connect("clicked", lambda *_: window.close())
        window.connect("close-request", closing)
        reload()
        window.present()

    app.connect("activate", activate)
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError) as exc:
        print(f"Diamond {NAME}: {exc}", file=sys.stderr)
        sys.exit(1)
