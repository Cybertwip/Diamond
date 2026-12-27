# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Exercise the host bridge on a virtual serial port while Wi-Fi video is live."""
import os
from pathlib import Path
import signal
import struct
import sys
import tempfile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "device/common"))
import app_update


def check_transfers(channel, master, folder):
    debug = app_update.debug
    # Only the device replies are simulated. Check every byte sent to the
    # port, including the deployment checksum and the OTA file header.
    with os.fdopen(master, "rb") as wire:
        os.write(master, b"MIXDBG/1 OK 20\nDiamond J36 debug 1\n")
        assert debug.request(channel, "hello") == "Diamond J36 debug 1\n"
        assert wire.readline() == b"MIXDBG/1 hello\n"

        payload = bytes(range(256))
        source = folder / "asset"
        source.write_bytes(payload)
        os.write(master, b"MIXDBG/2 READY 0\nMIXDBG/2 OK 0\n")
        debug.upload(channel, "PUT", source, "asset")
        assert wire.readline() == b"MIXDBG/2 PUT 256 asset\n"
        assert wire.read(len(payload) + 4) == payload + struct.pack("!I", zlib.crc32(payload))

        os.write(master, b"MIXDBG/2 OK 0\nOK\n")
        assert debug.reply_command(channel, "CTW") == b""
        app_update.send_file(channel, "update.ctw", payload, windowed=True)
        assert wire.readline() == b"MIXDBG/2 CTW\n"
        assert wire.readline() == b"FILE update.ctw 256\n"
        assert wire.read(len(payload)) == payload


if __name__ == "__main__":
    signal.alarm(15)
    master, slave = os.openpty()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.setdefault("XDG_CONFIG_HOME", tmp)
        with app_update.debug.connection(os.ttyname(slave), timeout=0, transferring=True) as channel:
            sys.stdout.write("1")  # Port is leased. Let the viewer connect.
            assert sys.stdin.read(1) == "1"  # Its first frame arrived.
            check_transfers(channel, master, Path(tmp))
    os.close(slave)
