#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Publish portable flash images separately from detailed build reports."""
from __future__ import annotations

from contextlib import nullcontext
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import uuid

SCHEMA = "diamond.flash-package.v1"
J36_BOOT = ("BOOTIMG", 0x1F40000 // 512, 9 * 1024 * 1024 // 512)
J36_APPS = ("ANDROID", 0x05000000 // 512, 1200 * 1024 * 1024 // 512)
J36_DIAMOND_APPS = ("DIAMOND_APPS", J36_APPS[1], 1712 * 1024 * 1024 // 512)
J36_SPLASH = ("UBOOT", 0x01D40000 // 512, 0x00200000 // 512)
SHARED_APPS = "apps.img"
APPS_CHECKSUM = SHARED_APPS + ".sha256"


def package_stage(destination):
    """Find the staging tree for a local build/package output, if applicable."""
    for parent in destination.absolute().parents:
        if parent.name == "package" and parent.parent.name == "build":
            stage = parent.parent / "stage"
            if stage.is_symlink() or parent.is_symlink():
                raise ValueError("build/stage and build/package must be independent directories")
            return stage
    return None


def publication_dir(destination):
    """Prepare local replacements in stage, keeping custom exports on their own filesystem."""
    stage = package_stage(destination)
    if stage is None:
        return destination.parent
    scratch = stage / "publish"
    scratch.mkdir(parents=True, exist_ok=True)
    return scratch


def apps_lock_path(image):
    stage = package_stage(image)
    if stage is None:
        return image.parent / ".apps.lock"
    return stage / "locks" / image.parent.name / "apps.lock"


def apps_checksum(digest):
    return f"{digest}  {SHARED_APPS}\n".encode("ascii")


def apps_checksum_path(image):
    """Only replace or retire an existing single-image checksum we recognize."""
    path = image.with_name(APPS_CHECKSUM)
    if path.exists() or path.is_symlink():
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_size == len(apps_checksum("0" * 64))
                and re.fullmatch(rb"[0-9a-f]{64}  apps\.img\n", path.read_bytes()),
                f"Refusing to replace an unrecognized apps checksum: {path}")
    return path


def architecture_layout(directory, board, arch):
    return (directory is not None and directory.name == board and
            arch in ("arm", "arm64") and directory.parent.name == arch)


def apps_path(directory, board, arch):
    """Only the fixed architecture layout can reference a file outside a package."""
    require(architecture_layout(directory, board, arch), "expected an architecture/board package")
    return directory.parent / SHARED_APPS


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def package_files(directory):
    files = []
    for path in sorted(directory.rglob("*")):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"package contains a link or special file: {path}")
        if path.is_file() and path.relative_to(directory).as_posix() != "SHA256SUMS":
            files.append(path)
    return files


def write_checksums(directory):
    files = package_files(directory)
    if not files:
        raise ValueError("cannot publish an empty package")
    (directory / "SHA256SUMS").write_text("".join(
        f"{sha256(path)}  {path.relative_to(directory).as_posix()}\n" for path in files))


def verify_checksums(directory, complete=True, required=()):
    expected = {path.relative_to(directory).as_posix() for path in package_files(directory)}
    seen = set()
    for line in (directory / "SHA256SUMS").read_text().splitlines():
        if "  " not in line:
            raise ValueError("malformed package checksum inventory")
        digest, name = line.split("  ", 1)
        if not re.fullmatch(r"[0-9a-f]{64}", digest) or name not in expected or name in seen:
            raise ValueError("unexpected or duplicate package checksum entry")
        if sha256(directory / name) != digest:
            raise ValueError(f"package checksum mismatch: {name}")
        seen.add(name)
    if (complete and seen != expected) or not set(required).issubset(seen):
        raise ValueError("package checksum inventory is incomplete")


def json_file(path):
    if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError(f"release metadata is not bounded regular JSON: {path}")
    result = json.loads(path.read_text())
    if not isinstance(result, dict):
        raise ValueError(f"release metadata is not a JSON object: {path}")
    return result


def require(condition, message):
    if not condition:
        raise ValueError(message)


def file_record(directory, name):
    require(Path(name).name == name and name not in (".", ".."), "release filenames must be flat")
    path = directory / name
    require(stat.S_ISREG(path.lstat().st_mode) and path.stat().st_size > 0,
            f"release file is not regular and nonempty: {path}")
    return {"filename": name, "sha256": sha256(path), "size_bytes": path.stat().st_size}


def image_record(directory, name, geometry, *, shared_reference=False):
    partition, start, sectors = geometry
    require(type(start) is int and type(sectors) is int and 0 < start < 2**64 and 0 < sectors < 2**64 - start,
            "release partition geometry is invalid")
    result = file_record(directory, name)
    require(result["size_bytes"] % 512 == 0 and (shared_reference or result["size_bytes"] <= sectors * 512),
            f"{name} does not fit its validated partition")
    result.update(partition=partition, start_sector=start, partition_sectors=sectors,
                  sector_size=512, physical_partition=0)
    return result


def j36_apps_record(staged, shared):
    # Only the apps flash action requires the shared image to fit. Boot and
    # LK remain usable independently even if the shared image grows too large.
    apps = image_record(staged, "diamond-apps.img", J36_APPS, shared_reference=shared)
    if shared:
        receipt = json_file(staged / "apps-image.json")
        require(receipt.get("board") == "diamond-tablet" and receipt.get("architecture") == "arm"
                and receipt.get("image_sha256") == apps["sha256"]
                and receipt.get("image_bytes") == apps["size_bytes"],
                "J36 expected the verified shared ARM32 apps image")
        if apps["size_bytes"] > J36_APPS[2] * 512:
            apps["partition"], apps["start_sector"], apps["partition_sectors"] = J36_DIAMOND_APPS
    return apps


def _validate_alcatel_apps(args, staged, expected_binding, portable, partitions, images, boot):
    apps = json_file(staged / "apps-build.json")
    require(apps.get("schema") == "diamond.alcatel9006w.apps.v1" and apps.get("board") == args.target
            and apps.get("architecture") == args.architecture and apps.get("kernel_arch") == args.kernel_arch,
            "Alcatel apps report differs from the requested board architecture")
    require(all(apps.get(key) == value for key, value in expected_binding.items()),
            "Alcatel apps image is not bound to this validated device input")
    if portable:
        require(not any(key in apps for key in ("disk_guid", "capture_sha256")),
                "portable apps report must not carry a per-unit binding")
    require(apps.get("partition") == partitions["system"], "Alcatel apps partition differs from the validated system partition")
    require(apps.get("image") == {key: images["apps"][key] for key in ("filename", "sha256", "size_bytes")},
            "Alcatel apps image differs from its build report")
    config = file_record(staged, "apps-runtime.conf")
    require(config["size_bytes"] <= 2048 and apps.get("runtime_config_sha256") == config["sha256"],
            "Alcatel apps runtime configuration differs from its build report")
    fields = {}
    for line in (staged / "apps-runtime.conf").read_text(encoding="ascii").splitlines():
        require(line.count("=") == 1, "Alcatel apps runtime configuration is malformed")
        key, value = line.split("=", 1)
        require(key not in fields, "Alcatel apps runtime configuration has duplicate fields")
        fields[key] = value
    expected = {"board": args.target, "architecture": args.kernel_arch,
                "start_sector": str(partitions["system"]["start_sector"]),
                "num_sectors": str(partitions["system"]["num_sectors"]),
                "filesystem_uuid": apps.get("filesystem_uuid"), "release_id": apps.get("release_id"),
                "manifest_sha256": apps.get("manifest_sha256")}
    # New Pixi7 releases must bind the complete verity parameters into the boot
    # config. The old schema is retained only for inspection of old packages.
    verity = apps.get("verity")
    if verity is not None:
        require(isinstance(verity, dict) and set(verity) ==
                {"verity_data_blocks", "verity_root_hash", "verity_salt"},
                "Alcatel verity report has invalid fields")
        expected.update(verity)
    require(fields == expected, "Alcatel boot-pinned apps identity differs from the built filesystem")
    if verity is not None:
        location = Path(__file__).resolve().parents[1] / "alcatel-9006w/apps_verity.py"
        spec = importlib.util.spec_from_file_location("diamond_release_apps_verity", location)
        verifier = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(verifier)
        require(apps.get("verity_full_verification") == "passed" and apps.get("veritysetup_verification") == "passed",
                "Alcatel apps verity seal was not independently verified")
        verifier.verify(staged / "diamond-apps.img", fields)
    require(bool(re.fullmatch(r"[0-9a-f]{64}", fields["release_id"]))
            and bool(re.fullmatch(r"[0-9a-f]{64}", fields["manifest_sha256"]))
            and str(uuid.UUID(fields["filesystem_uuid"])) == fields["filesystem_uuid"]
            and uuid.UUID(fields["filesystem_uuid"]).int != 0, "Alcatel apps identity is malformed")
    require(boot.get("runtime", {}).get("apps_mount_config_sha256") == config["sha256"]
            and boot.get("runtime", {}).get("apps_mount_mode") == "ro,noload,nodev,nosuid",
            "Alcatel boot image does not pin the matching read-only apps configuration")
    kernel = json_file(staged / "kernel-build-manifest.json")
    require(isinstance(apps.get("kernel_sha256"), str) and bool(re.fullmatch(r"[0-9a-f]{64}", apps["kernel_sha256"]))
            and isinstance(apps.get("kernel_release"), str) and bool(re.fullmatch(r"[A-Za-z0-9._+-]{1,128}", apps["kernel_release"]))
            and apps.get("kernel_sha256") == kernel.get("kernel", {}).get("sha256")
            and apps.get("kernel_release") == (kernel.get("kernel_release") or kernel.get("release")),
            "Alcatel apps image targets a different compiled kernel")
    return apps


def alcatel_details(args, staged):
    board_input = Path(getattr(args, "board_input", None) or getattr(args, "device", None) or args.capture)
    captured = json_file(board_input)
    portable = captured.get("schema") == "diamond.device-model.v1"
    if portable:
        location = Path(__file__).resolve().parents[1] / "alcatel-9006w/device_profile.py"
        spec = importlib.util.spec_from_file_location("diamond_release_device_profile", location)
        profile = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(profile)
        model = profile.load_device(board_input)
        capture = {**model["storage"], "device": model["firmware"], "partitions": [
            {key: part[key] for key in ("name", "start_sector", "num_sectors")} for part in model["storage"]["partitions"]]}
        expected_binding = profile.binding(board_input)
    else:
        capture = captured
        expected_binding = {"capture_sha256": sha256(board_input), "disk_guid": capture.get("disk_guid")}
    partitions = {}
    for label in ("boot", "system"):
        matches = [p for p in capture["partitions"] if p["name"] == label]
        require(len(matches) == 1, f"capture does not identify exactly one {label} partition")
        partitions[label] = matches[0]
    images = {
        "diamond": image_record(staged, args.output_name,
                                ("boot", partitions["boot"]["start_sector"], partitions["boot"]["num_sectors"])),
    }
    # A separate optional action preserves compatibility with already built
    # boot/apps packages. Current r22 builds always create this flashable file.
    if (staged / "splash.img").exists():
        splash = json_file(staged / "splash-image.json")
        found = [p for p in capture["partitions"] if p["name"] == "splash"]
        require(found == [{"name": "splash", "start_sector": 4915200, "num_sectors": 16384}],
                "capture differs from the inspected 9006W splash layout")
        splash_binding = expected_binding if portable else {"capture_sha256": sha256(board_input)}
        require(all(splash.get(key) == value for key, value in splash_binding.items())
                and splash.get("partition") == found[0]
                and splash.get("hardware_display_tested") is False,
                "splash is not bound to this captured board")
        images["splash"] = image_record(staged, "splash.img", ("splash", 4915200, 16384))
        require(images["splash"]["size_bytes"] == 1843712
                and images["splash"]["sha256"] == splash.get("image_sha256"),
                "raw splash image differs from its report")
    boot = json_file(staged / (args.output_name + ".json"))
    if getattr(args, "board_only", False):
        runtime = boot.get("runtime", {})
        require(runtime.get("apps_mount_config_sha256") is None and not runtime.get("full_application_runtime"),
                "Alcatel board-only boot unexpectedly requires an apps image")
        apps = {}
    else:
        images["apps"] = image_record(staged, "diamond-apps.img",
                                      ("system", partitions["system"]["start_sector"], partitions["system"]["num_sectors"]))
        apps = _validate_alcatel_apps(args, staged, expected_binding, portable, partitions, images, boot)
    loader = dict(file_record(staged, "prog_firehose.mbn"), kind="firehose")
    read_mode = apps.get("read_mode", capture.get("device", {}).get("read_mode", "direct"))
    require(read_mode in ("direct", "standard") and read_mode == capture.get("device", {}).get("read_mode", "direct"),
            "Alcatel Firehose read mode differs from its captured device profile")
    loader["read_mode"] = read_mode
    expected_loader = capture.get("device", {}).get("programmer_sha256")
    require(expected_loader == loader["sha256"], "Alcatel programmer differs from the validated capture programmer")
    if portable:
        layout = dict(profile.runtime_layout(model), validation="model-gpt-crc",
                      device_profile_sha256=expected_binding["device_profile_sha256"])
        gpt = model["storage"]["gpt"]
        array_sectors = (gpt["entry_count"] * gpt["entry_size"] + 511) // 512
        layout["gpt_primary"] = {"start_sector": 0, "num_sectors": gpt["primary_entries_lba"] + array_sectors}
        layout["gpt_backup"] = {"start_sector": gpt["backup_entries_lba"],
                                "num_sectors": layout["disk_sectors"] - gpt["backup_entries_lba"]}
        require("emmc_bootlog" not in boot, "portable model must not enable an unbound persistent boot-tail writer")
        return images, loader, layout
    layout = {"disk_guid": capture["disk_guid"], "disk_sectors": capture["disk_sectors"]}
    require(type(layout["disk_sectors"]) is int and 0 < layout["disk_sectors"] < 2**64,
            "Alcatel captured disk sector count is invalid")
    for side in ("primary", "backup"):
        record = capture["gpt"][side]
        require(type(record["start_sector"]) is int and type(record["num_sectors"]) is int
                and record["start_sector"] >= 0 and 0 < record["num_sectors"] <= 16384
                and record["start_sector"] + record["num_sectors"] <= layout["disk_sectors"]
                and re.fullmatch(r"[0-9a-f]{64}", record["sha256"]), "Alcatel captured GPT record is invalid")
        layout["gpt_" + side] = {key: record[key] for key in ("start_sector", "num_sectors", "sha256")}
    return images, loader, layout


def split(args, staged, package, reports, source_files, write_checksums, verify_checksums):
    """Consume an already verified internal package and return a portable pair."""
    require(not (staged / "release.json").exists() and not (staged / "release-binding.json").exists(),
            "expected a complete internal build export, not an already split release")
    source = json_file(staged / "kernel-source.json")
    require(source.get("board") == args.target and source.get("architecture") == args.architecture
            and source.get("kernel_arch") == args.kernel_arch and source.get("kernel_only") is args.kernel_only,
            "release source receipt differs from the requested build")
    manifest = {"schema": SCHEMA, "board": args.target, "architecture": args.architecture,
                "kernel_arch": args.kernel_arch, "kernel_only": args.kernel_only,
                "kernel": {key: source[key] for key in ("url", "branch", "commit", "version")}}
    require(bool(re.fullmatch(r"[0-9a-f]{40}", manifest["kernel"]["commit"])), "release source commit is invalid")
    keep = set()
    board_only = getattr(args, "board_only", False)
    if board_only:
        manifest["role"] = "board-only"
        require(not any(path.name in {"diamond-apps.img", "apps.img", "apps-image.json", "apps-build.json",
                                     "apps-runtime.conf", "application-runtime.json", "rawprogram-apps.xml",
                                     "rawprogram-apps.xml.json"} for path in source_files),
                "unexpected apps artifact in a board-only release")
    shared = (not args.kernel_only and not board_only and
              architecture_layout(getattr(args, "package_dir", None), args.target, args.kernel_arch))
    if not args.kernel_only:
        if not board_only:
            keep.add("diamond-apps.img")
        if args.target == "j36-ultra":
            manifest["images"] = {"diamond": image_record(staged, "boot.img", J36_BOOT)}
            if not board_only:
                manifest["images"]["apps"] = j36_apps_record(staged, shared)
            manifest["images"]["splash"] = image_record(staged, "diamond-lk.img", J36_SPLASH)
            manifest["loader"] = dict(file_record(staged, "MVIIFlash.bin"), kind="mvii-feed")
            keep.update(("boot.img", "MVIIFlash.bin", "diamond-lk.img", "firmware-version.txt"))
            if board_only or getattr(args, "raw_images_only", False):
                require("update.ctw" not in {p.relative_to(staged).as_posix() for p in source_files},
                        "raw J36 package unexpectedly contains update.ctw")
            else:
                keep.add("update.ctw")
        else:
            manifest["images"], manifest["loader"], manifest["layout"] = alcatel_details(args, staged)
            boot_report = json_file(staged / (args.output_name + ".json"))
            if "emmc_bootlog" in boot_report:
                log = boot_report["emmc_bootlog"]
                require(isinstance(log, dict) and isinstance(log.get("profile"), dict),
                        "Alcatel persistent bootlog report is malformed")
                profile, boot = log["profile"], manifest["images"]["diamond"]
                require(type(log.get("image_limit_bytes")) is int
                        and type(log.get("reserved_boot_tail_bytes")) is int
                        and log["reserved_boot_tail_bytes"] == 2 * 1024 * 1024
                        and profile.get("partition_name") == "boot"
                        and profile.get("partition_start_sector") == boot["start_sector"]
                        and profile.get("partition_num_sectors") == boot["partition_sectors"]
                        and profile.get("tail_size_bytes") == log["reserved_boot_tail_bytes"]
                        and profile.get("tail_offset_bytes") == log.get("image_limit_bytes")
                        and log["image_limit_bytes"] + log["reserved_boot_tail_bytes"] == boot["partition_sectors"] * 512
                        and boot["size_bytes"] <= log["image_limit_bytes"],
                        "Alcatel boot image overlaps or disagrees with its reserved log tail")
                identity = log.get("image_id")
                require(log.get("compiled_logger") is True
                        and type(log.get("kernel_logger_enabled")) is bool
                        and log["kernel_logger_enabled"] is (identity is not None)
                        and (identity is None or isinstance(identity, str)
                             and bool(re.fullmatch(r"[0-9a-f]{32}", identity))
                             and identity != "0" * 32)
                        and profile.get("format") == "linux-pstore-zone-console-le32",
                        "Alcatel persistent bootlog identity is invalid")
                manifest["reserved_boot_tail_bytes"] = log["reserved_boot_tail_bytes"]
                manifest["emmc_bootlog"] = {"image_id": log["image_id"],
                                           "enabled": log["kernel_logger_enabled"],
                                           "format": profile["format"],
                                           "tail_offset_bytes": log["image_limit_bytes"]}
            keep.update((args.output_name, "prog_firehose.mbn", "firmware-version.txt"))
            if "splash" in manifest["images"]:
                keep.add("splash.img")
        for name in keep:
            file_record(staged, name)
    else:
        manifest["images"] = {}
    if not args.kernel_only and (staged / "ctw-version.txt").is_file():
        keep.add("ctw-version.txt")
    if shared:
        # release.json binds the external image by digest and size. SHA256SUMS
        # continues to inventory only the files inside the board directory.
        manifest["images"]["apps"]["filename"] = SHARED_APPS
    # A deterministic ID binds board, kernel, images and loader without making
    # the portable package depend on external report paths.
    manifest["release_id"] = hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    package.mkdir()
    reports.mkdir()
    for path in source_files:
        relative = path.relative_to(staged)
        if shared and relative.as_posix() == "diamond-apps.img":
            continue
        destination = package / relative if relative.as_posix() in keep else reports / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Both are private staging directories on the same filesystem in the
        # normal pipeline. Final publication makes independent copies below.
        try:
            os.link(path, destination)
        except OSError:
            shutil.copy2(path, destination)
    binding = {"schema": "diamond.build-reports.v1", "release_id": manifest["release_id"],
               "board": args.target, "architecture": args.architecture, "kernel_arch": args.kernel_arch}
    (reports / "release-binding.json").write_text(json.dumps(binding, indent=2, sort_keys=True) + "\n")
    write_checksums(reports)
    manifest["reports_sha256"] = sha256(reports / "SHA256SUMS")
    (package / "release.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    write_checksums(package)
    verify_checksums(reports)
    verify_checksums(package)
    return manifest


def publish_pair(package, reports, package_destination, reports_destination, work, verify_checksums,
                 shared_image=None):
    """Commit a board release and optional architecture image under one publication lock."""
    sources = [(package, package_destination)]
    if reports is not None:
        sources.insert(0, (reports, reports_destination))
    shared = None
    guard = nullcontext()
    manifest = json_file(package / "release.json")
    if shared_image is not None:
        from build_cache import lock
        arch = manifest.get("kernel_arch", manifest["architecture"])
        destination = apps_path(package_destination, manifest["board"], arch)
        record = manifest["images"]["apps"]
        require(record["filename"] == SHARED_APPS and not shared_image.is_symlink()
                and shared_image.is_file() and shared_image.stat().st_size == record["size_bytes"],
                "invalid shared application image")
        shared = (shared_image, destination, record["sha256"])
        guard = lock(apps_lock_path(destination))
    with guard:
        # Signing belongs on the publishing host. Never send the signing key
        # to a VM, a board builder, or an application chroot.
        sign = False
        if ((shared or manifest.get("role") == "board-only") and
                (package / "ctw-version.txt").is_file() and not (package / "update.ctw").exists()):
            import update_package
            sign = update_package.signing_enabled()
            if sign:
                bits = 64 if manifest.get("kernel_arch", manifest["architecture"]) == "arm64" else 32
                update_package.sign_boot(package, bits, manifest["board"])
                write_checksums(package)
        _publish(sources, shared, verify_checksums)
        if sign and shared:
            update_package.sign_apps(destination, bits)
    print(f"Published images: {package_destination}", flush=True)
    if reports is not None:
        print(f"Build reports: {reports_destination}", flush=True)


def _remove(path):
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()


def publish_shared_image(source, destination, digest):
    """Caller holds the architecture publication lock."""
    _publish([], (source, destination, digest), verify_checksums)


def _publish(sources, shared, verify_checksums):
    """Stage every output on its destination filesystem before replacing any of them."""
    for source, destination in sources:
        verify_checksums(source)
        require(not destination.is_symlink() and (not destination.exists() or destination.is_dir()),
                f"release destination is not a regular directory: {destination}")
    token = uuid.uuid4().hex
    prepared = []
    previous = []
    installed = []
    committed = False
    try:
        if shared is not None:
            source, destination, digest = shared
            require(not destination.is_symlink() and (not destination.exists() or destination.is_file()),
                    f"shared image is not a regular file: {destination}")
            checksum = apps_checksum_path(destination)
            if destination.is_file() and sha256(destination) == digest:
                print(f"Reusing {destination}", flush=True)
            else:
                fd, name = tempfile.mkstemp(prefix=".diamond-apps-", dir=publication_dir(destination))
                os.close(fd)
                new = Path(name)
                prepared.append((new, destination))
                shutil.copy2(source, new)
                require(sha256(new) == digest, "shared apps image differs from the board release")
            # Give raw flashers an independent digest, even if a previous signed
            # index remains on disk. Successful signing retires this sidecar.
            if not checksum.exists() or checksum.read_bytes() != apps_checksum(digest):
                fd, name = tempfile.mkstemp(prefix=".diamond-apps-", dir=publication_dir(destination))
                prepared.append((Path(name), checksum))
                with os.fdopen(fd, "wb") as stream:
                    stream.write(apps_checksum(digest))
        # Complete copies before moving either current directory. Each final
        # rename occurs on its destination filesystem.
        for source, destination in sources:
            destination.parent.mkdir(parents=True, exist_ok=True)
            new = Path(tempfile.mkdtemp(prefix=".diamond-release-", dir=publication_dir(destination)))
            prepared.append((new, destination))
            shutil.copytree(source, new, dirs_exist_ok=True)
            verify_checksums(new)
        for new, destination in prepared:
            if destination.exists():
                backup = publication_dir(destination) / (".diamond-previous-" + token + "-" + destination.name)
                os.replace(destination, backup)
                previous.append((backup, destination))
            os.replace(new, destination)
            installed.append(destination)
        committed = True
    except BaseException:
        for destination in reversed(installed):
            _remove(destination)
        for backup, destination in reversed(previous):
            os.replace(backup, destination)
        raise
    finally:
        for new, _ in prepared:
            if new.exists():
                _remove(new)
    if committed:
        # Rollback copies are transaction-local, not historical releases.
        # Both verified outputs are now installed; discard the old pair.
        for backup, _ in previous:
            discard_previous(backup)


def discard_previous(backup):
    """Delete only this transaction's rollback directory after commitment."""
    try:
        _remove(backup)
    except OSError as exc:
        # The new publication is already committed. Report a cleanup failure
        # without rolling it back or creating another archival copy.
        print(f"Warning: previous release cleanup failed for {backup}: {exc}", flush=True)
