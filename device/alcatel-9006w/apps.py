#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Bind a shared tablet apps image to the Pixi boot and measured system partition."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import re
import uuid
import xml.etree.ElementTree as ET

from gpt import SECTOR_SIZE, file_sha256, load_capture
from device_profile import binding, is_device, load_device, load_layout
from safe_output import check_output_paths, write_atomic
import apps_verity

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CONFIG_KEYS = {"board", "architecture", "start_sector", "num_sectors",
               "filesystem_uuid", "release_id", "manifest_sha256"}
MIB = 1024 * 1024


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def system_partition(capture):
    matches = [part for part in capture["partitions"] if part["name"].casefold() == "system"]
    if len(matches) != 1 or matches[0]["name"] != "system":
        raise ValueError("Alcatel apps require one unambiguous captured system partition")
    part = matches[0]
    start, count = part["start_sector"], part["num_sectors"]
    if (type(start) is not int or type(count) is not int or start < 1 or count < 1
            or start + count > capture["disk_sectors"]
            or count * SECTOR_SIZE % MIB or not 16 * MIB <= count * SECTOR_SIZE <= 2 * 1024 * MIB):
        raise ValueError("Captured system partition is outside the supported apps filesystem bounds")
    return dict(name="system", start_sector=start, num_sectors=count)


def validate_config(data):
    if not isinstance(data, bytes) or not 0 < len(data) <= 2048:
        raise ValueError("Apps runtime configuration must be bounded UTF-8 text")
    values = {}
    for line in data.decode("ascii").splitlines():
        if not line or line.count("=") != 1:
            raise ValueError("Malformed apps runtime configuration")
        key, value = line.split("=", 1)
        if key not in CONFIG_KEYS | apps_verity.KEYS or key in values or not value:
            raise ValueError("Unknown, duplicate or empty apps runtime field")
        values[key] = value
    if set(values) not in (CONFIG_KEYS, CONFIG_KEYS | apps_verity.KEYS) or values["board"] != "alcatel-pixi7" or values["architecture"] not in ("arm", "arm64"):
        raise ValueError("Apps runtime configuration is not a complete Alcatel apps profile")
    for key in ("start_sector", "num_sectors"):
        if not re.fullmatch(r"[1-9][0-9]{0,14}", values[key]):
            raise ValueError("Invalid apps partition sector count or start")
    if int(values["num_sectors"]) * SECTOR_SIZE > 2 * 1024 * MIB:
        raise ValueError("Apps runtime partition capacity is unsupported")
    if str(uuid.UUID(values["filesystem_uuid"])) != values["filesystem_uuid"] or uuid.UUID(values["filesystem_uuid"]).int == 0:
        raise ValueError("Invalid apps filesystem UUID")
    for key in ("release_id", "manifest_sha256"):
        if not re.fullmatch(r"[0-9a-f]{64}", values[key]):
            raise ValueError("Invalid apps runtime hash")
    if apps_verity.KEYS & values.keys():
        apps_verity.validate_fields(values)
    return values


def make_config(partition, receipt, release_id, manifest_sha256, architecture="arm"):
    values = {"board": "alcatel-pixi7", "architecture": architecture,
              "start_sector": str(partition["start_sector"]),
              "num_sectors": str(partition["num_sectors"]),
              "filesystem_uuid": receipt["filesystem"]["uuid"],
              "release_id": release_id, "manifest_sha256": manifest_sha256}
    values.update(receipt.get("verity", {}))
    data = "".join(f"{key}={values[key]}\n" for key in sorted(values)).encode("ascii")
    validate_config(data)
    return data


