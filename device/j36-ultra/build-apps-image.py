#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Create a compact ext4 apps filesystem within the unchanged J36 ANDROID slot.

Only a private temporary regular file is passed to e2fsprogs. Compact images
start at a content-derived size with a proportional inode budget and no journal,
then are checked, shrunk by resize2fs and rounded to a whole MiB. Both board
runtimes mount these apps read-only; mutable application data lives elsewhere.
Legacy J36 migration images retain their original full-size filesystem policy.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import tempfile
import uuid


MIB = 1 << 20
BLOCK_BYTES = 4096
PARTITION_BYTES = 1200 * MIB
DEFAULT_HEADROOM_MIB = 0
LABEL = b"DIAMOND_APPS"


def inventory(source):
    """Count source objects without following symlinks, and detect concurrent edits.

    The fingerprint covers names and lstat metadata, not file content. atime is
    deliberately excluded because e2fsprogs reads these files while populating.
    Filesystem usage is measured independently from the completed superblock.
    """
    counts = {"regular_files": 0, "unique_regular_files": 0,
              "directories": 0, "symlinks": 0,
              "regular_file_bytes": 0, "unique_regular_file_bytes": 0,
              "regular_file_block_bytes": 0, "directory_block_budget_bytes": 0,
              "symlink_block_budget_bytes": 0, "xattr_block_budget_bytes": 0,
              "extended_attribute_value_bytes": 0}
    unique = set()
    attribute_inodes = set()
    records = []
    pending = [source]
    while pending:
        path = pending.pop()
        info = path.lstat()
        mode = info.st_mode
        record = [os.fsdecode(path.relative_to(source)), mode, info.st_size,
                  info.st_mtime_ns, info.st_dev, info.st_ino, info.st_nlink]
        # mke2fs -d also copies extended attributes. Account for their storage
        # rather than assuming empty regular files consume no data blocks.
        # Small attributes may fit in the inode; reserving one external block
        # is conservative and the final resize removes unused construction space.
        attributes = []
        attribute_bytes = 32  # external ext4 attribute-block header
        attribute_values = 0
        for name in sorted(os.listxattr(path, follow_symlinks=False)):
            value = os.getxattr(path, name, follow_symlinks=False)
            attributes.append([name, hashlib.sha256(value).hexdigest()])
            attribute_bytes += ((16 + len(os.fsencode(name)) + 3) // 4 * 4
                                + (len(value) + 3) // 4 * 4)
            attribute_values += len(value)
        record.append(attributes)
        identity = (info.st_dev, info.st_ino)
        if attributes and identity not in attribute_inodes:
            counts["extended_attribute_value_bytes"] += attribute_values
            counts["xattr_block_budget_bytes"] += (
                attribute_bytes + BLOCK_BYTES - 1) // BLOCK_BYTES * BLOCK_BYTES
            attribute_inodes.add(identity)
        if stat.S_ISDIR(mode):
            counts["directories"] += 1
            children = sorted(path.iterdir(), reverse=True)
            pending.extend(children)
            # ext4 directory entries contain an eight-byte header and a
            # four-byte-aligned name. Include . and .. plus one index/slack
            # block per directory; this is construction space, not final
            # padding. Names are measured as filesystem bytes.
            entries = 24 + sum((8 + len(os.fsencode(child.name)) + 3) // 4 * 4
                               for child in children)
            counts["directory_block_budget_bytes"] += (
                (entries + BLOCK_BYTES - 1) // BLOCK_BYTES + 1) * BLOCK_BYTES
        elif stat.S_ISREG(mode):
            counts["regular_files"] += 1
            counts["regular_file_bytes"] += info.st_size
            identity = (info.st_dev, info.st_ino)
            if identity not in unique:
                counts["unique_regular_files"] += 1
                counts["unique_regular_file_bytes"] += info.st_size
                counts["regular_file_block_bytes"] += (
                    info.st_size + BLOCK_BYTES - 1) // BLOCK_BYTES * BLOCK_BYTES
                unique.add(identity)
        elif stat.S_ISLNK(mode):
            counts["symlinks"] += 1
            target = os.readlink(path)
            record.append(target)
            length = len(os.fsencode(target))
            # The inline inode area holds a terminating NUL too: a 60-byte
            # target already needs a block with this ext4 creation policy.
            if length >= 60:
                counts["symlink_block_budget_bytes"] += (
                    length + BLOCK_BYTES - 1) // BLOCK_BYTES * BLOCK_BYTES
        else:
            raise ValueError(f"Unsupported object in apps source: {path}")
        records.append(record)
    counts["metadata_sha256"] = hashlib.sha256(
        json.dumps(records, ensure_ascii=True, separators=(",", ":")).encode()
    ).hexdigest()
    return counts, unique


def compact_construction(source, partition_bytes):
    """Budget initial ext4 geometry from content, never from slot capacity.

    resize2fs -M may retain a large minimum when the populated filesystem starts
    at the full partition size, even when most blocks are free. A small initial
    geometry also avoids partition-proportional inode tables. The allowance
    below covers filesystem metadata while constructing the image; it is
    removed by the later shrink. e2fsprogs remains authoritative for fit.
    """
    objects = source["unique_regular_files"] + source["directories"] + source["symlinks"]
    # Reserved ext4 inodes and lost+found need space too. A small bounded extra
    # budget tolerates metadata allocation without reserving tens of thousands
    # of unused inodes for a read-only release.
    inode_slack = min(256, max(16, (objects + 31) // 32))
    inodes = max(128, (objects + 16 + inode_slack + 15) // 16 * 16)
    content_blocks = sum(source[key] for key in (
        "regular_file_block_bytes", "directory_block_budget_bytes",
        "symlink_block_budget_bytes", "xattr_block_budget_bytes"))
    allowance = max(8 * MIB, min(64 * MIB, content_blocks // 20))
    requested = max(16 * MIB, content_blocks + inodes * 256 + allowance)
    requested = (requested + MIB - 1) // MIB * MIB
    return {"initial_bytes": min(requested, partition_bytes),
            "requested_initial_bytes": requested, "requested_inodes": inodes,
            "estimated_content_block_bytes": content_blocks,
            "construction_allowance_bytes": allowance,
            "limited_by_partition_capacity": requested > partition_bytes}


def destination(path, source, source_inodes):
    path = Path(path).expanduser()
    # Resolve parent directories, but never dereference a destination symlink.
    if path.is_symlink():
        raise ValueError(f"Refusing a symlink destination: {path}")
    path = path.parent.resolve() / path.name
    if path == source or path.is_relative_to(source) or source.is_relative_to(path):
        raise ValueError(f"Destination overlaps the apps source: {path}")
    if path.exists():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"Destination is not a regular file: {path}")
        if (info.st_dev, info.st_ino) in source_inodes:
            raise ValueError(f"Destination aliases an apps source file: {path}")
    return path


def run(command):
    result = subprocess.run([str(arg) for arg in command], text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        detail = (result.stdout + result.stderr).strip()
        raise RuntimeError(f"{Path(command[0]).name} failed ({result.returncode}):\n{detail[-6000:]}")
    return result.stdout + result.stderr


def filesystem_info(image, partition_bytes=None):
    if partition_bytes is None:
        partition_bytes = PARTITION_BYTES
    with image.open("rb") as stream:
        stream.seek(1024)
        sb = stream.read(1024)
    if len(sb) != 1024 or struct.unpack_from("<H", sb, 56)[0] != 0xEF53:
        raise ValueError("Apps image has no valid ext4 superblock")
    word = lambda at: struct.unpack_from("<I", sb, at)[0]
    log_block_bytes = word(24)
    if log_block_bytes != 2:
        raise ValueError(f"Unexpected apps filesystem block-size exponent: {log_block_bytes}")
    block_bytes = BLOCK_BYTES
    blocks, free = word(4), word(12)
    if word(96) & 0x80:  # EXT4_FEATURE_INCOMPAT_64BIT
        blocks |= word(336) << 32
        free |= word(344) << 32
    label = sb[120:136].rstrip(b"\0")
    if label != LABEL or not blocks or free > blocks:
        raise ValueError("Invalid apps filesystem label or block accounting")
    if not (struct.unpack_from("<H", sb, 58)[0] & 1):
        raise ValueError("Apps filesystem is not marked clean")
    size = blocks * block_bytes
    if size > partition_bytes or size != image.stat().st_size:
        raise ValueError("Apps filesystem does not match its bounded regular image file")
    return {"label": label.decode(), "uuid": str(uuid.UUID(bytes=sb[104:120])), "block_bytes": block_bytes,
            "total_blocks": blocks, "free_blocks": free,
            "filesystem_bytes": size, "free_bytes": free * block_bytes,
            "used_bytes": (blocks - free) * block_bytes,
            "total_inodes": word(0), "free_inodes": word(16),
            "has_journal": bool(word(92) & 0x4), "journal_inode": word(224)}


def build(source, output, *, mode="compact", headroom_mib=DEFAULT_HEADROOM_MIB,
          report=None, partition_bytes=None, board="j36-ultra"):
    if partition_bytes is None:
        partition_bytes = PARTITION_BYTES
    if (type(partition_bytes) is not int or partition_bytes < 16 * MIB
            or partition_bytes > 8 * 1024 * MIB or partition_bytes % MIB):
        raise ValueError("Apps partition capacity must be a whole MiB from 16 MiB through 8 GiB")
    if board not in ("j36-ultra", "alcatel-pixi7", "joinet-j13", "diamond-tablet"):
        raise ValueError("Unknown apps filesystem board profile")
    if board != "j36-ultra" and mode != "compact":
        raise ValueError("The tablet apps filesystem uses compact mode")
    if mode not in ("compact", "legacy"):
        raise ValueError("J36_APPS_IMAGE_MODE must be compact or legacy")
    if isinstance(headroom_mib, bool) or not isinstance(headroom_mib, int) or not 0 <= headroom_mib <= 256:
        raise ValueError("Apps headroom must be an integer from 0 through 256 MiB")
    source = Path(source).expanduser().resolve()
    if not source.is_dir():
        raise ValueError(f"Apps source is not a directory: {source}")
    before, source_inodes = inventory(source)
    construction = compact_construction(before, partition_bytes) if mode == "compact" else None
    output = destination(output, source, source_inodes)
    report = destination(report or output.parent / "apps-image.json", source, source_inodes)
    if report == output or (report.exists() and output.exists() and os.path.samefile(report, output)):
        raise ValueError("Image and report destinations must be different files")
    if report.parent != output.parent:
        raise ValueError("The apps image and its report must be in the same directory")
    tools = {}
    for name in ("mke2fs", "e2fsck", "resize2fs"):
        tools[name] = shutil.which(name)
        if not tools[name]:
            raise ValueError(f"Missing {name}; install the e2fsprogs build dependency")
    version = run([tools["mke2fs"], "-V"]).strip()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".apps-image-", dir=output.parent) as directory:
        temporary = Path(directory)
        image = temporary / "diamond-apps.img"
        initial_bytes = construction["initial_bytes"] if construction else partition_bytes
        with image.open("xb") as stream:
            stream.truncate(initial_bytes)
        command = [tools["mke2fs"], "-q", "-F", "-t", "ext4", "-b", BLOCK_BYTES,
                   "-m", "0", "-L", LABEL.decode()]
        if construction:
            # Both internal apps runtimes are read-only and updates replace the
            # complete image. Keep journaling for legacy migration images only.
            # The J13's Linux 3.4 ext4 predates metadata checksums and the
            # orphan file. Select an explicit feature set for that reader.
            features = ("none,ext_attr,resize_inode,dir_index,filetype,extent,sparse_super,large_file,extra_isize"
                        if board in ("joinet-j13", "diamond-tablet") else "^has_journal")
            command += ["-O", features, "-I", "256", "-N", construction["requested_inodes"]]
        # truncate creates a sparse file. mke2fs can run out of backing storage
        # even when the target ext4 filesystem has plenty of room.
        available = shutil.disk_usage(temporary).free
        try:
            run([*command, "-d", source, image])
        except RuntimeError as exc:
            remaining = shutil.disk_usage(temporary).free
            raise RuntimeError(
                f"{exc}\nBuild filesystem at {output.parent} had {available // MIB} MiB free "
                f"before mke2fs and {remaining // MIB} MiB at failure. "
                f"Initial ext4 image {initial_bytes // MIB} MiB, "
                f"maximum ext4 size {partition_bytes // MIB} MiB."
            ) from None
        run([tools["e2fsck"], "-fn", image])
        initial = filesystem_info(image, partition_bytes)
        minimum = None
        added_headroom = 0
        limited = False
        if mode == "compact":
            run([tools["resize2fs"], "-M", image])
            run([tools["e2fsck"], "-fn", image])
            minimum = filesystem_info(image, partition_bytes)["filesystem_bytes"]
            desired = ((minimum + headroom_mib * MIB + MIB - 1) // MIB) * MIB
            target = min(desired, partition_bytes)
            limited = target < desired
            if target < minimum:
                raise ValueError("Minimum apps filesystem exceeds the verified partition capacity")
            if target != minimum:
                run([tools["resize2fs"], image, target // BLOCK_BYTES])
            added_headroom = target - minimum
        run([tools["e2fsck"], "-fn", image])
        final = filesystem_info(image, partition_bytes)
        if mode == "compact" and final["has_journal"]:
            raise ValueError("Compact read-only apps filesystem unexpectedly has a journal")
        if final["filesystem_bytes"] % MIB:
            raise ValueError("Published apps image must be aligned to one MiB")
        if mode == "legacy" and final["filesystem_bytes"] != partition_bytes:
            raise ValueError("Legacy apps image must fill the verified partition capacity")
        after, _ = inventory(source)
        if after != before:
            raise ValueError("Apps source changed during image creation; previous outputs were preserved")
        with image.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        receipt = {
            "schema": {"j36-ultra": "diamond.j36.apps-image.v1", "alcatel-pixi7": "diamond.alcatel.apps-image.v1",
                       "joinet-j13": "diamond.j13.apps-image.v1",
                       "diamond-tablet": "diamond.tablet.apps-image.v1"}[board],
            "board": board, "mode": mode,
            "layout_policy": "content-sized-readonly-v2" if construction else "legacy-full-slot-v1",
            "construction": construction,
            "partition_capacity_bytes": partition_bytes,
            "image_bytes": final["filesystem_bytes"], "image_sha256": digest,
            "bytes_saved_against_full_slot": partition_bytes - final["filesystem_bytes"],
            "resize2fs_minimum_bytes": minimum,
            "requested_extra_headroom_bytes": headroom_mib * MIB if mode == "compact" else 0,
            "added_after_minimum_bytes": added_headroom,
            "headroom_limited_by_partition_capacity": limited,
            "filesystem": final, "initial_filesystem": initial,
            "source_inventory": before,
            "size_breakdown": {
                "image_bytes": final["filesystem_bytes"],
                "filesystem_used_bytes": final["used_bytes"],
                "filesystem_free_bytes": final["free_bytes"],
                "unique_source_file_bytes": before["unique_regular_file_bytes"],
                "note": "Source bytes are logical file lengths; filesystem use includes metadata and may save sparse extents. No application content was removed.",
            },
            "source_metadata_unchanged": True, "e2fsck": "passed",
            "mke2fs_version": version,
            "measurement_scope": "This actual staged tree and ext4 image; no browser size or performance comparison.",
            "compatibility": ("Read-only tablet userspace compatible with Linux 3.4 ext4 and dm-verity."
                              if board == "diamond-tablet" else
                              "Read-only J13 Linux 3.4 loop image in the data filesystem."
                              if board == "joinet-j13" else
                              "Capture-bound Alcatel system image; read-only apps runtime, no J36 signed-update format."
                              if board == "alcatel-pixi7" else
                              "Compact signed updates require the new verifier; raw writes retain the stock partition geometry."
                              if mode == "compact" else "Full-size image for the original J36CTW01 verifier."),
        }
        staged_report = temporary / "apps-image.json"
        staged_report.write_text(json.dumps(receipt, indent=2) + "\n")
        image.chmod(0o644)
        staged_report.chmod(0o644)
        for path in (image, staged_report):
            with path.open("rb") as stream:
                os.fsync(stream.fileno())
        # Each file is published atomically. The enclosing board pipeline
        # verifies and publishes the complete package directory as one unit.
        os.replace(image, output)
        os.replace(staged_report, report)
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--mode", choices=("compact", "legacy"),
                        default=os.environ.get("J36_APPS_IMAGE_MODE", "compact"))
    parser.add_argument("--headroom-mib", type=int, default=DEFAULT_HEADROOM_MIB)
    args = parser.parse_args(argv)
    try:
        receipt = build(args.source, args.output, mode=args.mode,
                        headroom_mib=args.headroom_mib, report=args.report)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Apps image build failed: {error}\n")
    print(f"Apps image: {receipt['mode']}, {receipt['image_bytes'] // MIB} MiB / "
          f"{PARTITION_BYTES // MIB} MiB slot, "
          f"{receipt['filesystem']['free_bytes'] // MIB} MiB free; e2fsck passed")


if __name__ == "__main__":
    main()
