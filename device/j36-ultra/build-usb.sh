#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
WORK="$1"
SHARED_BUILD_CACHE="${DIAMOND_SHARED_BUILD_CACHE:-$WORK}"
source "$ROOT/../common/apt-cache.sh"
diamond_apt_cache_options "$WORK/apt-cache/usb"
ARTIFACTS="$2"
boot_only=false
board_only=false
if [[ ${3:-} == --board-only ]]; then board_only=true; fi
if [[ ${3:-} == --boot-only ]]; then boot_only=true; fi
# Reject stale kernel artifacts before the expensive application builds. The
# complete build selects XZ in the kernel itself, while keeping the fixed
# BOOTIMG limit and every recovery/UI component in the initial ramdisk.
if ! grep -qx 'CONFIG_KERNEL_XZ=y' "$ARTIFACTS/kernel.config"; then
    echo "J36 kernel artifacts use the old compression profile; run make j36-ultra to rebuild with CONFIG_KERNEL_XZ=y." >&2
    exit 1
fi
initial_budget=$(python3 "$ROOT/create_boot_image.py" --kernel "$ARTIFACTS/zImage-j36-ultra" --ramdisk-budget)
printf 'J36 BOOTIMG: fixed 9437184-byte partition; XZ kernel leaves %s bytes for the ramdisk\n' "$initial_budget"
export PATH="$HOME/.cargo/bin:$PATH"
TARGET=armv7-unknown-linux-musleabihf
if $boot_only && [[ -n ${J36_BOOT_BIN:-} ]]; then
    init="$J36_BOOT_BIN/init"
    dashboard="$J36_BOOT_BIN/dashboard"
