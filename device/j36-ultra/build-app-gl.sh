#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
set -euo pipefail
work=$1 sysroot=$2 output=$3
source "$(dirname "$0")/../common/apt-cache.sh"
diamond_apt_cache_options "$work/apt-cache/virtualgl"
version=3.1.5
archive="$work/virtualgl-$version.tar.gz"
if [[ ! -f "$archive" ]]; then
    curl -fL --retry 2 "https://codeload.github.com/VirtualGL/virtualgl/tar.gz/refs/tags/$version" -o "$archive.tmp"
    mv "$archive.tmp" "$archive"
fi
echo "e7fb0f4266219d614de89530c7eea686dd9362897000ed0e541891ea817f2072  $archive" | sha256sum -c -
src="$work/virtualgl-$version"
[[ -d "$src" ]] || tar -xf "$archive" -C "$work"
# Always patch a pristine copy of the affected sources, including in an
# incremental build after the board patch has changed.
tar -xf "$archive" -C "$work" "virtualgl-$version/server/FakePbuffer.cpp" \
    "virtualgl-$version/server/backend.cpp" "virtualgl-$version/server/glxvisual.cpp"
patch -s -d "$src" -p1 < "$(dirname "$0")/virtualgl-lima.patch"
build="$work/virtualgl-armhf-$version"
if [[ ${4:-} == --prepared-sdk ]]; then
    # Tablet builds already have the authenticated development packages.
    dev=$sysroot
else
dev="$build/dev"
cache="$build/debs"
mkdir -p "$cache/partial" "$dev"
apt-get "${DIAMOND_APT_CACHE_OPTIONS[@]}" -q -y --no-install-recommends --download-only -o Debug::NoLocking=true \
    -o APT::Architecture=armhf -o Dir::Etc="$sysroot/etc/apt" -o Dir::State::Lists="$sysroot/var/lib/apt/lists" \
    -o Dir::State::status="$sysroot/var/lib/dpkg/status" -o Dir::Cache::archives="$cache" \
    install libturbojpeg0-dev:armhf libglu1-mesa-dev:armhf libxkbfile-dev:armhf libxv-dev:armhf libxt-dev:armhf
for deb in "$cache"/*.deb; do [[ ! -f "$deb" ]] || dpkg-deb -x "$deb" "$dev"; done
fi
arch=arm-linux-gnueabihf
lib="$sysroot/usr/lib/$arch"
extra="$dev/usr/lib/$arch"
cmake -S "$src" -B "$build/target" -DCMAKE_SYSTEM_NAME=Linux -DCMAKE_SYSTEM_PROCESSOR=armv7l -DCMAKE_SYSROOT="$sysroot" \
    -DCMAKE_C_COMPILER="/usr/bin/$arch-gcc" -DCMAKE_CXX_COMPILER="/usr/bin/$arch-g++" \
    -DCMAKE_FIND_ROOT_PATH="$dev;$sysroot" -DCMAKE_FIND_ROOT_PATH_MODE_LIBRARY=ONLY \
    -DCMAKE_FIND_ROOT_PATH_MODE_INCLUDE=ONLY -DCMAKE_FIND_ROOT_PATH_MODE_PROGRAM=NEVER \
    -DCMAKE_C_FLAGS="-mcpu=cortex-a7 -mfpu=neon-vfpv4 -I$dev/usr/include -I$sysroot/usr/include -I$sysroot/usr/include/$arch" \
    -DCMAKE_CXX_FLAGS="-mcpu=cortex-a7 -mfpu=neon-vfpv4 -I$dev/usr/include -I$sysroot/usr/include -I$sysroot/usr/include/$arch" \
    -DCMAKE_EXE_LINKER_FLAGS="-L$extra -L$lib -Wl,-rpath-link,$extra -Wl,-rpath-link,$lib" \
    -DCMAKE_SHARED_LINKER_FLAGS="-L$extra -L$lib -Wl,-rpath-link,$extra -Wl,-rpath-link,$lib" \
    -DTJPEG_LIBRARY="$extra/libturbojpeg.so" -DTJPEG_INCLUDE_DIR="$dev/usr/include" \
    -DVGL_FAKEXCB=OFF -DVGL_FAKEOPENCL=OFF -DVGL_USEXV=OFF -DCMAKE_BUILD_TYPE=Release
cmake --build "$build/target" --target vglfaker dlfaker --parallel "${J36_JOBS:-$(nproc)}"
mkdir -p "$output/usr/lib/$arch" "$output/usr/share/doc/virtualgl"
for so in libvglfaker.so libdlfaker.so; do
    file=$(find "$build/target" -name "$so" -print -quit)
    "$arch-strip" --strip-unneeded -o "$output/usr/lib/$arch/$so" "$file"
done
if [[ ${4:-} != --prepared-sdk ]]; then
    cp -L "$extra/libturbojpeg.so.0" "$output/usr/lib/$arch/"
fi
cp "$src/LICENSE.txt" "$output/usr/share/doc/virtualgl/copyright"
