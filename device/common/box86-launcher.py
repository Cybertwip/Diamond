#!/usr/bin/python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Launch Windows packages from the DIAMOND SD library and keep runtime state on SD."""
import errno
import fcntl
import os
from pathlib import Path
import re
import select
import stat
import subprocess
import sys
import threading
import time

# APK Starter and the compatibility engines ship in the same read-only
# prefix. Never import launcher modules from an SD app directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "share/apk-starter"))
from apk_starter.diamond_catalog import catalog_renderer
from apk_starter.diamond_mount import private_mount
from apk_starter.diamond_library import ProgramFile, RemovedPrograms, visible

# The supervisor binds the SD directory /.diamond-windows here in the
# app namespace. Never create this mount point or fall back to local tmpfs.
WINDOWS_CARD = Path("/home/diamond-app")
SHARED_HOME = "wine"
LEGACY_HOME = re.compile(r"(?:msi|sd)-[0-9a-f]{32}")
PORTABLE = re.compile(r"portable-[0-9a-f]{32}")
SYSTEM_DIRS = {"windows", "users", "programdata", "recovery", "system volume information", "temp"}
WINDOWS_FOLDERS = (Path("/volumes/SD/windows"), Path("/volumes/DIAMOND/windows"))
DEPLOYMENTS = Path("/volumes/Installed")
WINDOWS_LAUNCHER = "/usr/bin/diamond-windows"
# Keep the existing app ID and SD layout when moving between images.
BOX64 = Path("/usr/bin/box64").is_file()
NAME = "Box64" if BOX64 else "Box86"


def check_mount(card, mountinfo):
    if not private_mount(card, "/.diamond-windows", mountinfo):
        raise RuntimeError("Windows requires its private writable ext4 SD environment.")


def private_dir(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        path.mkdir(mode=0o700, exist_ok=True)
        info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077):
        raise RuntimeError(f"Unsafe Windows profile directory: {path}")
    return info


def configure():
    card = WINDOWS_CARD
    if os.getuid() == 0:
        raise RuntimeError("Windows must run without root privileges.")
    check_mount(card, Path("/proc/self/mountinfo").read_text())
    private_dir(card)
    for name in ("home", "config", "data", "cache", "tmp"):
        private_dir(card / name)
    env = {}
    for key, folder in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"),
                        ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"),
                        ("TMPDIR", "tmp")):
        env[key] = str(card / folder)
    env["GDK_BACKEND"] = "x11"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ.update(env)
    return dict(os.environ)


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


def checked_packages(directory, candidates):
    for position in range(0, len(candidates), 128):
        batch = candidates[position:position + 128]
        if len(batch) == 1:
            if is_windows_package(batch[0]):
                yield batch[0]
            continue
        try:
            result = subprocess.run([WINDOWS_LAUNCHER, "--check-many", *(p.name for p in batch)],
                                    cwd=directory, stdout=subprocess.PIPE)
        except OSError:
            continue
        if not result.returncode and len(result.stdout) == len(batch):
            yield from (path for path, valid in zip(batch, result.stdout) if valid == ord("1"))


def catalog(root, installed=False, watch=lambda p: None, *, deployment=None, shortcuts=None):
    result = []
    if root.is_symlink():
        return result
    scanned = 0
    for directory, dirs, files in os.walk(root, followlinks=False):
        base = Path(directory)
        watch(base)
        if shortcuts is not None:
            for name in sorted(n for n in files if n.lower().endswith(".lnk")):
                from apk_starter.diamond_shortcuts import remember
                remember(shortcuts, base / name, None, watch)
        dirs[:] = sorted(d for d in dirs if visible(d) and not (base / d).is_symlink())
        if installed and base == root:
            # Wine creates these directories before the installer has even run.
            dirs[:] = [d for d in dirs if d.casefold() not in
                       {"common files", "internet explorer", "windows media player", "windows nt"}]
        if len(base.relative_to(root).parts) >= (31 if deployment else 8):
            dirs[:] = []
        candidates = []
        # Game archives can contain thousands of textures before the first
        # program. Only candidate filenames should count against the scan limit.
        names = sorted(n for n in files if n.lower().endswith((".exe", ".msi")))
        for name in names[:10000 - scanned]:
            path = base / name
            if installed and (path.suffix.lower() != ".exe" or name.lower().startswith("unins")):
                continue
            if (visible(name) and path.suffix.lower() in (".exe", ".msi")
                    and not any(c in name for c in ":\\") and not path.is_symlink()):
                watch(path)
                if deployment and (path == deployment or not extracted_program(root, path)):
                    continue
                candidates.append(path)
        for path in checked_packages(base, candidates):
            result.append(path)
            if len(result) == 512:
                return result
        scanned += len(names)
        if scanned >= 10000:
            return result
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
    return real_directory(prefix / "drive_c") and registry_ready(prefix)


