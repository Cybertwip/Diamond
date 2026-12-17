#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Launch Windows packages from the DIAMOND SD library and keep runtime state on SD."""
import errno
import fcntl
import os
from pathlib import Path
import re
import secrets
import select
import shutil
import stat
import subprocess
import sys
import threading
import time

# APK Starter and the compatibility engines ship in the same read-only
# prefix. Never import launcher modules from an SD app directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "share/apk-starter"))
from apk_starter.diamond_mount import private_mount
from apk_starter.diamond_library import visible

# The supervisor binds the SD directory /.diamond-windows here in the
# app namespace. Never create this mount point or fall back to local tmpfs.
WINDOWS_CARD = Path("/home/diamond-app")
SHARED_HOME = "wine"
LEGACY_HOME = re.compile(r"(?:msi|sd)-[0-9a-f]{32}")
WINDOWS_FOLDERS = (Path("/volumes/SD/windows"), Path("/volumes/DIAMOND/windows"))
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


def prefix_dir(home):
    return home / ("prefix64" if BOX64 else "prefix")


def prefix_ready(home):
    prefix = prefix_dir(home)
    try:
        return (real_directory(prefix / "drive_c") and
                all(stat.S_ISREG((prefix / name).lstat().st_mode) and (prefix / name).stat().st_size
                    for name in ("system.reg", "user.reg")))
    except FileNotFoundError:
        return False


DESKTOP_FILES = ("explorer.exe", "system32/winex11.drv", "system32/user32.dll")


def wine_modules():
    arch = "x86_64" if BOX64 else "i386"
    return Path(f"/usr/lib/{arch}-linux-gnu/wine/{arch}-windows")


def desktop_ready(prefix):
    # The registry can be committed before Wine finishes populating the
    # desktop. Never replace an existing SD prefix just because setup stopped.
    windows = prefix / "drive_c/windows"
    if not real_directory(windows / "system32"):
        return False
    for relative in DESKTOP_FILES:
        try:
            info = (windows / relative).lstat()
        except FileNotFoundError:
            return False
        if not stat.S_ISREG(info.st_mode) or not info.st_size:
            return False
    return True


def restore_desktop(prefix, system):
    """Finish an interrupted Wine file copy without resetting the SD registry."""
    # Wine can return success from -u and still leave a missing/empty PE.
    # These three files are verbatim copies of the runtime's Windows modules.
    # Pin each parent on the private filesystem. Never follow a program's
    # links or truncate an existing file, even if it has other hard links.
    directory = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    parent = os.open(prefix, directory)
    try:
        device = os.fstat(parent).st_dev
        for folder in ("drive_c", "windows", "system32"):
            child = os.open(folder, directory, dir_fd=parent)
            os.close(parent)
            parent = child
            if os.fstat(parent).st_dev != device:
                raise RuntimeError("Windows desktop is outside its private SD profile.")
            if folder == "drive_c":
                continue
            for relative in DESKTOP_FILES:
                module = Path(relative)
                if (folder == "system32") != (module.parent.name == "system32"):
                    continue
                name = module.name
                try:
                    before = os.stat(name, dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError:
                    before = None
                if before is not None:
                    if not stat.S_ISREG(before.st_mode):
                        raise RuntimeError(f"Unsafe Windows desktop file: {name}")
                    if before.st_size:
                        continue
                with (system / name).open("rb") as source:
                    info = os.fstat(source.fileno())
                    if not stat.S_ISREG(info.st_mode) or source.read(2) != b"MZ":
                        raise RuntimeError(f"Windows runtime is missing a valid {name}.")
                    source.seek(0)
                    temporary = ".diamond-" + secrets.token_hex(12)
                    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o700 if name.endswith(".exe") else 0o600, dir_fd=parent)
                    try:
                        with os.fdopen(fd, "wb") as out:
                            shutil.copyfileobj(source, out)
                            out.flush()
                            os.fsync(out.fileno())
                        if before is None:
                            os.link(temporary, name, src_dir_fd=parent, dst_dir_fd=parent)
                        else:
                            current = os.stat(name, dir_fd=parent, follow_symlinks=False)
                            if not os.path.samestat(current, before) or current.st_size:
                                raise RuntimeError(f"Windows desktop changed while restoring {name}.")
                            os.replace(temporary, name, src_dir_fd=parent, dst_dir_fd=parent)
                            temporary = None
                    finally:
                        if temporary is not None:
                            os.unlink(temporary, dir_fd=parent)
                    os.fsync(parent)
    finally:
        os.close(parent)


