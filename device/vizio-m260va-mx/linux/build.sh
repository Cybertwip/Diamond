#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Use a private board worktree prepared with device/common/kernel_source.py.
set -eu
src="$(cd "$(dirname "$0")" && pwd)"
work="$(cd "$1" && pwd)"
kernel="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["source_directory"])' "$work/kernel.json")"
case "$kernel" in
    "$work/kernel-sources/"*) ;;
    *) echo "Expected a dedicated TV kernel worktree" >&2; exit 1 ;;
esac
# Multipass stages the shared installer and its source files beside this script.
overlay="$src/../../common/hyperram"
if [[ -f "$src/install.py" ]]; then overlay="$src"; fi
python3 "$overlay/install.py" "$kernel"
out="$work/out"
mkdir -p "$out" "$kernel/arch/arm/mach-mt5387"
for input in Kconfig Makefile platform.c bim.c; do
    dst="$kernel/arch/arm/mach-mt5387/$input"
    cmp -s "$src/$input" "$dst" || install -m 644 "$src/$input" "$dst"
done
python3 - "$kernel/arch/arm" <<'PY'
from pathlib import Path
import sys
arm = Path(sys.argv[1])
for file, marker, entry in (
    ("Makefile", "machine-$(CONFIG_ARCH_MEDIATEK)", "machine-$(CONFIG_ARCH_MT5387)\t\t+= mt5387"),
    ("Kconfig", 'source "arch/arm/mach-mediatek/Kconfig"', 'source "arch/arm/mach-mt5387/Kconfig"'),
):
    path = arm / file
    text = path.read_text()
    if entry not in text:
        if text.count(marker) != 1:
            raise ValueError("Unsupported kernel layout: " + file)
        path.write_text(text.replace(marker, entry + "\n" + marker))
PY
export ARCH=arm CROSS_COMPILE="${CROSS_COMPILE:-arm-linux-gnueabihf-}"
export KBUILD_BUILD_USER=diamond KBUILD_BUILD_HOST=arm926
export KBUILD_BUILD_TIMESTAMP="$(git -C "$kernel" log -1 --format=%cD)"
build_kernel() { make -s -C "$kernel" O="$out" -j"${JOBS:-3}" "$@"; }
build_kernel KCONFIG_ALLCONFIG="$src/diamond.config" allnoconfig
for flag in ARCH_MT5387 ARCH_VERSATILE CPU_ARM926T AEABI BLK_DEV_INITRD BINFMT_ELF SERIAL_AMBA_PL011_CONSOLE SWAP DIAMOND_RAM64 ZSMALLOC; do
    grep -qx "CONFIG_$flag=y" "$out/.config" || { echo "Missing $flag" >&2; exit 1; }
done
build_kernel arch/arm/mach-mt5387/
build_kernel zImage arm/versatile-pb.dtb
dtc -I dts -O dtb -o "$out/mt5387-vizio-m260va-mx.dtb" "$src/mt5387-vizio-m260va-mx.dts"
grep -q ' mt5387_handle_irq$' "$out/System.map"
grep -q ' mt5387_timer_init$' "$out/System.map"
ls -lh "$out/arch/arm/boot/zImage" "$out/mt5387-vizio-m260va-mx.dtb"
