# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Bind optional eMMC boot logging to a validated capture and packed image."""
from __future__ import annotations

import json
from pathlib import Path
import re
import uuid

from safe_output import check_output_paths, write_atomic


def prepare_config(args, stage: Path, protected: list[Path]) -> dict | None:
    requested = getattr(args, "bootlog_config", None)
    built = getattr(args, "kernel_build_report", {}).get("emmc_bootlog")
    if (getattr(args, "kernel_build_report", {}).get("input_kind") == "device-model"
            and isinstance(built, dict) and built.get("enabled") is False and built.get("compiled") is False
            and built.get("reason") == "portable-model-without-unit-binding"):
        if requested is not None:
            raise ValueError("portable model build has no per-unit boot-tail writer; use a validated --capture build")
        return None
    if requested is None and built is None:
        return None
    if args.capture is None:
        raise ValueError("eMMC boot logs require the original validated GPT capture")
    from emmc_bootlog import profile_for_capture
    profile = profile_for_capture(args.capture)
    if built is not None:
        if (not isinstance(built, dict) or built.get("enabled") is not True or
                built.get("compiled") is not True or built.get("backend") != "diamond_bootlog" or
                any(built.get(key) != value for key, value in profile.items())):
            raise ValueError("compiled eMMC boot logger does not match this validated capture")
    if requested is not None:
        if requested.is_symlink() or not requested.is_file() or requested.stat().st_size > 16384:
            raise ValueError("bootlog configuration must be a bounded regular JSON file")
        supplied = json.loads(requested.read_text())
        if (built is None and getattr(args, "runtime", None) == "diagnostic" and
                isinstance(supplied, dict) and supplied.get("image_role") == "recovery"):
            profile = dict(profile, image_role="recovery")
        if supplied != profile:
            raise ValueError("bootlog configuration differs from the validated capture")
    else:
        requested = stage / "diamond-bootlog.json"
        check_output_paths([requested], protected)
        write_atomic(requested, (json.dumps(profile, indent=2, sort_keys=True) + "\n").encode())
        args.bootlog_config = requested
    return {"profile": profile, "compiled_logger": built is not None,
            "reserved_boot_tail_bytes": profile["tail_size_bytes"],
            "image_limit_bytes": profile["tail_offset_bytes"],
            "hardware_tested": False}


def command_line(value: str, *, automatic: bool, compiled_logger: bool) -> tuple[str, str | None]:
    """Keep explicit overrides verbatim; instrument automatic mainline builds."""
    if not compiled_logger:
        return value, None
    from emmc_bootlog import _kernel_parameters
    if any(ord(char) < 32 or ord(char) >= 127 for char in value):
        raise ValueError("bootlog command line must contain printable ASCII")
    parameters = list(_kernel_parameters(value))
    tokens = re.findall(r'(?:[^\s"]|"[^"]*"|")+', value)
    def key(token):
        return token.strip('"').split("=", 1)[0].replace("-", "_")
    separator = next((i for i, token in enumerate(tokens) if token.strip('"') == "--"), len(tokens))
    kernel, init = tokens[:separator], tokens[separator:]
    if not automatic:
        ids = [argument for name, argument in parameters
               if name.replace("-", "_") == "diamond.bootlog_id"]
        if not ids:
            return value, None
        if len(ids) != 1 or ids[0] is None or not re.fullmatch(r"[0-9a-f]{32}", ids[0]) or ids[0] == "0" * 32:
            raise ValueError("explicit bootlog command line must contain one 32-digit lowercase ID")
        if '"' in value or any(name != "diamond.bootlog_id" for name, _ in parameters
                               if name.replace("-", "_") == "diamond.bootlog_id"):
            raise ValueError("the kernel bootlog header gate requires an unquoted command line and canonical diamond.bootlog_id")
        return value, ids[0]
    if '"' in value:
        raise ValueError("automatic persistent boot logging requires an unquoted captured command line")
    trace_id = uuid.uuid4().hex
    replaced = {"diamond.bootlog_id", "initcall_debug", "printk.time", "ignore_loglevel", "log_buf_len"}
    kernel = [token for token in kernel if key(token) not in replaced]
    # Keep normal kernel evidence without tracing every initcall. The board
    # profile disables fbcon, so persistent logging never paints the panel.
    kernel += ["printk.time=1", "log_buf_len=1M",
               "diamond.bootlog_id=" + trace_id]
    return " ".join(kernel + init), trace_id


def image_report(binding: dict | None, image_size: int, trace_id: str | None) -> dict | None:
    if binding is None:
        return None
    if image_size > binding["image_limit_bytes"]:
        raise ValueError("boot image overlaps the reserved persistent log tail")
    return dict(binding, image_id=trace_id,
                kernel_logger_enabled=bool(binding["compiled_logger"] and trace_id),
                recovery_reader_included=True,
                persistence_limit="Logs require initialized eMMC and a completed write; no panic-safe or pre-MMC persistence is promised.")
