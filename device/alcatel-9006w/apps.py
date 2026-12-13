#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Package the implemented ARM32 Diamond applications for the measured system slot.

The apps filesystem contains the real compiled Alcatel dashboard, target helper
and the actual isolated ARMhf openxcloud, FFmpeg, native Phone/Wi-Fi
runtime. It never imports J36 kernel modules, Mali binaries or power controls.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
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


def build_apps(capture_path, dashboard, target_helper, busybox, kernel_report, package, stage,
               *, application_runtime=None, application_report=None):
    """Build a real checked ext4 image and the exact mount contract for boot.img."""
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
    runtime = load_module("alcatel_apps_initramfs", HERE / "build-initramfs.py")
    sources = {"dashboard": Path(dashboard).resolve(strict=True),
               "diamond-target": Path(target_helper).resolve(strict=True),
               "busybox": Path(busybox).resolve(strict=True)}
    runtime_tree = Path(application_runtime).resolve(strict=True) if application_runtime else None
    application_report = dict(application_report or {})
    if application_report.get("kernel_arch", "arm") != arch or (bits == 64 and not runtime_tree):
        raise ValueError("Application runtime does not match the selected kernel architecture")
    if runtime_tree:
        runtime_builder = load_module("alcatel_application_runtime_packaging", HERE / "application_runtime.py")
        _entries, runtime_digest = runtime_builder.runtime_inventory(runtime_tree)
        if runtime_digest != application_report.get("runtime_sha256"):
            raise ValueError("Application runtime changed after its build report was produced")
        sources["diamond-app-supervisor"] = Path(application_report["supervisor"]).resolve(strict=True)
    identities = {}
    for name, path in sources.items():
        if not path.is_file() or runtime.require_static_arm(path.read_bytes(), name) != "arm":
            raise ValueError(f"Apps executable is not static ARM32: {name}")
        identities[name] = {"sha256": file_sha256(path), "size_bytes": path.stat().st_size}
    runtime.require_apps_applets(sources["busybox"].read_bytes())
    kernel_release = kernel_report.get("kernel_release") or kernel_report.get("release")
    if not isinstance(kernel_release, str) or not re.fullmatch(r"[A-Za-z0-9._+-]{1,128}", kernel_release):
        raise ValueError("Compiled kernel report has no usable release string")
    version = "Diamond alcatel-pixi7 " + ("arm64 " if bits == 64 else "") + kernel_release
    identity = {"board": "alcatel-pixi7", "architecture": bits, "kernel_release": kernel_release,
                "kernel": kernel_report["kernel"]["sha256"], "executables": identities,
                **input_binding, "partition": partition,
                "application_runtime": application_report.get("runtime_sha256")}
    release_id = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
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
    check_output_paths(outputs + [stage], [*protected_directories, *sources.values()])
    stage.mkdir(parents=True, exist_ok=True)
    package.mkdir(parents=True, exist_ok=True)
    image_builder = load_module("alcatel_shared_apps_image", HERE.parent / "j36-ultra/build-apps-image.py")
    with tempfile.TemporaryDirectory(prefix="apps-source-", dir=stage) as temporary:
        tree = Path(temporary)
        for name in ("etc", "opt/diamond/bin", "opt/diamond/share/licenses"):
            (tree / name).mkdir(parents=True, exist_ok=True)
        for name, source in sources.items():
            destination = tree / "opt/diamond/bin" / name
            shutil.copyfile(source, destination)
            destination.chmod(0o755)
        if runtime_tree:
            shutil.copytree(runtime_tree, tree / "opt/diamond/runtime", symlinks=True)
        info = tree / "opt/diamond/bin/diamond-info"
        info.write_text("#!/bin/sh\n/opt/diamond/bin/busybox uname -a\nexec /opt/diamond/bin/diamond-target status\n")
        info.chmod(0o755)
        (tree / "etc/diamond-apps-release").write_text(release_id + "\n")
        (tree / "etc/diamond-apps-board").write_text(f"alcatel-pixi7\n{arch}\n")
        (tree / "etc/diamond-apps-kernel").write_text(kernel_release + "\n")
        (tree / "opt/diamond/firmware-version").write_text(version + "\n")
        for source in runtime.FONT_LICENSES:
            shutil.copyfile(source, tree / "opt/diamond/share/licenses" / source.name)
        if runtime_tree:
            links = []
            for path in sorted((tree / "opt/diamond/runtime").rglob("*")):
                if path.is_symlink():
                    links.append(f"{path.relative_to(tree).as_posix()}\t{os.readlink(path)}\n")
            (tree / "etc/diamond-apps.links").write_text("".join(links))
        apps_verity.validate_tree_policy(tree)
        manifest = "".join(f"{file_sha256(path)}  {path.relative_to(tree).as_posix()}\n"
                           for path in sorted(tree.rglob("*")) if path.is_file() and not path.is_symlink())
        manifest_path = tree / "etc/diamond-apps.sha256"
        manifest_path.write_text(manifest)
        manifest_sha256 = file_sha256(manifest_path)
        capacity = partition["num_sectors"] * SECTOR_SIZE
        # Build and seal in a private directory; a failed fsck, capacity check
        # or full verity verification cannot overwrite the previous image.
        with tempfile.TemporaryDirectory(prefix=".apps-verity-", dir=package) as sealed_dir:
            sealed = Path(sealed_dir) / image.name
            sealed_report = Path(sealed_dir) / "apps-image.json"
            receipt = image_builder.build(tree, sealed, report=sealed_report, mode="compact",
                                          partition_bytes=apps_verity.data_capacity(capacity), board="alcatel-pixi7")
            fields = apps_verity.seal(sealed, capacity)
            apps_verity.verify_standard(sealed, {**fields, "num_sectors": str(partition["num_sectors"])})
            total = sealed.stat().st_size
            receipt.update(verity=fields, image_bytes=total, image_sha256=file_sha256(sealed),
                           partition_capacity_bytes=capacity, bytes_saved_against_full_slot=capacity-total,
                           layout_policy="content-sized-dm-verity-v1", verity_full_verification="passed",
                           veritysetup_verification="passed",
                           verity_hash_tree_bytes=apps_verity.tree_end_bytes(int(fields["verity_data_blocks"]))-receipt["filesystem"]["filesystem_bytes"],
                           flash_alignment_padding_bytes=total-apps_verity.tree_end_bytes(int(fields["verity_data_blocks"])))
            receipt["size_breakdown"]["image_bytes"] = total
            receipt["size_breakdown"]["verity_hash_tree_bytes"] = receipt["verity_hash_tree_bytes"]
            receipt["size_breakdown"]["flash_alignment_padding_bytes"] = receipt["flash_alignment_padding_bytes"]
            write_atomic(sealed_report, (json.dumps(receipt, indent=2) + "\n").encode())
            os.replace(sealed, image)
            os.replace(sealed_report, package / "apps-image.json")
    config_data = make_config(partition, receipt, release_id, manifest_sha256, arch)
    write_atomic(config, config_data)
    report = {"schema": "diamond.alcatel9006w.apps.v1", "board": "alcatel-pixi7",
              "architecture": bits, "kernel_arch": arch, "release_id": release_id,
              "kernel_release": kernel_release, "kernel_sha256": kernel_report["kernel"]["sha256"],
              **input_binding,
              "disk_sectors": capture["disk_sectors"], "gpt": capture["gpt"], "read_mode": read_mode,
              "partition": partition,
              "image": {"filename": image.name, "sha256": file_sha256(image), "size_bytes": image.stat().st_size},
              "filesystem_uuid": receipt["filesystem"]["uuid"], "manifest_sha256": manifest_sha256,
              "verity": receipt["verity"], "verity_full_verification": "passed",
              "veritysetup_verification": "passed",
              "runtime_config_sha256": hashlib.sha256(config_data).hexdigest(),
              "executables": identities, "payload": f"compiled Diamond dashboard, target helper, BusyBox and {arch} app runtime" if runtime_tree else "compiled Diamond dashboard, target helper and static BusyBox utilities",
              "application_runtime": application_report or None,
              "browser_media_game_ports_included": bool(runtime_tree), "mounted_read_only": True,
              "hardware_tested": False, "source_inventory": receipt["source_inventory"]}
    report_path = package / "apps-build.json"
    write_atomic(report_path, (json.dumps(report, indent=2) + "\n").encode())
    write_atomic(package / "firmware-version.txt", (version + "\n").encode())
    make_apps_xml(capture_path, capture, partition, image, package / "rawprogram-apps.xml", report_path)
    return report, config
