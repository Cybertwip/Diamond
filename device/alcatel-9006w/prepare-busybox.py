#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Prepare a static BusyBox for the Alcatel diagnostic ramdisk, without executing it.

By default the architecture is read from ALCATEL_INPUT_DIR/stock-boot.img,
using firmware/alcatel-9006w when that environment variable is unset.
ARM32 uses a pinned official BusyBox download. For ARM64, or a newer local build,
pass --source /path/to/static/busybox. Existing different outputs are preserved.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from boot_image import parse_stock
from safe_output import check_output_paths

HERE = Path(__file__).resolve().parent
FIRMWARE = HERE.parents[1] / "firmware/alcatel-9006w"
BASE_URL = "https://busybox.net/downloads/binaries/1.31.0-defconfig-multiarch-musl/"
OFFICIAL = {
    "url": BASE_URL + "busybox-armv7l",
    "version": "1.31.0",
    "size": 1152216,
    "sha256": "cd04052b8b6885f75f50b2a280bfcbf849d8710c8e61d369c533acf307eda064",
    "source_url": "https://busybox.net/downloads/busybox-1.31.0.tar.bz2",
    "build_script_url": BASE_URL + "build-cross.sh",
    "build_script_sha256": "dd8bb7240716e812796c06ce8aae315bbcf082fdcf2db9432b3d5efc9d61d2d8",
    "build_log_url": BASE_URL + "busybox-armv7l.log",
    "build_log_sha256": "beb63fbb5476ad5f2e38850cfb21791b3d6818fcc309e7f7cb9bc3b15add3b3d",
    "configuration": "Official build log contains .config; CONFIG_STATIC=y, armv7l-linux-musleabihf- toolchain.",
}
MAX_BINARY_BYTES = 8 * 1024 * 1024
MAX_STOCK_BYTES = 128 * 1024 * 1024

_spec = importlib.util.spec_from_file_location("alcatel_busybox_initramfs", HERE / "build-initramfs.py")
_initramfs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_initramfs)


def read_bounded(path: Path, maximum: int) -> bytes:
    if not path.is_file():
        raise ValueError(f"not a regular file: {path}")
    with path.open("rb") as stream:
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError(f"file exceeds {maximum} byte limit: {path}")
    return data


def select_architecture(arch: str | None, stock: Path | None) -> str:
    if stock is not None and stock.exists():
        measured = parse_stock(read_bounded(stock, MAX_STOCK_BYTES))["kernel_arch"]
        if arch is not None and measured != arch:
            raise ValueError(f"requested {arch} differs from stock kernel architecture {measured}")
        return measured
    if arch is None:
        raise ValueError(f"stock boot image not found: {stock}; capture it first, or pass --arch arm|arm64 from the actual kernel")
    return arch


def validate_binary(data: bytes, arch: str, expected: dict | None = None) -> dict:
    if len(data) > MAX_BINARY_BYTES:
        raise ValueError("BusyBox exceeds the 8 MiB size limit")
    digest = hashlib.sha256(data).hexdigest()
    if expected is not None:
        if len(data) != expected["size"]:
            raise ValueError(f"official BusyBox size mismatch: {len(data)} != {expected['size']}")
        if digest != expected["sha256"]:
            raise ValueError("official BusyBox SHA-256 mismatch; no output was installed")
    measured = _initramfs.require_static_arm(data)
    if measured != arch:
        raise ValueError(f"BusyBox architecture {measured} differs from kernel architecture {arch}")
    banner = re.search(rb"BusyBox v([0-9]+\.[0-9]+(?:\.[0-9]+)?)", data)
    if not banner:
        raise ValueError("ELF has no BusyBox version banner")
    version = banner.group(1).decode("ascii")
    if expected is not None and version != expected["version"]:
        raise ValueError("official BusyBox version banner differs from pinned release")
    # An offline sanity check, not execution or a claim of target boot success.
    missing = [name for name in _initramfs.APPLETS if b"\0" + name.encode() + b"\0" not in data]
    if missing:
        raise ValueError("BusyBox lacks required diagnostic applet names: " + ", ".join(missing))
    return {"arch": measured, "version": version, "size": len(data), "sha256": digest,
            "static_elf": True, "required_applet_names_present": list(_initramfs.APPLETS),
            "target_executed": False}