else
    rust_target="$WORK/rust-target"
    # Keep the dashboard's musl compiler out of the apps worker. OpenXCloud
    # uses its own pinned Rust release and the GNU hard-float target.
    (
        if command -v cargo >/dev/null && command -v rustup >/dev/null; then
            rustup target add "$TARGET"
        else
            # Plain Multipass workers have no login Rust installation. Use the same
            # pinned Cargo, rustc, rust-lld and ARM musl std as the tablet dashboard.
            rust_stage="$SHARED_BUILD_CACHE/dashboard-rust"
            pixi_stage="$SHARED_BUILD_CACHE/../../boards/alcatel-pixi7/runtime/ui-build"
            if compgen -G "$pixi_stage/toolchain/rust-*/diamond-toolchain.json" >/dev/null; then
                rust_stage="$pixi_stage"
            fi
            rust_bin=$(python3 - "$ROOT/../alcatel-9006w" "$rust_stage" <<'PY'
import runpy, sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
dashboard = runpy.run_path(str(Path(sys.argv[1]) / "build-diamond-ui.py"))
cargo, _ = dashboard["prepare_toolchain"](Path(sys.argv[2]))
print(cargo.parent)
PY
            )
            # A cold install also prints download and installer progress.
            rust_bin=${rust_bin##*$'\n'}
            [[ -x "$rust_bin/cargo" && -x "$rust_bin/rustc" ]] || exit 1
            export PATH="$rust_bin:$PATH" RUSTC="$rust_bin/rustc"
            export CARGO_HOME="$rust_stage/cargo-home"
        fi
        export CARGO_TARGET_DIR="$rust_target"
        export CARGO_TARGET_ARMV7_UNKNOWN_LINUX_MUSLEABIHF_LINKER=rust-lld
        # Resolve only the committed lockfile; download missing dependencies once.
        fetch_args=(--manifest-path "$ROOT/rust/Cargo.toml" --target "$TARGET" --locked)
        if ! cargo fetch "${fetch_args[@]}" --offline >/dev/null 2>&1; then
            echo "Dashboard Cargo cache probe did not succeed; fetching locked crates."
            cargo fetch "${fetch_args[@]}"
        fi
        cargo_args=("${fetch_args[@]}" --offline)
        cargo build "${cargo_args[@]}" --profile boot-init --bin init
        cargo build "${cargo_args[@]}" --release --bin dashboard
    )
    init="$rust_target/$TARGET/boot-init/init"
    dashboard="$rust_target/$TARGET/release/dashboard"
fi
for file in "$init" "$dashboard"; do
    readelf -h "$file" | grep -q 'Machine:.*ARM'
    if readelf -l "$file" | grep -q INTERP; then
        echo "$file is dynamically linked" >&2
        exit 1
    fi
done
stage="$(mktemp -d "$WORK/diamond-stage.XXXXXX")"
trap 'rm -rf "$stage"' EXIT
mkdir -p "$stage/init/"{dev,proc,sys,usb,modules,gadget-modules,power-modules,share}
install -m 755 "$init" "$stage/init/init"
mkdir -p "$stage/init/opt/diamond/volumes/downloads"
mkdir -p "$stage/init/opt/diamond/"{bin,etc} "$stage/init/run/diamond-userdata"
install -m 755 "$dashboard" "$stage/init/opt/diamond/bin/dashboard"
# Keep card initialization available before the shared apps image mounts.
python3 - "$ROOT/../common" "$SHARED_BUILD_CACHE" "$stage/init/opt/diamond" <<'SD_TOOLS'
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
import card_runtime
for name, data in card_runtime.files(Path(sys.argv[2]), fuse=False).items():
    path = Path(sys.argv[3]) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(0o755 if path.name in ("mke2fs", "ld-linux-armhf.so.3") else 0o644)
SD_TOOLS
printf 'volume=4\nmuted=0\nbrightness=40\nspeaker=1\nauto_audio=1\ntheme=dark\n' > "$stage/init/opt/diamond/etc/settings"
printf 'ctrl_interface=/run/diamond-wifi\nupdate_config=1\n' > "$stage/init/opt/diamond/etc/wifi.conf"
SYSROOT="${J36_ARM_SYSROOT:-$WORK/armhf-chroot}"
if $board_only; then
    # Drivers and the USB debug service need the SDK, independent of the apps filesystem.
    SYSROOT="$WORK/board-sdk/sdk"
    python3 - "$ROOT/../alcatel-9006w" "$WORK/board-sdk" <<'PYTHON'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from application_runtime import prepare_sdk
prepare_sdk(Path(sys.argv[2]))
PYTHON
elif ! $boot_only; then
    python3 "$ROOT/../common/tablet_apps.py" --architecture 32 --worker-export \
        --cache "$SHARED_BUILD_CACHE" --output "$stage" --jobs "${DIAMOND_JOBS:-$(nproc)}"
    SYSROOT="$SHARED_BUILD_CACHE/tablet-apps/arm/app-runtime/sdk"
fi
if ! $boot_only || [[ -f "$SYSROOT/usr/lib/arm-linux-gnueabihf/libsodium.a" ]]; then
    bash "$ROOT/stage-boot-drivers.sh" "$WORK" "$stage/init" "$SYSROOT" "$ARTIFACTS"
fi
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/init/modules"
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/init/usb-phy-modules" j36_mt6592_usb_phy
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/init/usb-pc-modules" mediatek
# Keep HID support available to the optional apps runtime.
if [[ ! -f "$stage/init/usb/system/gamepad-modules/load.order" ]]; then
    python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/init/usb/system/gamepad-modules" libcomposite usb_f_hid
fi
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/init/gadget-modules" g_mass_storage
# ACM is obtained by function name at bind time and does not appear in modinfo depends.
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/init/debug-modules" usb_f_acm g_acm_ms
if [[ -f "$SYSROOT/usr/lib/arm-linux-gnueabihf/libsodium.a" ]]; then
    # The shared ARM SDK already has static libsodium and the ARM cross
    # compiler has libc. No apps root or network downloads are needed.
    python3 "$ROOT/update-key-header.py" "$stage/update-key.h"
    arm-linux-gnueabihf-gcc -mcpu=cortex-a7 -mfpu=neon-vfpv4 -Os -mthumb -Wall -Wextra -Werror \
        -ffunction-sections -fdata-sections -pthread -static -s -DDIAMOND_CTW_BOOT -I"$stage" "$ROOT/tools/usb-debug.c" \
        -Wl,--gc-sections "$SYSROOT/usr/lib/arm-linux-gnueabihf/libsodium.a" -o "$stage/init/opt/diamond/bin/usb-debug"
    install -Dm644 "$SYSROOT/usr/share/doc/libsodium-dev/copyright" "$stage/init/opt/diamond/licenses/libsodium"
else
# Diagnostics start from flash even with the app card removed. Use the ARM
# sysroot's musl headers and static library, caching them on older build VMs.
musl_root="$SYSROOT"
if [[ ! -f "$musl_root/usr/lib/arm-linux-musleabihf/libc.a" ]]; then
    musl_root="$WORK/armhf-musl"
    if [[ ! -f "$musl_root/usr/lib/arm-linux-musleabihf/libc.a" ]]; then
        mkdir -p "$stage/musl" "$musl_root"
        (cd "$stage/musl" && apt-get "${DIAMOND_APT_CACHE_OPTIONS[@]}" -o APT::Architecture=armhf -o Dir::Etc="$SYSROOT/etc/apt" \
            -o Dir::State::Lists="$SYSROOT/var/lib/apt/lists" download musl-dev:armhf)
        dpkg-deb -x "$stage"/musl/musl-dev_*_armhf.deb "$musl_root"
    fi
fi
python3 "$ROOT/update-key-header.py" "$stage/update-key.h"
musl_lib="$musl_root/usr/lib/arm-linux-musleabihf"
bash "$ROOT/build-debug-crypto.sh" "$WORK" "$SYSROOT" "$musl_root"
arm-linux-gnueabihf-gcc -mcpu=cortex-a7 -mfpu=neon-vfpv4 -Os -mthumb -Wall -Wextra -Werror -ffunction-sections -fdata-sections \
    -pthread -static -s -nostdinc -isystem "$musl_root/usr/include/arm-linux-musleabihf" \
    -isystem "$(arm-linux-gnueabihf-gcc -print-file-name=include)" -idirafter /usr/arm-linux-gnueabihf/include -nostdlib \
    "$musl_lib/crt1.o" "$musl_lib/crti.o" -DDIAMOND_CTW_BOOT -I"$stage" "$ROOT/tools/usb-debug.c" -Wl,--gc-sections \
    -Wl,--start-group "$WORK/bridge-crypto/libsodium.a" "$musl_lib/libc.a" -lgcc -Wl,--end-group "$musl_lib/crtn.o" \
    -o "$stage/init/opt/diamond/bin/usb-debug"
mkdir -p "$stage/init/opt/diamond/licenses"
install -m 644 "$musl_root/usr/share/doc/musl-dev/copyright" "$stage/init/opt/diamond/licenses/musl"
install -m 644 "$WORK/bridge-crypto/LICENSE" "$stage/init/opt/diamond/licenses/libsodium"
fi
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/init/power-modules" j36_mt6592_pmic j36_mt6592_backlight j36_mt6592_input
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/init/boot-power-modules" j36_mt6592_pmic
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/init/boot-input-modules" j36_mt6592_input
# Store identical module payloads once in the newc archive while retaining
# each independent load order. The kernel reconstructs the hard links.
python3 - "$stage/init" <<'MODULE_LINKS'
import hashlib
import os
from pathlib import Path
import sys
seen = {}
for path in sorted(Path(sys.argv[1]).rglob("*.ko")):
    key = (path.name, hashlib.sha256(path.read_bytes()).digest())
    if key in seen:
        path.unlink()
        os.link(seen[key], path)
    else:
        seen[key] = path
MODULE_LINKS
# Keep the hardware in passive peripheral mode until userspace selects its role.
cp "$ARTIFACTS/mt6592-j36-ultra.dtb" "$stage/release.dtb"
fdtput -t s "$stage/release.dtb" /usb@11200000 dr_mode peripheral
cat "$ARTIFACTS/zImage" "$stage/release.dtb" > "$stage/release.zImage"
# Bring both clusters online as soon as PMIC telemetry permits.
smp=${J36_APP_SMP:-staged}
case "$smp" in staged|mp0|apps) ;; *) echo "J36_APP_SMP must be staged, mp0 or apps" >&2; exit 2;; esac
# The ARM decompressor fills this field before Linux starts its uptime clock.
cmdline="diamond.usb=standard maxcpus=1 diamond.smp=$smp diamond.unpack_ms=000000 diamond.unpack_cache=0"
if $boot_only; then cmdline+=" diamond.boot_only=1"; fi
# Use a sortable, numeric UTC build version for support and retain the content
# signature for warm-boot integrity. Reproducible builds may set SOURCE_DATE_EPOCH.
version=$(python3 -c 'import datetime, os, time; print(datetime.datetime.fromtimestamp(int(os.environ.get("SOURCE_DATE_EPOCH") or time.time()), datetime.timezone.utc).strftime("%Y.%m.%d.%H%M%S"))')
printf '%s\n' "$version" > "$stage/init/firmware-version"
mkdir -p "$stage/init/etc"
printf '%s\n' "${DIAMOND_CTW_VERSION:-$(date +%s%N)}" > "$stage/init/etc/diamond-ctw-version"
printf '1\n' > "$stage/init/etc/diamond-ctw-components"
printf 'Diamond Virtua %s\n' "$version" > "$stage/firmware-version.txt"
# Hash the complete staged release, including links, modes and the host-built LK.
# The two ID files are added only after computing the digest.
python3 - "$stage" "${J36_LK_ID:-}" "$cmdline" <<'FIRMWARE_ID'
import hashlib
import os
from pathlib import Path
import stat
import sys
root = Path(sys.argv[1])
h = hashlib.sha256()
def field(value):
    h.update(len(value).to_bytes(8, 'little'))
    h.update(value)
