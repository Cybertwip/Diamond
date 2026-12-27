#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build the native, USB-enabled flash command without elevating the build."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile

import host_usb
if os.name != "nt":
    import kernel_source

TARGETS = {"macos": "darwin", "windows": "windows", "linux": "linux"}
# The updater resolves its modules, debug transport and pinned public key
# relative to its own location, also in the Mac app's private support tree.
APP_UPDATE_SUPPORT = (
    "device/common/app_update.py",
    "device/common/ctw_components.py",
    "device/common/ctw_contents.py",
    "device/common/split_ctw.py",
    "device/j36-ultra/resources/update-public.pem",
    "tools/diamond-debug.py",
)
VIZIO_SKETCH = Path("firmware/vizio-m260va-mx/M260VA/M260VA.ino")
VIZIO_SPI_SKETCH = Path("firmware/vizio-m260va-mx/M260VASPI/M260VASPI.ino")
BOARD_SUPPORT = {
    "gsv1201s": ("flash.py",),
    "vizio-m260va-mx": ("flash.py", "vga.py", "vga_gui.py", "direct_spi.py", "stock.py", "lzhs.py", "tpv.py"),
    "joinet-j13": ("flash.py", "package.py", "recovery.py", "misc_volume.py",
                   "build-boot.py", "device.json", "kernel/stock.json"),
    "common": ("release_package.py", "flash_gui.py", "flash_panel.py", "flash-icon.svg"),
    "alcatel-9006w": ("apps_verity.py", "boot_image.py", "safe_output.py",
                      "device.json", "firehose/prog_firehose.mbn"),
}

REPO = Path(__file__).resolve().parents[2]


def child_environment(environment=None):
    """A Python subprocess does not inherit Make's jobserver descriptors."""
    result = dict(os.environ if environment is None else environment)
    for name in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAKEOVERRIDES", "CARGO_MAKEFLAGS"):
        result.pop(name, None)
    return result


def checked_directory(path, root):
    for part in path.relative_to(root).parts:
        root = root / part
        if root.is_symlink() or (root.exists() and not root.is_dir()):
            raise ValueError(f"host tool output is not a regular directory: {root}")


