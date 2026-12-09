# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Add offline BOOT-tail log analysis to already completed EDL evidence."""
from __future__ import annotations

import json
from pathlib import Path

from emmc_bootlog import decode_boot_partition, profile_for_capture, RESULT_SCHEMA
from gpt import file_sha256
from safe_output import write_new

ARCHIVE_NAMES = frozenset({"emmc-bootlog.json", "emmc-bootlog.txt"})
MAX_TEXT_BYTES = 8 * 1024 * 1024


def add_emmc_log(output: Path, capture: Path) -> tuple[dict, dict]:
    """Analyze only the local BOOT copy; never invoke a device operation."""
    additions = {}
    summary = {"schema": RESULT_SCHEMA, "status": "unavailable",
               "device_write_operations": [], "device_reset_requested": False,
               "scope": "Offline analysis of the already captured BOOT tail; no additional device reads."}
    try:
        profile = profile_for_capture(capture)
        text, summary = decode_boot_partition(output / "boot-current.img", profile)
        if not isinstance(text, str) or not isinstance(summary, dict):
            raise ValueError("invalid offline eMMC log decoder result")
        summary["additional_device_reads"] = 0
        if text:
            data = text.encode("utf-8")
            if len(data) > MAX_TEXT_BYTES:
                raise ValueError("decoded persistent log exceeds its formatted size limit")
            path = output / "emmc-bootlog.txt"
            write_new(path, data)
            additions[path.name] = {"size_bytes": len(data), "sha256": file_sha256(path),
                                    "kind": "persistent-kernel-console"}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        summary.update(status="unavailable", reason=str(exc), additional_device_reads=0)
    try:
        path = output / "emmc-bootlog.json"
        data = (json.dumps(summary, indent=2) + "\n").encode()
        if len(data) > 65536:
            raise ValueError("persistent-log analysis metadata exceeds its limit")
        write_new(path, data)
        additions[path.name] = {"size_bytes": len(data), "sha256": file_sha256(path),
                                "kind": "persistent-kernel-console-analysis"}
    except (OSError, ValueError, TypeError) as exc:
        summary["result_publication_error"] = str(exc)
    print(f"Saved eMMC boot log: {summary['status']}", flush=True)
    if summary.get("reason"):
        print(f"eMMC log detail: {summary['reason']}", flush=True)
    return summary, additions
