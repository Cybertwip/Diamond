#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build the native Diamond Stream bridges using one Cargo job pool."""
import argparse
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STAGE = ROOT / "build/stage/stream"
CARGO = STAGE / "cargo"
PACKAGES = ROOT / "build/package/stream"
MAC = ("x86_64-apple-darwin", "aarch64-apple-darwin")
LINUX = "x86_64-unknown-linux-gnu"
WINDOWS = "x86_64-pc-windows-gnu"


def copy(source, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Replace the inode instead of truncating a program that may still be open.
    with tempfile.TemporaryDirectory(dir=STAGE) as scratch:
        staged = Path(scratch) / dest.name
        shutil.copyfile(source, staged)
        staged.chmod(0o644)
        os.replace(staged, dest)


def bundle(platform, targets):
    dest = PACKAGES / platform
    dest.mkdir(parents=True, exist_ok=True)
    copy(HERE / "README.md", dest / "README.md")
    binary = "diamond-stream.exe" if platform == "windows" else "diamond-stream"
    inputs = [CARGO / triple / "release" / binary for triple in targets]
    for executable in inputs:
        data = executable.read_bytes()
        if any(label in data for label in (b"Show test pattern", b"--test-pattern",
                                           b"Missing color bars", b"Diamond Stream display test")):
            raise ValueError(f"Refusing to package a display test binary: {executable}")
    if platform == "macos":
        app = dest / "Diamond Stream.app"
        contents = app / "Contents"
        output = contents / "MacOS" / binary
        output.parent.mkdir(parents=True, exist_ok=True)
        if len(inputs) == 2:
            with tempfile.TemporaryDirectory(dir=STAGE) as scratch:
                staged = Path(scratch) / binary
                subprocess.run(["lipo", "-create", *inputs, "-output", staged], check=True)
                os.replace(staged, output)
        else:
            copy(inputs[0], output)
        output.chmod(0o755)
        copy(HERE / "assets/diamond.icns", contents / "Resources/Diamond.icns")
        version = re.search(r'^version = "(.*?)"', (HERE / "Cargo.toml").read_text(), re.M)[1]
        info = dict(CFBundleName="Diamond Stream", CFBundleDisplayName="Diamond Stream",
                    CFBundleIdentifier="com.cybertwip.diamond.stream", CFBundleExecutable=binary,
                    CFBundleIconFile="Diamond.icns", CFBundlePackageType="APPL",
                    CFBundleShortVersionString=version, CFBundleVersion=version,
                    NSHighResolutionCapable=True, LSMinimumSystemVersion="11.0",
                    NSLocalNetworkUsageDescription="Find and stream from your paired Diamond handheld over Wi-Fi.")
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        subprocess.run(["codesign", "--force", "--sign", "-", "--timestamp=none", app], check=True)
        subprocess.run(["codesign", "--verify", "--strict", app], check=True)
    else:
        copy(inputs[0], dest / binary)
        (dest / binary).chmod(0o755)
        if platform == "linux":
            copy(HERE / "diamond-stream.desktop", dest / "diamond-stream.desktop")
            for size in (32, 128, 256, 512):
                copy(HERE / f"assets/diamond-{size}.png",
                     dest / f"icons/hicolor/{size}x{size}/apps/diamond-stream.png")
            copy(HERE / "assets/diamond-stream.svg", dest / "icons/hicolor/scalable/apps/diamond-stream.svg")
    print(f"Diamond Stream  {dest.relative_to(ROOT)}  ({', '.join(targets)})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=("linux", "macos", "windows", "android"))
    parser.add_argument("--test", action="store_true")
    parser.add_argument("--display-test", action="store_true")
    args = parser.parse_args()
    if args.platform == "android":
        if args.display_test:
            parser.error("The display test requires a desktop window")
        subprocess.run([sys.executable, "-B", HERE / "android/package.py",
                        *(["--test"] if args.test else [])], check=True)
        return
    env = dict(os.environ, CARGO_TARGET_DIR=str(CARGO))
    flags = env.pop("MAKEFLAGS", "")
    env.pop("MFLAGS", None)
    host = next(line.split()[1] for line in subprocess.check_output(
        ["rustc", "-vV"], text=True, env=env).splitlines() if line.startswith("host:"))
    match = re.search(r"(?:^|\s)(?:-j\s*|--jobs=)([0-9]+)", flags)
    jobs = env.get("CARGO_BUILD_JOBS") or (match[1] if match else str(min(os.cpu_count() or 1, 16)))
    command = "run" if args.display_test else "test" if args.test else "build"
    cargo = ["cargo", command, "--release", "--locked", "--no-default-features",
             "--jobs", jobs, "--manifest-path", str(HERE / "Cargo.toml")]
    STAGE.mkdir(parents=True, exist_ok=True)
    if args.display_test:
        subprocess.run([*cargo, "--target", host, "--features", "display-test", "--", STAGE / "screens"],
                       cwd=HERE, env=env, check=True)
        return
    if args.test:
        # These frames come from the actual J36 capture code with a padded framebuffer.
        if os.name == "posix":
            fixture = STAGE / "test-encoder"
            subprocess.run([env.get("CC", "cc"), "-O2", "-Idevice/common/usb-video",
                            "device/gsv1201s/test_stream.c", "device/common/usb-video/receive.c",
                            "-o", fixture], cwd=ROOT, check=True)
            with (STAGE / "panel.dvf").open("wb") as out:
                subprocess.run([fixture], cwd=STAGE, stdout=out, check=True)
            env["DIAMOND_STREAM_FIXTURE"] = str(STAGE / "panel.dvf")
            env["DIAMOND_STREAM_ENCODER"] = str(fixture)
        subprocess.run([*cargo, "--target", host], cwd=HERE, env=env, check=True)
        return
    if sys.platform == "darwin":
        defaults = ("macos", "linux", "windows")
    elif sys.platform == "win32":
        defaults = ("windows",)
    else:
        defaults = ("linux", "windows") if shutil.which("x86_64-w64-mingw32-gcc") else ("linux",)
    platforms = [args.platform] if args.platform else defaults
    targets = {}
    if "macos" in platforms:
        if sys.platform != "darwin":
            parser.error("The macOS bundle requires Xcode on macOS")
        installed = subprocess.check_output(["rustc", "--print", "sysroot"], text=True, env=env).strip()
        universal = all((Path(installed) / "lib/rustlib" / triple / "lib").is_dir() for triple in MAC)
        targets["macos"] = MAC if universal else (host,)
    if "linux" in platforms:
        targets["linux"] = (host if sys.platform.startswith("linux") else LINUX,)
    if "windows" in platforms:
        targets["windows"] = (host if os.name == "nt" else WINDOWS,)
    for triples in targets.values():
        for triple in triples:
            if triple != host and triple in (LINUX, WINDOWS):
                prefix = "x86_64-linux-gnu" if triple == LINUX else "x86_64-w64-mingw32"
                name = triple.replace("-", "_")
                cc = env.setdefault(f"CC_{name}", prefix + "-gcc")
                env.setdefault(f"AR_{name}", prefix + "-ar")
                env.setdefault(f"CARGO_TARGET_{name.upper()}_LINKER", cc)
                if not shutil.which(cc):
                    parser.error(f"Install {cc} for {triple}, or select a native build with PLATFORM")
            cargo.extend(["--target", triple])
    subprocess.run(cargo, cwd=HERE, env=env, check=True)
    for platform, triples in targets.items():
        bundle(platform, triples)


if __name__ == "__main__":
    main()
