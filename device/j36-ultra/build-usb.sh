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
if [[ ${3:-} == --boot-only ]]; then boot_only=true; fi
win32=$(python3 "$ROOT/../common/win32_config.py")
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
if ! command -v cargo >/dev/null || ! command -v rustup >/dev/null; then
    echo "Install Rust with rustup (minimal profile) before building the USB dashboard." >&2
    exit 1
fi
rustup target add "$TARGET"
export CARGO_TARGET_DIR="$WORK/rust-target"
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
init="$CARGO_TARGET_DIR/$TARGET/boot-init/init"
dashboard="$CARGO_TARGET_DIR/$TARGET/release/dashboard"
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
mkdir -p "$stage/init/"{dev,proc,sys,usb,modules,gadget-modules,power-modules,share} "$stage/usb/"{games,config,storage,system/bin,system/assets/audio}
install -m 755 "$init" "$stage/init/init"
mkdir -p "$stage/init/opt/diamond/volumes/downloads"
mkdir -p "$stage/init/opt/diamond/"{bin,etc} "$stage/init/run/diamond-userdata"
install -m 755 "$dashboard" "$stage/init/opt/diamond/bin/dashboard"
printf 'volume=4\nmuted=0\nbrightness=40\nspeaker=1\nauto_audio=1\ntheme=dark\n' > "$stage/init/opt/diamond/etc/settings"
printf 'ctrl_interface=/run/diamond-wifi\nupdate_config=1\n' > "$stage/init/opt/diamond/etc/wifi.conf"
SYSROOT="${J36_ARM_SYSROOT:-$WORK/armhf-chroot}"
if ! $boot_only; then
# Native archive tooling lives on the read-only apps volume, never in BOOTIMG.
python3 "$ROOT/../common/prepare-sevenzip.py" --cache "$SHARED_BUILD_CACHE/sevenzip" \
    --bin-dir "$stage/usb/system/bin" --notice-dir "$stage/usb/system/licenses/7zip"
# Same ARMhf BusyBox toolset as Pixi. Keep it off the tight boot ramdisk.
busybox_prepare="$ROOT/../alcatel-9006w/prepare-busybox.py"
if [[ -n ${DIAMOND_CI_BUSYBOX:-} ]]; then
    shared_busybox="$DIAMOND_CI_BUSYBOX"
    python3 "$busybox_prepare" --arch arm --output "$shared_busybox" --check-existing
else
    shared_busybox="$SHARED_BUILD_CACHE/busybox-armhf/busybox"
    python3 "$busybox_prepare" --arch arm --output "$shared_busybox"
fi
install -m 755 "$shared_busybox" "$stage/usb/system/bin/busybox"
install -Dm644 "$shared_busybox.provenance.json" "$stage/usb/system/licenses/busybox/provenance.json"
mkdir -p "$stage/usb/system/assets/ui"
cp "$ROOT/assets/ui/font.a8" "$ROOT/assets/ui/LICENSE_DEJAVU" "$ROOT/assets/ui/LICENSE_UNIFONT" "$stage/usb/system/assets/ui/"
arm-linux-gnueabihf-gcc -mcpu=cortex-a7 -mfpu=neon-vfpv4 -Os -Wall -Wextra -Werror -static -s "$ROOT/tools/mixer.c" -o "$stage/usb/system/bin/mixer"
arm-linux-gnueabihf-gcc -mcpu=cortex-a7 -mfpu=neon-vfpv4 -Os -Wall -Wextra -Werror -static -s "$ROOT/tools/ui-sound.c" -o "$stage/usb/system/bin/ui-sound"
arm-linux-gnueabihf-gcc -mcpu=cortex-a7 -mfpu=neon-vfpv4 -Os -Wall -Wextra -Werror -static -s "$ROOT/tools/diamond-mirror.c" -o "$stage/usb/system/bin/diamond-mirror"
arm-linux-gnueabihf-gcc -mcpu=cortex-a7 -mfpu=neon-vfpv4 -Os -Wall -Wextra -Werror -static -s -pthread "$ROOT/tools/gamepad-usb.c" -o "$stage/usb/system/bin/gamepad-usb"
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/usb/system/gamepad-modules" libcomposite usb_f_hid usb_f_fs
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/usb/system/display-modules" udl
# Host-only UVC and its automatic kmod dependency closure stay off BOOTIMG.
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/usb/system/camera-modules" uvcvideo
python3 "$ROOT/generate-ui-sounds.py" "$stage/usb/system/assets/audio"
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/usb/system/modules" j36_mt6592_pmic j36_mt6592_backlight j36_mt6592_audio
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/usb/system/wifi-modules" j36_mt6592_wifi
cp -a "$ROOT/firmware" "$stage/usb/system/firmware"
# Package only the ARM network executables and their shared library closure.
network="$stage/usb/system/network"
mkdir -p "$network/bin"
arm-linux-gnueabihf-gcc -mcpu=cortex-a7 -mfpu=neon-vfpv4 -Os -Wall -Wextra -Werror -s "$ROOT/tools/wifi-psk.c" \
    -Wl,-rpath-link,"$SYSROOT/usr/lib/arm-linux-gnueabihf" \
    "$SYSROOT/usr/lib/arm-linux-gnueabihf/libcrypto.so.3" -o "$network/bin/diamond-psk"
