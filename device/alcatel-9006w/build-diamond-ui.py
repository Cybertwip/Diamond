#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build Diamond's tablet dashboard as a static ARM32 Linux executable.

No J36 bootloader, init, storage service, GPU stack or app image is built here.
The optional bootstrap installs SHA-pinned official Rust components inside the
chosen stage; it does not modify shell profiles or a user's Rust installation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request

from safe_output import check_output_paths, write_atomic

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
VERSION = "1.85.1"
DATE = "2025-03-18"
TARGET = "armv7-unknown-linux-musleabihf"
FEATURE = "alcatel-9006w"
TABLETS = {FEATURE: "Alcatel", "joinet-j13": "Joinet J13"}
# The Rust entry point ships, logs and exposes this marker. Do not mirror its
# value here: a successful build would then be rejected after a UI revision bump.
UI_REVISION_DECLARATION = re.compile(
    r'^[ 	]*const[ 	]+UI_REVISION[ 	]*:[ 	]*&str[ 	]*=[ 	]*"'
    r'([A-Za-z0-9][A-Za-z0-9._-]{0,63})"[ 	]*;[ 	]*$',
    re.MULTILINE,
)
MAX_BINARY = 32 * 1024 * 1024
MAX_ARCHIVE = 256 * 1024 * 1024
# From https://static.rust-lang.org/dist/channel-rust-1.85.1.toml
# Manifest SHA256: 1e7dae690cd12e27405a97e64704917489a27c650201bf47780a936055d67909
HOST_HASHES = {
    "x86_64-unknown-linux-gnu": (
        "92a5c532b9e87912190128704e0d65825912e3b08a6ee9203c4068d6d1df62c4",
        "7373132c13e394755d15f01bda4374af59b4daef01b12a83cb3df3f3be38e289",
        "0aaeffba85359503f874315cd08e0ae8490275d14b41470d36d4fa57fd085916"),
    "aarch64-unknown-linux-gnu": (
        "43442726ae9549bdff87984322dd0cc48207584ece41e4b042f64f919bbe96b4",
        "87063b4fae710c282e778dfe80effb77ca4bc6c0b94080e7b6b635a13f111ebf",
        "760fa132058ed45a67d0cd7d04638fde86fd26adc563dff1a3e6d97d300446ff"),
    "x86_64-apple-darwin": (
        "d65d59e3687fd92d16bd69c92d4b5a2639ccafacba887d9bc0da1dea56b56018",
        "70e4b8db358b35cfda0090010352f71485116ea2997e785037622f84d4121efb",
        "30d3324771063f7923ad5fe0695a09d5097d07234415a84019fe91fca912cf23"),
    "aarch64-apple-darwin": (
        "93a6fd55cf1a88bb50e133c5bdb629197b80ad0ccab128ce3a84902992786b4c",
        "21edfaa6d97dd5eca08c50d2520d1a821e917be98d3515cbf00ddafd9001b634",
        "a066d9b033f5fc74283ca86e38da8178c201e86b17113e184383904573734a67"),
}
ARM_STD_HASH = "cbbfb908af816a089bddf626223b431c3581aff42f48d71289f616056b70719c"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def host_triple() -> str:
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(platform.machine().lower(), platform.machine().lower())
    suffix = {"Linux": "unknown-linux-gnu", "Darwin": "apple-darwin"}.get(platform.system())
    host = f"{machine}-{suffix}"
    if host not in HOST_HASHES:
        raise ValueError("Rust bootstrap supports Linux/macOS on x86_64 or arm64; supply an explicit compatible Cargo/Rust compiler")
    return host


