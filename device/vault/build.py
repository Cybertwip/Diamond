#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build the Vault service into the board ramdisk. No shared-app dependency."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def client(go="go"):
    if binary := os.environ.get("DIAMOND_VAULT_CLIENT"):
        result = Path(binary).read_bytes()
    else:
        stage = HERE.parents[1] / "build/stage/vault"
        stage.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=stage) as temp:
            output = Path(temp) / "diamond-vault"
            # Disable inlining to fit the fixed J36 BOOTIMG budget, even when
            # building without the optional applications partition.
            subprocess.run([go, "build", "-mod=readonly", "-buildvcs=false", "-trimpath",
                            "-gcflags=all=-l", "-ldflags=-s -w", "-o", output, "."],
                           env={**os.environ, "GOOS": "linux", "GOARCH": "arm",
                                "GOARM": "7", "CGO_ENABLED": "0"}, cwd=HERE, check=True)
            result = output.read_bytes()
    if (result[:6] != b"\x7fELF\x01\x01" or result[18:20] != b"\x28\0"
            or b"DiamondVault1" not in result):
        raise ValueError("expected the static ARMv7 Diamond Vault service")
    return result


if __name__ == "__main__":
    target = Path(sys.argv[1])
    with target.open("xb") as f:
        f.write(client(sys.argv[2] if len(sys.argv) > 2 else "go"))
    target.chmod(0o755)
