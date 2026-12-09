# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Capture-bound existing-userdata contract. This never creates a filesystem."""
from pathlib import Path
from gpt import load_capture


def profile_for_capture(capture_path: Path):
    capture = load_capture(capture_path)
    matches = [p for p in capture["partitions"] if p["name"] == "userdata"]
    if len(matches) != 1:
        raise ValueError("Expected one measured userdata partition")
    p = matches[0]
    return {"schema": "diamond.pixi7.storage.v1", "board": "alcatel-pixi7",
            "disk_sectors": capture["disk_sectors"], "start_sector": p["start_sector"],
            "num_sectors": p["num_sectors"], "gpt_prefix_sectors": capture["gpt"]["primary"]["num_sectors"],
            "gpt_prefix_sha256": capture["gpt"]["primary"]["sha256"],
            "directory": "Diamond", "filesystem": "existing-ext4-only",
            "format": False, "fallback": "volatile-ram", "old_android_files": "preserved"}


def render_profile(p):
    if not isinstance(p, dict) or p.get("schema") != "diamond.pixi7.storage.v1":
        raise ValueError("Unknown storage schema")
    if any(p.get(key) != value for key, value in {
            "board": "alcatel-pixi7", "directory": "Diamond", "filesystem": "existing-ext4-only",
            "fallback": "volatile-ram", "old_android_files": "preserved"}.items()) or p.get("format") is not False:
        raise ValueError("Storage must preserve existing userdata and use the dedicated Diamond directory")
    values = {"DISK_SECTORS": p.get("disk_sectors"), "START": p.get("start_sector"),
              "SECTORS": p.get("num_sectors"), "GPT_SECTORS": p.get("gpt_prefix_sectors"),
              "GPT_SHA256": p.get("gpt_prefix_sha256")}
    for key in ("DISK_SECTORS", "START", "SECTORS", "GPT_SECTORS"):
        if type(values[key]) is not int or not 0 < values[key] < 10**10:
            raise ValueError("Invalid storage geometry")
    if not 2 <= values["GPT_SECTORS"] <= 131072 or not values["GPT_SECTORS"] <= values["START"] < values["DISK_SECTORS"] or \
            values["SECTORS"] >= values["DISK_SECTORS"] - values["START"]:
        raise ValueError("Storage geometry overlaps GPT or exceeds the captured disk")
    if not isinstance(values["GPT_SHA256"], str) or len(values["GPT_SHA256"]) != 64 or any(c not in "0123456789abcdef" for c in values["GPT_SHA256"]):
        raise ValueError("Invalid storage GPT hash")
    return "".join(f"{k}={v}\n" for k, v in values.items())
