#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Reproduce the pinned, offline J13 supplicant. Requires Zig 0.13 and GNU make.
set -eu
here=$(CDPATH='' cd "$(dirname "$0")" && pwd)
stage="$here/../../../build/stage/j13-wpa"
mkdir -p "$stage"
cd "$stage"
version=2.12
archive=wpa_supplicant-$version.tar.gz
test -f "$archive" || curl -fsSL "https://w1.fi/releases/$archive" -o "$archive"
echo "08e23937e16d0155e55cab2b51f51fbe10d80a1aa91c4e15442645059b737ef6  $archive" | shasum -a 256 -c -
dir=$(mktemp -d "$PWD/build.XXXXXX")
tar -xzf "$archive" -C "$dir"
export ZIG_GLOBAL_CACHE_DIR="$PWD/zig-global" ZIG_LOCAL_CACHE_DIR="$PWD/zig-local"
cd "$dir/wpa_supplicant-$version/wpa_supplicant"
cp "$here/../runtime/wpa.config" .config
export CFLAGS="-Os -ffunction-sections -fdata-sections" LDFLAGS="-s -Wl,--gc-sections"
make -j6 CC="${ZIG:-zig} cc -target arm-linux-musleabihf -mcpu=cortex_a5 -static" wpa_supplicant
shasum -a 256 wpa_supplicant
cmp "$here/wpa_supplicant.arm" wpa_supplicant
