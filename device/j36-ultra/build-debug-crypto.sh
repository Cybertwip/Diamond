#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# The bridge starts from initramfs before the ARM application runtime is mounted.
set -euo pipefail
work=$1
sysroot=$2
musl=$3
dest="$work/bridge-crypto"
source "$(dirname "$0")/../common/apt-cache.sh"
diamond_apt_cache_options "$dest/apt-cache"
version=$(dpkg-query --admindir="$sysroot/var/lib/dpkg" -W -f='${source:Version}' libsodium23:armhf)
cflags="-mcpu=cortex-a7 -mfpu=neon-vfpv4 -Os -ffunction-sections -fdata-sections"
cache_key="$version $cflags"
if [[ -s "$dest/libsodium.a" && -f "$dest/version" && $(cat "$dest/version") == "$cache_key" ]]; then exit 0; fi
mkdir -p "$dest/sources/lists/partial"
cd "$dest/sources"
sed 's/^deb /deb-src /' "$sysroot/etc/apt/sources.list" > sources.list
apt_opts=(-o "Dir::Etc::sourcelist=$PWD/sources.list" -o Dir::Etc::sourceparts=-
    -o "Dir::State::Lists=$PWD/lists" -o "Dir::Etc::TrustedParts=$sysroot/etc/apt/trusted.gpg.d")
apt-get "${DIAMOND_APT_CACHE_OPTIONS[@]}" "${apt_opts[@]}" update -qq
apt-get "${DIAMOND_APT_CACHE_OPTIONS[@]}" "${apt_opts[@]}" source --download-only "libsodium=$version"
src="$dest/sodium-$version"
if [[ ! -f "$src/configure.ac" ]]; then dpkg-source -x "libsodium_${version#*:}.dsc" "$src"; fi
sed "s|/usr/|$musl/usr/|g" "$musl/usr/lib/arm-linux-musleabihf/musl-gcc.specs" > "$dest/musl.specs"
cd "$src"
if [[ ! -x ./configure ]]; then
    if ! command -v autoreconf >/dev/null || ! command -v libtoolize >/dev/null; then
        sudo apt-get install -y autoconf automake libtool
    fi
    autoreconf -fi
fi
CC="arm-linux-gnueabihf-gcc -specs=$dest/musl.specs" CFLAGS="$cflags" LDFLAGS="-static" \
    ./configure --host=arm-linux-gnueabihf --disable-shared --enable-static --enable-minimal --disable-asm
make -C src/libsodium clean
make -j"${J36_JOBS:-$(nproc)}" -C src/libsodium
cp src/libsodium/.libs/libsodium.a "$dest/libsodium.a"
cp LICENSE "$dest/LICENSE"
printf '%s\n' "$cache_key" > "$dest/version"