def registry_ready(prefix):
    try:
        for name in ("system.reg", "user.reg"):
            info = (prefix / name).lstat()
            if not stat.S_ISREG(info.st_mode) or not info.st_size:
                return False
        return True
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
    import secrets
    import shutil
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


def prepare_prefix(card, guest, installed, progress, *, before_setup=None):
    if before_setup is None:
        check_mount(card, Path("/proc/self/mountinfo").read_text())
    # Serialize the initial wineboot across simultaneous launch requests.
    fd = os.open(card, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        profile = installed or shared_home(card)
        home = card / profile
        prefix = prefix_dir(home)
        # A valid desktop already resolves every component through drive_c.
        # Avoid walking those ancestors twice on the SD card. Recheck both
        # registry files on every launch, including after interrupted setup.
        desktop = desktop_ready(prefix)
        existing = registry_ready(prefix) if desktop else prefix_ready(home)
        if profile != SHARED_HOME and not existing:
            raise RuntimeError("The installed program's Wine prefix is incomplete.")
        private_dir(home)
        if private_dir(prefix).st_dev != os.fstat(fd).st_dev:
            raise RuntimeError("The Wine prefix must be on the SD card.")
        # Older native launchers also use this field to select the SD home.
        guest["DIAMOND_DEBUG_APP_ID"] = profile
        guest["WINEPREFIX"] = str(prefix)
        if existing and desktop:
            return
        if before_setup is not None:
            before_setup()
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


def deployed_entry(folder):
    """The USB entry identifies a complete Windows deployment."""
    try:
        if (folder.parent != DEPLOYMENTS or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63}", folder.name)
                or not real_directory(folder)):
            return None
        kind = folder / ".mixdbg-kind"
        entry = folder / ".mixdbg-entry"
        if (not stat.S_ISREG(kind.lstat().st_mode) or kind.stat().st_size != 8
                or kind.read_bytes() != b"windows\n" or not stat.S_ISREG(entry.lstat().st_mode)
                or not 0 < entry.stat().st_size < 1024):
            return None
        parts = entry.read_text(encoding="utf-8").split("/")
        if len(parts) > 32 or not all(part and visible(part) for part in parts):
            return None
        path = folder.joinpath(*parts)
        if path.suffix.lower() == ".exe" and path.resolve(strict=True) == path and path.is_file():
            return path
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def extracted_program(folder, program):
    """Wine owns newly created files. The USB originals are protected hard links."""
    try:
        parts = program.relative_to(folder).parts
        if (not 1 <= len(parts) <= 32 or not all(visible(part) for part in parts)
                or program.suffix.lower() not in (".exe", ".msi")):
            return False
        info = program.lstat()
        return (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and info.st_nlink == 1 and info.st_dev == folder.stat().st_dev
                and program.resolve(strict=True) == program)
    except (OSError, ValueError, RuntimeError):
        return False


def deployment_selection(folder, program):
    entry = deployed_entry(folder)
    if not entry or (program != entry and not extracted_program(folder, program)):
        raise RuntimeError("The installed program has changed.")
    return entry


