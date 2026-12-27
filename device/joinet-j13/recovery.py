# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""File installation through the Joinet J13's stock recovery only."""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import re
import secrets
import subprocess
import tempfile

import package

BOARD = package.BOARD
BOOT = BOARD["boot"]
PROFILE = BOOT["stock_recovery"]
STOCK = package.ROOT / "firmware/joinet-j13"
ORIGINALS = {
    "diamond": ("stock-boot.img", BOOT["stock_boot_sha256"]),
    "splash": ("stock-boot_pic.bin", BOOT["stock_splash_sha256"]),
}
# These are relative to a private mount in the recovery RAM filesystem.
TARGETS = {
    "diamond": ("actb", "boot.img"),
    "splash": ("actb", "boot_pic.bin"),
    "apps": ("actd", "diamond/diamond-apps.img"),
}
VOLUMES = {"acta": (0, "vfat"), "actb": (8, "vfat"), "actd": (24, "ext4")}
RESERVE = 1024 * 1024


def verified_file(path, digest):
    if path.is_symlink() or not path.is_file() or package.release_package.sha256(path) != digest:
        raise ValueError(f"missing or mismatched J13 stock backup {path}")
    return path


def check_backups(directory):
    for vol in ("acta", "actb"):
        verified_file(directory / (vol + ".img"), PROFILE[vol + "_sha256"])
    for filename, digest in ORIGINALS.values():
        verified_file(directory / filename, digest)


def select_transport(devices, serial):
    # Recovery exposes a generic serial. Bind the whole operation to a single
    # ADB transport so a reconnect or a different tablet cannot inherit it.
    rows = [row for row in map(str.split, devices.splitlines())
            if len(row) >= 2 and row[1] == "recovery" and (not serial or row[0] == serial)
            and any(field.startswith("usb:") and len(field) > 4 for field in row[2:])]
    if len(rows) != 1:
        raise ValueError("connect one J13 in stock recovery. From Android use adb reboot recovery, "
                         "then run adb root in recovery")
    ids = [x.split(":", 1)[1] for x in rows[0] if x.startswith("transport_id:")]
    if len(ids) != 1 or not re.fullmatch("[1-9][0-9]*", ids[0]):
        raise ValueError("expected a USB recovery transport with an ADB transport ID")
    return ids[0]


def run_adb(*args, timeout=60):
    result = subprocess.run(["adb", *args], capture_output=True, text=True,
                            errors="replace", timeout=timeout)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "ADB failed")
    return result.stdout.strip()