def shared_home(card):
    # On an upgraded card reuse a single working prefix in place. Renaming
    # a legacy folder would also move its extracted programs and saved games.
    if not os.path.lexists(prefix_dir(card / SHARED_HOME)):
        existing = [p.name for p in card.iterdir() if LEGACY_HOME.fullmatch(p.name)
                    and real_directory(p) and prefix_ready(p)]
        if len(existing) == 1:
            return existing[0]
    return SHARED_HOME


def start_session(env):
    """Overlap Wine service startup with the first interactive catalog scan."""
    try:
        check_mount(WINDOWS_CARD, Path("/proc/self/mountinfo").read_text())
        home = WINDOWS_CARD / SHARED_HOME
        if not (real_directory(home) and prefix_ready(home) and desktop_ready(prefix_dir(home))):
            return
        # Wine serializes concurrent clients through the boot-time server.
        # The first tap needn't start another initialization or wait on GTK.
        subprocess.run([WINDOWS_LAUNCHER, "--start-session", "cmd.exe"],
                       cwd=wine_modules(), env=dict(env, DIAMOND_DEBUG_APP_ID=SHARED_HOME),
                       stdin=subprocess.DEVNULL, timeout=90)
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        # The regular launch path handles first setup, repairs and errors.
        return


def prepare_prefix(card, guest, installed, progress):
    check_mount(card, Path("/proc/self/mountinfo").read_text())
    # Serialize the initial wineboot across simultaneous launch requests.
    fd = os.open(card, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        profile = installed or shared_home(card)
        home = card / profile
        prefix = prefix_dir(home)
        if profile != SHARED_HOME and not prefix_ready(home):
            raise RuntimeError("The installed program's Wine prefix is incomplete.")
        private_dir(home)
        private_dir(prefix)
        if prefix.stat().st_dev != os.fstat(fd).st_dev:
            raise RuntimeError("The Wine prefix must be on the SD card.")
        # Older native launchers also use this field to select the SD home.
        guest["DIAMOND_DEBUG_APP_ID"] = profile
        guest["WINEPREFIX"] = str(prefix)
        existing = prefix_ready(home)
        if existing and desktop_ready(prefix):
            return
        progress("Restoring Windows desktop files on the SD card…" if existing else
                 "Setting up Windows on the SD card…")
        system = wine_modules()
        # Use the image's own Wine executable through the normal runtime
        # checks. Do not run a package from the inbox to initialize Wine.
        action = "--update-prefix" if existing else "--run"
        result = subprocess.run([WINDOWS_LAUNCHER, action, "wineboot.exe"],
                                cwd=system, env=guest, stdin=subprocess.DEVNULL)
        # Wine's server can outlive wineboot by eight seconds. Give it
        # time to flush the first registry while we still hold the lock.
        if not result.returncode and real_directory(prefix / "drive_c"):
            deadline = time.monotonic() + 12
            while not prefix_ready(home) and time.monotonic() < deadline:
                time.sleep(0.25)
        if result.returncode or not prefix_ready(home):
            raise RuntimeError("Windows setup on the SD card failed. Check free space and try again.")
        if not desktop_ready(prefix):
            try:
                restore_desktop(prefix, system)
            except FileNotFoundError as exc:
                raise RuntimeError(f"Windows setup is missing {Path(exc.filename).name}.") from exc
            if not desktop_ready(prefix):
                raise RuntimeError("Windows desktop files are still incomplete after repair.")
    finally:
        os.close(fd)


def windows_sources(watch=lambda p: None):
    """An installer and its installed programs must use the same Wine prefix."""
    watch(WINDOWS_CARD)
    for profile in sorted(WINDOWS_CARD.iterdir()):
        legacy = LEGACY_HOME.fullmatch(profile.name)
        if profile.name not in (SHARED_HOME, "packages") and not legacy:
            continue
        if not real_directory(profile):
            continue
        # Surface completed installations from older images without ever
        # re-opening the original SFX archive or staging a new prefix.
        if profile.name == "packages" or legacy:
            watch(profile)
            for folder in sorted(profile.iterdir()):
                if re.fullmatch(r"portable-[0-9a-f]{32}", folder.name) and real_directory(folder):
                    yield folder, profile.name if legacy and prefix_ready(profile) else shared_home(WINDOWS_CARD)
        if profile.name == "packages":
            continue
        drive = prefix_dir(profile) / "drive_c"
        watch(drive)
        if not real_directory(drive):
            continue
        # Some installers default to C:\Games or a product directory at C:\.
        # Keep Wine's system executables and user documents out of the list.
        roots = [item for item in sorted(drive.iterdir()) if visible(item.name)
                 and item.name.casefold() not in {"windows", "users", "programdata", "recovery",
                                                  "system volume information", "temp"}]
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
    installed = set()
    for root, installed_id in windows_sources(watch):
        for path in catalog(root, installed=bool(installed_id), watch=watch):
            title = path.stem.replace("_", " ")
            if title.casefold() in ("start", "launcher", "game", "setup") and path.parent != root:
                title = path.parent.name
            # A matching installer remains accessible in Add apps. The
            # installed tile always points directly at its actual EXE.
            key = "".join(c for c in title.casefold() if c.isalnum())
            if installed_id:
                installed.add(key)
                title += "   ·   Installed"
            elif key and key in installed:
                continue
            elif path.suffix.lower() == ".msi":
                title += "   ·   Installer"
            yield path, title


def start_program(program, env, progress=lambda _: None):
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
    action = "--install" if installer else "--run"
    # Let Wine run the selected EXE, including self-extracting installers.
    # Do not interpret archives or neighboring batch files in the catalog.
    prepare_prefix(card, guest, profile, progress)
    check_mount(card, Path("/proc/self/mountinfo").read_text())
    progress("Opening Windows app…")
    command = [WINDOWS_LAUNCHER, action, program.name]
    return subprocess.Popen(command, cwd=program.parent, env=guest, stderr=subprocess.PIPE)


def preparation_error(exc):
    """Only fixed categories go to USB diagnostics."""
    if isinstance(exc, OSError):
        if exc.errno == errno.ENOSPC:
            return "prepare-full", "Not enough space on the SD card to prepare this app."
        if exc.errno in (errno.EIO, errno.EROFS, errno.ENODEV, errno.ENOTCONN, errno.ESTALE):
            return "prepare-io", "SD storage stopped responding. Check the card before trying again."
        if exc.errno == errno.EPIPE:
            return "prepare-pipe", "The transfer stopped while preparing this app. Check SD storage before retrying."
        if exc.errno == errno.ENOMEM:
            return "prepare-memory", "Not enough memory to prepare this app."
    return "prepare-error", str(exc)


def graphics_detail(output):
    """A fixed diagnostic for the first failing stage of Wine's 3D setup."""
    text = output.lower()
    for label, markers in (
        ("video-memory", (b"gl_out_of_memory", b"d3derr_outofvideomemory", b"0x8876017c", b"0x8007000e")),
        ("gl-context", (b"failed to create default context", b"failed to create a wgl context",
                        b"failed to create a gl context", b"failed to create an opengl context",
                        b"failed to create a glx context", b"could not initialize glx")),
        ("gl-adapter", (b"failed to initialize gl caps", b"failed to initialize gl format info",
                        b"received a null gl_renderer", b"failed to initialize adapter")),
        ("shader", (b"failed to initialize vertex shader", b"failed to initialize pixel shader",
                    b"failed to compile shader", b"failed to link shader")),
        ("swapchain", (b"failed to initialize swapchain", b"failed to create swapchain")),
        ("d3d-unavailable", (b"d3derr_notavailable", b"0x8876086a")),
        ("d3d-invalid", (b"d3derr_invalidcall", b"0x8876086c")),
        ("d3d-device", (b"failed to initialize device, hr", b"failed to create a direct3d device",
                        b"failed to create wined3d device", b"failed to create the primary stateblock")),
    ):
        if any(marker in text for marker in markers):
            return label
    return None


def failure_reason(code, output):
    """Only fixed categories can be published on USB. Never include guest output."""
    # A failed optional DLL lookup earlier in startup must not hide the
    # terminating signal. The diagnostic worker reports live errors separately.
    if code in (-11, 139):
        return "crash"
    text = output.lower()
    if b"no space left" in text or b"disk full" in text:
        return "storage-full"
    if b"wine client error" in text and b"connection reset" in text:
        return "server"
    if any(msg in text for msg in (b"permission denied", b"read-only file system", b"access denied")):
        return "access"
    if any(msg in text for msg in (b"status_conflicting_addresses", b"c0000018",
                                   b"cannot allocate required memory", b"address space conflict")):
        return "address-space"
    if any(msg in text for msg in (b"out of memory", b"cannot allocate memory", b"c0000017")):
        return "memory"
    # A window can fail before the program makes any 3D calls. Prefer
    # the concrete cause over Wine's follow-on messages or optional DLLs.
    if any(msg in text for msg in (b"could not open display", b"cannot open display",
                                   b"can't open display", b"failed to open display",
                                   b"make sure that your x server", b"make sure that your display server",
                                   b"on x server ")):
        return "x11"
    if b"failed to start explorer" in text or b"explorer process failed to start" in text:
        return "desktop"
    if b"graphics driver is missing" in text or b"nodrv_createwindow" in text:
        return "display-driver"
    if any(msg in text for msg in (b"failed to change display mode", b"failed to set display mode",
                                   b"no matching display mode", b"unsupported display mode")):
        return "display-mode"
    if any(msg in text for msg in (b"err:wgl:", b"couldn't find matching glx visual",
                                   b"failed to load libgl", b"no opengl library available")):
        return "opengl"
    if any(msg in text for msg in (b"failed to create a gl context", b"failed to create an opengl context",
                                   b"failed to initialize wined3d", b"failed to initialize 3d",
                                   b"failed to create a direct3d", b"d3derr_notavailable",
                                   b"err:d3d:", b"err:d3d9:", b"err:dxgi:")):
        return "graphics"
    if b"err:x11drv:" in text:
        return "display"
    if any(msg in text for msg in (b"bad exe format", b"wrong elf class", b"exec format error",
                                   b"unsupported machine", b"c000007b", b"not a valid win32")):
        return "format"
    if any(msg in text for msg in (b"c0000135", b"err:module:import_dll", b"error loading needed lib",
                                   b"error while loading shared libraries", b"library not found")):
        return "library"
    if b"segmentation fault" in text or b"sigsegv" in text:
        return "crash"
    return "signal" if code < 0 else "exit"


def windows_failure(code, output, installer=False):
    """Translate known runtime failures without showing guest output or paths."""
    reason = failure_reason(code, output)
    # Both the lightweight waiter and the GTK fallback already recorded the
    # exit on USB Debug. Return straight to the tiles after an app crash.
    if not installer and (code < 0 or reason == "crash"):
        return ""
    messages = {
        "storage-full": "Storage is full. Check free space on the SD card and the app's temporary storage.",
        "server": "Windows lost its connection to the Wine server. Wait a few seconds and open the app again.",
        "access": "Windows could not access its files. Check the SD card and its writable Windows profile.",
        "format": ("Incompatible application or DLL. This device supports " +
                   ("32-bit and 64-bit" if BOX64 else "32-bit") + " Windows programs."),
        "library": "Windows could not load a required library. Keep the app, its DLLs and installer files together.",
        "memory": "Windows ran out of memory while opening this program.",
        "address-space": "The program needs a memory address that is already in use.",
        "desktop": "Wine could not start its desktop process.",
        "x11": "Wine could not connect to the display. Close Windows and reopen it.",
        "display-driver": "Wine could not load its window driver.",
        "display": "Wine reported a window or display error while opening the program.",
        "display-mode": "The program requested an unsupported screen mode.",
        "opengl": "Wine reported an OpenGL error while starting 3D graphics.",
        "graphics": "Wine could not initialize 3D graphics on this device.",
        "crash": "The Windows runtime crashed. This program may be incompatible with this device.",
    }
    if reason in messages:
        return messages[reason]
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
        # Wine can leave the program in a modal dialog indefinitely. Publish
        # each fixed category once while it is still running, without guest
        # output or paths. Keep overlap for messages split across reads.
        reported = set()

        def report(reason):
            if reason not in reported:
                reported.add(reason)
                print(f"\ndiamond-windows: live-{reason}", file=sys.stderr, flush=True)

        try:
            with pipe:
                fd = pipe.fileno()
                while not self.finished.is_set():
                    if not select.select([fd], [], [], 0.1)[0]:
                        continue
                    chunk = os.read(fd, 8192)
                    if not chunk:
                        break
                    recent = self.tail[-128:] + chunk
                    if b"diamond-gles: sgx-context" in recent:
                        report("sgx-context")
                    if b"diamond-windows: gpu-unavailable" in recent:
                        report("gpu-unavailable")
                    reason = failure_reason(1, recent)
                    self.tail = (self.tail + chunk)[-16384:]
                    # A failed media probe may be optional. Record it for
                    # debugging without treating it as the program's exit.
                    if (b"relocating Plt symbols in elf winegstreamer.so" in recent or
                            b"failed to delay load winegstreamer.dll" in recent):
                        report("media")
                    if reason in ("opengl", "graphics", "display-mode", "address-space", "memory", "x11"):
                        report(reason)
                    detail = graphics_detail(recent)
                    if detail:
                        report(detail)
        except (OSError, ValueError):
            pass
        finally:
            self.finished.set()


def wait_for_program(pid, pipe, installing):
    """Remain the supervised parent, without the launcher renderer or tile cache."""
    print("\ndiamond-windows: running", file=sys.stderr, flush=True)
    diagnostics = Diagnostics(pipe)
    _, status = os.waitpid(pid, 0)
    code = os.waitstatus_to_exitcode(status)
    # Allow the drain thread to consume a final short error. A Wine helper
    # can hold stderr open, so never wait for EOF without a deadline.
    diagnostics.finished.wait(0.15)
    output = diagnostics.tail
    reason = failure_reason(code, output) if code else "closed"
    print(f"\ndiamond-windows: {reason} {code}", file=sys.stderr, flush=True)
    timer = threading.Timer(10, diagnostics.finished.set)
    timer.daemon = True
    timer.start()
    return (windows_failure(code, output, installing) if code else
            "Installer closed" if installing else "Application closed")


def handoff(process, installing):
    # Preserve the PID that the supervisor tracks. Only the diagnostic pipe
    # needs to cross exec. Wine was started once, with its own cwd and env.
    fd = process.stderr.fileno()
    os.set_inheritable(fd, True)
    try:
        os.execl(sys.executable, sys.executable, __file__, "--wait",
                 str(process.pid), str(fd), str(int(installing)))
    finally:
        os.set_inheritable(fd, False)


def main():
    notice = ""
    if len(sys.argv) == 5 and sys.argv[1] == "--wait":
        pid, fd, mode = map(int, sys.argv[2:])
        if pid <= 0 or fd < 3 or mode not in (0, 1) or not stat.S_ISFIFO(os.fstat(fd).st_mode):
            raise RuntimeError("Invalid Windows launch state.")
        os.set_inheritable(fd, False)
        notice = wait_for_program(pid, os.fdopen(fd, "rb"), bool(mode))
    if not os.access(WINDOWS_LAUNCHER, os.X_OK):
        raise RuntimeError("The Windows runtime is missing from this apps image.")
    env = configure()
    if len(sys.argv) == 1:
        threading.Thread(target=start_session, args=(env,), daemon=True).start()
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
        preparing = False
        closed = threading.Event()

        def scan(watch):
            return sorted(windows_catalog(watch), key=lambda item: item[1].casefold())

        def packages(folder, files, watch, select):
            for path in files:
                if path.suffix.lower() not in (".exe", ".msi"):
                    continue
                watch(path)
                installer = path.suffix.lower() == ".msi"
                yield Tile(path.name, "Install MSI" if installer else "Run EXE", str(path),
                           lambda path=path: select(path), load_icon=lambda path=path: windows_icon(path),
                           platform="installer" if installer else "windows")

        def add_apps():
            browse(stack, WINDOWS_FOLDERS, packages, choose,
                   "Copy an EXE or MSI with its companion files to windows/ on the SD card.")

        def show_catalog(entries, notice):
            tiles = []
            for path, text in entries or ():
                label, _, kind = text.partition("   ·   ")
                verb = "Install MSI" if kind == "Installer" else kind
                tiles.append(Tile(label, verb, str(path), lambda path=path: choose(path),
                                  load_icon=lambda path=path: windows_icon(path),
                                  platform="installer" if kind == "Installer" else "windows"))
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
            output = diagnostics.tail
            reason = failure_reason(code, output) if code else "closed"
            print(f"diamond-windows: {reason} {code}", file=sys.stderr, flush=True)
            # A second launch can reuse the server for eight seconds. Drain
            # its inherited stderr until it closes, with a bounded grace time.
            GLib.timeout_add_seconds(10, diagnostics.finished.set)
            message = (windows_failure(code, output, installing) if code else
                       "Installer closed" if installing else "Application closed")
            child = diagnostics = None
            collection.set_sensitive(True)
            # An EXE may itself be an installer. Recheck its profile too.
            collection.message(message)
            discovery.refresh(message)
            window.present()
            return False

        def started(process, error):
            nonlocal preparing, child, diagnostics
            preparing = False
            if closed.is_set():
                if process is not None and process.poll() is None:
                    process.terminate()
                return False
            if process is None:
                collection.set_sensitive(True)
                collection.message(error)
                return False
            child = process
            try:
                handoff(child, installing)
            except OSError:
                # A failed exec must not lose or start a second copy of the
                # running program. Keep watching from this GTK instance.
                pass
            diagnostics = Diagnostics(child.stderr)
            window.set_visible(False)
            GLib.timeout_add(250, done)
            return False

        def progress(text):
            if closed.is_set():
                raise RuntimeError("Windows closed.")
            GLib.idle_add(collection.message, text)

        def launch(program):
            try:
                process = start_program(program, env, progress)
            except (OSError, RuntimeError, ValueError) as exc:
                reason, message = preparation_error(exc)
                print(f"diamond-windows: {reason}", file=sys.stderr, flush=True)
                GLib.idle_add(started, None, message)
                return
            GLib.idle_add(started, process, None)

        def start(program):
            nonlocal preparing, installing
            if preparing or child is not None:
                return
            preparing = True
            installing = program.suffix.lower() == ".msi"
            collection.set_sensitive(False)
            collection.message("Starting Windows…")
            print("diamond-windows: preparing", file=sys.stderr, flush=True)
            threading.Thread(target=launch, args=(program,), daemon=True).start()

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
            closed.set()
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
        discovery.refresh(notice)
        window.present()

    app.connect("activate", activate)
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError) as exc:
        print(f"Diamond Windows: {exc}", file=sys.stderr)
        sys.exit(1)
