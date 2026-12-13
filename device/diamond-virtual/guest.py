# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Linux inputs shared by the virtual board and the Samsung bring-up ramdisk."""
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import runpy
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STAGE = ROOT / "build/stage/emulator"
PIXI = HERE.parent / "alcatel-9006w"
sys.path.insert(0, str(PIXI))
CPIO = runpy.run_path(str(PIXI / "build-initramfs.py"))
UI = runpy.run_path(str(PIXI / "build-diamond-ui.py"))
ARCH = {32: "arm", 64: "arm64"}
RUST = {"arm": UI["TARGET"], "arm64": "aarch64-unknown-linux-musl"}
PACKAGES = json.loads((HERE / "debian.json").read_text())
# Dependency order for the two pinned Debian kernel configs. Use virtio-mmio
# throughout, including the display, so PCI discovery isn't a boot prerequisite.
MODULES = """virtio_mmio virtio_rng virtio_blk failover net_failover virtio_net evdev
virtio_input drm drm_kms_helper drm_shmem_helper virtio_dma_buf virtio_gpu
crc32c_generic crc16 mbcache jbd2 ext4 fat nls_cp437 nls_iso8859_1 vfat loop uinput""".split()


def sha256(path):
    with path.open("rb") as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
        return h.hexdigest()


def get_package(record):
    cache = STAGE / "downloads"
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / Path(record["path"]).name
    if path.is_file() and sha256(path) == record["sha256"]:
        return path
    print("Fetching", path.name, flush=True)
    for url in ("https://deb.debian.org/debian/" + record["path"],
                "https://snapshot.debian.org/file/" + record["snapshot"]):
        try:
            with tempfile.TemporaryDirectory(dir=cache) as tmp:
                part = Path(tmp) / path.name
                with urllib.request.urlopen(url, timeout=90) as src, part.open("wb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
                if sha256(part) != record["sha256"]:
                    raise ValueError("SHA-256 mismatch for " + path.name)
                os.replace(part, path)
                return path
        except urllib.error.HTTPError as exc:
            if exc.code not in (404, 410):
                raise
    raise ValueError("Missing pinned Debian package " + path.name)


def debian(arch, name):
    # Never extract arbitrary paths from a package. Cache just the selected
    # kernel, modules and static utility, tied to the verified source digest.
    record = PACKAGES[arch][name]
    wanted = ["busybox"] if name == "busybox" else ["vmlinuz", *MODULES]
    cache = STAGE / arch / record["sha256"]
    receipt = cache / "files.json"
    if receipt.exists():
        hashes = json.loads(receipt.read_text())
        if all((cache / k).is_file() and sha256(cache / k) == hashes.get(k) for k in wanted):
            return {k: (cache / k).read_bytes() for k in wanted}
    archive = get_package(record)
    raw = subprocess.check_output(["ar", "-p", str(archive), "data.tar.xz"])
    values = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r|xz", bufsize=1024 * 1024) as tar:
        for f in tar:
            if not f.isfile():
                continue
            path = PurePosixPath(f.name)
            if str(path) == "bin/busybox":
                key = "busybox"
            elif str(path).startswith("boot/vmlinuz-"):
                key = "vmlinuz"
            elif path.suffix == ".ko":
                key = path.stem.replace("-", "_")
            else:
                continue
            if key in wanted:
                if key in values:
                    raise ValueError("Ambiguous kernel input: " + key)
                values[key] = tar.extractfile(f).read()
    missing = set(wanted).difference(values)
    if missing:
        raise ValueError("Missing kernel inputs: " + ", ".join(sorted(missing)))
    cache.mkdir(parents=True, exist_ok=True)
    for k, v in values.items():
        (cache / k).write_bytes(v)
    receipt.write_text(json.dumps({k: hashlib.sha256(v).hexdigest() for k, v in values.items()}))
    return values


def dashboard(arch, feature):
    stage = STAGE / "ui"
    stage.mkdir(parents=True, exist_ok=True)
    cargo, rustc = UI["prepare_toolchain"](stage, include_arm64=True)
    crate = HERE.parent / "j36-ultra/rust"
    env = dict(os.environ, RUSTC=str(rustc), CARGO_HOME=str(stage / "cargo-home"),
               CARGO_TARGET_DIR=str(stage / "target"),
               CARGO_TARGET_ARMV7_UNKNOWN_LINUX_MUSLEABIHF_LINKER="rust-lld",
               CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_LINKER="rust-lld",
               PATH=str(rustc.parent) + os.pathsep + os.environ.get("PATH", ""),
               CARGO_ENCODED_RUSTFLAGS="-C\x1flink-self-contained=yes\x1f-C\x1ftarget-feature=+crt-static")
    subprocess.run([cargo, "build", "--manifest-path", crate / "Cargo.toml", "--locked", "--release",
                    "--target", RUST[arch], "--features", feature, "--bin", "dashboard"],
                   check=True, env=env, cwd=ROOT)
    return (stage / "target" / RUST[arch] / "release/dashboard").read_bytes()


def ramdisk(arch, feature, init, extra):
    entries = {}
    def add(path, data, mode=stat.S_IFREG | 0o644):
        for parent in reversed(PurePosixPath(path).parents):
            if parent != PurePosixPath("."):
                entries.setdefault(str(parent), (b"", stat.S_IFDIR | 0o755))
        entries[path] = data, mode

    for directory in ("dev", "proc", "sys", "run", "tmp", "etc", "sbin", "storage"):
        add(directory, b"", stat.S_IFDIR | 0o755)
    for path, data in [("bin/busybox", debian(arch, "busybox")["busybox"]),
                       ("opt/diamond/bin/dashboard", dashboard(arch, feature))]:
        if CPIO["require_static_arm"](data, path) != arch:
            raise ValueError(f"{path} has the wrong architecture for {arch}")
        add(path, data, stat.S_IFREG | 0o755)
    add("bin/sh", b"busybox", stat.S_IFLNK | 0o777)
    add("init", init.read_bytes(), stat.S_IFREG | 0o755)
    add("etc/diamond-arch", (arch + "\n").encode())
    for license_file in CPIO["FONT_LICENSES"]:
        add("usr/share/licenses/" + license_file.name, license_file.read_bytes())
    for path, data in extra.items():
        if isinstance(data, Path):
            add(path, data.read_bytes(), stat.S_IFREG | 0o755)
        else:
            add(path, data)
    return CPIO["pack_initramfs"]([(p, *entries[p]) for p in sorted(entries)])


def publish(directory, files, info):
    directory.mkdir(parents=True, exist_ok=True)
    hashes = {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}
    manifest = json.dumps(dict(info, sha256=hashes), indent=2, sort_keys=True) + "\n"
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        for name, data in {**files, "manifest.json": manifest.encode()}.items():
            path = Path(tmp) / name
            path.write_bytes(data)
            os.replace(path, directory / name)
    print("Built", directory.relative_to(ROOT), flush=True)
