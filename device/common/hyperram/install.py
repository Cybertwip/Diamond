# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Install the native RAM64 disk and compatibility codec in the Linux worktree."""
import hashlib
import os
from pathlib import Path
import sys
import tempfile


KCONFIG = """config DIAMOND_RAM64
	bool "Diamond RAM64 compressed swap disk"
	depends on BLK_DEV && SWAP
	select ZSMALLOC
	help
	  Create /dev/diamond-ram64 with a sparse 16x logical address space
	  backed by compressed, deduplicated pages in volatile memory.
"""


def append_once(path, text, marker):
    old = path.read_text()
    if text not in old:
        if marker in old:
            raise ValueError(f"unexpected RAM64 definition in {path}")
        old = old.rstrip("\n") + "\n\n" + text
    return old.encode()


def zram_files(folder):
    zcomp, make = folder / "zcomp.c", folder / "Makefile"
    backend = folder / "backend_hyperram.c"
    if not (folder / "zcomp.h").exists():
        return {}
    header = (folder / "zcomp.h").read_text()
    if "struct zcomp_ops" not in header:
        return {}
    if not all(field in header for field in ("struct zcomp_req", "setup_params", "create_ctx", "dict_sz")):
        raise ValueError("unrecognized zram backend interface")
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
    return {backend: Path(__file__).with_name(backend.name).read_bytes(),
            zcomp: src.encode(), make: mk.encode()}


def install(source):
    source = Path(source).resolve()
    block = source / "drivers/block"
    driver, codec = block / "diamond_ram64.c", block / "ram64_codec.h"
    kconfig, kbuild = block / "Kconfig", block / "Makefile"
    here = Path(__file__).parent
    payloads = {
        driver: (here / driver.name).read_bytes(),
        codec: (here / codec.name).read_bytes(),
        kconfig: append_once(kconfig, KCONFIG, "DIAMOND_RAM64"),
        kbuild: append_once(kbuild, "obj-$(CONFIG_DIAMOND_RAM64) += diamond_ram64.o\n", "diamond_ram64"),
        **zram_files(block / "zram"),
    }
    if any(p.is_symlink() or p.resolve() != p for p in payloads):
        raise ValueError("unexpected RAM64 target")
    for target, signature in ((driver, b"Diamond RAM64 for Linux"),
                              (codec, b"DIAMOND_RAM64_CODEC_H"),
                              (block / "zram/backend_hyperram.c", b"Diamond Linux zram adapter")):
        if target in payloads and target.exists() and signature not in target.read_bytes():
            raise ValueError(f"refusing to replace an unrelated file: {target}")
    records = []
    for target, data in payloads.items():
        if not target.exists() or target.read_bytes() != data:
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
                tmp.write(data)
            os.chmod(tmp.name, 0o644)
            os.replace(tmp.name, target)
        records.append({"path": str(target.relative_to(source)), "sha256": hashlib.sha256(data).hexdigest()})
    return records


if __name__ == "__main__":
    install(Path(sys.argv[1]))