def require_official_url(url: str) -> None:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in ("busybox.net", "www.busybox.net") or parsed.username or parsed.password or parsed.port not in (None, 443):
        raise ValueError("BusyBox download redirected outside the official HTTPS origin")


class OfficialRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        require_official_url(newurl)
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def fetch_once(url: str) -> bytes:
    require_official_url(url)
    opener = urllib.request.build_opener(OfficialRedirect())
    request = urllib.request.Request(url, headers={"User-Agent": "Diamond-Alcatel-BusyBox/1", "Accept-Encoding": "identity"})
    deadline = time.monotonic() + 60
    with opener.open(request, timeout=25) as response:
        require_official_url(response.geturl())
        length = response.headers.get("Content-Length")
        if length is not None and int(length) != OFFICIAL["size"]:
            raise ValueError("official BusyBox HTTP Content-Length differs from pinned size")
        data = bytearray()
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError("BusyBox download exceeded the 60 second deadline")
            chunk = response.read1(min(65536, OFFICIAL["size"] + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > OFFICIAL["size"]:
                raise ValueError("official BusyBox download exceeds pinned size")
    if len(data) != OFFICIAL["size"]:
        raise http.client.IncompleteRead(bytes(data), OFFICIAL["size"] - len(data))
    result = bytes(data)
    validate_binary(result, "arm", OFFICIAL)
    return result


def download_official() -> bytes:
    # Both official hostnames serve the same pinned bytes. Retry only network
    # failures, not a changed redirect, hash, advertised size, or ELF.
    primary = OFFICIAL["url"]
    alternate = primary.replace("https://busybox.net/", "https://www.busybox.net/", 1)
    for attempt, url in enumerate((primary, alternate, primary), 1):
        try:
            return fetch_once(url)
        except urllib.error.HTTPError as exc:
            if exc.code not in {408, 429, 500, 502, 503, 504}:
                raise
            failure = exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.IncompleteRead) as exc:
            failure = exc
        if attempt < 3:
            print(f"BusyBox download attempt {attempt} failed; retrying the pinned official release.", flush=True)
            time.sleep(2 * attempt)
    raise OSError(f"Pinned BusyBox download failed after three official HTTPS attempts: {failure}") from failure


def existing_matches(path: Path, data: bytes) -> bool:
    if path.is_symlink():
        raise ValueError(f"existing output symlink was preserved: {path}")
    if path.exists():
        if not path.is_file() or read_bounded(path, max(len(data), 65536)) != data:
            raise ValueError(f"existing different output was preserved: {path}; select another --output or move it aside")
        return True
    return False


def install_exclusive(path: Path, data: bytes, mode: int) -> bool:
    """Publish a complete file atomically without replacing any existing inode."""
    if existing_matches(path, data):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    target = path.parent.resolve() / path.name
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", prefix=f".{path.name}.", dir=target.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        try:
            os.link(temporary, target)
            return True
        except FileExistsError:
            existing_matches(target, data)
            return False
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def prepare(arch: str | None, stock: Path | None, source: Path | None, output: Path) -> dict:
    metadata_path = output.with_name(output.name + ".provenance.json")
    check_output_paths([output, metadata_path], ([stock] if stock is not None else []) + ([source] if source is not None else []))
    selected = select_architecture(arch, stock)
    if source is None:
        if selected != "arm":
            raise ValueError("the pinned official multiarch release has no AArch64 binary; pass --source /path/to/static/aarch64/busybox --arch arm64")
        # An already verified pinned artifact permits repeat use without network.
        if output.exists():
            data = read_bounded(output, MAX_BINARY_BYTES)
            validate_binary(data, selected, OFFICIAL)
        elif shared := os.environ.get("DIAMOND_PINNED_BUSYBOX_CACHE"):
            # Hosted CI preflights the exact official artifact before a long
            # build. Keep the same provenance and reverify before publication.
            data = read_bounded(Path(shared), MAX_BINARY_BYTES)
        else:
            data = download_official()
        origin = {"kind": "official-download", **OFFICIAL}
        expected = OFFICIAL
    else:
        data = read_bounded(source, MAX_BINARY_BYTES)
        origin = {"kind": "local-file", "path": str(source.resolve()),
                  "source_notice": "Retain the corresponding source, configuration and build scripts for this local binary."}
        expected = None
    checked = validate_binary(data, selected, expected)
    metadata = {"schema": "diamond-busybox-provenance-v1", **checked, "origin": origin,
                "license": "GPL-2.0-only", "license_url": "https://busybox.net/license.html",
                "redistribution_note": "The Diamond source archive does not bundle BusyBox. Keep complete corresponding source, configuration and build scripts with any redistributed generated image."}
    encoded = (json.dumps(metadata, indent=2, sort_keys=True) + "\n").encode()
    # Preflight both files before publishing either, preserving backups and links.
    existing_matches(output, data)
    existing_matches(metadata_path, encoded)
    install_exclusive(output, data, 0o755)
    install_exclusive(metadata_path, encoded, 0o644)
    return metadata


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    input_dir = Path(os.environ.get("ALCATEL_INPUT_DIR", FIRMWARE)).expanduser()
    output = Path(os.environ.get("ALCATEL_BUSYBOX", input_dir / "busybox")).expanduser()
    parser.add_argument("--arch", choices=("arm", "arm64"), help="Actual kernel architecture; checked against stock boot when present")
    parser.add_argument("--stock-boot", type=Path, help="Optional legacy stock architecture check")
    parser.add_argument("--device", type=Path, help="Portable model architecture; no firmware input needed")
    parser.add_argument("--source", type=Path, help="Existing static ARM/ARM64 BusyBox; avoids network")
    parser.add_argument("--output", type=Path, default=output)
    parser.add_argument("--check-existing", action="store_true",
                        help="Validate an explicitly selected existing runtime without downloading or changing it")
    args = parser.parse_args()
    try:
        if args.device is not None:
            if args.stock_boot is not None:
                raise ValueError("choose --device or --stock-boot")
            from device_profile import load_device
            architecture = load_device(args.device)["boot"]["architecture"]
            if args.arch is not None and args.arch != architecture:
                raise ValueError("BusyBox architecture differs from device.json")
            args.arch = architecture
        elif args.stock_boot is None and args.arch is None:
            # Standalone legacy invocation preserves its existing capture
            # discovery; the normal model build passes --device explicitly.
            args.stock_boot = input_dir / "stock-boot.img"
        if args.check_existing:
            if args.source is not None:
                raise ValueError("--check-existing does not accept --source")
            if args.output.is_symlink():
                raise ValueError(f"existing BusyBox symlink was preserved: {args.output}")
            arch = select_architecture(args.arch, args.stock_boot)
            metadata = validate_binary(read_bounded(args.output, MAX_BINARY_BYTES), arch)
            print(f"Validated existing {args.output}: BusyBox {metadata['version']} {metadata['arch']}, SHA-256 {metadata['sha256']}")
            return 0
        metadata = prepare(args.arch, args.stock_boot, args.source, args.output)
        print(f"Prepared {args.output}: BusyBox {metadata['version']} {metadata['arch']}, SHA-256 {metadata['sha256']}")
        print(f"Provenance: {args.output}.provenance.json")
        return 0
    except (OSError, ValueError) as exc:
        parser.exit(1, f"BusyBox preparation failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