def make_apps_xml(capture_path, capture, partition, image, output, build_report):
    size = image.stat().st_size
    capacity = partition["num_sectors"] * SECTOR_SIZE
    if not 0 < size <= capacity or size % SECTOR_SIZE:
        raise ValueError("Apps image does not fit its measured system partition")
    root = ET.Element("data")
    ET.SubElement(root, "program", {
        "SECTOR_SIZE_IN_BYTES": str(SECTOR_SIZE), "file_sector_offset": "0",
        "filename": image.name, "label": "system", "num_partition_sectors": str(size // SECTOR_SIZE),
        "physical_partition_number": "0", "start_sector": str(partition["start_sector"]), "sparse": "false",
    })
    ET.indent(root)
    write_atomic(output, ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n")
    model_mode = is_device(capture_path)
    metadata = {"schema": "diamond.rawprogram-provenance.v2" if model_mode else "diamond.rawprogram-provenance.v1",
                "source": "device-model" if model_mode else "qdl-gpt", **binding(capture_path), "gpt": capture["gpt"],
                "disk_sectors": capture["disk_sectors"],
                "entries": [{"partition": "system", "filename": image.name, "size_bytes": size,
                             "sha256": file_sha256(image), "start_sector": partition["start_sector"],
                             "sector_size": SECTOR_SIZE, "num_partition_sectors": size // SECTOR_SIZE,
                             "partition_size_bytes": capacity}],
                "patch_required": False, "build_report_sha256": file_sha256(build_report),
                "note": "Only the existing captured system partition contains the Diamond apps payload; no GPT or other partition is written."}
    if not model_mode:
        metadata["device_id"] = capture["device_id"]
    else:
        metadata["live_validation_required"] = "primary-and-backup-gpt-crc-and-model-geometry"
    write_atomic(output.with_suffix(output.suffix + ".json"), (json.dumps(metadata, indent=2) + "\n").encode())


def bind_apps(capture_path, kernel_report, package, stage, receipt, application_report):
    """Record hardware-specific metadata outside the shared sealed image."""
    capture_path = Path(capture_path).resolve(strict=True)
    model_mode = is_device(capture_path)
    capture = load_layout(capture_path)
    input_binding = binding(capture_path)
    partition = system_partition(capture)
    arch = kernel_report.get("arch")
    bits = 64 if arch == "arm64" else 32
    if kernel_report.get("profile") != "msm8916-mainline" or arch not in ("arm", "arm64"):
        raise ValueError("Alcatel apps require the matching compiled mainline kernel profile")
    if not re.fullmatch(r"[0-9a-f]{64}", kernel_report.get("kernel", {}).get("sha256", "")):
        raise ValueError("Compiled kernel report has no valid image hash")
    read_mode = load_device(capture_path)["firmware"]["read_mode"] if model_mode else capture.get("device", {}).get("read_mode", "direct")
    if read_mode not in ("standard", "direct"):
        raise ValueError("Captured Firehose read framing is unsupported")
    if receipt["architecture"] != arch or application_report["kernel_arch"] != arch:
        raise ValueError("Application runtime does not match the selected kernel architecture")
    if (receipt["runtime_sha256"] != application_report["runtime_sha256"] or
            receipt["executables"] != {"diamond-app-supervisor": application_report["supervisor_sha256"]}):
        raise ValueError("Application runtime differs from the sealed image")
    kernel_release = kernel_report.get("kernel_release") or kernel_report.get("release")
    if not isinstance(kernel_release, str) or not re.fullmatch(r"[A-Za-z0-9._+-]{1,128}", kernel_release):
        raise ValueError("Compiled kernel report has no usable release string")
    version = "Diamond alcatel-pixi7 " + ("arm64 " if bits == 64 else "") + kernel_release
    release_id = receipt["release_id"]
    manifest_sha256 = receipt["manifest_sha256"]
    package, stage = Path(package).resolve(), Path(stage).resolve()
    protected_directories = (capture_path.parent, HERE, REPO / "device/j36-ultra")
    for directory in (package, stage):
        if directory == REPO or directory in REPO.parents:
            raise ValueError("Apps output must not be the source root or one of its ancestors")
        for source in protected_directories:
            if directory == source or source in directory.parents:
                raise ValueError("Apps output must not be inside sources or captured inputs")
    image = package / "diamond-apps.img"
    config = stage / "apps-runtime.conf"
    outputs = [image, package / "apps-image.json", package / "apps-build.json", config,
               package / "rawprogram-apps.xml", package / "rawprogram-apps.xml.json",
               package / "firmware-version.txt"]
    check_output_paths(outputs + [stage], protected_directories)
    stage.mkdir(parents=True, exist_ok=True)
    capacity = partition["num_sectors"] * SECTOR_SIZE
    if (image.is_symlink() or image.stat().st_size > capacity or
            receipt["image_bytes"] != image.stat().st_size or receipt["image_sha256"] != file_sha256(image)):
        raise ValueError("Shared tablet apps image differs from its receipt or exceeds the system partition")
    receipt = dict(receipt, board="alcatel-pixi7", partition_capacity_bytes=capacity,
                   bytes_saved_against_full_slot=capacity - image.stat().st_size)
    write_atomic(package / "apps-image.json", (json.dumps(receipt, indent=2) + "\n").encode())
    config_data = make_config(partition, receipt, release_id, manifest_sha256, arch)
    write_atomic(config, config_data)
    report = {"schema": "diamond.alcatel9006w.apps.v1", "board": "alcatel-pixi7",
              "architecture": bits, "kernel_arch": arch, "release_id": release_id,
              "kernel_release": kernel_release, "kernel_sha256": kernel_report["kernel"]["sha256"],
              **input_binding,
              "disk_sectors": capture["disk_sectors"], "gpt": capture["gpt"], "read_mode": read_mode,
              "partition": partition,
              "image": {"filename": image.name, "sha256": receipt["image_sha256"], "size_bytes": image.stat().st_size},
              "filesystem_uuid": receipt["filesystem"]["uuid"], "manifest_sha256": manifest_sha256,
              "verity": receipt["verity"], "verity_full_verification": "passed",
              "veritysetup_verification": "passed",
              "runtime_config_sha256": hashlib.sha256(config_data).hexdigest(),
              "executables": receipt["executables"], "payload": f"shared {arch} tablet userspace and app supervisor",
              "application_runtime": application_report,
              "browser_media_game_ports_included": True, "mounted_read_only": True,
              "hardware_tested": False, "source_inventory": receipt["source_inventory"]}
    report_path = package / "apps-build.json"
    write_atomic(report_path, (json.dumps(report, indent=2) + "\n").encode())
    write_atomic(package / "firmware-version.txt", (version + "\n").encode())
    make_apps_xml(capture_path, capture, partition, image, package / "rawprogram-apps.xml", report_path)
    return report, config
