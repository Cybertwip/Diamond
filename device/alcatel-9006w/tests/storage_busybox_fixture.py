#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Fake BusyBox for storage tests. Never creates nodes or mounts filesystems.

Mount visibility is modeled by copying only directories below STORAGE_FIXTURE.
All backing 'block devices' are ordinary fixture files. mount/umount/chown/sync
are never delegated to host commands.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(os.environ["STORAGE_FIXTURE"]).resolve()
CONFIG = json.loads((ROOT / "config.json").read_text())
STATE = ROOT / "mount-state.json"
mounts = json.loads(STATE.read_text()) if STATE.exists() else []
command, *args = sys.argv[1:]
with (ROOT / "calls.jsonl").open("a") as stream:
    stream.write(json.dumps([command, *args]) + "\n")


def inside(value):
    path = Path(value)
    # Do not resolve symlinks: copying must preserve the test's hostile link.
    if not path.is_absolute() or ROOT not in path.parents:
        raise RuntimeError(f"fixture command attempted a non-fixture path: {value}")
    return path


def replace(source, target):
    source, target = inside(source), inside(target)
    if target.is_symlink() or target.is_file():
        target.unlink()
    elif target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target, symlinks=True)


def publish():
    STATE.write_text(json.dumps(mounts))
    lines = [f"{100+i} 20 179:27 {record['root']} {record['target']} {record['mode']} - ext4 {record['device']} rw\n"
             for i, record in enumerate(mounts)]
    (ROOT / "proc/self/mountinfo").write_text("".join(lines))


if command == "id":
    print("0")
elif command in ("chmod", "chown"):
    for value in args[1:]:
        inside(value)
    # Record ownership requests; no privileged operation is performed.
elif command == "test" and args and args[0] == "-b":
    path = inside(args[1])
    sys.exit(0 if path.is_file() and path.name in ("mmcblk0", "mmcblk0p27") else 1)
elif command == "stat":
    path = inside(args[-1])
    if args[1] == "%u":
        print(1000 if CONFIG.get("foreign_owner") and path.name == "Diamond" else 0)
    elif args[1] == "%s":
        print(path.stat().st_size)
    elif args[1] == "%h":
        print(path.stat().st_nlink)
    else:
        raise RuntimeError(f"unexpected stat format: {args}")
elif command == "timeout":
    sys.exit(subprocess.run(args[1:], timeout=int(args[0])).returncode)
elif command == "dd":
    values = dict(value.split("=", 1) for value in args)
    if set(values) != {"if", "bs", "count"}:
        raise RuntimeError("tests permit only read-only bounded GPT dd")
    source = inside(values["if"])
    if source != ROOT / "dev/mmcblk0":
        raise RuntimeError("unexpected fixture block file")
    if CONFIG.get("dd_failure"):
        sys.exit(1)
    sys.stdout.buffer.write(source.read_bytes()[:int(values["bs"]) * int(values["count"])])
elif command == "sha256sum":
    print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest() + "  -")
elif command == "blkid":
    print(f'{inside(args[0])}: UUID="fixture" TYPE="{CONFIG.get("filesystem", "ext4")}"')
elif command == "mount":
    if args[0] == "--bind":
        source, target = inside(args[1]), inside(args[2])
        if CONFIG.get("fail_bind") == target.name:
            sys.exit(1)
        mode, root, device = "rw,nosuid,nodev,noexec", "/Diamond/" + target.name, str(ROOT / "dev/mmcblk0p27")
    else:
        if args[:3] != ["-t", "ext4", "-o"]:
            raise RuntimeError(f"unexpected fake mount: {args}")
        mode, device, target = args[3], args[4], inside(args[5])
        source, root = ROOT / "userdata", "/"
        if CONFIG.get("fail_mount") == mode.split(",")[0]:
            sys.exit(1)
    if any(record["target"] == str(target) for record in mounts):
        raise RuntimeError("test attempted to stack a mount")
    backup = ROOT / "backups" / str(len(list((ROOT / "backups").iterdir())))
    shutil.copytree(target, backup, symlinks=True)
    replace(source, target)
    mounts.append(dict(source=str(source), target=str(target), backup=str(backup), mode=mode, root=root, device=device))
    if root == "/" and mode.startswith("rw") and CONFIG.get("journal_replay"):
        diamond = target / "Diamond"
        if diamond.is_symlink() or diamond.is_file():
            diamond.unlink()
        elif diamond.exists():
            shutil.rmtree(diamond)
        if CONFIG["journal_replay"] == "file":
            diamond.write_text("journal-owned existing file")
        else:
            diamond.symlink_to(ROOT / "outside")
    publish()
elif command == "umount":
    target = inside(args[0])
    if CONFIG.get("fail_unmount") == target.name:
        sys.exit(1)
    matching = [record for record in mounts if record["target"] == str(target)]
    if len(matching) != 1:
        raise RuntimeError("attempted to unmount a nonexistent/ambiguous fixture mount")
    record = matching[0]
    if record["mode"].startswith("rw"):
        replace(target, record["source"])
    replace(record["backup"], target)
    mounts.remove(record)
    publish()
elif command == "sync":
    pass
elif command in ("cat", "mkdir", "tr", "grep", "awk", "readlink"):
    executable = shutil.which(command)
    if not executable:
        raise RuntimeError(f"missing ordinary host fixture helper: {command}")
    os.execv(executable, [executable, *args])
elif command == "rm":
    if args != ["-f", str(ROOT / "run/diamond-data/volume-device")]:
        raise RuntimeError(f"unexpected fixture removal: {args}")
    (ROOT / "run/diamond-data/volume-device").unlink(missing_ok=True)
else:
    raise RuntimeError(f"unmodeled storage operation: {command} {args}")