def windows_sources(watch=lambda p: None, *, drives=None):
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
                if PORTABLE.fullmatch(folder.name) and real_directory(folder):
                    yield folder, profile.name if legacy and prefix_ready(profile) else shared_home(WINDOWS_CARD)
        if profile.name == "packages":
            continue
        drive = prefix_dir(profile) / "drive_c"
        watch(drive)
        if not real_directory(drive):
            continue
        if drives is not None:
            drives.append(drive)
        # Some installers default to C:\Games or a product directory at C:\.
        # Keep Wine's system executables and user documents out of the list.
        roots = [item for item in sorted(drive.iterdir()) if visible(item.name)
                 and item.name.casefold() not in SYSTEM_DIRS]
        users = drive / "users"
        watch(users)
        if real_directory(users) and os.access(users, os.R_OK | os.X_OK):
            roots.extend(user / "AppData/Local/Programs" for user in sorted(users.iterdir()))
        for root in roots:
            watch(root)
            if real_directory(root):
                yield root, profile.name
    watch(DEPLOYMENTS)
    if real_directory(DEPLOYMENTS):
        for folder in sorted(DEPLOYMENTS.iterdir()):
            if real_directory(folder):
                watch(folder)
                watch(folder / ".mixdbg-entry")
                watch(folder / ".mixdbg-kind")
            if deployed_entry(folder):
                yield folder, None
    for root in WINDOWS_FOLDERS:
        watch(root)
        if real_directory(root):
            yield root, None


def windows_title(path):
    # Parsing desktop metadata pulls in APK, ZIP and image support. A
    # supervised guest already has a title and doesn't need any of it.
    from apk_starter.diamond_icons import windows_title as read_title
    return read_title(path)


def display_title(path, fallback):
    title = windows_title(path)
    if not title:
        return fallback
    # Some launchers embed the packaging label in their version resource.
    # Keep ordinary words in product titles, including names like PortableApps.
    return re.sub(r"\s*(?:\[portable\]|\(portable\))$", "", title, flags=re.I).strip() or fallback


def windows_catalog(watch=lambda p: None):
    from apk_starter.diamond_shortcuts import from_profiles
    drives = []
    roots = list(windows_sources(watch, drives=drives))
    shortcuts = from_profiles(drives, watch)
    for root, installed_id in roots:
        deployed = root.parent == DEPLOYMENTS
        if deployed:
            entry = deployed_entry(root)
            if not entry:
                continue
            watch(entry)
            programs = catalog(root, watch=watch, deployment=entry, shortcuts=shortcuts)
            if is_windows_package(entry):
                programs.insert(0, entry)
        else:
            programs = catalog(root, installed=bool(installed_id), watch=watch, shortcuts=shortcuts)
        for path in programs:
            title = path.stem.replace("_", " ")
            if title.casefold() in ("start", "launcher", "game", "setup") and path.parent != root:
                title = path.parent.name
            # A loose installer is a separate file even when a program in
            # the Wine prefix has the same display name.
            shortcut = shortcuts.get(str(path).casefold())
            title = shortcut or display_title(path, title)
            if path.suffix.lower() == ".msi":
                title += "   ·   Installer"
            elif shortcut:
                title += "   ·   Shortcut"
            elif deployed and path != entry:
                title += "   ·   Extracted"
            elif deployed and len(programs) > 1:
                title += "   ·   USB package"
            elif installed_id or deployed:
                title += "   ·   Installed"
            yield path, title


def removal_target(program):
    check_mount(WINDOWS_CARD, Path("/proc/self/mountinfo").read_text())
    for root, profile in windows_sources():
        if program.is_relative_to(root) and program != root:
            break
    else:
        raise RuntimeError("This program is outside the Windows collection.")
    item = ProgramFile(root, program)
    if root.parent == DEPLOYMENTS:
        deployment_selection(root, program)
    if not is_windows_package(program) or (profile and program.suffix.lower() != ".exe"):
        raise RuntimeError("This program is no longer available.")
    # Never infer an uninstaller from another directory, a command string,
    # or the root of a shared Program Files folder.
    helper = None
    if profile and program.parent.name.casefold() not in ("program files", "program files (x86)", "programs"):
        candidates = [p for p in program.parent.iterdir()
                      if re.fullmatch(r"unins(?:tall|[0-9]{3})?\.exe", p.name, re.I)]
        if len(candidates) == 1 and candidates[0] != program and is_windows_package(candidates[0]):
            helper = ProgramFile(root, candidates[0])
    return item, profile, helper