def require_libusb(pkg_config, environment):
    check = subprocess.run([*pkg_config, "--exists", "libusb-1.0"], env=environment,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if check.returncode:
        raise ValueError("libusb development files are missing. On macOS run brew install libusb pkg-config")


def build_board_support(repo, temporary, destination, *, required, mac_app=False):
    # Compile the freestanding ARM loader with the host toolchain in a fresh
    # directory, independent of both the cgo target and any built board image.
    loader = Path("device/j36-ultra/MVIIFlash.bin")
    output = temporary / "feed"
    command = ["bash", repo / "MVII/flash/build.sh", output]
    if not required:
        command.append("--if-available")
    available = required or shutil.which("bash") is not None
    if available:
        result = subprocess.run(command, cwd=repo, env=child_environment())
        if not required and result.returncode == 77:
            available = False
        else:
            result.check_returncode()
    support = temporary / "support"
    if available:
        source = output / loader.name
        if not stat.S_ISREG(source.lstat().st_mode) or not 0 < source.stat().st_size <= 16 << 20:
            raise ValueError("J36 loader build did not produce a valid MVIIFlash.bin")
        target = support / loader
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        target.with_suffix(".bin.sha256").write_bytes(f"{digest}  {loader.name}\n".encode("ascii"))
    else:
        if (destination / "support" / loader).exists():
            raise ValueError("Cannot refresh the bundled J36 loader. Install bash, clang, lld and llvm.")
        print("Skipping J36 loader. Install bash, clang, lld and llvm to build it.", file=sys.stderr)
    for folder, files in BOARD_SUPPORT.items():
        for name in files:
            relative = Path("device") / folder / name
            target = support / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(repo / relative, target)
    # Only the adapter sketches are portable. Never bundle TV backups.
    for sketch in (VIZIO_SKETCH, VIZIO_SPI_SKETCH):
        (support / sketch).parent.mkdir(parents=True)
        shutil.copyfile(repo / sketch, support / sketch)
    if mac_app:
        build_macos_app(repo, temporary, destination)


def publish_support(temporary, destination):
    support = temporary / "support"
    for source in support.rglob("*"):
        if source.is_file():
            target = destination / source.relative_to(temporary)
            checked_directory(target.parent, destination)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(source, target)


def build_macos_app(repo, temporary, destination):
    """Package the same native CLI, private copy of support files and USB library."""
    name = "Diamond Flash.app"
    target = destination / name
    identifier = "com.cybertwip.diamond.flash"
    if target.is_symlink() or target.exists():
        info = target / "Contents/Info.plist"
        if (target.is_symlink() or not info.is_file()
                or plistlib.loads(info.read_bytes()).get("CFBundleIdentifier") != identifier):
            raise ValueError(f"Refusing to replace an unrelated app at {target}")
    app = temporary / name
    contents = app / "Contents"
    resources = contents / "Resources"
    executable = contents / "MacOS/flash"
    executable.parent.mkdir(parents=True)
    shutil.copy(temporary / "flash", executable)
    launcher = executable.with_name("DiamondFlash")
    subprocess.run(["clang", "-fobjc-arc", "-framework", "AppKit", repo / "device/common/flash_macos.m",
                    "-o", launcher], check=True)
    shutil.copytree(temporary / "support", resources / "support")
    shutil.copyfile(repo / "device/common/flash-icon.icns", resources / "Diamond.icns")
    # Finder does not source the user's shell profile.
    path = os.pathsep.join([str(Path(sys.executable).parent), "/opt/homebrew/bin", "/usr/local/bin",
                            "/Library/Frameworks/Python.framework/Versions/Current/bin", "/usr/bin", "/bin", "/usr/sbin"])
    (contents / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleName": "Diamond Flash", "CFBundleDisplayName": "Diamond Flash",
        "CFBundleExecutable": launcher.name, "CFBundleIdentifier": identifier, "CFBundleIconFile": "Diamond.icns",
        "DiamondPython": sys.executable,
        "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "1.0", "CFBundleVersion": "1",
        "NSHighResolutionCapable": True, "LSEnvironment": {"PATH": path},
    }))
    links = subprocess.run(["otool", "-L", executable], check=True, text=True, capture_output=True).stdout
    for line in links.splitlines():
        lib = Path(line.strip().split(" (compatibility")[0])
        if not lib.is_absolute() or not lib.name.startswith("libusb-"):
            continue
        framework = contents / "Frameworks" / lib.name
        framework.parent.mkdir(exist_ok=True)
        shutil.copyfile(lib, framework)
        license_file = lib.parent.parent / "COPYING"
        if license_file.is_file():
            shutil.copyfile(license_file, resources / "libusb-COPYING.txt")
        subprocess.run(["install_name_tool", "-change", lib, "@executable_path/../Frameworks/" + lib.name,
                        executable], check=True)
        subprocess.run(["codesign", "--force", "--sign", "-", framework], check=True)
    subprocess.run(["codesign", "--force", "--sign", "-", executable], check=True)
    subprocess.run(["codesign", "--force", "--sign", "-", app], check=True)
    subprocess.run(["codesign", "--verify", "--strict", "--deep", app], check=True)
    old = temporary / "previous.app"
    if target.exists():
        os.replace(target, old)
    try:
        os.replace(app, target)
    except OSError:
        if old.exists():
            os.replace(old, target)
        raise
    print(f"macOS app ready: {target}", flush=True)


