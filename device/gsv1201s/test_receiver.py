#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Drive both receiver builds with bytes emitted by the J36 mirror."""
import json
import os
from pathlib import Path
import select
import socket
import struct
import subprocess
import tempfile
import zlib

OUT = Path(__file__).resolve().parents[2] / "build/stage/gsv1201s"


def split_frames(data):
    frames = []
    while data:
        name, seq, count, size, checksum = struct.unpack_from("<4sHHII", data)
        assert name == b"DVF1" and seq == len(frames)
        packet, data = data[:16 + size], data[16 + size:]
        assert checksum == zlib.adler32(packet[:12] + packet[16:])
        assert count == (600 if not frames else 2)
        frames.append(packet)
    assert list(map(len, frames)) == [4816, 44]
    return frames


def command(qmp, op, **args):
    qmp.write(json.dumps({"execute": op, "arguments": args}).encode() + b"\n")
    while True:
        reply = json.loads(qmp.readline())
        if "event" not in reply:
            assert "return" in reply, reply
            return


def check_screen(qmp, directory, changed):
    path = directory / "scanout.ppm"
    command(qmp, "screendump", filename=str(path))
    magic, dimensions, depth, pixels = path.read_bytes().split(b"\n", 3)
    assert (magic, dimensions, depth) == (b"P6", b"640 480", b"255")
    colors = bytes.fromhex("ff0000 00ff00 0000ff ffffff 000000")
    line = b"".join(colors[i:i+3] * 128 for i in range(0, 15, 3))
    expected = bytearray(line * 480)
    if changed:
        offset = (17 * 640 + 33) * 3
        expected[offset:offset+3] = bytes.fromhex("00ffff")
        expected[-3:] = bytes.fromhex("ffffff")
    assert pixels == expected, (pixels[:3], pixels[-3:], changed)


def arm_test(directory, frames):
    sock, child = socket.socketpair()
    cmd = ["qemu-system-arm", "-M", "versatilepb", "-m", "64M",
           "-kernel", OUT / "receiver-versatilepb.elf", "-display", "none",
           "-audio", "none", "-nic", "none", "-serial", "stdio",
           "-chardev", f"socket,id=monitor,fd={child.fileno()}",
           "-mon", "chardev=monitor,mode=control"]
    with child:
        proc = subprocess.Popen(cmd, cwd=directory, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, pass_fds=(child.fileno(),))

    def reply(expected):
        if not select.select([proc.stdout], [], [], 8)[0]:
            raise TimeoutError(f"ARM receiver did not answer {expected!r}")
        got = proc.stdout.read(1)
        assert got == expected, (expected, got)

    try:
        reply(b"R")
        with sock:
            sock.settimeout(5)
            with sock.makefile("rwb", buffering=0) as qmp:
                assert "QMP" in json.loads(qmp.readline())
                command(qmp, "qmp_capabilities")
                for i, packet in enumerate(frames):
                    proc.stdin.write(packet)
                    proc.stdin.flush()
                    reply(b"F")
                    check_screen(qmp, directory, i == 1)
                # A late integrity failure must leave the last scanout intact.
                proc.stdin.write(frames[0][:-1] + b"\x01")
                proc.stdin.flush()
                reply(b"!")
                check_screen(qmp, directory, True)
                command(qmp, "quit")
                assert proc.wait(timeout=5) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        data = subprocess.check_output([OUT / "test-stream"], cwd=directory, timeout=15)
        frames = split_frames(data)
        env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_RENDER_DRIVER="software")
        viewer = OUT / "receiver-sdl"
        displays = subprocess.check_output([viewer, "--list"], cwd=directory, env=env, timeout=10)
        assert displays.startswith(b"0  "), displays
        for args, status in ((["--display", "0"], 0), (["--display", "1"], 2),
                             (["--display", "0abc"], 2), (["--bars", "--display", "-1"], 2)):
            result = subprocess.run([viewer, *args], cwd=directory, env=env,
                                    input=data, capture_output=True, timeout=10)
            assert result.returncode == status, result.stderr
        for stream, expected in ((data, 0), (data[:-1], 1), (frames[1], 1)):
            result = subprocess.run([viewer], cwd=directory, env=env,
                                    input=stream, capture_output=True, timeout=10)
            assert result.returncode == expected, result.stderr
        arm_test(directory, frames)
    print("J36 sender, SDL receiver and ARM scanout passed (640x480, full + delta + damaged frame)")


if __name__ == "__main__":
    main()