def installed_profile(program):
    """Match a canonical selection to the same roots as windows_sources in O(path depth)."""
    if program.is_relative_to(WINDOWS_CARD):
        parts = program.relative_to(WINDOWS_CARD).parts
        if len(parts) >= 3 and all(visible(part) for part in parts):
            profile, folder = parts[:2]
            legacy = LEGACY_HOME.fullmatch(profile)
            if (legacy or profile == "packages") and PORTABLE.fullmatch(folder):
                if legacy and prefix_ready(WINDOWS_CARD / profile):
                    return profile
                return shared_home(WINDOWS_CARD)
            if ((profile == SHARED_HOME or legacy) and len(parts) >= 5
                    and folder == prefix_dir(WINDOWS_CARD / profile).name and parts[2] == "drive_c"):
                if parts[3].casefold() not in SYSTEM_DIRS:
                    return profile
                if (len(parts) >= 9 and parts[3] == "users" and parts[5:8] == ("AppData", "Local", "Programs")
                        and os.access(WINDOWS_CARD.joinpath(*parts[:4]), os.R_OK | os.X_OK)):
                    return profile
    raise RuntimeError("The Windows folder is no longer available.")


def start_program(program, env, progress=lambda _: None, *, supervised=False, graphics=None):
    if not program.is_relative_to(DEPLOYMENTS):
        return _start_program(program, env, progress, supervised, graphics)
    # Hold a lease through Wine's exit. The transfer service may publish
    # a replacement only when no one needs this generation's assets.
    relative = program.relative_to(DEPLOYMENTS)
    if len(relative.parts) < 2 or ".." in relative.parts:
        raise RuntimeError("Invalid installed program.")
    folder = DEPLOYMENTS / relative.parts[0]
    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        if not os.path.samestat(os.fstat(fd), folder.lstat()):
            raise RuntimeError("The installed program has changed.")
        deployment_selection(folder, program)
        process = _start_program(program, env, progress, supervised, graphics)
        process.diamond_package_fd = fd
        return process
    except BaseException:
        os.close(fd)
        raise


def _start_program(program, env, progress, supervised, graphics):
    card = WINDOWS_CARD
    # The supervised entry has just verified the mount in configure().
    # A catalog can remain open across a card change and needs a fresh check.
    if not supervised:
        check_mount(card, Path("/proc/self/mountinfo").read_text())
    guest = dict(env)
    # deployment_selection resolved the exact file under its live lease.
    deployed = program.is_relative_to(DEPLOYMENTS)
    if not deployed and (".." in program.parts or program.resolve(strict=True) != program):
        raise RuntimeError("The selected executable is no longer available.")
    if deployed or any(program.is_relative_to(root) and program != root for root in WINDOWS_FOLDERS):
        profile = None
    else:
        profile = installed_profile(program)
    installer = program.suffix.lower() == ".msi"

    def incompatible():
        bits = "32-bit or 64-bit" if BOX64 else "32-bit"
        raise RuntimeError(f"Cannot open {program.name}. Choose a compatible {bits} Windows EXE or MSI.")

    def await_gpu():
        finish_graphics(graphics, guest)
        if graphics is not None and guest.get("DIAMOND_REQUIRE_GPU") == "1" and not guest.get("DIAMOND_WINDOWS_EGL"):
            raise RuntimeError("Windows requires GPU presentation on the J36. Check the Mali driver.")

    def before_setup():
        # First boot and repair write to the SD profile. Check the selection
        # before running any setup even on the supervised path.
        if not is_windows_package(program):
            incompatible()
        await_gpu()

    if ((installer and profile) or (not installer and program.suffix.lower() != ".exe")
            or not visible(program.name) or not stat.S_ISREG(program.lstat().st_mode)):
        incompatible()
    action = "--install" if installer else "--run"
    if supervised:
        # Overlap the GPU probe with profile I/O. On an initialized card
        # --run/--install validates the pinned file itself, so no separate
        # --check process or second PE/MSI header read is needed.
        prepare_prefix(card, guest, profile, progress, before_setup=before_setup)
        await_gpu()
    else:
        if not is_windows_package(program):
            incompatible()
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
                    b"failed to compile shader", b"failed to link shader",
                    b"shader compile failed", b"program link failed")),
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
                    if reason in ("opengl", "graphics", "display-mode", "address-space", "memory", "x11",
                                  "server", "library", "desktop", "display-driver"):
                        report(reason)
                    if any(message in recent.lower() for message in
                           (b"unhandled exception", b"unhandled page fault", b"unhandled stack overflow")):
                        report("exception")
                    detail = graphics_detail(recent)
                    if detail:
                        report(detail)
        except (OSError, ValueError):
            pass
        finally:
            self.finished.set()


