#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Install a verified ARM32 helper into the running r6 console's RAM filesystem.

Leave the tablet shell at its prompt, then close miniterm. This uses the existing
pyserial installation. It never runs the uploaded helper, reboots, flashes,
replaces /sbin/diamond-target, or opens tablet block devices. The temporary helper
disappears at reboot. --dry-run needs no pyserial and opens no serial port.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import multiprocessing
from pathlib import Path
import re
import secrets
import shlex
import stat
import struct
import sys
import time

MAX_HELPER = 8 * 1024 * 1024
FRAME_BYTES = 768  # base64 characters; complete frames remain below 900 bytes
COMMAND_LIMIT = 900  # below BusyBox's usual 1024-byte interactive editing buffer
READ_SECONDS = 5

# This is read from a file by a noninteractive shell. Its stdin remains the
# serial tty, so the shell parser cannot consume payload frames as source code.
# BusyBox 1.31 ash supports read -r -t -n; abort on nonzero, never reuse a stale
# variable after timeout. The persistent r6 supervisor already holds ttyGS open.
RECEIVER = r'''#!/bin/sh
B=/bin/busybox
t=$1; n=$2; h=$3; d=$4
say() { printf '\n%s%s %s\n' 'MXHELP/' "$t" "$*"; }
fail() { say "ERROR $1"; exit 1; }
case "$t" in ''|*[!0-9a-f]*) exit 1;; esac
[ "${#t}" -eq 16 ] || exit 1
[ "$d" = "/run/diamond-helper-$t" ] || exit 1
case "$n" in ''|*[!0-9]*) exit 1;; esac
[ "$n" -gt 0 ] && [ "$n" -le 8388608 ] || exit 1
case "$h" in ''|*[!0-9a-f]*) exit 1;; esac
[ "${#h}" -eq 64 ] || exit 1
s=$($B stty -g) || fail STTY_READ
cleanup() {
    $B stty "$s" || true
    $B rm -f "$d/payload.b64" "$d/diamond-target.part"
}
trap cleanup 0
trap 'exit 1' HUP INT TERM
$B stty raw -echo clocal -crtscts -ixon -ixoff -opost || fail STTY_SET
umask 077
: >"$d/payload.b64" || fail CREATE
total=$((4 * ((n + 2) / 3)))
seen=0; i=0
say READY
while [ "$seen" -lt "$total" ]; do
    IFS= read -r -t 5 -n 900 line || fail FRAME_TIMEOUT
    [ "${#line}" -lt 900 ] || fail FRAME_LIMIT
    p="$t:$i:"
    case "$line" in "$p"*) data=${line#"$p"};; *) fail FRAME_SEQUENCE;; esac
    need=$((total - seen))
    [ "$need" -le 768 ] || need=768
    [ "${#data}" -eq "$need" ] || fail FRAME_LENGTH
    case "$data" in *[!A-Za-z0-9+/=]*) fail FRAME_ALPHABET;; esac
    printf '%s' "$data" >>"$d/payload.b64" || fail FRAME_WRITE
    seen=$((seen + need))
    say "ACK $i"
    i=$((i + 1))
done
IFS= read -r -t 5 -n 900 line || fail FINAL_TIMEOUT
[ "$line" = "$t:END:$n:$h" ] || fail FINAL_FRAME
$B base64 -d "$d/payload.b64" >"$d/diamond-target.part" || fail DECODE
actual=$($B wc -c <"$d/diamond-target.part") || fail SIZE_READ
[ "$actual" -eq "$n" ] || fail SIZE_MISMATCH
sum=$($B sha256sum "$d/diamond-target.part") || fail HASH_READ
[ "${sum%% *}" = "$h" ] || fail HASH_MISMATCH
$B chmod 700 "$d/diamond-target.part" || fail CHMOD
$B mv "$d/diamond-target.part" "$d/diamond-target" || fail PUBLISH
say "INSTALLED $n $h $d/diamond-target"
'''.encode("ascii")