arm-linux-gnueabihf-gcc -mcpu=cortex-a7 -mfpu=neon-vfpv4 -Os -Wall -Wextra -Werror -static -s "$ROOT/tools/dhcp-hook.c" -o "$network/dhcp-hook"
python3 "$ROOT/stage-network.py" "$SYSROOT" "$network"
# Fullscreen applications run in an isolated ARM runtime, with only the public
# FAT share bound into their filesystem.
apps="$stage/usb/system/apps"
game_debs="$WORK/armhf-game-debs"
game_libs="$stage/game-libs"
mkdir -p "$game_debs" "$game_libs"
for dependency in libglu1-mesa:libGLU.so.1 libopengl0:libOpenGL.so.0 libnss3:libnssckbi.so \
        mesa-vulkan-drivers:libvulkan_lvp.so libxkbcommon-x11-0:libxkbcommon-x11.so.0 libxcb-xkb1:libxcb-xkb.so.1; do
    package=${dependency%%:*}
    [[ -e "$SYSROOT/usr/lib/arm-linux-gnueabihf/${dependency#*:}" ]] && continue
    version=$(apt-cache "${DIAMOND_APT_CACHE_OPTIONS[@]}" -o APT::Architecture=armhf -o Dir::Etc="$SYSROOT/etc/apt" \
        -o Dir::State::Lists="$SYSROOT/var/lib/apt/lists" policy "$package:armhf" | awk '/Candidate:/ { print $2 }')
    archive="$game_debs/${package}_${version}_armhf.deb"
    if [[ ! -f "$archive" ]]; then
        mkdir -p "$stage/debs/$package"
        (cd "$stage/debs/$package" && apt-get "${DIAMOND_APT_CACHE_OPTIONS[@]}" -o APT::Architecture=armhf -o Dir::Etc="$SYSROOT/etc/apt" \
            -o Dir::State::Lists="$SYSROOT/var/lib/apt/lists" download "$package:armhf=$version" &&
            mv ./*.deb "$archive")
    fi
    dpkg-deb -x "$archive" "$game_libs"
done
if [[ ! -s "$SYSROOT/etc/ssl/certs/ca-certificates.crt" ]]; then
    apt_ca=(-o APT::Architecture=armhf -o Dir::Etc="$SYSROOT/etc/apt" -o Dir::State::Lists="$SYSROOT/var/lib/apt/lists" -o Dir::State::status="$SYSROOT/var/lib/dpkg/status")
    version=$(apt-cache "${DIAMOND_APT_CACHE_OPTIONS[@]}" "${apt_ca[@]}" policy ca-certificates | awk '/Candidate:/ { print $2 }')
    archive="$game_debs/ca-certificates_${version}_all.deb"
    if [[ ! -f "$archive" ]]; then
        mkdir -p "$stage/debs/ca-certificates"
        (cd "$stage/debs/ca-certificates" && apt-get "${DIAMOND_APT_CACHE_OPTIONS[@]}" "${apt_ca[@]}" download "ca-certificates=$version" && mv ./*.deb "$archive")
    fi
    dpkg-deb -x "$archive" "$game_libs"
fi
# Preserve the shared GUI and NSS libraries without downloading a browser.
shared_gui_missing=false
for library in libgtk-3.so.0 libnspr4.so libplc4.so libnss3.so libXt.so.6; do
    [[ -e "$SYSROOT/usr/lib/arm-linux-gnueabihf/$library" || -e "$game_libs/usr/lib/arm-linux-gnueabihf/$library" ]] || shared_gui_missing=true
done
if $shared_gui_missing; then
    apt_options=(-o APT::Architecture=armhf -o Dir::Etc="$SYSROOT/etc/apt"
        -o Dir::State::Lists="$SYSROOT/var/lib/apt/lists" -o Dir::State::status="$SYSROOT/var/lib/dpkg/status")
    cache="$WORK/armhf-shared-gui-debs"
    mkdir -p "$cache/partial"
    apt-get "${DIAMOND_APT_CACHE_OPTIONS[@]}" -q -y --no-install-recommends --download-only -o Debug::NoLocking=true \
        "${apt_options[@]}" -o Dir::Cache::archives="$cache" install libgtk-3-0t64:armhf libnss3:armhf libnspr4:armhf libxt6t64:armhf
    for archive in "$cache"/*.deb; do
        [[ -f "$archive" ]] || continue
        dpkg-deb -x "$archive" "$game_libs"
    done
fi
bash "$ROOT/build-app-gl.sh" "$WORK" "$SYSROOT" "$game_libs"
bash "$ROOT/build-openxcloud.sh" "$WORK" "$SYSROOT"
source "$ROOT/../common/openxcloud-profile.sh"
cloud_cache=$(diamond_openxcloud_target "$WORK/openxcloud-build")
cloud_target="$cloud_cache/armv7-unknown-linux-gnueabihf/release/openxcloud"
install -Dm755 "$cloud_target" "$game_libs/usr/bin/openxcloud"
arm-linux-gnueabihf-strip "$game_libs/usr/bin/openxcloud"
python3 "$ROOT/../common/build-box86.py" --work "$SHARED_BUILD_CACHE/box86-build" --jobs "${DIAMOND_JOBS:-${J36_JOBS:-$(nproc)}}" --output "$game_libs/usr/bin/box86"
python3 "$ROOT/stage-apps.py" "$SYSROOT" "$apps" "$game_libs"
if [[ "$win32" == 1 ]]; then
    grep -qx 'CONFIG_SQUASHFS=y' "$ARTIFACTS/kernel.config"
    grep -qx 'CONFIG_SQUASHFS_ZSTD=y' "$ARTIFACTS/kernel.config"
    python3 "$ROOT/../common/stage-wine32.py" --work "$SHARED_BUILD_CACHE/wine32" \
        --apps-root "$apps" --squashfs --jobs "${DIAMOND_JOBS:-${J36_JOBS:-$(nproc)}}"
fi
python3 "$ROOT/../common/build-android-runtime.py" --work "$SHARED_BUILD_CACHE/android-build" --output "$apps" --jobs "${DIAMOND_JOBS:-${J36_JOBS:-$(nproc)}}" --stage-dependencies
install -Dm644 "$ROOT/../common/diamond-camera.py" "$apps/opt/diamond/bin/diamond-camera.py"
install -Dm644 "$ROOT/../../apps/box86/LICENSE" "$apps/licenses/box86/LICENSE"
mkdir -p "$apps/licenses/openxcloud"
cp "$ROOT"/../../apps/openxcloud/{LICENSE,THIRD_PARTY_NOTICES.md} "$apps/licenses/openxcloud/"
music_headers="$SYSROOT"
if [[ ! -f "$music_headers/usr/include/SDL2/SDL.h" || ! -f "$music_headers/usr/include/arm-linux-gnueabihf/mpg123.h" || ! -f "$music_headers/usr/include/arm-linux-gnueabihf/libswscale/swscale.h" || ! -f "$music_headers/usr/include/arm-linux-gnueabihf/libavformat/avio.h" ]]; then
    music_headers="$WORK/armhf-music-dev"
    if [[ ! -f "$music_headers/usr/include/SDL2/SDL.h" || ! -f "$music_headers/usr/include/arm-linux-gnueabihf/mpg123.h" || ! -f "$music_headers/usr/include/arm-linux-gnueabihf/libswscale/swscale.h" || ! -f "$music_headers/usr/include/arm-linux-gnueabihf/libavformat/avio.h" ]]; then
        mkdir -p "$stage/music-dev" "$music_headers"
        (cd "$stage/music-dev" && apt-get "${DIAMOND_APT_CACHE_OPTIONS[@]}" -o APT::Architecture=armhf -o Dir::Etc="$SYSROOT/etc/apt" \
            -o Dir::State::Lists="$SYSROOT/var/lib/apt/lists" download libsdl2-dev:armhf libmpg123-dev:armhf libavformat-dev:armhf libavutil-dev:armhf libavcodec-dev:armhf libswresample-dev:armhf libswscale-dev:armhf)
        for deb in "$stage"/music-dev/*.deb; do dpkg-deb -x "$deb" "$music_headers"; done
    fi
fi
arm_lib="$SYSROOT/usr/lib/arm-linux-gnueabihf"
arm-linux-gnueabihf-gcc -Os -Wall -Wextra -Werror -s "$ROOT/tools/volume-label.c" \
    -Wl,--dynamic-linker=/usb/system/apps/lib/ld-linux-armhf.so.3 \
    -Wl,--disable-new-dtags,-rpath,/usb/system/apps/lib/arm-linux-gnueabihf \
    "$apps/lib/arm-linux-gnueabihf/libblkid.so.1" -o "$stage/init/opt/diamond/bin/volume-label"
# Module CRCs and the apps layout determine compatibility for boot-only updates.
{
    cat "$WORK/kernel-build/Module.symvers"
    # Do not let an old launcher accept the new compressed guest by mistake.
    # Keep the previous identifier for releases without a Win32 runtime.
    if [[ "$win32" == 1 ]]; then
        printf '%s\n' 'diamond-j36-wine32-squashfs-zstd-v1'
    fi
} | sha256sum | cut -d' ' -f1 > "$stage/init/apps-module-abi"
cp "$stage/init/apps-module-abi" "$stage/usb/system/apps-module-abi"
arm-linux-gnueabihf-gcc -mcpu=cortex-a7 -mfpu=neon-vfpv4 -Os -Wall -Wextra -Werror -s -I"$SYSROOT/usr/include" \
    -I"$SYSROOT/usr/include/arm-linux-gnueabihf" "$ROOT/tools/app-gl-device.c" \
    -Wl,-rpath-link,"$apps/lib/arm-linux-gnueabihf" "$arm_lib/libEGL.so.1" "$arm_lib/libGL.so.1" "$arm_lib/libX11.so.6" -o "$apps/usr/bin/diamond-gl-device"
arm-linux-gnueabihf-gcc -O2 -mcpu=cortex-a7 -mfpu=neon-vfpv4 -Wall -Wextra -Werror -s \
    -I"$music_headers/usr/include/SDL2" -I"$music_headers/usr/include/arm-linux-gnueabihf" "$ROOT/tools/video-player.c" \
    -Wl,-rpath-link,"$apps/lib/arm-linux-gnueabihf" -Wl,-rpath-link,"$arm_lib" \
    "$arm_lib/libSDL2-2.0.so.0" "$arm_lib/libavformat.so.61" "$arm_lib/libavcodec.so.61" \
    "$arm_lib/libavutil.so.59" "$arm_lib/libswscale.so.8" -o "$apps/usr/bin/diamond-video"
arm-linux-gnueabihf-gcc -O2 -mcpu=cortex-a7 -mfpu=neon-vfpv4 -Wall -Wextra -Werror -s \
    -I"$music_headers/usr/include/SDL2" -I"$music_headers/usr/include/arm-linux-gnueabihf" \
    -I"$SYSROOT/usr/include/freetype2" "$ROOT/tools/music-player.c" \
    -Wl,-rpath-link,"$apps/lib/arm-linux-gnueabihf" -Wl,-rpath-link,"$arm_lib" \
    "$arm_lib/libSDL2-2.0.so.0" "$arm_lib/libmpg123.so.0" \
    "$arm_lib/libfreetype.so.6" "$arm_lib/libavformat.so.61" -lm -o "$stage/init/opt/diamond/bin/music-player"
mkdir -p "$stage/usb/system/bin"
damage_headers="$WORK/armhf-display-dev"
if [[ ! -f "$damage_headers/usr/include/X11/extensions/Xdamage.h" || ! -f "$damage_headers/usr/include/X11/extensions/Xfixes.h" ]]; then
    mkdir -p "$stage/display-dev" "$damage_headers"
    (cd "$stage/display-dev" && apt-get "${DIAMOND_APT_CACHE_OPTIONS[@]}" -o APT::Architecture=armhf -o Dir::Etc="$SYSROOT/etc/apt" \
        -o Dir::State::Lists="$SYSROOT/var/lib/apt/lists" download libxdamage-dev:armhf libxfixes-dev:armhf)
    for archive in "$stage"/display-dev/*.deb; do dpkg-deb -x "$archive" "$damage_headers"; done
fi
arm-linux-gnueabihf-gcc -mcpu=cortex-a7 -mfpu=neon-vfpv4 -Os -Wall -Wextra -Werror -I"$damage_headers/usr/include" \
    -I"$SYSROOT/usr/include" -I"$SYSROOT/usr/include/arm-linux-gnueabihf" \
    "$ROOT/tools/app-runner.c" \
    -Wl,-rpath-link,"$SYSROOT/usr/lib/arm-linux-gnueabihf" \
    -Wl,--dynamic-linker=/usb/system/apps/lib/ld-linux-armhf.so.3 \
    -Wl,--disable-new-dtags,-rpath,/usb/system/apps/lib/arm-linux-gnueabihf \
    "$SYSROOT/usr/lib/arm-linux-gnueabihf/libX11.so.6" \
    "$SYSROOT/usr/lib/arm-linux-gnueabihf/libXtst.so.6" "$arm_lib/libXdamage.so.1" \
    -o "$stage/init/opt/diamond/bin/app-runner"
mkdir -p "$apps/opt/diamond-debug" "$stage/usb/config/debug-files"
arm-linux-gnueabihf-gcc -mcpu=cortex-a7 -mfpu=neon-vfpv4 -Os -Wall -Wextra -Werror -s \
    -I"$SYSROOT/usr/include" -I"$SYSROOT/usr/include/arm-linux-gnueabihf" \
    -I"$music_headers/usr/include/SDL2" -I"$music_headers/usr/include/arm-linux-gnueabihf" "$ROOT/examples/usb-debug/hello.c" \
    -Wl,-rpath-link,"$apps/lib/arm-linux-gnueabihf" -Wl,-rpath-link,"$arm_lib" \
    "$arm_lib/libSDL2-2.0.so.0" "$arm_lib/libX11.so.6" -o "$ARTIFACTS/debug-hello"
ln -s /opt/diamond/bin/app-runner "$stage/usb/system/bin/app-runner"


printf 'Diamond J36 Ultra v1\n' > "$stage/usb/diamond.marker"
printf 'Diamond eMMC apps v1\n' > "$stage/usb/diamond-apps.marker"
fi
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/init/modules"
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/init/usb-phy-modules" j36_mt6592_usb_phy
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/init/usb-pc-modules" mediatek
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/init/gadget-modules" g_mass_storage
# ACM is obtained by function name at bind time and does not appear in modinfo depends.
python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/init/debug-modules" usb_f_acm g_acm_ms
if $boot_only && [[ -f "$SYSROOT/usr/lib/arm-linux-gnueabihf/libsodium.a" ]]; then
    # The shared ARM SDK already has static libsodium and the ARM cross
    # compiler has libc. No apps root or network downloads are needed.
    python3 "$ROOT/update-key-header.py" "$stage/update-key.h"
    arm-linux-gnueabihf-gcc -mcpu=cortex-a7 -mfpu=neon-vfpv4 -Os -mthumb -Wall -Wextra -Werror \
        -ffunction-sections -fdata-sections -static -s -I"$stage" "$ROOT/tools/usb-debug.c" \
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
    -static -s -nostdinc -isystem "$musl_root/usr/include/arm-linux-musleabihf" -nostdlib \
    "$musl_lib/crt1.o" "$musl_lib/crti.o" -I"$stage" "$ROOT/tools/usb-debug.c" -Wl,--gc-sections \
    -Wl,--start-group "$WORK/bridge-crypto/libsodium.a" "$musl_lib/libc.a" -lgcc -Wl,--end-group "$musl_lib/crtn.o" \
    -o "$stage/init/opt/diamond/bin/usb-debug"
install -m 755 "$stage/init/opt/diamond/bin/usb-debug" "$stage/usb/system/bin/usb-debug"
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
# Always package the working Lima GPU runtime before fingerprinting the release.
if ! $boot_only; then
    bash "$ROOT/build-mali.sh" "$WORK" "$stage/usb/system/gpu" "$apps"
    python3 "$ROOT/stage_modules.py" "$WORK/kernel-build" "$WORK/module-src" "$stage/usb/system/gpu/modules" lima
fi
# Keep the hardware in passive peripheral mode until userspace selects its role.
cp "$ARTIFACTS/mt6592-j36-ultra.dtb" "$stage/release.dtb"
fdtput -t s "$stage/release.dtb" /usb@11200000 dr_mode peripheral
cat "$ARTIFACTS/zImage" "$stage/release.dtb" > "$stage/release.zImage"
# Bring both clusters online as soon as PMIC telemetry permits.
smp=${J36_APP_SMP:-staged}
case "$smp" in staged|mp0|apps) ;; *) echo "J36_APP_SMP must be staged, mp0 or apps" >&2; exit 2;; esac
cmdline="diamond.usb=standard maxcpus=1 diamond.smp=$smp"
if $boot_only; then cmdline+=" diamond.boot_only=1"; fi
# Use a sortable, numeric UTC build version for support and retain the content
# signature for warm-boot integrity. Reproducible builds may set SOURCE_DATE_EPOCH.
version=$(python3 -c 'import datetime, os, time; print(datetime.datetime.fromtimestamp(int(os.environ.get("SOURCE_DATE_EPOCH") or time.time()), datetime.timezone.utc).strftime("%Y.%m.%d.%H%M%S"))')
printf '%s\n' "$version" > "$stage/init/firmware-version"
install -m 644 "$stage/init/firmware-version" "$stage/usb/system/firmware-version"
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
for path in [root / 'release.zImage', *sorted((root / 'init').rglob('*')), *sorted((root / 'usb').rglob('*'))]:
    field(os.fsencode(path.relative_to(root)))
    mode = path.lstat().st_mode
    field(str(mode).encode())
    if stat.S_ISLNK(mode):
        field(os.fsencode(os.readlink(path)))
    elif stat.S_ISREG(mode):
        field(bytes.fromhex(hashlib.file_digest(path.open('rb'), 'sha256').hexdigest()))
identity = h.hexdigest() + '\n'
(root / 'init/firmware-id').write_text(identity)
(root / 'usb/system/firmware-id').write_text(identity)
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
      fit_ramdisk XZ-ARM XZ xz --threads=1 --check=crc32 --arm --lzma2=preset=9e,dict=4MiB -c; } ||
    { echo "No supported ramdisk fits the J36 BOOTIMG slot" >&2; exit 1; }
pack_boot

if $boot_only; then
    files=(boot.img boot-layout.json initramfs-j36-ultra.cpio.compressed firmware-version.txt)
    for file in "${files[@]}"; do mv "$stage/$file" "$ARTIFACTS/$file"; done
    (cd "$ARTIFACTS"; sha256sum "${files[@]}" zImage zImage-j36-ultra mt6592-j36-ultra.dtb kernel.config > SHA256SUMS)
    exit 0
fi

# Keep the verified 1200 MiB ANDROID partition, while publishing only the
# filesystem bytes needed by this release. Legacy mode retains full-size
# images for a device still using the original signed-update verifier.
python3 "$ROOT/build-apps-image.py" --source "$stage/usb" --output "$stage/diamond-apps.img"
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
