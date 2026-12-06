# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Emit the pinned Ed25519 public key for the early boot verifier."""
from base64 import b64decode
from pathlib import Path
import sys

pem = Path(__file__).with_name("resources").joinpath("update-public.pem").read_text().splitlines()
if pem[0] != "-----BEGIN PUBLIC KEY-----" or pem[-1] != "-----END PUBLIC KEY-----":
    raise SystemExit("Expected PEM public key")
key = b64decode("".join(pem[1:-1]), validate=True)
if key[:-32] != bytes.fromhex("302a300506032b6570032100"):
    raise SystemExit("Expected an Ed25519 release public key")
Path(sys.argv[1]).write_text("static const unsigned char release_key[32]={" + ",".join(map(str,key[-32:])) + "};\n")