def components(host: str, *, include_arm64: bool = False) -> list[dict]:
    result = []
    targets = [(TARGET, ARM_STD_HASH)]
    if include_arm64:
        targets.append(("aarch64-unknown-linux-musl",
                        "6c43b9165de9fd3b92ca371fd09cf725846557e2a8881b7b2557f674fa5e08ae"))
    for package, target, digest in [
        *[(name, host, digest) for name, digest in zip(("rustc", "cargo", "rust-std"), HOST_HASHES[host])],
        *[("rust-std", target, digest) for target, digest in targets],
    ]:
        filename = f"{package}-{VERSION}-{target}.tar.xz"
        result.append({"filename": filename, "sha256": digest,
                       "url": f"https://static.rust-lang.org/dist/{DATE}/{filename}"})
    return result


def download_component(record: dict, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / record["filename"]
    if output.is_file() and sha256(output) == record["sha256"]:
        return output
    # A failed/truncated download never replaces the verified cache entry.
    temporary = None
    try:
        print(f"Fetching official Rust {record['filename']}", flush=True)
        deadline = time.monotonic() + 600
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".download-", delete=False) as destination:
            temporary = Path(destination.name)
            digest = hashlib.sha256()
            size = 0
            with urllib.request.urlopen(record["url"], timeout=30) as source:
                while chunk := source.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_ARCHIVE or time.monotonic() > deadline:
                        raise ValueError("Rust component exceeds the download size/time limit")
                    digest.update(chunk)
                    destination.write(chunk)
            if digest.hexdigest() != record["sha256"]:
                raise ValueError(f"SHA256 mismatch for {record['filename']}; nothing was installed")
        os.replace(temporary, output)
        return output
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def extract_component(archive: Path, directory: Path) -> Path:
    expected = archive.name.removesuffix(".tar.xz")
    with tarfile.open(archive, "r:xz") as source:
        members = source.getmembers()
        expanded = 0
        for member in members:
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts or not name.parts or name.parts[0] != expected:
                raise ValueError("Rust component contains a path outside its package")
            if not (member.isfile() or member.isdir() or member.issym() or member.islnk()):
                raise ValueError("Rust component contains an unsupported archive entry")
            if member.issym() or member.islnk():
                target = name.parent / member.linkname if member.issym() else PurePosixPath(member.linkname)
                # Official archives do not need escaping links, including '..'.
                if target.is_absolute() or ".." in target.parts or not target.parts or target.parts[0] != expected:
                    raise ValueError("Rust component contains an escaping link")
            expanded += max(0, member.size)
            if expanded > 2 * 1024 * 1024 * 1024 or len(members) > 100000:
                raise ValueError("Rust component exceeds extraction limits")
        source.extractall(directory, members=members)
    return directory / expected


def prepare_toolchain(stage: Path, *, include_arm64: bool = False) -> tuple[Path, Path]:
    """Install verified components in stage, returning (cargo, rustc)."""
    host = host_triple()
    records = components(host, include_arm64=include_arm64)
    base = stage / "toolchain"
    base.mkdir(parents=True, exist_ok=True)
    prefix = base / f"rust-{VERSION}-{host}"
    receipt = {"version": VERSION, "host": host, "components": records}
    marker = prefix / "diamond-toolchain.json"
    if prefix.exists():
        try:
            previous = json.loads(marker.read_text())
        except (OSError, ValueError) as exc:
            raise ValueError(f"unrecognized/incomplete toolchain directory preserved: {prefix}") from exc
        if previous != receipt:
            raise ValueError(f"toolchain receipt mismatch; existing directory preserved: {prefix}")
    else:
        with tempfile.TemporaryDirectory(prefix=".rust-install-", dir=base) as temporary:
            unpack = Path(temporary) / "unpack"
            install = Path(temporary) / "install"
            unpack.mkdir()
            for record in records:
                archive = download_component(record, stage / "downloads")
                component = extract_component(archive, unpack)
                subprocess.run(["sh", str(component / "install.sh"), f"--prefix={install}",
                                "--disable-ldconfig"], check=True, timeout=180)
                shutil.rmtree(component)
            (install / marker.name).write_text(json.dumps(receipt, indent=2) + "\n")
            os.rename(install, prefix)
    return prefix / "bin/cargo", prefix / "bin/rustc"