def validate_helper(path: Path, expected_hash: str | None = None) -> tuple[bytes, str]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 52 <= info.st_size <= MAX_HELPER:
        raise ValueError("--helper must be a regular ELF file between 52 bytes and 8 MiB")
    with path.open("rb") as stream:
        data = stream.read(MAX_HELPER + 1)
    if len(data) != info.st_size or len(data) > MAX_HELPER:
        raise ValueError("helper changed size while being read")
    if data[:7] != b"\x7fELF\x01\x01\x01":
        raise ValueError("helper must be a little-endian ELF32 executable")
    kind, machine, version, entry, phoff = struct.unpack_from("<HHIII", data, 16)
    phsize, count = struct.unpack_from("<HH", data, 42)
    if (kind, machine, version) != (2, 40, 1) or phsize != 32 or not 1 <= count <= 128:
        raise ValueError("helper must be an ARM32 ET_EXEC with valid program headers")
    if phoff < 52 or phoff + count * phsize > len(data):
        raise ValueError("ELF program headers extend outside the helper")
    executable_entry = False
    for offset in range(phoff, phoff + count * phsize, phsize):
        ptype, fileoff, address, _, filesz, memsz, flags, _ = struct.unpack_from("<8I", data, offset)
        if ptype in (2, 3):
            raise ValueError("helper must be static: PT_DYNAMIC/PT_INTERP is not accepted")
        if ptype == 1:
            if filesz > memsz or fileoff + filesz > len(data) or address + memsz > 1 << 32:
                raise ValueError("invalid ELF load-segment bounds")
            executable_entry |= bool(flags & 1 and address <= entry < address + memsz)
    if not executable_entry:
        raise ValueError("ELF entry point is outside executable load segments")
    digest = hashlib.sha256(data).hexdigest()
    if expected_hash and digest != expected_hash:
        raise ValueError(f"helper SHA-256 mismatch: observed {digest}")
    return data, digest


def acknowledged_command(body: str, token: str, label: str) -> bytes:
    # The complete response marker is never present in transmitted shell source;
    # echo of a command cannot satisfy the host's complete-line response parser.
    command = (f"if ( {body} ); then printf '\\nMXHELP/%s {label}\\n' '{token}'; "
               f"else printf '\\nMXHELP/%s ERROR {label}\\n' '{token}'; fi\n").encode("ascii")
    if len(command) > COMMAND_LIMIT:
        raise ValueError("bootstrap command exceeds the interactive line limit")
    return command


class Link:
    def __init__(self, port, token: str, deadline: float, clock=time.monotonic):
        self.port, self.token, self.deadline, self.clock = port, token, deadline, clock
        self.pending = bytearray()
        self.noise = 0
        self.prefix = ("MXHELP/" + token + " ").encode("ascii")

    def write(self, data: bytes):
        sent = 0
        while sent < len(data):
            remaining = self.deadline - self.clock()
            if remaining <= 0:
                raise TimeoutError("global transfer deadline reached while writing")
            self.port.write_timeout = min(1.0, remaining)
            count = self.port.write(data[sent:])
            if not isinstance(count, int) or not 0 < count <= len(data) - sent:
                raise OSError("serial write returned an invalid length; no retry")
            sent += count

    def expect(self, expected: str, seconds: float = READ_SECONDS):
        deadline = min(self.deadline, self.clock() + seconds)
        while True:
            while b"\n" in self.pending:
                line, _, rest = self.pending.partition(b"\n")
                self.pending = bytearray(rest)
                line = bytes(line).rstrip(b"\r")
                if line.startswith(self.prefix):
                    response = line[len(self.prefix):].decode("ascii", errors="replace")
                    if response != expected:
                        raise RuntimeError(f"target response {response!r}; expected {expected!r}")
                    return
                self.noise += len(line) + 1
                if self.noise > 65536:
                    raise RuntimeError("excessive non-protocol console output")
            if len(self.pending) > 4096:
                raise RuntimeError("console response exceeds the line limit")
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise TimeoutError(f"waiting for target {expected!r}; no automatic retry")
            self.port.timeout = min(0.2, remaining)
            # PySerial read(N) waits for N bytes or its timeout. ACKs are short;
            # requesting 1024 would add 0.2 s to every frame (~615 s total).
            chunk = self.port.read(1)
            if not isinstance(chunk, bytes) or len(chunk) > 1:
                raise OSError("serial read returned an invalid byte count")
            self.pending.extend(chunk)


