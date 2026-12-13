#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Launch Linux x86 programs from Diamond's separate SD-card environment."""
import os
from pathlib import Path
import stat
import subprocess
import sys

CARD = Path("/tmp/diamond-box86")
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
    if (fields[3] != "/.diamond-box86" or fs[0] != "ext4"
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


def catalog(root):
    result = []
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
            if not name.startswith(".") and is_x86_elf(path):
                result.append(path)
    return result


def main():
    env = configure()
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gio, GLib, Gtk

    app = Gtk.Application(application_id="org.diamond." + NAME,
                          flags=Gio.ApplicationFlags.NON_UNIQUE)
    root = CARD / "apps"

    def activate(application):
        window = Gtk.ApplicationWindow(application=application)
        window.set_title(f"{NAME} Apps")
        window.set_default_size(580, 360)
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for side in ("top", "bottom", "start", "end"):
            getattr(panel, f"set_margin_{side}")(12)
        window.set_child(panel)
        info = Gtk.Label(label="Linux x86 (32/64-bit) • SD card" if BOX64 else "Linux x86 (32-bit) • SD card")
        panel.append(info)
        description = Gtk.Label(label="Copy x86 Linux apps into .diamond-box86/apps on your SD card. "
                                      "Include their required guest libraries.")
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
            while listing.get_first_child() is not None:
                listing.remove(listing.get_first_child())
            paths[:] = catalog(root)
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
            status.set_text(f"{NAME} exited with status {code}")
            launch.set_sensitive(bool(paths))
            window.present()
            return False

        def start(*_):
            nonlocal child
            row = listing.get_selected_row()
            if child is not None or row is None:
                return
            try:
                check_mount(CARD, Path("/proc/self/mountinfo").read_text())
                program = paths[row.get_index()]
                if (not program.resolve(strict=True).is_relative_to(root)
                        or not is_x86_elf(program)):
                    raise RuntimeError("The selected executable is no longer available.")
                guest = dict(env)
                guest[NAME.upper() + "_PATH"] = str(program.parent)
                guest[NAME.upper() + "_LD_LIBRARY_PATH"] = ":".join(
                    str(p) for p in (program.parent, program.parent / "lib", CARD / "lib"))
                child = subprocess.Popen([EMULATOR, str(program)], cwd=program.parent, env=guest)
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
