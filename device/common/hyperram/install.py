# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Register the RAM64 backend in a Diamond-owned Linux zram worktree."""
import hashlib
import os
from pathlib import Path
import sys
import tempfile


def install(source):
    folder = Path(source) / "drivers/block/zram"
    zcomp, make = folder / "zcomp.c", folder / "Makefile"
    backend = folder / "backend_hyperram.c"
    if not (folder / "zcomp.h").exists():
        return []  # Older vendor kernels keep their existing compressor.
    header = (folder / "zcomp.h").read_text()
    if "struct zcomp_ops" not in header:
        return []
    if not all(field in header for field in ("struct zcomp_req", "setup_params", "create_ctx", "dict_sz")):
        raise ValueError("unrecognized zram backend interface")
    targets = (backend, zcomp, make)
    if any(p.is_symlink() or p.resolve().parent != folder.resolve() for p in targets):
        raise ValueError("unexpected zram target")
    src = zcomp.read_text()
    mk = make.read_text()
    marker = "static const struct zcomp_ops *backends[] = {"
    entry = "extern const struct zcomp_ops backend_hyperram;\n" + marker + "\n\t&backend_hyperram,"
    if entry not in src:
        if src.count(marker) != 1 or "backend_hyperram" in src:
            raise ValueError("unrecognized zram backend list")
        src = src.replace(marker, entry)
    rule = "zram-y += backend_hyperram.o"
    if rule not in mk.splitlines():
        if "backend_hyperram" in mk or "zcomp.o" not in mk:
            raise ValueError("unrecognized zram Makefile")
        mk = mk.rstrip("\n") + "\n" + rule + "\n"
    payloads = [Path(__file__).with_name(backend.name).read_bytes(), src.encode(), mk.encode()]
    if backend.exists() and b"Diamond Linux zram adapter" not in backend.read_bytes():
        raise ValueError("refusing to replace an unrelated zram backend")
    records = []
    for target, data in zip(targets, payloads):
        if not target.exists() or target.read_bytes() != data:
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
                tmp.write(data)
            os.chmod(tmp.name, 0o644)
            os.replace(tmp.name, target)
        records.append({"path": str(target.relative_to(source)), "sha256": hashlib.sha256(data).hexdigest()})
    return records


if __name__ == "__main__":
    install(Path(sys.argv[1]))
