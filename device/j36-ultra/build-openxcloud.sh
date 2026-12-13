#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
set -euo pipefail
work=$1
sysroot=$2
board=$(cd "$(dirname "$0")" && pwd)
source_dir="$board/../../apps/openxcloud"
arch=arm-linux-gnueabihf
target=armv7-unknown-linux-gnueabihf
cache="$work/openxcloud-build"
source "$board/../common/apt-cache.sh"
diamond_apt_cache_options "$cache/apt-cache"
mkdir -p "$cache/debs"
# Build the board patch in the cache so native Linux builds also leave the
# pinned submodule clean. Preserve mtimes on identical inputs for Cargo.
app=crates/xcloud-app/src/app.rs
main=crates/xcloud-app/src/main.rs
rsync -a --checksum --no-times --omit-dir-times --delete --exclude='/.git' --exclude='/target' --exclude="/$app" --exclude="/$main" "$source_dir/" "$cache/source/"
patched=$(mktemp "$cache/app-rs.XXXXXX")
trap 'rm -f "$patched"' EXIT
patch --silent --fuzz=0 -o "$patched" "$source_dir/$app" "$board/openxcloud-gl.patch"
if ! cmp -s "$patched" "$cache/source/$app"; then
    install -m 644 "$patched" "$cache/source/$app"
fi
patch --silent --fuzz=0 -o "$patched" "$source_dir/$main" "$board/openxcloud-handheld.patch"
if ! cmp -s "$patched" "$cache/source/$main"; then
    install -m 644 "$patched" "$cache/source/$main"
fi
cd "$cache/source"
patch --silent --fuzz=0 -p1 -i "$board/../common/openxcloud-session-lifecycle.patch"
export PATH="$HOME/.cargo/bin:$PATH"
toolchain=$(awk -F'"' '/^channel/ {print $2}' rust-toolchain.toml)
rustup toolchain install "$toolchain" --profile minimal --target "$target"
if ! command -v clang >/dev/null || ! ldconfig -p | grep 'libclang-.*\.so' >/dev/null; then
    sudo apt-get install -y clang libclang-dev cmake
fi
# Kernel builds prepend compiler-cache wrappers to PATH. Bindgen needs the
# real clang binary to locate its builtin headers.
export CLANG_PATH="${CLANG_PATH:-/usr/bin/clang}"
# Use an independent sysroot so desktop build dependencies never enter the boot image.
dev="$cache/arm-dev"
if [[ ! -f "$dev/.ready" || ! -f "$dev/usr/include/vulkan/vulkan.h" ]]; then
    mkdir -p "$dev/usr/lib" "$dev/usr/share"
    ln -sfn usr/lib "$dev/lib"
    cp -a --reflink=auto "$sysroot/usr/include" "$dev/usr/"
    cp -a --reflink=auto "$sysroot/usr/lib/$arch" "$dev/usr/lib/"
    cp -a --reflink=auto "$sysroot/usr/share/pkgconfig" "$dev/usr/share/"
    opts=(-o APT::Architecture=armhf -o Dir::Etc="$sysroot/etc/apt" -o Dir::State::Lists="$sysroot/var/lib/apt/lists" -o Dir::State::status="$sysroot/var/lib/dpkg/status")
    mkdir -p "$cache/debs/partial"
    apt-get "${DIAMOND_APT_CACHE_OPTIONS[@]}" -y --download-only --no-install-recommends -o Debug::NoLocking=true "${opts[@]}" -o Dir::Cache::archives="$cache/debs" install libvulkan-dev libavcodec-dev libavformat-dev libavutil-dev libswscale-dev libasound2-dev libudev-dev libopus-dev libssl-dev libdbus-1-dev libxkbcommon-dev libwayland-dev
    for archive in "$cache"/debs/*.deb; do dpkg-deb -x "$archive" "$dev"; done
    touch "$dev/.ready"
fi
# The ARM libc linker script names its interpreter at the ABI path /lib.
# Restore that distribution link on both existing and fresh sysroots.
ln -sfn "$arch/ld-linux-armhf.so.3" "$dev/lib/ld-linux-armhf.so.3"
# ffmpeg-sys executes its C version probe on the build host. Expose only
# FFmpeg's headers there so stdio.h and glibc use the host ABI. Bindgen
# and the final link still use the target sysroot.
export FFMPEG_DIR="$cache/ffmpeg"
mkdir -p "$FFMPEG_DIR/include"
for library in libavcodec libavformat libavutil libswscale libswresample; do
    ln -sfn "$dev/usr/include/$arch/$library" "$FFMPEG_DIR/include/$library"
done
ln -sfn "$dev/usr/lib/$arch" "$FFMPEG_DIR/lib"
source "$board/../common/openxcloud-profile.sh"
diamond_openxcloud_profile "$cache"
export CARGO_TARGET_ARMV7_UNKNOWN_LINUX_GNUEABIHF_LINKER="$arch-gcc"
export CC_armv7_unknown_linux_gnueabihf="$arch-gcc" CXX_armv7_unknown_linux_gnueabihf="$arch-g++" AR_armv7_unknown_linux_gnueabihf="$arch-ar"
export CFLAGS_armv7_unknown_linux_gnueabihf="-mcpu=cortex-a7 -mfpu=neon-vfpv4"
export CXXFLAGS_armv7_unknown_linux_gnueabihf="$CFLAGS_armv7_unknown_linux_gnueabihf"
export PKG_CONFIG_SYSROOT_DIR_armv7_unknown_linux_gnueabihf="$dev"
export PKG_CONFIG_LIBDIR_armv7_unknown_linux_gnueabihf="$dev/usr/lib/$arch/pkgconfig:$dev/usr/share/pkgconfig"
# The crate's private Vulkan shim assumes 64-bit pointers. Include the
# target SDK's vulkan.h first so its include guard covers the shim as well.
# Keep -include joined to its path. A bare -include is an invalid libclang
# argument and aborts bindgen before it parses the FFmpeg headers.
export BINDGEN_EXTRA_CLANG_ARGS_armv7_unknown_linux_gnueabihf="--target=$target -mcpu=cortex-a7 -mfpu=neon-vfpv4 --sysroot=$dev -I$dev/usr/include -I$dev/usr/include/$arch -include$dev/usr/include/vulkan/vulkan.h"
export CARGO_TARGET_ARMV7_UNKNOWN_LINUX_GNUEABIHF_RUSTFLAGS="-C link-arg=--sysroot=$dev -L native=$dev/usr/lib/$arch -C link-arg=-Wl,-rpath-link,$dev/usr/lib/$arch"
cargo +"$toolchain" build --locked --release --target "$target" -p xcloud-app --bin openxcloud --no-default-features --features ffmpeg,eframe/glow -j "${J36_JOBS:-$(nproc)}"
