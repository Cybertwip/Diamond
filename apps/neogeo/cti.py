#!/usr/bin/env python3
"""Build an authenticated NeoGeo installer. Installation is exclusively in the store."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "device/common"))
import split_ctw

MAGIC = b"NGCTI001"
LIMIT = 512 << 20


def package(output, *, slug, title, version, cover, programs, assets=None, hub=False):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", slug) or (slug == "neogeo") != hub:
        raise ValueError("Choose a game slug. The neogeo slug is reserved for store releases.")
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,7})(?:\.(?:0|[1-9][0-9]{0,7})){2}", version):
        raise ValueError("Expected numeric major.minor.patch")
    if not title.strip() or len(title.encode()) > 128 or not title.isprintable():
        raise ValueError("Invalid title")
    if not programs or set(programs) - {"arm32", "arm64"} or (hub and len(programs) != 2):
        raise ValueError("Supply an executable for each supported ARM architecture")
    files = {"cover.png": cover}
    for arch, path in sorted(programs.items()):
        with path.open("rb") as src:
            head = src.read(20)
        bits, machine = (1, 40) if arch == "arm32" else (2, 183)
        if head[:6] != b"\x7fELF" + bytes((bits, 1)) or head[18:20] != struct.pack("<H", machine):
            raise ValueError(f"Expected a {arch} Linux ELF at {path}")
        files["bin/" + arch] = path
    if assets:
        if not assets.is_dir() or assets.is_symlink():
            raise ValueError("Expected a directory of game assets")
        for path in sorted(assets.rglob("*")):
            if path.is_symlink():
                raise ValueError("Links are not allowed")
            if path.is_file():
                name = "assets/" + path.relative_to(assets).as_posix()
                if len(name) > 240 or any(not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._ -]*", p) for p in name.split("/")):
                    raise ValueError(f"Invalid asset path {name}")
                files[name] = path
    if len(files) > 4096 or sum(p.stat().st_size for p in files.values()) > LIMIT - (1 << 20):
        raise ValueError("Package exceeds the CTI limits")
    with cover.open("rb") as src:
        head = src.read(24)
    if (head[:8] != b"\x89PNG\r\n\x1a\n" or cover.stat().st_size > 4 << 20
            or not all(0 < x <= 2048 for x in struct.unpack(">II", head[16:24]))):
        raise ValueError("Use a PNG cover up to 2048 × 2048 and 4 MiB")
    manifest = dict(kind="neogeo" if hub else "game", slug=slug, title=title, version=version,
                    targets=sorted(programs), files=[])
    for name, path in files.items():
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Expected a regular input file at {path}")
        with path.open("rb") as stream:
            sha = hashlib.sha256()
            for block in iter(lambda: stream.read(1 << 20), b""):
                sha.update(block)
        manifest["files"].append(dict(path=name, size=path.stat().st_size, sha256=sha.hexdigest()))
    raw = json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode()
    if len(raw) > 900000:
        raise ValueError("CTI inventory is too large")
    header = MAGIC + struct.pack("<I", len(raw)) + raw
    signature = split_ctw._signature(header, split_ctw.PUBLIC_KEY)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        new = Path(tmp) / "new.cti"
        with new.open("wb") as dst:
            dst.write(header + signature)
            for item in manifest["files"]:
                sha = hashlib.sha256()
                with files[item["path"]].open("rb") as stream:
                    for block in iter(lambda: stream.read(1 << 20), b""):
                        sha.update(block)
                        dst.write(block)
                if sha.hexdigest() != item["sha256"]:
                    raise ValueError("Input changed during packaging")
        new.replace(output)
    print(f"{output}  {version}  {', '.join(programs)}  {output.stat().st_size} bytes")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("slug", "title", "version"):
        p.add_argument("--" + arg, required=True)
    for arg in ("arm32", "arm64", "assets", "cover", "output"):
        p.add_argument("--" + arg, type=Path, required=arg in {"cover", "output"})
    args = vars(p.parse_args())
    programs = {arch: args.pop(arch) for arch in ("arm32", "arm64")}
    package(programs={k: v for k, v in programs.items() if v}, **args)