def prepare(repo=REPO, go="go", jobs=None, platform=None, *, standalone=False):
    """Build the launcher. Standalone tools also carry their own board inputs."""
    repo = Path(repo).resolve()
    destination = repo / "build/package/tools"
    if platform:
        destination /= platform
    checked_directory(destination, repo)
    windows = platform == "windows" or (not platform and os.name == "nt")
    output = destination / ("flash.exe" if windows else "flash")
    debug_name = "diamond-debug.py" if windows else "diamond-debug"
    for path in (output, destination / debug_name):
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f"existing host tool is not a regular file and was preserved: {path}")
    environment = child_environment()
    if jobs is not None:
        environment["GOMAXPROCS"] = str(jobs)
    go_path = shutil.which(go, path=environment.get("PATH"))
    if not go_path:
        raise ValueError("Go compiler is missing; install Go, then rerun the same make command")
    pkg_config = shlex.split(environment.get("PKG_CONFIG", "pkg-config"))
    if not pkg_config or not shutil.which(pkg_config[0], path=environment.get("PATH")):
        raise ValueError("pkg-config is missing; install pkg-config and libusb, then rerun the same make command")
    if not platform:
        require_libusb(pkg_config, environment)
    # A firmware build may export GOOS/GOARCH. Only PLATFORM selects a cross build.
    settings = subprocess.run([go_path, "env", "-json", "GOHOSTOS", "GOHOSTARCH"],
                              check=True, env=environment, capture_output=True, text=True)
    host = json.loads(settings.stdout)
    if host.get("GOHOSTOS") not in TARGETS.values() or not host.get("GOHOSTARCH"):
        raise ValueError("flash tools require a Linux, macOS or Windows Go compiler")
    target = TARGETS[platform] if platform else host["GOHOSTOS"]
    cross = target != host["GOHOSTOS"]
    if cross and target == "darwin":
        raise ValueError("PLATFORM=macos requires a Mac with the Apple SDK")
    environment.update(GOOS=target, GOARCH="amd64" if cross else host["GOHOSTARCH"],
                       CGO_ENABLED="1", GOFLAGS="")
    link_flags = "-s -w"
    # Both USB backends get libusb from pkg-config. Apple's newer linker
    # warns when cgo combines their identical library flags.
    if target == "darwin" and shutil.which("ld") and subprocess.run(
            ["ld", "-no_warn_duplicate_libraries", "-v"], env=environment,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        link_flags += " -extldflags=-Wl,-no_warn_duplicate_libraries"
    for name in ("GOARM", "GOARM64", "GOAMD64"):
        environment.pop(name, None)
    stage = repo / "build/stage/diamond"
    stage.mkdir(parents=True, exist_ok=True)
    with (kernel_source._lock(stage / "host-tools.lock") if os.name != "nt" else nullcontext()):
        extras = host_usb.prepare(stage / "host-usb", target, environment,
                                  jobs or os.cpu_count() or 1) if cross else ()
        if platform:
            require_libusb(pkg_config, environment)
        destination.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".flash-build-", dir=stage) as temporary:
            temporary = Path(temporary)
            command = [go_path, "build", "-buildvcs=false", "-trimpath", "-tags", "libusb", "-ldflags=" + link_flags,
                       "-o", str(temporary / output.name), "./cmd/mvii-flash"]
            print(f"Preparing {target}/{environment['GOARCH']} Diamond flash tool.", flush=True)
            subprocess.run(command, cwd=repo / "tools", env=environment, check=True)
            binary = temporary / output.name
            if not stat.S_ISREG(binary.lstat().st_mode) or binary.stat().st_size == 0:
                raise ValueError("Go did not produce a regular, nonempty flash executable")
            binary.chmod(0o755)
            helper = temporary / debug_name
            shutil.copyfile(repo / "tools/diamond-debug.py", helper)
            helper.chmod(0o755)
            for relative in APP_UPDATE_SUPPORT:
                target_path = temporary / "support" / relative
                target_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(repo / relative, target_path)
            if platform or standalone:
                build_board_support(repo, temporary, destination, required=bool(platform), mac_app=target == "darwin")
            publish_support(temporary, destination)
            for source in extras:
                name = source.name if source.suffix == ".dll" else "libusb-COPYING.txt"
                shutil.copyfile(source, temporary / name)
                os.replace(temporary / name, destination / name)
            os.replace(binary, output)
            os.replace(helper, destination / debug_name)
    print(f"Host tools ready: {output}", flush=True)
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--go", default=os.environ.get("GO", "go"))
    parser.add_argument("--platform", choices=TARGETS)
    args = parser.parse_args(argv)
    try:
        prepare(go=args.go, platform=args.platform, standalone=True)
        return 0
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f"Host tool preparation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