def input_files(feature: str = FEATURE) -> list[Path]:
    crate = ROOT / "device/j36-ultra/rust"
    board = HERE / "diamond-ui"
    if not (board / "ui.rs").is_file():
        raise ValueError("Alcatel Diamond UI source is missing: diamond-ui/ui.rs")
    files = [ROOT / "device/vault/dashboard.rs", crate / "Cargo.toml", crate / "Cargo.lock", Path(__file__).resolve()]
    files += sorted((crate / "src").rglob("*.rs"))
    files += sorted((crate / "src").rglob("*.tsv"))
    files += sorted(board.rglob("*.rs"))
    if feature == "joinet-j13":
        files.append(ROOT / "device/joinet-j13/tablet.rs")
    files += [ROOT / "device/j36-ultra/assets/ui" / name for name in
              ("font.a8", "localized-glyphs.bin", "language-flags.rgba", "firefox-relief.rgba", "alice-icon.rgba", "neogeo-icon.rgba")]
    # Shared splash modules may embed this file even though the Alcatel entry
    # point uses its own framebuffer path. Keep every compiler input bound.
    files += [ROOT / "device/common/splash" / name for name in
              ("j36-microsoft.bin", "j36_microsoft.rs")]
    for path in files:
        if not path.is_file():
            raise ValueError(f"missing dashboard source input: {path}")
    return sorted(set(files))


def dashboard_ui_revision(source: Path) -> str:
    """Read the canonical runtime UI marker or fail before invoking Cargo."""
    matches = UI_REVISION_DECLARATION.findall(source.read_text(encoding="utf-8"))
    if len(matches) != 1:
        raise ValueError(f"expected one literal UI_REVISION declaration in {source}")
    return matches[0]


def source_receipt(files: list[Path]) -> tuple[str, list[dict]]:
    records = [{"path": path.relative_to(ROOT).as_posix(), "sha256": sha256(path)} for path in files]
    encoded = json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest(), records


def preflight_paths(output: Path, stage: Path, sources: list[Path]) -> None:
    metadata = Path(str(output) + ".json")
    # Source trees and measured device inputs are never output/cache locations.
    protected = [ROOT / "device", ROOT / "apps", ROOT / "tools", ROOT / "firmware"]
    artifacts = [output, metadata, stage / "cargo-target" / TARGET / "release/dashboard",
                 stage / "cargo-target" / ".diamond-dashboard-source.sha256"]
    check_output_paths(artifacts, sources + protected)
    for path in [stage, stage / "cargo-target", stage / "cargo-home", stage / "downloads", stage / "toolchain", *artifacts]:
        resolved = path.resolve()
        for source in protected:
            if resolved == source.resolve() or source.resolve() in resolved.parents:
                raise ValueError(f"build output/stage is inside protected source or firmware input: {path}")
    if stage.resolve() == ROOT.resolve() or stage.resolve() in ROOT.resolve().parents:
        raise ValueError("stage must be a separate build directory, not the source root or its ancestor")


def validate_dashboard_elf(data: bytes) -> dict:
    if not 84 <= len(data) <= MAX_BINARY or data[:7] != b"\x7fELF\x01\x01\x01":
        raise ValueError("dashboard must be a bounded little-endian ELF32 executable")
    kind, machine, version = struct.unpack_from("<HHI", data, 16)
    entry, phoff = struct.unpack_from("<II", data, 24)
    flags = struct.unpack_from("<I", data, 36)[0]
    header_size, phsize, count = struct.unpack_from("<HHH", data, 40)
    if kind != 2 or machine != 40 or version != 1 or header_size != 52 or flags & 0xff000000 != 0x05000000 or flags & 0x600 != 0x400:
        raise ValueError("dashboard must be a static ARM EABI5 hard-float executable")
    if phsize != 32 or not 1 <= count <= 128 or phoff < 52 or phoff + count * phsize > len(data):
        raise ValueError("dashboard has an invalid ELF program-header table")
    executable = False
    for index in range(count):
        kind, offset, address, _, size, memory, permissions, _ = struct.unpack_from("<8I", data, phoff + index * phsize)
        if kind in (2, 3):
            raise ValueError("dashboard contains a dynamic loader or dynamic-linking segment")
        if offset + size > len(data) or (kind == 1 and (size > memory or address + memory > 1 << 32)):
            raise ValueError("dashboard ELF segment exceeds its file or address bounds")
        if kind == 1 and permissions & 1 and address <= entry & ~1 < address + size:
            executable = True
    if not executable:
        raise ValueError("dashboard entry point is outside executable load segments")
    return {"class": "ELF32", "machine": "ARM", "abi": "EABI5 hard-float", "type": "EXEC", "static": True}