field(b'Diamond firmware identity v1')
field(sys.argv[2].encode())
field(sys.argv[3].encode())
for path in [root / 'release.zImage', *sorted((root / 'init').rglob('*'))]:
    field(os.fsencode(path.relative_to(root)))
    mode = path.lstat().st_mode
    field(str(mode).encode())
    if stat.S_ISLNK(mode):
        field(os.fsencode(os.readlink(path)))
    elif stat.S_ISREG(mode):
        field(bytes.fromhex(hashlib.file_digest(path.open('rb'), 'sha256').hexdigest()))
identity = h.hexdigest() + '\n'
(root / 'init/firmware-id').write_text(identity)
FIRMWARE_ID
# Prefer fast initramfs decompression when the fixed BOOTIMG partition permits it.
grep -q '^CONFIG_RD_GZIP=y$' "$ARTIFACTS/kernel.config"
grep -q '^CONFIG_RD_XZ=y$' "$ARTIFACTS/kernel.config"
(cd "$stage/init"; find . -print0 | LC_ALL=C sort -z | cpio --null -o --format=newc --owner=0:0 2>/dev/null) > "$stage/initramfs.cpio"
ramdisk="$stage/initramfs-j36-ultra.cpio.compressed"
pack_boot() {
    python3 "$ROOT/create_boot_image.py" --kernel "$stage/release.zImage" \
        --ramdisk "$ramdisk" --extra-cmdline "$cmdline" --output "$stage/boot.img" \
        --layout-report "$stage/boot-layout.json"
}
budget=$(python3 "$ROOT/create_boot_image.py" --kernel "$stage/release.zImage" --ramdisk-budget)
fit_ramdisk() {
    local codec="$1" decoder="$2"
    shift 2
    grep -qx "CONFIG_RD_${decoder}=y" "$ARTIFACTS/kernel.config" || return 1
    command -v "$1" >/dev/null || return 1
    "$@" < "$stage/initramfs.cpio" > "$ramdisk" || exit 1
    local bytes
    bytes=$(stat -c %s "$ramdisk")
    printf '%s ramdisk: %s bytes, slot budget %s bytes\n' "$codec" "$bytes" "$budget"
    (( bytes <= budget )) || return 1
    echo "Boot ramdisk: $codec"
}
# Prefer cheap decoding on the handheld. Higher Zstandard levels spend the
# extra time on the build machine and can fit where both -3 and gzip overflow.
fit_ramdisk LZ4 LZ4 lz4 -l -12 -q -c ||
    fit_ramdisk Zstandard ZSTD zstd -q -3 -c ||
    fit_ramdisk Zstandard ZSTD zstd -q -19 -c ||
    fit_ramdisk gzip GZIP gzip -n -9 -c ||
    fit_ramdisk XZ XZ xz --threads=1 --check=crc32 --lzma2=preset=9e,dict=4MiB -c ||
    { grep -qx 'CONFIG_XZ_DEC_ARM=y' "$ARTIFACTS/kernel.config" &&
      fit_ramdisk XZ-ARM XZ xz --threads=1 --check=crc32 --arm --lzma2=preset=9e,dict=16MiB -c; } ||
    { echo "No supported ramdisk fits the J36 BOOTIMG slot" >&2; exit 1; }