def transfer(data: bytes, options: dict, factory, report, clock=time.monotonic,
             token: str | None = None) -> dict:
    token = token or secrets.token_hex(8)
    if not re.fullmatch("[0-9a-f]{16}", token):
        raise ValueError("invalid transfer nonce")
    directory = "/run/diamond-helper-" + token
    destination = directory + "/diamond-target"
    digest = hashlib.sha256(data).hexdigest()
    encoded = base64.b64encode(data)
    deadline = clock() + options["seconds"]
    port, primary_error, stage = None, None, "OPEN"

    def state(value):
        nonlocal stage
        stage = value
        report({"kind": "stage", "text": value})

    try:
        state("OPEN")
        port = factory(port=None, baudrate=115200, bytesize=8, parity="N", stopbits=1,
                       timeout=0.2, write_timeout=1, xonxoff=False, rtscts=False, dsrdtr=False)
        port.dtr, port.rts, port.port = True, False, options["port"]
        port.open()
        link = Link(port, token, deadline, clock)

        def command(body, label):
            link.write(acknowledged_command(body, token, label))
            link.expect(label)

        state("PRECHECK")
        command('[ "$(/bin/busybox id -u)" = 0 ] && '
                '[ "$(/bin/busybox uname -m)" = armv7l ] && '
                '[ "$(/bin/busybox cat /sys/class/android_usb/android0/iProduct)" = "Diamond 9006W diagnostic" ] && '
                '[ -d /run ] && [ ! -L /run ] && '
                "/bin/busybox grep -q '^[^ ]* /run tmpfs ' /proc/mounts", "PRECHECK")
        command("umask 077 && /bin/busybox mkdir " + shlex.quote(directory), "DIRECTORY")
        state("RECEIVER")
        receiver64 = base64.b64encode(RECEIVER).decode("ascii")
        for index, offset in enumerate(range(0, len(receiver64), 512)):
            body = "umask 077 && printf '%s' '" + receiver64[offset:offset + 512] + "' >>" + shlex.quote(directory + "/receiver.b64")
            command(body, f"SCRIPT {index}")
        script_hash = hashlib.sha256(RECEIVER).hexdigest()
        command(f"/bin/busybox base64 -d {directory}/receiver.b64 >{directory}/receiver.sh && "
                f"s=$(/bin/busybox sha256sum {directory}/receiver.sh) && "
                f"[ \"${{s%% *}}\" = {script_hash} ]", "SCRIPT_VERIFIED")
        state("START_RECEIVER")
        # timeout requests TERM at the overall budget; this BusyBox signals
        # only the receiver PID, not every child. The host watchdog is hard,
        # and read -t bounds the receiver's waits for abandoned payload frames.
        # BusyBox 1.31 timeout supports -s, but has no -k option.
        launch = (f"/bin/busybox timeout -s TERM {int(math.ceil(options['seconds']))} "
                  f"/bin/busybox sh {directory}/receiver.sh {token} {len(data)} {digest} {directory}\n")
        link.write(launch.encode("ascii"))
        link.expect("READY")
        state("TRANSFER")
        frames = (len(encoded) + FRAME_BYTES - 1) // FRAME_BYTES
        for sequence, offset in enumerate(range(0, len(encoded), FRAME_BYTES)):
            frame = f"{token}:{sequence}:".encode("ascii") + encoded[offset:offset + FRAME_BYTES] + b"\n"
            link.write(frame)
            link.expect(f"ACK {sequence}")
            if sequence % 128 == 0 or sequence + 1 == frames:
                report({"kind": "progress", "frames": sequence + 1, "total": frames})
        state("VERIFY")
        link.write(f"{token}:END:{len(data)}:{digest}\n".encode("ascii"))
        link.expect(f"INSTALLED {len(data)} {digest} {destination}", seconds=15)
        result = {"path": destination, "bytes": len(data), "sha256": digest}
        report({"kind": "installed", **result})
        return result
    except Exception as exc:
        primary_error = exc
        exc.transfer_stage = stage
        raise
    finally:
        if port is not None:
            state("CLOSE")
            try:
                port.close()
            except Exception as exc:
                if primary_error is None:
                    exc.transfer_stage = "CLOSE"
                    raise
                report({"kind": "note", "text": f"Secondary close error: {type(exc).__name__}: {exc}"})


def worker(data, options, connection):
    def report(event):
        connection.send(event)
    status = 0
    try:
        try:
            import serial
        except ImportError as exc:
            raise RuntimeError("pyserial is unavailable; use the Python that runs your existing miniterm") from exc
        transfer(data, options, serial.Serial, report)
    except Exception as exc:
        report({"kind": "error", "text": f"{getattr(exc, 'transfer_stage', 'SETUP')}: {type(exc).__name__}: {exc}"})
        status = 1
    finally:
        try:
            report({"kind": "done", "status": status})
        except (BrokenPipeError, EOFError, OSError):
            pass
        connection.close()