def executable(value: str | Path | None, name: str) -> Path:
    candidate = str(value) if value else name
    found = shutil.which(candidate)
    if not found:
        raise ValueError(f"{name} is unavailable; use --prepare-toolchain for the isolated pinned Rust installation")
    # Keep a rustup proxy's filename; resolving its cargo symlink changes argv[0].
    return Path(found).absolute()


def build_ui(output: Path, stage: Path, *, cargo: str | Path | None = None,
             rustc: str | Path | None = None, prepare_toolchain: bool = False,
             feature: str = FEATURE) -> dict:
    """Build, validate, and atomically publish the dashboard plus output.json."""
    output, stage = Path(output).absolute(), Path(stage).absolute()
    if feature not in TABLETS:
        raise ValueError("unknown touchscreen board")
    sources = input_files(feature)
    preflight_paths(output, stage, sources)
    before_hash, source_files = source_receipt(sources)
    ui_revision = dashboard_ui_revision(HERE / "diamond-ui" / "ui.rs")
    stage.mkdir(parents=True, exist_ok=True)
    if prepare_toolchain and cargo is None and rustc is None:
        cargo_path, rustc_path = globals()["prepare_toolchain"](stage)
    else:
        cargo_path = executable(cargo or os.environ.get("CARGO"), "cargo")
        sibling = cargo_path.parent / "rustc"
        rustc_path = executable(rustc or os.environ.get("RUSTC") or (sibling if sibling.is_file() else None), "rustc")
    env = os.environ.copy()
    env.update({"RUSTC": str(rustc_path), "RUSTUP_TOOLCHAIN": VERSION,
                "CARGO_HOME": str(stage / "cargo-home"), "CARGO_TARGET_DIR": str(stage / "cargo-target"),
                "CARGO_TARGET_ARMV7_UNKNOWN_LINUX_MUSLEABIHF_LINKER": "rust-lld",
                "CARGO_ENCODED_RUSTFLAGS": "-C\x1flink-self-contained=yes\x1f-C\x1ftarget-feature=+crt-static",
                "PATH": str(rustc_path.parent) + os.pathsep + env.get("PATH", "")})
    for name in ("RUSTFLAGS", "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER"):
        env.pop(name, None)
    versions = {}
    for name, path in (("cargo", cargo_path), ("rustc", rustc_path)):
        result = subprocess.run([str(path), "--version"], env=env, check=True, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        version = result.stdout.strip()
        if not version.startswith(f"{name} {VERSION} "):
            raise ValueError(f"expected {name} {VERSION}, found {version!r}; use --prepare-toolchain")
        versions[name] = version
    crate = ROOT / "device/j36-ultra/rust"
    # The dashboard now depends on external crates. Warm the exact isolated
    # Cargo cache from the lockfile, keeping cache hits and compilation offline.
    fetch = [str(cargo_path), "fetch", "--manifest-path", str(crate / "Cargo.toml"),
             "--locked", "--target", TARGET]
    cached = subprocess.run(fetch + ["--offline"], env=env, cwd=ROOT, timeout=1200,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if cached.returncode != 0:
        print("Dashboard Cargo dependencies missing from cache; fetching locked crates.", flush=True)
        subprocess.run(fetch, env=env, cwd=ROOT, check=True, timeout=1200)
    # Source snapshots are extracted into new Multipass run directories but
    # share this Cargo target cache. Their mtimes can predate cached dep-info.
    # Invalidate only our package (including its shared library) on content
    # changes; keep the downloaded and compiled third-party dependencies.
    stamp = stage / "cargo-target" / ".diamond-dashboard-source.sha256"
    try:
        cached_source = stamp.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        cached_source = None
    if cached_source != before_hash:
        preflight_paths(output, stage, sources)
        stamp.unlink(missing_ok=True)
        print("Dashboard source receipt changed; rebuilding diamond-j36 package.", flush=True)
        subprocess.run([str(cargo_path), "clean", "--manifest-path", str(crate / "Cargo.toml"),
                        "--package", "diamond-j36", "--target", TARGET, "--release",
                        "--locked", "--offline"], env=env, cwd=ROOT, check=True, timeout=1200)
    command = [str(cargo_path), "build", "--manifest-path", str(crate / "Cargo.toml"),
               "--locked", "--offline", "--release", "--target", TARGET,
               "--features", feature, "--bin", "dashboard"]
    subprocess.run(command, env=env, cwd=ROOT, check=True, timeout=1200)
    artifact = stage / "cargo-target" / TARGET / "release/dashboard"
    if artifact.stat().st_size > MAX_BINARY:
        raise ValueError("dashboard exceeds the 32 MiB inspection limit")
    data = artifact.read_bytes()
    elf = validate_dashboard_elf(data)
    if ui_revision.encode("ascii") not in data:
        raise ValueError(f"compiled dashboard lacks current UI revision {ui_revision!r}; refusing stale output")
    if feature == "joinet-j13" and b"Joinet J13" not in data:
        raise ValueError("dashboard lacks the Joinet J13 board marker")
    if source_receipt(sources)[0] != before_hash or input_files(feature) != sources:
        raise ValueError("dashboard sources changed during compilation; rerun the build")
    preflight_paths(output, stage, sources)
    schema = "diamond.j13-ui-build.v1" if feature == "joinet-j13" else "diamond.alcatel-ui-build.v1"
    report = {"schema": schema, "target": TARGET, "feature": feature,
              "profile": "release", "ui_revision": ui_revision, "toolchain": versions, "source_sha256": before_hash,
              "source_files": source_files, "sha256": hashlib.sha256(data).hexdigest(),
              "size_bytes": len(data), "static_elf": elf, "hardware_tested": False,
              "runtime": f"{TABLETS[feature]} CPU framebuffer and evdev entry point"}
    write_atomic(output, data)
    output.chmod(0o755)
    write_atomic(Path(str(output) + ".json"), (json.dumps(report, indent=2) + "\n").encode())
    # Commit the cache receipt only after ELF, revision and source checks pass.
    write_atomic(stamp, (before_hash + "\n").encode("ascii"))
    print(f"Built static {TABLETS[feature]} Diamond dashboard: {output} ({len(data)} bytes, SHA256 {report['sha256']})")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="dashboard executable destination; metadata uses the .json suffix")
    parser.add_argument("--stage", type=Path, required=True, help="isolated build/cache directory")
    parser.add_argument("--board", choices=tuple(TABLETS), default=FEATURE)
    parser.add_argument("--cargo", help="explicit Cargo executable, version 1.85.1")
    parser.add_argument("--rustc", help="explicit Rust compiler, version 1.85.1")
    parser.add_argument("--prepare-toolchain", action="store_true", help="fetch SHA-pinned official Rust components when no explicit compiler paths are given")
    args = parser.parse_args(argv)
    try:
        build_ui(args.output, args.stage, cargo=args.cargo, rustc=args.rustc,
                 prepare_toolchain=args.prepare_toolchain, feature=args.board)
    except (ValueError, OSError, subprocess.SubprocessError, tarfile.TarError) as exc:
        print(f"build-diamond-ui: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
