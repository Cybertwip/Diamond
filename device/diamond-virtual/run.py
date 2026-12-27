#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Boot Diamond on QEMU virt or the ARM926 TV prototype on Versatile/PB."""
import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time

from guest import ARCH, CPIO, HERE, ROOT, sha256

TV = "vizio-m260va-mx"
TV_PROFILES = ("vizio-m260va", TV)
GALAXY = json.loads((HERE.parent / "samsung/boards.json").read_text())


def dimensions(board, native):
    if board == "diamond-virtual":
        return 1024, 600
    short, long = GALAXY[board]["panel"]
    # The touch dashboard runs in landscape. Keep the exact aspect ratio
    # while reducing the framebuffer blit cost under software emulation.
    return (long, short) if native else (long * 576 // short, 576)


def ext4(path, size, seed=None):
    if path.is_file() and not path.is_symlink():
        return
    mkfs = shutil.which("mkfs.ext4")
    if not mkfs:
        for prefix in ("/opt/homebrew/opt/e2fsprogs", "/usr/local/opt/e2fsprogs", "/usr", ""):
            candidate = Path(prefix + "/sbin/mkfs.ext4")
            if candidate.is_file():
                mkfs = str(candidate)
                break
    if not mkfs:
        raise ValueError("Install e2fsprogs to create virtual disks.")
    path.parent.mkdir(parents=True, exist_ok=True)
    # mkfs only ever sees a newly created, private regular file.
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        new = Path(tmp) / "new.raw"
        with new.open("xb") as f:
            f.truncate(size << 20)
        populate = ["-d", str(seed)] if seed else []
        subprocess.run([mkfs, "-q", "-F", *populate, new], check=True)
        os.link(new, path)


def disk(tag, path, *, readonly=False, snapshot=False):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected a regular {tag} image: {path}")
    options = f"if=none,format=raw,id={tag},file={str(path.absolute()).replace(',', ',,')}"
    if readonly:
        options += ",readonly=on"
    if snapshot:
        options += ",snapshot=on"
    return ["-drive", options, "-device", f"virtio-blk-device,drive={tag},serial=diamond-{tag}"]


def qemu_args(bits, package, width, height, args):
    cpu, program = {32: ("cortex-a15", "arm"), 64: ("cortex-a53", "aarch64")}[bits]
    params = (f"console=ttyAMA0 rdinit=/init panic=1 loglevel=4 diamond.profile={args.board} "
              f"diamond.battery={args.battery} diamond.charging={int(args.charging)} "
              f"diamond.rotation={args.rotation} diamond.smoke={int(args.smoke)}")
    return ["qemu-system-" + program, "-machine", "virt,gic-version=2,highmem=off", "-cpu", cpu,
            "-global", "virtio-mmio.force-legacy=false",
            "-m", "1024", "-smp", "1" if bits == 32 else "2", "-nodefaults", "-no-reboot", "-monitor", "none",
            "-kernel", str(package / "vmlinuz"), "-initrd", str(package / "initramfs.cpio.gz"),
            "-append", params,
            "-device", f"virtio-gpu-device,xres={width},yres={height}",
            "-device", "virtio-tablet-device", "-device", "virtio-keyboard-device",
            "-device", "virtio-rng-device",
            *(["-nic", "none"] if args.offline else
              ["-netdev", "user,id=net", "-device", "virtio-net-device,netdev=net"])]


def android32(cmd, package, tmp, args):
    """Run 32-bit Android native programs on the virtual board's ARM kernel."""
    runtime = args.android32
    data = args.android_data
    if not data:
        data = tmp / "probe"
        data.mkdir()
        (data / "run.sh").write_text("echo 'ARM32 Android shell started'\n")
    if data.is_dir() and not (data / "run.sh").is_file():
        raise ValueError("The Android data directory must contain run.sh")
    if runtime.is_dir():
        system = runtime / "system" if (runtime / "system/bin/linker").is_file() else runtime
        for rel in ("bin/linker", "lib/libc.so"):
            path = system / rel
            if not path.is_file() or path.is_symlink():
                raise ValueError(f"Missing Android ARM32 runtime file: {path}")
            with path.open("rb") as stream:
                header = stream.read(20)
            if header[:6] != b"\x7fELF\x01\x01" or header[18:20] != b"\x28\x00":
                raise ValueError(f"Expected ARM32 little-endian ELF: {path}")
        runtime = system
    for tag, source in (("system", runtime), ("test", data)):
        if source.is_dir():
            # Seed disposable disks using the same path as --sd. Budget for
            # metadata and the many small files in compiler SDKs.
            size = sum(p.lstat().st_size + 8192 for p in source.rglob("*"))
            image = tmp / (tag + ".raw")
            ext4(image, 64 + (size * 5 // 4 >> 20), source)
            source = image
        cmd += disk(tag, source, readonly=True)

    # The Android system, the test payload and the kernel stay read-only.
    # Append a different PID 1 without changing the dashboard package.
    initrd = tmp / "android32.cpio.gz"
    with initrd.open("xb") as out, (package / "initramfs.cpio.gz").open("rb") as original:
        shutil.copyfileobj(original, out)
        out.write(CPIO["pack_initramfs"]([
            ("init-android32", (HERE / "init-android32").read_bytes(), stat.S_IFREG | 0o755),
        ]))
    cmd[cmd.index("-initrd") + 1] = str(initrd)
    cmd[cmd.index("-append") + 1] = "console=ttyAMA0 rdinit=/init-android32 panic=1 loglevel=4"
    cmd[cmd.index("-m") + 1] = "2048"
    result = subprocess.run(cmd + ["-display", "none", "-serial", "stdio"], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=args.timeout, check=True)
    sys.stdout.buffer.write(result.stdout)
    if b"DIAMOND ANDROID32 PASS" not in result.stdout.splitlines():
        raise ValueError("ARM32 Android guest failed. Check the serial output.")


def diagnostic_boot(cmd, board, package, tmp):
    # Linux unpacks concatenated initramfs archives in order. Keep the virt
    # modules, replace PID 1 and dashboard with the actual phone build, and
    # load display drivers before that PID 1 starts. No storage is attached.
    phone = package.parent / board
    target = phone / "initramfs.cpio.gz"
    manifest = json.loads((phone / "manifest.json").read_text())
    if (manifest.get("schema") != "diamond.samsung.diagnostic.v1" or
            manifest.get("board") != board or manifest.get("profile") != GALAXY[board] or
            manifest.get("sha256", {}).get(target.name) != sha256(target)):
        raise ValueError(f"Rebuild the diagnostic ramdisk with make {board}")
    loader = b"""#!/bin/sh
while read -r module; do
    /bin/busybox insmod "/lib/modules/$module.ko" || exit 1
done </etc/modules
exec /init
"""
    combined = tmp / "diagnostic.cpio.gz"
    with combined.open("xb") as image:
        for path in (package / target.name, target):
            with path.open("rb") as stream:
                shutil.copyfileobj(stream, image)
        image.write(CPIO["pack_initramfs"]([("load-virt", loader, stat.S_IFREG | 0o755)]))
    cmd[cmd.index("-initrd") + 1] = str(combined)
    cmd[cmd.index("-append") + 1] = ("console=ttyAMA0 rdinit=/load-virt panic=1 loglevel=4 "
                                    "androidboot.product.device=" + GALAXY[board]["device"])


def qmp(stream, cmd, **args):
    stream.write(json.dumps({"execute": cmd, "arguments": args}).encode() + b"\n")
    while True:
        reply = json.loads(stream.readline())
        if "error" in reply:
            raise ValueError(f"QEMU {cmd}: {reply['error']}")
        if "return" in reply:
            return reply["return"]


def test_touch(conn, log):
    # Send a press in the empty space above the app carousel.
    qmp(conn, "input-send-event", events=[
        {"type": "abs", "data": {"axis": "x", "value": 16384}},
        {"type": "abs", "data": {"axis": "y", "value": 6800}},
        {"type": "btn", "data": {"button": "left", "down": True}}])
    time.sleep(.15)
    qmp(conn, "input-send-event", events=[
        {"type": "btn", "data": {"button": "left", "down": False}}])
    for _ in range(80):
        if "DIAMOND TOUCH down" in log.read_text(errors="replace"):
            break
        time.sleep(.1)
    else:
        raise ValueError(f"Dashboard did not receive the tablet press. See {log}")


def test_tv(conn, log, report):
    def press(key, expected):
        offset = log.stat().st_size
        qmp(conn, "send-key", keys=[{"type": "qcode", "data": key}], **{"hold-time": 60})
        for _ in range(40):
            time.sleep(.1)
            if expected in log.read_bytes()[offset:].decode(errors="replace").splitlines():
                return
        raise ValueError(f"No {expected} after {key}. See {log}")

    def capture(name):
        shot = report / (name + ".ppm")
        qmp(conn, "screendump", filename=str(shot))
        return shot.read_bytes().split(b"\n", 3)[-1]

    press("ret", "DISPLAY")
    pattern = capture("colors")
    for index, color in enumerate((0xffffff, 0xffff00, 0x00ffff, 0x00ff00,
                                   0xff00ff, 0xff0000, 0x0000ff, 0)):
        offset = (160*1024 + 127 + 110*index)*3
        if pattern[offset:offset+3] != color.to_bytes(3, "big"):
            raise ValueError(f"Incorrect TV color bar {index}. See {report}/colors.ppm")
    press("esc", "HOME")
    press("right", "HOME")
    press("ret", "SYSTEM")
    capture("system")
    press("right", "HARDWARE")
    capture("hardware")
    press("left", "SYSTEM")
    press("esc", "HOME")
    press("left", "HOME")
    press("left", "HOME")
    press("ret", "STOPWATCH")
    press("ret", "STOPWATCH")
    before = capture("stopwatch")
    time.sleep(1.2)
    after = capture("stopwatch")
    if before[210*3072:318*3072] == after[210*3072:318*3072]:
        raise ValueError("Stopwatch failed to advance")
    press("esc", "HOME")
    press("i", "INPUTS")
    press("right", "INPUTS")
    press("ret", "HDMI 2")
    capture("inputs")
    press("left", "INPUTS")
    press("ret", "HDMI 1")
    press("i", "HOME")
    press("p", "SLEEP")
    if any(capture("sleep")):
        raise ValueError("TV screen did not blank in standby")
    press("p", "HOME")


def run_tv(bits, args):
    if bits != 32 or args.diagnostic or args.apps or args.sd or args.rotation or args.charging:
        raise ValueError("The native TV prototype accepts only ARM32 without phone hardware or disks")
    if args.linux or args.usb:
        command = [sys.executable, str(HERE.parent / TV / "softboot.py")]
        if args.usb:
            if args.linux:
                raise ValueError("Use --linux for the test suite or --usb for a single TV package")
            command += ["--usb", str(args.usb)]
            if args.smoke:
                command.append("--smoke")
        if args.offline:
            command.append("--offline")
        return subprocess.check_call(command)
    package = ROOT / "build/stage/armv5te" / TV
    elf = package / "diamond-virt.elf"
    if not elf.is_file():
        raise ValueError("First run make vizio-emulator")
    manifest = json.loads((package / "manifest.json").read_text())
    if (manifest.get("schema") != "diamond.tv.emulator.v1" or
            manifest.get("board") != TV or manifest.get("flashable") is not False or
            manifest.get("sha256", {}).get(elf.name) != sha256(elf)):
        raise ValueError(f"Rebuild the virtual TV with make {TV}")
    cmd = ["qemu-system-arm", "-machine", "versatilepb", "-cpu", "arm926", "-m", "64",
           "-nodefaults", "-no-reboot", "-monitor", "none", "-nic", "none",
           "-audio", "none", "-kernel", str(elf)]
    print("Diamond TV · virtual ARM926 · native apps only", flush=True)
    if args.smoke:
        with tempfile.TemporaryDirectory(prefix="diamond-tv-", dir="/tmp") as tmp:
            return smoke(cmd, Path(tmp), ROOT / "build/stage/reports/armv5te" / TV,
                         "armv5te", None, args, 1024, 576)
    raise SystemExit(subprocess.call(cmd + ["-name", "Diamond TV - ARM926", "-serial", "stdio"]))


def smoke(cmd, tmp, report, arch, apps, args, width, height):
    report.mkdir(parents=True, exist_ok=True)
    log = report / "serial.log"
    sock = tmp / "monitor"
    cmd += ["-display", "none", "-serial", "file:" + str(log),
            "-qmp", "unix:" + str(sock) + ",server=on,wait=off"]
    start = time.monotonic()
    markers = [f"DIAMOND READY {arch} {width},{height}", f"DIAMOND PROFILE {args.board} ",
               "DIAMOND DATA mounted", "DIAMOND MEDIA /storage/SD",
               "QEMU Virtio Tablet", "Single; X"]
    if args.board == TV:
        markers = ["DIAMOND ARM926 Versatile/PB native 64 MiB", "HOME"]
    elif args.diagnostic:
        markers = [f"Diamond Galaxy: target={args.board} ", "Diamond Galaxy: Starting software dashboard",
                   "Diamond Galaxy UI:", "Diamond: first dashboard framebuffer commit completed"]
    if args.usb:
        markers.append("DIAMOND MEDIA /storage/USB")
    if apps:
        markers.append("DIAMOND APPS mounted " + arch)
    if "-netdev" in cmd:
        markers.append("DIAMOND NETWORK eth0")
    log.write_bytes(b"")
    with subprocess.Popen(cmd) as proc:
        try:
            while True:
                text = log.read_text(errors="replace")
                missing = [x for x in markers if x not in text]
                if (proc.poll() is not None or "DIAMOND ERROR" in text or "Dashboard stopped" in text
                        or "Kernel panic" in text or time.monotonic()-start > args.timeout):
                    raise ValueError(f"Boot failed, missing {missing}. See {log}\n{text[-1250:]}")
                if not missing:
                    break
                time.sleep(.2)
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(10)
                s.connect(str(sock))
                with s.makefile("rwb", buffering=0) as conn:
                    if "QMP" not in json.loads(conn.readline()):
                        raise ValueError("No QMP greeting")
                    qmp(conn, "qmp_capabilities")
                    shot = report / "dashboard.ppm"
                    # Wait for the deferred fbdev upload, especially with TCG.
                    for _ in range(20):
                        qmp(conn, "screendump", filename=str(shot))
                        frame = shot.read_bytes()
                        if frame.startswith(f"P6\n{width} {height}\n".encode()) and len(set(frame[64:])) >= 16:
                            break
                        time.sleep(.1)
                    else:
                        raise ValueError(f"Dashboard display is blank. See {shot}")
                    if args.board == TV:
                        test_tv(conn, log, report)
                    elif not args.diagnostic:
                        test_touch(conn, log)
                    qmp(conn, "quit")
            proc.wait(timeout=10)
            print(f"Diamond {arch} dashboard ready in {time.monotonic()-start:.1f}s. {shot}")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    proc.kill()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", nargs="?", default="diamond-virtual",
                        choices=["diamond-virtual", *GALAXY, *TV_PROFILES])
    parser.add_argument("--architecture", type=int, choices=ARCH)
    parser.add_argument("--native-resolution", action="store_true", help="Use the full Galaxy panel resolution")
    parser.add_argument("--battery", type=int, default=85, help="Simulated percentage (0-100)")
    parser.add_argument("--charging", action="store_true")
    parser.add_argument("--rotation", type=int, choices=(0, 180), default=0)
    parser.add_argument("--smoke", action="store_true", help="Boot headlessly with disposable disks and check the dashboard")
    parser.add_argument("--diagnostic", action="store_true",
                        help="Test a Galaxy hardware ramdisk headlessly with a synthetic identity and virt display")
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--android32", type=Path, metavar="SYSTEM",
                        help="Run a headless ARM32 Android native test with a local Bionic system directory or raw ext4 image")
    parser.add_argument("--android-data", type=Path, metavar="DATA",
                        help="Read-only directory or raw ext4 with run.sh for --android32")
    parser.add_argument("--linux", action="store_true", help="Test the ARM926 TV Linux handoff in RAM")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--no-apps", action="store_true")
    group.add_argument("--apps", type=Path)
    for role in ("sd", "usb"):
        parser.add_argument("--"+role, type=Path, help="Directory or raw filesystem image, used as a disposable copy")
    args = parser.parse_args()
    try:
        default = "64" if args.board in GALAXY else "32"
        bits = args.architecture or int(os.getenv("ARCHITECTURE", os.getenv("DIAMOND_ARCHITECTURE", default)))
        if bits not in ARCH:
            raise ValueError("Select ARCHITECTURE=32 or 64")
        if args.android_data and not args.android32:
            raise ValueError("--android-data requires --android32")
        if args.android32:
            if bits != 32 or args.board != "diamond-virtual":
                raise ValueError("--android32 requires the 32-bit diamond-virtual board")
            if args.apps or args.sd or args.usb or args.diagnostic or args.smoke or args.linux:
                raise ValueError("--android32 is an isolated test without dashboard disks or other test modes")
            args.offline = args.no_apps = True
        if args.board in TV_PROFILES:
            args.board = TV
            return run_tv(bits, args)
        if args.linux:
            raise ValueError("--linux is only for the ARM926 TV profile")
        if args.board in GALAXY and bits != 64:
            raise ValueError("Galaxy targets require ARCHITECTURE=64")
        if not 0 <= args.battery <= 100:
            raise ValueError("Battery percentage must be in 0..100")
        if args.diagnostic:
            if args.board not in GALAXY or args.apps or args.sd or args.usb:
                raise ValueError("Diagnostic tests require a Galaxy board and no attached disks")
            args.smoke = args.offline = args.no_apps = True
        arch = ARCH[bits]
        base = ROOT / "build/package" / arch
        package = base / "diamond-virtual"
        if not (package / "manifest.json").is_file():
            raise ValueError(f"Build first with make diamond-virtual ARCHITECTURE={bits}")
        manifest = json.loads((package / "manifest.json").read_text())
        if manifest.get("architecture") != arch or manifest.get("schema") != "diamond.emulator.v1":
            raise ValueError("Incompatible emulator manifest")
        for name in ("vmlinuz", "initramfs.cpio.gz"):
            if sha256(package / name) != manifest.get("sha256", {}).get(name):
                raise ValueError("Incomplete emulator package. Rebuild before launch.")
        width, height = dimensions(args.board, args.native_resolution)
        if args.diagnostic:
            width, height = height, width
        cmd = qemu_args(bits, package, width, height, args)
        if not shutil.which(cmd[0]):
            raise ValueError(f"Missing {cmd[0]}. Install QEMU system emulation.")
        if args.android32:
            with tempfile.TemporaryDirectory(prefix="diamond-android32-") as tmp:
                return android32(cmd, package, Path(tmp), args)
        apps = args.apps or (base / "apps.img" if not args.no_apps and (base / "apps.img").exists() else None)
        print(f"Diamond Emulator · {args.board} · ARM{bits} · {apps or 'standalone dashboard'}", flush=True)
        with tempfile.TemporaryDirectory(prefix="diamond-", dir="/tmp") as scratch:
            tmp = Path(scratch)
            if args.diagnostic:
                diagnostic_boot(cmd, args.board, package, tmp)
                report = ROOT / "build/stage/reports" / arch / args.board / "diagnostic"
                return smoke(cmd, tmp, report, arch, None, args, width, height)
            state = tmp if args.smoke else ROOT / "build/stage/emulator" / arch / args.board
            for tag in ("data", "sd", "usb"):
                source = getattr(args, tag, None)
                if tag == "usb" and source is None:
                    continue
                if source and not source.is_dir():
                    cmd += disk(tag, source, snapshot=True)
                else:
                    path = (tmp if source else state) / (tag + ".raw")
                    ext4(path, 512 if tag != "data" else 256, source)
                    cmd += disk(tag, path)
            if apps:
                cmd += disk("apps", apps, readonly=True)
            if args.smoke:
                report = ROOT / "build/stage/reports" / arch / args.board
                smoke(cmd, tmp, report, arch, apps, args, width, height)
            else:
                title = GALAXY.get(args.board, {}).get("name", args.board)
                raise SystemExit(subprocess.call(cmd + ["-name", f"Diamond Emulator - {title} ARM{bits}", "-serial", "stdio"]))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Diamond Emulator: {exc}\n")


if __name__ == "__main__":
    main()
