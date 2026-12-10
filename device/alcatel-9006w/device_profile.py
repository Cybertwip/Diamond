#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Portable, declarative 9006W model facts, separate from unit captures.

The database contains boot-header fields, reviewed panel commands and storage
geometry. It contains no boot/kernel image, serial, disk/partition UUID, RF
calibration or modem NV. The strict legacy capture validator remains available
for per-unit forensic builds. Live GPT CRCs and model geometry must be checked
before a model package is flashed or its existing OEM filesystems are mounted.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import uuid

HERE = Path(__file__).resolve().parent
DEFAULT = HERE / "device.json"
SCHEMA = "diamond.device-model.v1"
MODEL_ID = "alcatel-9006w-msm8916-8gb"
MODEL_KEYS = {"schema", "id", "board", "identity", "storage", "boot", "panels",
              "preferred_panel", "hardware", "firmware", "provenance", "policy"}
PARTITION_KEYS = {"number", "name", "type_guid", "attributes", "start_sector", "num_sectors"}
BOOT_KEYS = {"format", "architecture", "page_size", "kernel_address", "ramdisk_address",
             "second_address", "tags_address", "board_name", "cmdline", "dt_layout", "dt_version"}
LAYOUT_SCHEMA = "diamond.device-layout.v1"
BOOTLOADER_COMPATIBILITY = {
    "partition": "aboot", "start_sector": 396384, "num_sectors": 2048,
    "sha256": "e6c9f7d46e9202279e6086c65109037a4132537423ec7c62021432a4c9639d79",
    "source": "Existing inspected splash.py OEM_ABOOT_SHA256; compatibility gate only; no bootloader image included.",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _integer(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def _hash(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _no_unit_data(value):
    forbidden = {"disk_guid", "partition_uuid", "unique_guid", "device_id", "serial",
                 "serialno", "imei", "imsi", "iccid", "mac_address", "calibration_blob", "nv_blob"}
    if isinstance(value, dict):
        require(not (set(value) & forbidden), "device.json must not contain per-unit identity/calibration data")
        for item in value.values():
            _no_unit_data(item)
    elif isinstance(value, list):
        for item in value:
            _no_unit_data(item)


def validate_device(model):
    require(isinstance(model, dict) and set(model) == MODEL_KEYS and model.get("schema") == SCHEMA,
            "expected the complete diamond.device-model.v1 database")
    require(model["id"] == MODEL_ID and model["board"] == "alcatel-pixi7", "unsupported model database identity")
    _no_unit_data(model)
    require(model["identity"] == {"compatible": ["alcatel,9006w", "qcom,msm8916"], "soc_id": 206},
            "9006W model must retain its exact board/SoC runtime checks")
    storage = model["storage"]
    require(isinstance(storage, dict) and set(storage) == {"sector_size", "physical_partition", "disk_sectors", "gpt", "partitions"},
            "model storage fields differ")
    require(storage["sector_size"] == 512 and type(storage["sector_size"]) is int
            and storage["physical_partition"] == 0 and type(storage["physical_partition"]) is int
            and storage["disk_sectors"] == 15269888 and type(storage["disk_sectors"]) is int,
            "model storage is not the measured 9006W 8 GB eMMC USER geometry")
    gpt = storage["gpt"]
    require(gpt == {"revision": 65536, "header_size": 92, "first_usable_lba": 34,
                    "last_usable_lba": 15269854, "entry_count": 36, "entry_size": 128,
                    "primary_entries_lba": 2, "backup_entries_lba": 15269855},
            "model GPT structure differs from the reviewed 9006W layout")
    parts = storage["partitions"]
    require(isinstance(parts, list) and len(parts) == 36, "model must contain every measured GPT partition")
    names, numbers, ranges = set(), set(), []
    for part in parts:
        require(isinstance(part, dict) and set(part) == PARTITION_KEYS, "invalid model partition fields")
        require(isinstance(part["name"], str) and re.fullmatch(r"[A-Za-z0-9_-]{1,36}", part["name"]), "invalid model partition name")
        require(part["name"].casefold() not in names and part["number"] not in numbers,
                "duplicate model partition name or number")
        require(_integer(part["number"], 1, 36) and _integer(part["attributes"], 0, 2**64-1)
                and _integer(part["start_sector"], gpt["first_usable_lba"], gpt["last_usable_lba"])
                and _integer(part["num_sectors"], 1, gpt["last_usable_lba"] - part["start_sector"] + 1),
                "model partition is outside measured GPT bounds")
        require(str(uuid.UUID(part["type_guid"])) == part["type_guid"] and uuid.UUID(part["type_guid"]).int != 0,
                "invalid GPT partition type GUID (unit GUIDs are forbidden)")
        names.add(part["name"].casefold()); numbers.add(part["number"])
        ranges.append((part["start_sector"], part["start_sector"] + part["num_sectors"]))
    for previous, current in zip(sorted(ranges), sorted(ranges)[1:]):
        require(previous[1] <= current[0], "model partitions overlap")
    for name, start, sectors in (("boot", 400480, 65536), ("system", 531552, 4194304),
                                  ("splash", 4915200, 16384), ("userdata", 5631056, 9638799)):
        require([(p["start_sector"], p["num_sectors"]) for p in parts if p["name"] == name] == [(start, sectors)],
                "model must retain the reviewed " + name + " geometry")
    boot = model["boot"]
    require(isinstance(boot, dict) and set(boot) == BOOT_KEYS, "invalid declarative boot-header fields")
    require(boot["format"] == "qualcomm-android-legacy-dt-size" and boot["architecture"] == "arm"
            and boot["page_size"] == 2048 and boot["dt_layout"] == "separate-qcdt" and boot["dt_version"] == 3,
            "unsupported model boot format")
    for key, expected in (("kernel_address", 0x80008000), ("ramdisk_address", 0x81000000),
                          ("second_address", 0x80f00000), ("tags_address", 0x80000100)):
        require(type(boot[key]) is int and boot[key] == expected, "model boot load address differs: " + key)
    require(isinstance(boot["board_name"], str) and len(boot["board_name"].encode("ascii")) <= 15,
            "invalid model boot board name")
    require(isinstance(boot["cmdline"], str) and len(boot["cmdline"]) <= 1534
            and all(32 <= ord(c) < 127 for c in boot["cmdline"])
            and not re.search(r"(?:serialno|imei|imsi|iccid|macaddr)=", boot["cmdline"], re.I),
            "model boot command line is invalid or contains unit identity")
    require(model["preferred_panel"] in ("hx8279a", "txd-boe") and set(model["panels"]) == {"hx8279a", "txd-boe"},
            "model must preserve both inspected panel variants")
    timing_keys = {"panel-width", "panel-height", "h-front-porch", "h-back-porch", "h-pulse-width",
                   "v-front-porch", "v-back-porch", "v-pulse-width", "panel-framerate", "bpp"}
    for panel in model["panels"].values():
        require(isinstance(panel, dict) and set(panel) == {"name", "node", "timings", "init_delay_us", "commands", "command_sha256", "reset"},
                "invalid model panel fields")
        require(isinstance(panel["name"], str) and len(panel["name"]) <= 128
                and all(32 <= ord(c) < 127 for c in panel["name"]), "invalid panel name")
        require(set(panel["timings"]) == timing_keys and all(_integer(x, 1, 4096) for x in panel["timings"].values())
                and (panel["timings"]["panel-width"], panel["timings"]["panel-height"], panel["timings"]["bpp"]) == (600, 1024, 24),
                "unsupported model panel timing")
        require(_integer(panel["init_delay_us"], 0, 1000000) and set(panel["commands"]) == {"on", "off"}, "invalid panel delays or command groups")
        for state, commands in panel["commands"].items():
            require(isinstance(commands, list) and 1 <= len(commands) <= 1024 and _hash(panel["command_sha256"][state]), "invalid model panel stream")
            for command in commands:
                require(isinstance(command, dict) and set(command) == {"packet_type", "bytes", "delay_ms"}
                        and command["packet_type"] in (5, 21) and _integer(command["delay_ms"], 0, 255)
                        and isinstance(command["bytes"], list) and len(command["bytes"]) == (1 if command["packet_type"] == 5 else 2)
                        and all(_integer(x, 0, 255) for x in command["bytes"]), "unsupported panel DCS command")
        require(isinstance(panel["reset"], list) and 1 <= len(panel["reset"]) <= 16
                and all(isinstance(x, list) and len(x) == 2 and type(x[0]) is int and x[0] in (0, 1) and _integer(x[1], 0, 1000) for x in panel["reset"]),
                "invalid model reset sequence")
    require(model["hardware"]["selection_ids"] == [[chip, 8, 0, 0, 0, 0, 0, 0] for chip in (206, 248, 249, 250)],
            "model bootloader board selectors differ")
    require(model["hardware"]["memory"] == {"external": {"base": 0x86000000, "size": 0x800000},
            "modem": {"base": 0x86800000, "size": 0x5500000}, "peripheral": {"base": 0x8bd00000, "size": 0x600000},
            "splash": {"base": 0x83000000, "size": 0x1400000}}, "model reserved memory differs")
    require(model["firmware"] == {"programmer_sha256": "9da07dbe925d832a93a9aae02b7a3f1837adce443f8af4833d38d65c606c74c4",
                                   "read_mode": "direct", "per_unit_radio_firmware": "read-only from the connected device",
                                   "bootloader_compatibility": BOOTLOADER_COMPATIBILITY},
            "model firmware policy differs")
    require([(p["start_sector"], p["num_sectors"]) for p in parts if p["name"] == "aboot"] == [(396384, 2048)],
            "model bootloader compatibility geometry differs")
    require(model["policy"] == {"persistent_boot_tail": "disabled-without-per-unit-capture",
                                "unit_calibration": "never imported or shared", "live_layout_validation": "primary-and-backup-gpt-crc-and-model-geometry"},
            "model must retain live validation and the unbound boot-tail write prohibition")
    require(_hash(model["provenance"].get("stock_boot_sha256")) and _hash(model["provenance"].get("stock_qcdt_sha256"))
            and _hash(model["provenance"].get("validated_capture_sha256")), "model needs input provenance hashes")
    return model


def load_device(path=DEFAULT):
    path = Path(path)
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= 256*1024,
            "device.json must be bounded regular JSON")
    return validate_device(json.loads(path.read_text(), object_pairs_hook=_unique_fields))


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON field in device model: " + key)
        result[key] = value
    return result


def is_device(path):
    path = Path(path)
    require(path.is_file() and path.stat().st_size <= 4*1024*1024, "board input must be bounded JSON")
    return json.loads(path.read_text()).get("schema") == SCHEMA


def load_layout(path):
    """Common geometry interface; the legacy capture path is still revalidated."""
    if is_device(path):
        return copy.deepcopy(load_device(path)["storage"])
    from gpt import load_capture
    return load_capture(Path(path))


def binding(path):
    if is_device(path):
        model = load_device(path)
        return {"input_kind": "device-model", "device_profile_id": model["id"], "device_profile_sha256": file_hash(path)}
    from gpt import load_capture
    capture = load_capture(Path(path))
    return {"input_kind": "unit-capture", "capture_sha256": file_hash(path), "disk_guid": capture["disk_guid"]}


def runtime_layout(model):
    validate_device(model)
    return {"schema": LAYOUT_SCHEMA, "model_id": model["id"], "identity": copy.deepcopy(model["identity"]),
            **copy.deepcopy(model["storage"])}


def boot_metadata(model):
    """Construct a header from typed fields, with no synthetic stock payload."""
    validate_device(model)
    boot = model["boot"]
    header = bytearray(boot["page_size"])
    header[:8] = b"ANDROID!"
    struct.pack_into("<10I", header, 8, 0, boot["kernel_address"], 0, boot["ramdisk_address"],
                     0, boot["second_address"], boot["tags_address"], boot["page_size"], 0, 0)
    header[48:64] = boot["board_name"].encode("ascii").ljust(16, b"\0")
    cmdline = boot["cmdline"].encode("ascii")
    header[64:576] = cmdline[:511].ljust(512, b"\0")
    header[608:1632] = cmdline[511:].ljust(1024, b"\0")
    return {**copy.deepcopy(boot), "kernel_arch": boot["architecture"], "appended_dtb": False,
            "header": bytes(header), "metadata_source": "device-model"}


def import_capture(path):
    """Maintainer-only import: validate real input files, then retain model facts."""
    from gpt import load_capture, parse_table
    from boot_image import parse_stock
    path = Path(path).resolve(strict=True)
    capture = load_capture(path)
    stock = (path.parent / capture["boot"]["filename"]).read_bytes()
    meta = parse_stock(stock)
    primary = parse_table((path.parent / capture["gpt"]["primary"]["filename"]).read_bytes())
    sys.path.insert(0, str(HERE / "mainline"))
    from captured import generate, dcs_commands, scalar, stock_tree, PANEL_PATHS
    _, _, entries = stock_tree(stock)
    panels = {}
    reports = []
    for variant in ("hx8279a", "txd-boe"):
        _, _, report, _, _ = generate(stock, variant)
        reports.append(report)
        node = entries[0]["nodes"][PANEL_PATHS[variant]]
        panels[variant] = {"name": report["panel_name"], "node": report["panel_node"],
                           "timings": report["panel_timings"], "init_delay_us": scalar(node, "qcom,mdss-dsi-init-delay-us"),
                           "commands": {state: dcs_commands(node[f"qcom,mdss-dsi-{state}-command"]) for state in ("on", "off")},
                           "command_sha256": report["panel_command_sha256"], "reset": [list(x) for x in report["panel_reset_physical_levels_ms"]]}
    report = reports[0]
    hardware = {key: report[key] for key in ("selection_ids", "gpios", "memory", "panel_power_sequence", "touch_mount",
                "hardware_wiring", "radio_memory", "gpu", "boot_recovery", "battery_charging", "touch_driver", "telephony")}
    battery_path = "/qcom,battery-data/qcom,scud-4v2-3240mAh-data"
    battery_tables = {}
    for node_path, props in entries[0]["nodes"].items():
        if node_path.startswith(battery_path + "/"):
            battery_tables[node_path] = {key: list(struct.unpack(">" + "i" * (len(data)//4), data))
                                        for key, data in props.items() if key.startswith("qcom,lut-")}
    hardware["battery_reference_tables"] = {
        "source_node": battery_path, "profile": "tcp032b2_3240mah", "id_kohm": 100,
        "tables": battery_tables,
        "values": "Exact signed 32-bit DT cells, with original property names and row-major order.",
        "live_soc_enabled": False,
        "limitation": "No verified rested OCV/current/coulomb measurement is exported by the current native monitor; design capacity and loaded voltage are not a state-of-charge reading.",
    }
    parts = []
    for number in range(primary.header["entry_count"]):
        raw = primary.entries[number*primary.header["entry_size"]:(number+1)*primary.header["entry_size"]]
        if raw[:16] == bytes(16):
            continue
        name = raw[56:128].decode("utf-16-le").split("\0", 1)[0]
        start, end, attrs = struct.unpack_from("<3Q", raw, 32)
        parts.append({"number": number+1, "name": name, "type_guid": str(uuid.UUID(bytes_le=raw[:16])),
                      "attributes": attrs, "start_sector": start, "num_sectors": end-start+1})
    result = {"schema": SCHEMA, "id": MODEL_ID, "board": "alcatel-pixi7",
              "identity": {"compatible": ["alcatel,9006w", "qcom,msm8916"], "soc_id": 206},
              "storage": {"sector_size": 512, "physical_partition": 0, "disk_sectors": capture["disk_sectors"],
                          "gpt": {**{key: primary.header[key] for key in ("revision", "header_size", "first_usable_lba", "last_usable_lba", "entry_count", "entry_size")},
                                  "primary_entries_lba": primary.header["entries_lba"],
                                  "backup_entries_lba": capture["gpt"]["backup"]["start_sector"]}, "partitions": parts},
              "boot": {"format": "qualcomm-android-legacy-dt-size", "architecture": meta["kernel_arch"],
                       **{key: meta[key] for key in BOOT_KEYS - {"format", "architecture"}}},
              "panels": panels, "preferred_panel": report["captured_preferred_panel_variant"], "hardware": hardware,
              "firmware": {"programmer_sha256": capture["device"]["programmer_sha256"], "read_mode": capture["device"].get("read_mode", "direct"),
                           "per_unit_radio_firmware": "read-only from the connected device",
                           "bootloader_compatibility": copy.deepcopy(BOOTLOADER_COMPATIBILITY)},
              "provenance": {"stock_boot_sha256": file_hash(path.parent / capture["boot"]["filename"]),
                             "stock_qcdt_sha256": report["stock_qcdt_sha256"], "validated_capture_sha256": file_hash(path),
                             "import": "Real stock header/QCDT and CRC-checked primary/backup GPT; unit identifiers and raw images deliberately omitted.",
                             "battery": "Stock DT qcom,battery-data profiles and charger limits; design capacity is not live state of charge."},
              "policy": {"persistent_boot_tail": "disabled-without-per-unit-capture", "unit_calibration": "never imported or shared",
                         "live_layout_validation": "primary-and-backup-gpt-crc-and-model-geometry"}}
    return validate_device(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", type=Path, default=DEFAULT)
    parser.add_argument("--import-capture", type=Path, help="maintainer import; strict legacy file/CRC validation still applies")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        if args.import_capture:
            require(args.output is not None, "--import-capture requires an explicit --output")
            model = import_capture(args.import_capture)
            from gpt import load_capture
            from safe_output import check_output_paths, write_atomic
            capture = load_capture(args.import_capture)
            protected = [args.import_capture, args.import_capture.parent / capture["boot"]["filename"]]
            protected += [args.import_capture.parent / record["filename"] for record in capture["gpt"].values()
                          if isinstance(record, dict) and "filename" in record]
            check_output_paths([args.output], protected)
            write_atomic(args.output, (json.dumps(model, indent=2, sort_keys=True) + "\n").encode())
            print("Imported model facts only: " + str(args.output))
        else:
            model = load_device(args.check)
            print("Validated portable device model: " + model["id"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, "device profile: " + str(error) + "\n")


if __name__ == "__main__":
    main()