def wait_for_program(process, installing):
    """Reap this program independently of Wine services sharing the pipe."""
    print("\ndiamond-windows: running", file=sys.stderr, flush=True)
    diagnostics = Diagnostics(process.stderr)
    try:
        code = process.wait()
    finally:
        lease = getattr(process, "diamond_package_fd", None)
        if isinstance(lease, int):
            os.close(lease)
    # Allow the drain thread to consume a final short error. A Wine helper
    # can hold stderr open, so never wait for EOF without a deadline.
    if code:
        diagnostics.finished.wait(0.1)
    output = diagnostics.tail
    reason = failure_reason(code, output) if code else "closed"
    print(f"\ndiamond-windows: {reason} {code}", file=sys.stderr, flush=True)
    if not diagnostics.finished.is_set():
        # A service can still be flushing stderr. Bound its drain time
        # independently of returning control to the user.
        timer = threading.Timer(10, diagnostics.finished.set)
        timer.daemon = True
        timer.start()
    return (windows_failure(code, output, installing) if code else
            "Installer closed" if installing else "Application closed")


def graphics_channel():
    value = os.environ.pop("DIAMOND_WINDOWS_GL_FD", None)
    if value is None:
        return None
    fd = int(value)
    if fd < 3 or not stat.S_ISFIFO(os.fstat(fd).st_mode):
        raise RuntimeError("Invalid Windows graphics channel")
    os.set_inheritable(fd, False)
    return os.fdopen(fd, "rb")


def finish_graphics(channel, env):
    # Called on the launch worker. The runner closes the pipe with no data
    # if either the EGL probe or the X11 presentation check failed.
    if channel is not None and not channel.closed:
        with channel:
            display = channel.read(32)
        if re.fullmatch(rb"egl[0-9]{1,3}", display):
            env.update(VGL_DISPLAY=display.decode("ascii"), DIAMOND_WINDOWS_EGL="1", DIAMOND_LIMA_GLX="1")


def uninstall(program, collection, removed, start):
    item, profile, helper = removal_target(program)
    relative = program.relative_to(item.root)
    generation = None
    extracted = item.root.parent == DEPLOYMENTS and deployment_selection(item.root, program) != program
    if extracted:
        detail = "Remove only this file. Keep the USB package, other programs and saves."
    elif (item.root.parent == DEPLOYMENTS and collection.button_watch is not None
            and os.environ.get("DIAMOND_WINDOWS_MANAGEMENT") == "1"):
        generation = (item.root / ".mixdbg-entry").lstat().st_ino
        detail = "Remove this package and all files created beside it. Keep the shared Windows C: drive."
    elif item.root.parent == DEPLOYMENTS:
        detail = "Keep the USB package and saves. Use Restore hidden apps to show it again."
    elif helper:
        detail = f"Run {helper.path.name} in this program's Wine profile to uninstall it."
    elif profile:
        detail = "No dedicated uninstaller found. Remove only this executable and keep other files and saves."
    else:
        detail = "Keep the original files on the SD card. Use Restore hidden apps to show it again."

    def remove():
        check_mount(WINDOWS_CARD, Path("/proc/self/mountinfo").read_text())
        if profile or extracted:
            item.unlink()
        else:
            removed.remove(item)

    def accept():
        if generation is not None:
            item.validate()
            collection.uninstall_package(item.root.name, generation)
        elif helper:
            item.validate()
            helper.validate()
            start(helper.path)
        else:
            collection.remove_program(remove)

    collection.confirm_removal(str(program), f"{item.root.name}/{relative}\n{detail}",
                               accept, installed=bool(profile) or extracted or generation is not None)