class Recovery:
    def __init__(self, serial=None):
        self.transport = select_transport(run_adb("devices", "-l"), serial)

    def adb(self, *args, timeout=60):
        return run_adb("-t", self.transport, *args, timeout=timeout)

    def shell(self, command, timeout=60):
        # This adbd predates shell_v2. A failed command can still exit 0 on the host.
        # Only fixed commands, fixed filenames and local hex tokens enter the shell.
        marker = "J13_OK_" + secrets.token_hex(8)
        result = self.adb("shell", f"({command}) && echo {marker}", timeout=timeout)
        if not result.endswith(marker):
            raise RuntimeError("stock recovery command failed: " + (result or command))
        return result[:-len(marker)].strip()

    def sha(self, path):
        result = self.shell(f"busybox sha256sum {path}", timeout=1800).split()
        if len(result) != 2 or result[1] != path or not re.fullmatch("[0-9a-f]{64}", result[0]):
            raise ValueError(f"unexpected recovery checksum output for {path}")
        return result[0]

    def matches(self, path, expected):
        if self.sha(path) != expected:
            raise ValueError("SHA-256 mismatch for " + path)

    def unmounted(self):
        rows = self.shell("busybox cat /proc/self/mountinfo").splitlines()
        if not rows or any(len(row.split()) < 7 for row in rows):
            raise ValueError("cannot confirm recovery mount state")
        for row in rows:
            if row.split()[2] in {f"93:{minor}" for minor, _ in VOLUMES.values()}:
                raise ValueError("J13 boot, recovery and data volumes must be unmounted")

    def identify(self):
        expected = {
            "ro.product.model": PROFILE["model"],
            "ro.product.board": BOARD["soc"]["board"],
            "ro.product.device": BOARD["soc"]["device"],
            "ro.board.platform": BOARD["soc"]["platform"],
            "ro.build.version.incremental": BOARD["stock_build"]["incremental"],
            "ro.build.type": "userdebug",
        }
        props = self.shell("busybox grep '^ro\\.' /default.prop")
        actual = dict(line.split("=", 1) for line in props.splitlines() if "=" in line)
        if any(actual.get(k) != v for k, v in expected.items()):
            raise ValueError("unexpected J13 recovery build")
        if self.shell("busybox id -u") != "0":
            raise ValueError("run adb root in stock recovery, wait for reconnection and retry")
        self.matches("/etc/recovery.fstab", PROFILE["fstab_sha256"])
        kernel = json.loads((package.HERE / "kernel/stock.json").read_text())
        if self.shell("busybox cat /proc/version") != kernel["kernel_version"]:
            raise ValueError("unexpected J13 kernel")
        rows = [row.split() for row in self.shell("busybox cat /proc/partitions").splitlines()]
        for vol, (minor, _) in VOLUMES.items():
            size = BOARD["storage"]["observed_sizes_kib"][vol]
            device = f"/dev/block/{vol}"
            if ([row for row in rows if row and row[-1] == vol] != [["93", str(minor), str(size), vol]]
                    or self.shell(f"busybox stat -c '%t %T %F' {device}") != f"5d {minor:x} block special file"):
                raise ValueError("unexpected J13 logical storage layout for " + vol)
        self.unmounted()
        self.matches("/dev/block/acta", PROFILE["acta_sha256"])

    @contextmanager
    def mount(self, vol, *, writable=False):
        if vol not in ("actb", "actd"):
            raise ValueError("unexpected installation volume")
        self.unmounted()
        fs = VOLUMES[vol][1]
        point = "/tmp/j13-" + secrets.token_hex(8)
        mode = "rw" if writable else "ro"
        flags = mode + ",nodev,nosuid,noexec"
        if fs == "ext4" and not writable:
            flags += ",noload"
        device = "/dev/block/" + vol
        self.shell(f"busybox mkdir -m 700 {point}")
        try:
            self.shell(f"busybox mount -t {fs} -o {flags} {device} {point}")
            try:
                mounts = self.shell("busybox cat /proc/mounts").splitlines()
                if not any(row.split()[:3] == [device, point, fs] and
                           mode in row.split()[3].split(",") for row in mounts if len(row.split()) >= 4):
                    raise ValueError("recovery did not mount the expected filesystem")
                yield point
            finally:
                self.shell(f"busybox umount {point}", timeout=180)
        finally:
            self.shell(f"busybox rmdir {point}")

    def board_files(self, point):
        for name, key in (("boot_info.xml", "boot_info_sha256"), ("config.xml", "config_sha256")):
            self.matches(f"{point}/{name}", PROFILE[key])

    def available(self, point):
        fields = self.shell(f"busybox stat -f -c '%a %S' {point}").split()
        if len(fields) != 2 or not all(s.isdigit() for s in fields):
            raise ValueError("could not check space on the target filesystem")
        return int(fields[0]) * int(fields[1])

    def installed_sha(self, path):
        # Permit a stock restore when the target file itself is missing.
        exists = self.shell(f"test ! -L {path} && (test ! -e {path} || "
                            f"(test -f {path} && echo present))")
        return self.sha(path) if exists == "present" else None

    def inspect(self, *, apps=False):
        self.identify()
        with self.mount("actb") as point:
            self.board_files(point)
            result = {"board": BOARD["id"], "transport": "stock-recovery-adb",
                      "acta_sha256": PROFILE["acta_sha256"], "actb_free_bytes": self.available(point)}
            for name in ("boot.img", "boot_pic.bin"):
                result[name] = self.installed_sha(f"{point}/{name}")
        if apps:
            with self.mount("actd") as point:
                result["actd_free_bytes"] = self.available(point)
        return result

    def backup(self, output):
        """Capture only the two known factory FAT volumes. Never read user data."""
        if output.is_symlink() or output.exists():
            raise ValueError("choose a new backup directory")
        self.identify()
        with tempfile.TemporaryDirectory(dir=output.parent, prefix=".j13-capture-") as tmp:
            directory = Path(tmp) / "backup"
            directory.mkdir(mode=0o700)
            for vol in ("acta", "actb"):
                # The stock recovery lacks exec-out. Pull directly into a host file,
                # then independently hash the whole block device on the tablet.
                remote = "/dev/block/" + vol
                local = directory / (vol + ".img")
                self.adb("pull", remote, str(local), timeout=300)
                verified_file(local, PROFILE[vol + "_sha256"])
                self.matches(remote, PROFILE[vol + "_sha256"])
            with self.mount("actb") as point:
                self.board_files(point)
                for name, (filename, digest) in ORIGINALS.items():
                    self.adb("pull", f"{point}/{TARGETS[name][1]}", str(directory / filename), timeout=180)
                    verified_file(directory / filename, digest)
            self.unmounted()
            package.release_package.write_checksums(directory)
            directory.rename(output)

    def validate_path(self, point, component):
        if component == "apps":
            # No inherited symlink or user-writable directory on the data volume.
            parent = point + "/diamond"
            self.shell(f"test ! -L {parent} && (test ! -e {parent} || test -d {parent})")
            info = self.shell(f"if test -d {parent}; then busybox stat -c '%u %a' {parent}; fi")
            if info and info != "0 700":
                raise ValueError("expected /data/diamond to be a private root directory")
        else:
            self.board_files(point)
        path = point + "/" + TARGETS[component][1]
        self.shell(f"test ! -L {path} && (test ! -e {path} || test -f {path})")
        return path

    def check_previous_boot(self, expected):
        """Only use the automatic upgrade path for a recognized Diamond ramdisk."""
        with tempfile.TemporaryDirectory() as tmp, self.mount("actb") as point:
            local = Path(tmp) / "boot.img"
            self.adb("pull", self.validate_path(point, "diamond"), str(local), timeout=180)
            if package.release_package.sha256(local) != expected:
                raise ValueError("boot.img changed while preparing the update")
            _, kernel, ramdisk = package.BOOT["unpack"](local.read_bytes())
            if (package.BOOT["digest"](kernel) != BOOT["stock_kernel_sha256"]
                    or b"etc/j13-modules\0" not in ramdisk or b"sbin/diamond-target\0" not in ramdisk):
                raise ValueError("unrecognized installed boot image")
            package.apps_pin(ramdisk)
            return local.stat().st_size

    def replace(self, point, component, source, digest, expected, *, verify):
        dest = self.validate_path(point, component)
        if component != "apps" and self.installed_sha(dest) != expected:
            raise ValueError("installed firmware changed during the update")
        size = source.stat().st_size
        if self.available(point) < size + RESERVE:
            raise ValueError("insufficient free space for a staged copy. Existing file preserved")
        if component == "apps":
            self.shell(f"test -d {point}/diamond || busybox mkdir -m 700 {point}/diamond")
        # Keep the old file until a complete upload on the same filesystem
        # has been flushed. The boot ROM consumes the filename.
        staging = dest + ".new-" + secrets.token_hex(6)
        self.shell(f"test ! -e {staging} && test ! -L {staging}")
        renamed = False
        try:
            self.adb("push", str(source), staging, timeout=3600)
            if component == "apps":
                self.shell(f"busybox chmod 600 {staging}")
            self.shell("busybox sync", timeout=180)
            if verify:
                self.matches(staging, digest)
            elif self.shell(f"busybox stat -c %s {staging}") != str(size):
                raise ValueError("incomplete recovery upload. Existing file preserved")
            self.shell(f"busybox mv -f {staging} {dest} && busybox sync", timeout=180)
            renamed = True
        finally:
            if not renamed:
                self.shell(f"busybox rm -f {staging}")

    def install(self, component, source, digest, *, backup_dir=STOCK, restore=False, yes=False, verify=False):
        self.install_many([(component, source, digest)], backup_dir=backup_dir, restore=restore,
                          yes=yes, verify=verify)

    def install_many(self, updates, *, backup_dir=STOCK, restore=False, yes=False, verify=False):
        check_backups(backup_dir)
        info = self.inspect(apps=any(name == "apps" for name, _, _ in updates))
        # Preflight every destination on this pinned recovery transport before
        # asking for confirmation or remounting any volume read-write.
        pending = []
        for component, source, digest in updates:
            plan = self.plan_file(component, source, digest, backup_dir, restore, info)
            if plan:
                pending.append(plan)
        if not pending:
            return
        if not yes and input("Proceed with this file update? [y/N] ").strip().lower() not in ("y", "yes"):
            raise ValueError("cancelled before writing")
        for component, current, steps in pending:
            self.install_file(component, current, steps, verify)

    def plan_file(self, component, source, digest, backup_dir, restore, info):
        vol, name = TARGETS[component]
        if component == "apps":
            with self.mount(vol) as point:
                path = self.validate_path(point, component)
                current = self.installed_sha(path)
        else:
            current = info[name]
        if current == digest:
            print("The installed file already matches this SHA-256. No changes needed.")
            return
        steps = []
        available = info[vol + "_free_bytes"]
        required = source.stat().st_size + RESERVE
        if not restore and component == "diamond" and current != BOOT["stock_boot_sha256"]:
            if not current:
                raise ValueError("missing boot file. Restore it with diamond --stock first")
            previous_size = self.check_previous_boot(current)
            # Two large Diamond ramdisks may not fit together on the 48 MiB FAT.
            # Reinstall the stock backup first so every step uses rename.
            if available < required:
                filename, stock_sha = ORIGINALS["diamond"]
                stock = backup_dir / filename
                if available < stock.stat().st_size + RESERVE:
                    raise ValueError("insufficient space to stage even the stock boot file")
                available += previous_size - stock.stat().st_size
                steps.append((stock, stock_sha))
        if available < required:
            raise ValueError(f"not enough room to stage a replacement on {vol}. "
                             f"Need {required} bytes including the {RESERVE}-byte reserve, "
                             f"have {available} bytes after staging. Existing file preserved.")
        if steps:
            print("Limited boot space. Installing the smaller stock boot first.")
        steps.append((source, digest))
        print(f"Stock recovery verified. Will replace {vol}/{name}. Keep USB connected.")
        return component, current, steps

    def install_file(self, component, current, steps, verify):
        vol, name = TARGETS[component]
        digest = steps[-1][1]
        for path, expected in steps:
            if package.release_package.sha256(path) != expected:
                raise ValueError(f"source changed before uploading {name}")
            with self.mount(vol, writable=True) as point:
                self.replace(point, component, path, expected, current, verify=verify)
            if verify:
                with self.mount(vol) as point:
                    self.matches(self.validate_path(point, component), expected)
            self.unmounted()
            current = expected
            if current != digest:
                print("Stock boot installed. Staging the new Diamond boot.", flush=True)
        result = (f"Verified {vol}/{name} after remount." if verify else
                  f"Installed {vol}/{name}. Post-write verification skipped.")
        print(f"{result} The tablet remains in stock recovery.")