pack_boot

if $boot_only || $board_only; then
    files=(boot.img boot-layout.json initramfs-j36-ultra.cpio.compressed firmware-version.txt)
    for file in "${files[@]}"; do mv "$stage/$file" "$ARTIFACTS/$file"; done
    (cd "$ARTIFACTS"; sha256sum "${files[@]}" zImage zImage-j36-ultra mt6592-j36-ultra.dtb kernel.config > SHA256SUMS)
    exit 0
fi

files=(boot.img boot-layout.json diamond-apps.img apps-image.json initramfs-j36-ultra.cpio.compressed firmware-version.txt)
for file in "${files[@]}"; do
    mv "$stage/$file" "$ARTIFACTS/$file"
done
(cd "$ARTIFACTS"; sha256sum "${files[@]}" zImage zImage-j36-ultra mt6592-j36-ultra.dtb kernel.config > SHA256SUMS)
# Keep previously built diagnostic firmware recoverable, outside the release.
for file in boot-pc.img boot-charge.img boot-novbus.img boot-1cpu.img boot-4cpu.img diamond-usb.img diamond-usb-mali.img; do
    if [[ -f "$ARTIFACTS/$file" ]]; then
        recovery="${recovery:-$(mktemp -d "$(dirname "$ARTIFACTS")/previous-images.XXXXXX")}"
        mv "$ARTIFACTS/$file" "$recovery/$file"
    fi
done
(cd "$ARTIFACTS"; ls -lh "${files[@]}")
