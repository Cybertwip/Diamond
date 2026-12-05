#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Resolve and stage the exact kernel modules required by the USB bootstrap."""
import pathlib
import shutil
import subprocess
import sys

kernel, board, output = map(pathlib.Path, sys.argv[1:4])
output.mkdir(parents=True, exist_ok=True)
def normalize(name):
    return name.replace("-", "_")
def info(path, key):
    return subprocess.check_output(["modinfo", "-F", key, str(path)], text=True).strip()
modules = {}
for directory in (kernel, board):
    for path in directory.rglob("*.ko"):
        modules.setdefault(normalize(path.stem), []).append(path)
builtin = {normalize(pathlib.Path(line).stem) for line in (kernel / "modules.builtin").read_text().splitlines()}
roots = ["j36_mt6592_usb_phy", "musb_hdrc", "mediatek", "usb_storage", "sd_mod", "ntfs3",
         "j36_mt6592_input", "usbhid", "hid_generic", "xpad"]
if sys.argv[4:]:
    roots = sys.argv[4:]
done = set()
active = set()
order = []
def stage(name):
    name = normalize(name)
    if name in done or name in builtin:
        return
    if name in active:
        raise SystemExit(f"Module dependency cycle: {name}")
    paths = modules.get(name, [])
    if name == "mediatek":
        paths = [p for p in paths if p.as_posix().endswith("/drivers/usb/musb/mediatek.ko")]
    if len(paths) != 1:
        raise SystemExit(f"Expected exactly one module {name}: {paths}")
    path = paths[0]
    active.add(name)
    for dep in filter(None, info(path, "depends").split(",")):
        stage(dep)
    dest = output / path.name
    shutil.copy2(path, dest)
    subprocess.run(["arm-linux-gnueabihf-strip", "--strip-debug", str(dest)], check=True)
    order.append(dest.name)
    active.remove(name)
    done.add(name)
for root in roots:
    stage(root)
(output / "load.order").write_text("\n".join(order) + "\n")
print("Module order:", ", ".join(order))