def supervise(data, options, output=sys.stdout, context=None):
    context = context or multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=worker, args=(data, options, sender), daemon=True)
    process.start()
    sender.close()
    deadline, stage, status = time.monotonic() + options["seconds"] + 2, "SETUP", 1
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                print(f"ERROR: hard deadline during {stage}; stopping worker. No retry or execution.", file=output, flush=True)
                break
            if receiver.poll(min(0.1, remaining)):
                try:
                    event = receiver.recv()
                except EOFError:
                    print("ERROR: worker ended without a completion report.", file=output, flush=True)
                    break
                kind = event["kind"]
                if kind == "done":
                    status = event["status"]
                    break
                if kind == "stage":
                    stage = event["text"]
                    print(stage, file=output, flush=True)
                elif kind == "progress":
                    print(f"Transferred {event['frames']}/{event['total']} acknowledged frames", file=output, flush=True)
                elif kind == "installed":
                    print(f"Verified {event['bytes']} bytes; SHA256 {event['sha256']}", file=output, flush=True)
                    print("Installed in RAM: " + event["path"], file=output, flush=True)
                    print("After this tool exits, reopen the console. To request EDL explicitly, run:", file=output, flush=True)
                    print("  " + event["path"] + " edl", file=output, flush=True)
                    print("Optional alias for this tablet shell session:", file=output, flush=True)
                    print("  alias diamond-target=" + shlex.quote(event["path"]), file=output, flush=True)
                    print("Then the short command is: diamond-target edl", file=output, flush=True)
                else:
                    print(("ERROR: " if kind == "error" else "") + event["text"], file=output, flush=True)
            elif not process.is_alive():
                print("ERROR: worker stopped unexpectedly.", file=output, flush=True)
                break
    except KeyboardInterrupt:
        print("Interrupted. No helper execution was requested.", file=output, flush=True)
        status = 130
    finally:
        receiver.close()
        process.join(0.2)
        if process.is_alive():
            process.terminate()
            process.join(0.5)
        if process.is_alive():
            process.kill()
            process.join(0.5)
    return status


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", help="Explicit local USB serial device; required unless --dry-run")
    parser.add_argument("--helper", type=Path, required=True, help="Corrected, statically linked Linux ARM32 diamond-target executable")
    parser.add_argument("--sha256", help="Optional expected SHA-256 of the local helper")
    parser.add_argument("--seconds", type=float, default=180, help="Global transfer budget, 10..600 seconds (default 180)")
    parser.add_argument("--dry-run", action="store_true", help="Validate the local ELF and print the transfer plan without opening a port")
    args = parser.parse_args(argv)
    if not math.isfinite(args.seconds) or not 10 <= args.seconds <= 600:
        parser.error("--seconds must be between 10 and 600")
    if not args.dry_run and not args.port:
        parser.error("--port is required for installation")
    if args.port and not re.fullmatch(r"(?:/dev/(?:cu\.[A-Za-z0-9_.-]+|tty\.[A-Za-z0-9_.-]+|tty(?:ACM|USB)[0-9]+|serial/by-id/[A-Za-z0-9_.:+-]+)|COM[1-9][0-9]*)", args.port):
        parser.error("--port must name a local USB serial device; URLs and PTYs are not accepted")
    if args.sha256 and not re.fullmatch("[0-9a-f]{64}", args.sha256):
        parser.error("--sha256 must contain 64 lowercase hexadecimal characters")
    try:
        data, digest = validate_helper(args.helper, args.sha256)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    encoded_size = 4 * ((len(data) + 2) // 3)
    print(json.dumps({"helper_bytes": len(data), "sha256": digest, "base64_bytes": encoded_size,
                      "frames": (encoded_size + FRAME_BYTES - 1) // FRAME_BYTES,
                      "destination": "/run/diamond-helper-<nonce>/diamond-target", "executes_helper": False,
                      "deadline_seconds": args.seconds}, indent=2), flush=True)
    if args.dry_run:
        return 0
    print("Leave the tablet shell at its prompt and close miniterm before this transfer. No automatic reboot.", flush=True)
    return supervise(data, vars(args))


if __name__ == "__main__":
    raise SystemExit(main())
