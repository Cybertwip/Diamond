# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Capture-bound existing-userdata contract. This never creates a filesystem."""
from pathlib import Path
from gpt import load_capture
from device_profile import binding, is_device, load_layout


def profile_for_capture(capture_path: Path):
    return profile_for_inputs(capture_path)


def profile_for_inputs(capture_path: Path):
    model_mode = is_device(capture_path)
    capture = load_layout(capture_path)
    matches = [p for p in capture["partitions"] if p["name"] == "userdata"]
    if len(matches) != 1:
        raise ValueError("Expected one measured userdata partition")
    p = matches[0]
    profile = {"schema": "diamond.pixi7.storage.v2" if model_mode else "diamond.pixi7.storage.v1", "board": "alcatel-pixi7",
            "disk_sectors": capture["disk_sectors"], "start_sector": p["start_sector"],
            "num_sectors": p["num_sectors"],
            "directory": "Diamond", "filesystem": "existing-ext4-only",
            "format": False, "fallback": "volatile-ram", "old_android_files": "preserved"}
    if model_mode:
        profile.update(binding(capture_path), layout_validation="model-crc",
                       gpt_prefix_sectors=capture["gpt"]["primary_entries_lba"] +
                       (capture["gpt"]["entry_count"] * capture["gpt"]["entry_size"] + 511) // 512)
    else:
        profile.update(gpt_prefix_sectors=capture["gpt"]["primary"]["num_sectors"],
                       gpt_prefix_sha256=capture["gpt"]["primary"]["sha256"])
    return profile


def render_profile(p):
    if not isinstance(p, dict) or p.get("schema") not in ("diamond.pixi7.storage.v1", "diamond.pixi7.storage.v2"):
        raise ValueError("Unknown storage schema")
    if any(p.get(key) != value for key, value in {
            "board": "alcatel-pixi7", "directory": "Diamond", "filesystem": "existing-ext4-only",
            "fallback": "volatile-ram", "old_android_files": "preserved"}.items()) or p.get("format") is not False:
        raise ValueError("Storage must preserve existing userdata and use the dedicated Diamond directory")
    values = {"DISK_SECTORS": p.get("disk_sectors"), "START": p.get("start_sector"),
              "SECTORS": p.get("num_sectors"), "GPT_SECTORS": p.get("gpt_prefix_sectors")}
    for key in ("DISK_SECTORS", "START", "SECTORS", "GPT_SECTORS"):
        if type(values[key]) is not int or not 0 < values[key] < 10**10:
            raise ValueError("Invalid storage geometry")
    if not 2 <= values["GPT_SECTORS"] <= 131072 or not values["GPT_SECTORS"] <= values["START"] < values["DISK_SECTORS"] or \
            values["SECTORS"] >= values["DISK_SECTORS"] - values["START"]:
        raise ValueError("Storage geometry overlaps GPT or exceeds the captured disk")
    if p["schema"] == "diamond.pixi7.storage.v2":
        if p.get("layout_validation") != "model-crc" or p.get("input_kind") != "device-model":
            raise ValueError("Portable storage must require full live GPT CRC/model validation")
        values["LAYOUT_MODE"] = "model-crc"
    else:
        values["GPT_SHA256"] = p.get("gpt_prefix_sha256")
        if not isinstance(values["GPT_SHA256"], str) or len(values["GPT_SHA256"]) != 64 or any(c not in "0123456789abcdef" for c in values["GPT_SHA256"]):
            raise ValueError("Invalid storage GPT hash")
    return "".join(f"{k}={v}\n" for k, v in values.items())
