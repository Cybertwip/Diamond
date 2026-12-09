# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Optional retained printk evidence for one independently profiled kernel.

The installed boot image and device identity are checked before the private,
fixed-range native reader is invoked. This module cannot select RAM addresses.
Unavailable retained RAM does not discard the completed storage evidence.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess

from boot_image import parse_stock
from gpt import file_sha256
from printk_log import EXPECTED_ZIMAGE_SHA256, SNAPSHOT_FILES, decode_snapshot
from safe_output import write_new

ARCHIVE_NAMES = frozenset({f"kernel-log/{name}" for name in SNAPSHOT_FILES} |
                          {"kernel-log.txt", "kernel-log-result.json"})


def snapshot_records(snapshot: Path) -> dict:
    """Accept only the fixed file names and bounds; never follow output links."""
    if snapshot.is_symlink():
        raise ValueError("kernel-log output became a symlink; raw output was preserved but excluded")
    if not snapshot.exists():
        return {}
    if not snapshot.is_dir():
        raise ValueError("kernel-log output is not a directory")
    if {path.name for path in snapshot.iterdir()} - set(SNAPSHOT_FILES):
        raise ValueError("unexpected files in the fixed diagnostic output")
    records = {}
    for name, maximum in SNAPSHOT_FILES.items():
        path = snapshot / name
        if not path.exists() and not path.is_symlink():
            continue
        if path.is_symlink() or not path.is_file() or path.stat().st_size > maximum:
            raise ValueError(f"invalid bounded diagnostic output: {name}")
        size = path.stat().st_size
        records[f"kernel-log/{name}"] = {
            "size_bytes": size, "sha256": file_sha256(path),
            "kind": "retained-printk-snapshot", "expected_size_bytes": maximum,
            "complete_length": size == maximum,
        }
    return records


def add_kernel_log(output: Path, flash: Path, device_id: str, runner, recheck) -> tuple[dict, dict]:
    """Return a summary and bounded additional archive records; never flash."""
    snapshot = output / "kernel-log"
    summary = {
        "schema": "diamond.alcatel.retained-printk-result.v1",
        "status": "unavailable",
        "expected_zimage_sha256": EXPECTED_ZIMAGE_SHA256,
        "device_write_operations": [],
        "device_reset_requested": False,
        "freshness": "Retained RAM cannot independently establish which boot attempt produced a record.",
        "limit": "Missing or invalid retained data does not prove that Linux never executed.",
    }
    additions = {}
    text_created = False
    reader_started = False
    phase = "installed kernel identity"
    try:
        data = (output / "boot-current.img").read_bytes()
        header = parse_stock(data)
        begin, size = header["page_size"], header["kernel_size"]
        digest = hashlib.sha256(data[begin:begin + size]).hexdigest()
        summary["installed_zimage_sha256"] = digest
        if digest != EXPECTED_ZIMAGE_SHA256:
            summary["status"] = "unsupported-kernel"
            raise ValueError("the installed kernel differs from the independently profiled image; RAM was not read")
        phase = "device identity"
        recheck()
        if snapshot.exists() or snapshot.is_symlink():
            raise ValueError("existing kernel-log output was preserved")
        phase = "fixed native diagnostic reads"
        print("Checking the known kernel's retained log; no storage write or reboot.", flush=True)
        command = [str(flash), "_capture-pixi7-log", "--device", device_id,
                   "--output", str(snapshot)]
        reader_started = True
        result = runner(command, check=True, capture_output=True, text=True, timeout=300)
        if result.stdout:
            print(result.stdout[-8192:].rstrip(), flush=True)
        phase = "fixed diagnostic output validation"
        snapshot_records(snapshot)
        phase = "bounded offline log decoding"
        text, decoded = decode_snapshot(snapshot)
        if (not isinstance(text, str) or not isinstance(decoded, dict) or
                decoded.get("status") not in ("decoded", "no-finalized-records")):
            raise ValueError("invalid retained-log decoder result")
        # The raw diagnostic ring is fixed at 128 KiB; a 2 MiB formatted limit
        # leaves ample room for bounded per-record timestamps and annotations.
        encoded = text.encode("utf-8")
        if len(encoded) > 2 * 1024 * 1024:
            raise ValueError("formatted diagnostic log exceeds the supported limit")
        write_new(output / "kernel-log.txt", encoded)
        text_created = True
        summary["status"] = decoded["status"]
        summary["decoded"] = decoded
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        summary["stage"] = phase
        summary["reason"] = str(exc)
        for key in ("stdout", "stderr"):
            value = getattr(exc, key, None)
            if value:
                if isinstance(value, bytes):
                    value = value.decode("utf-8", errors="replace")
                summary[f"transport_{key}"] = str(value)[-8192:]
        print(f"Retained kernel log unavailable: {summary['reason']}", flush=True)

    # Only names and byte bounds compiled into the profile can enter evidence.
    # A failed transport can leave completed gate files; retain those as raw
    # evidence without treating the entire snapshot as a valid decoded log.
    try:
        additions = snapshot_records(snapshot) if reader_started else {}
        if text_created:
            path = output / "kernel-log.txt"
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
                raise ValueError("invalid retained-log text output")
            additions[path.name] = {"size_bytes": path.stat().st_size,
                                    "sha256": file_sha256(path),
                                    "kind": "retained-printk-analysis"}
    except (OSError, ValueError) as exc:
        additions = {}
        summary.update(status="unavailable", stage="fixed diagnostic output validation",
                       reason=str(exc), raw_outputs_excluded=True)
        print(f"Retained kernel log unavailable: {exc}", flush=True)
    # Even malformed optional output must not suppress the completed, validated
    # storage capture. Existing result files are preserved and excluded; the
    # same structured summary always goes in the main evidence manifest.
    path = output / "kernel-log-result.json"
    try:
        write_new(path, (json.dumps(summary, indent=2) + "\n").encode())
        additions[path.name] = {"size_bytes": path.stat().st_size,
                                "sha256": file_sha256(path),
                                "kind": "retained-printk-analysis"}
    except (OSError, ValueError) as exc:
        summary["result_file_error"] = str(exc)
    return summary, additions
