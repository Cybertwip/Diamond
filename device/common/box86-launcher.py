#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Launch Windows and Linux programs from their separate SD card profiles."""
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import sys

CARD = Path("/tmp/diamond-box86")
WINDOWS_CARD = Path("/tmp/diamond-windows")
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


def is_windows_exe(path):
    if path.suffix.lower() != ".exe" or any(c in path.name for c in ":\\"):
        return False
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return False
        # Use exactly the PE parser used by the USB Windows launcher.
        return subprocess.run([WINDOWS_LAUNCHER, "--check", path.name], cwd=path.parent).returncode == 0
    except OSError:
        return False


def catalog(root, windows=False):
    result = []
    if root.is_symlink():
        return result
    supported = is_windows_exe if windows else is_x86_elf
    scanned = 0
    for directory, dirs, files in os.walk(root, followlinks=False):
        base = Path(directory)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".")
                         and not (base / d).is_symlink())
        if len(base.relative_to(root).parts) >= 8:
            dirs[:] = []
        for name in sorted(files):
            scanned += 1
            if scanned > 10000 or len(result) >= 512:
                return result
            path = base / name
            if not name.startswith(".") and supported(path):
                result.append(path)
    return result


def start_program(program, env, windows):
    card = WINDOWS_CARD if windows else CARD
    check_mount(card, Path("/proc/self/mountinfo").read_text())
    root = card / "apps"
    guest = dict(env)
    if (root.is_symlink() or not program.is_relative_to(root)
            or program.resolve(strict=True) != program
            or not (is_windows_exe(program) if windows else is_x86_elf(program))):
        raise RuntimeError("The selected executable is no longer available.")
    if windows:
        # Keep one Wine prefix per SD executable, independent of display names.
        key = hashlib.sha256(os.fsencode(program.relative_to(root))).hexdigest()
        guest["DIAMOND_DEBUG_APP_ID"] = "sd-" + key[:32]
        command = [WINDOWS_LAUNCHER, "--run", program.name]
    else:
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
        private_dir(WINDOWS_CARD / "apps")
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

        def reload(*_):
            nonlocal windows
            windows = win.get_active()
            root = (WINDOWS_CARD if windows else CARD) / "apps"
            title = "Windows" if windows else "Linux"
            bits = "32/64-bit" if BOX64 else "32-bit"
            folder = ".diamond-windows" if windows else ".diamond-box86"
            files = "EXE files and their libraries" if windows else "ELF files and their libraries"
            window.set_title(f"{title} apps")
            description.set_text(f"{title} x86 ({bits}) · Copy {files} to {folder}/apps/ on the SD card.")
            while listing.get_first_child() is not None:
                listing.remove(listing.get_first_child())
            paths[:] = catalog(root, windows)
            for path in paths:
                row = Gtk.ListBoxRow()
                label = Gtk.Label(label=str(path.relative_to(root)), xalign=0)
                label.set_wrap(True)
                label.set_margin_top(8)
                label.set_margin_bottom(8)
                row.set_child(label)
                listing.append(row)
            if paths:
                listing.select_row(listing.get_row_at_index(0))
            launch.set_sensitive(bool(paths))
            status.set_text(f"{len(paths)} compatible executable(s)")

        def done():
            nonlocal child
            if child is None or child.poll() is None:
                return True
            code = child.returncode
            child = None
            status.set_text("Application closed" if code == 0 else f"Application exited with status {code}")
            launch.set_sensitive(bool(paths))
            window.present()
            return False

        def start(*_):
            nonlocal child
            row = listing.get_selected_row()
            if child is not None or row is None:
                return
            try:
                program = paths[row.get_index()]
                child = start_program(program, env, windows)
            except (OSError, RuntimeError) as exc:
                status.set_text(str(exc))
                return
            launch.set_sensitive(False)
            window.hide()
            GLib.timeout_add(250, done)

        def closing(*_):
            if child is not None and child.poll() is None:
                child.terminate()
            return False

        for tab in (win, linux):
            tab.connect("toggled", lambda button: reload() if button.get_active() else None)
        refresh.connect("clicked", reload)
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