def main():
    if not os.access(WINDOWS_LAUNCHER, os.X_OK):
        raise RuntimeError("The Windows runtime is missing from this apps image.")
    entry = os.environ.pop("DIAMOND_LAUNCH_ENTRY", "")
    graphics = graphics_channel()
    env = configure()
    env.pop("DIAMOND_LAUNCHER_BUTTON_FD", None)
    env.pop("DIAMOND_LAUNCHER_CONTROL_FD", None)
    if entry:
        # A supervised guest never imports GTK, scans icons, or owns the
        # launcher's event loop. The existing mount and PE checks still run.
        print("diamond-windows: preparing", file=sys.stderr, flush=True)
        try:
            process = start_program(Path(entry), env, supervised=True, graphics=graphics)
        except (OSError, RuntimeError, ValueError) as error:
            print("diamond-windows: " + preparation_error(error)[0], file=sys.stderr, flush=True)
            return 1
        wait_for_program(process, entry.lower().endswith(".msi"))
        return process.returncode or 0
    # configure() already captured the environment for Wine.
    catalog_renderer()
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gio, Gtk

    from apk_starter.diamond_icons import windows_icon
    from apk_starter.diamond_tiles import Launcher, Tile

    app = Gtk.Application(application_id="org.diamond." + NAME,
                          flags=Gio.ApplicationFlags.NON_UNIQUE)

    def activate(application):
        window = Gtk.ApplicationWindow(application=application, default_width=760, default_height=480)
        window.set_title("Windows")
        removed = RemovedPrograms(WINDOWS_CARD / "removed.json")
        def scan(watch):
            return sorted((pair for pair in windows_catalog(watch) if not removed.contains(pair[0])),
                          key=lambda item: item[1].casefold())

        def show_catalog(entries, notice):
            tiles = []
            for path, text in entries or ():
                label, _, kind = text.partition("   ·   ")
                verb = "Install MSI" if kind == "Installer" else kind
                tiles.append(Tile(label, verb, str(path), lambda path=path: choose(path),
                                  load_icon=lambda path=path: windows_icon(path),
                                  uninstall=lambda path=path: uninstall(path, collection, removed, start),
                                  platform="installer" if kind == "Installer" else "windows"))
            bits = "32/64-bit" if BOX64 else "32-bit"
            count = len(tiles)
            collection.populate(tiles, count, notice, f" · {bits}")

        def start(program):
            def failed(error):
                reason, message = preparation_error(error)
                print(f"diamond-windows: {reason}", file=sys.stderr, flush=True)
                return message

            installer = program.suffix.lower() == ".msi"
            def spawn(item, progress):
                finish_graphics(graphics, env)
                return start_program(item, env, progress)

            collection.start(program, spawn, lambda process: wait_for_program(process, installer), failed)

        def choose(program):
            if program in removed.entries:
                try:
                    removal_target(program)
                    removed.restore(program)
                except (OSError, ValueError, RuntimeError) as error:
                    collection.message(str(error))
                    return
                collection.reload()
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

        stack = Gtk.Stack(hhomogeneous=False, vhomogeneous=False)
        collection = Launcher(window, stack, "Windows", WINDOWS_CARD / "tiles.json")
        window.set_child(stack)
        collection.discover(scan, show_catalog)

    app.connect("activate", activate)
    try:
        return app.run([sys.argv[0]])
    finally:
        if graphics is not None:
            graphics.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, OSError) as exc:
        print(f"Diamond Windows: {exc}", file=sys.stderr)
        sys.exit(1)
