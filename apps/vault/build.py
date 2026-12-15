#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build the native Vault application for the shared, verified apps filesystem."""
from pathlib import Path
import os
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def build(target, go, bits):
    arch, header, machine = {32: ("arm", 1, 40), 64: ("arm64", 2, 183)}[bits]
    if binary := os.environ.get("DIAMOND_VAULT_CLIENT"):
        target.write_bytes(Path(binary).read_bytes())
    else:
        subprocess.run([go, "build", "-mod=readonly", "-buildvcs=false", "-trimpath",
                        "-ldflags=-s -w", "-o", target.resolve(), "."],
                       env={**os.environ, "GOOS": "linux", "GOARCH": arch,
                            "GOARM": "7", "CGO_ENABLED": "0"}, cwd=HERE, check=True)
    result = target.read_bytes()
    if (result[:6] != b"\x7fELF" + bytes([header, 1]) or result[18:20] != bytes([machine, 0])
            or b"DiamondVault1" not in result or b"Touch to approve" not in result):
        raise ValueError(f"Expected the native {arch} Vault application")
    target.chmod(0o755)


if __name__ == "__main__":
    build(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]))
