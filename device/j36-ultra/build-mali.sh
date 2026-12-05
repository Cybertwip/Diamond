#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
WORK="$1"
OUT="$2"
SYSROOT="${J36_ARM_SYSROOT:-$WORK/armhf-chroot}"
SOURCE="$WORK/mesa-source"
VERSION=24.3.4
TARBALL="$SOURCE/mesa-$VERSION.tar.xz"
PREFIX="$WORK/mesa-lima-install"
LIBDIR=lib/arm-linux-gnueabihf
mkdir -p "$SOURCE" "$OUT/lib" "$OUT/gbm" "$OUT/licenses"
if [[ ! -f "$TARBALL" ]]; then
    curl --fail --location --retry 2 -o "$TARBALL.tmp" "https://archive.mesa3d.org/mesa-$VERSION.tar.xz"
    mv "$TARBALL.tmp" "$TARBALL"
fi
printf '%s  %s\n' e641ae27191d387599219694560d221b7feaa91c900bcec46bf444218ed66025 "$TARBALL" | sha256sum -c -
[[ -d "$SOURCE/mesa-$VERSION" ]] || tar -xf "$TARBALL" -C "$SOURCE"
# Disabled video APIs contribute empty entries to the generated DRI symbol map.
# Mesa 24.3.4 leaves these substitutions unset, which Meson warns about.
python3 - "$SOURCE/mesa-$VERSION/src/gallium/targets/dri/meson.build" <<'PATCH_MESA'
from pathlib import Path
import sys

path = Path(sys.argv[1])
source = path.read_text()
anchor = 'if with_gallium_va or with_gallium_vdpau\n'
defaults = "sym_config.set('va_driver_init', '')\nsym_config.set('vdp_imp_device_create_x11', '')\n\n"
if defaults not in source:
    if anchor not in source:
        raise SystemExit('Mesa DRI symbol configuration has changed')
    path.write_text(source.replace(anchor, defaults + anchor, 1))
PATCH_MESA
# Fix allocation failure handling and initialize the fallback for the GLSL
# jump-strength switch. Keep these patches local to the pinned Mesa release.
python3 - "$SOURCE/mesa-$VERSION" <<'PATCH_MESA_WARNINGS'
from pathlib import Path
import sys

root = Path(sys.argv[1])
def replace(relative, old, new):
    path = root / relative
    source = path.read_text()
    if new in source:
        return
    if source.count(old) != 1:
        raise SystemExit(f'Mesa source has changed: {relative}')
    path.write_text(source.replace(old, new, 1))

replace('src/util/disk_cache_os.c',
        '   asprintf(&marker_path, "%s/marker", path);\n   if (!marker_path)',
        '   if (asprintf(&marker_path, "%s/marker", path) < 0)')
replace('src/util/disk_cache_os.c',
        '      asprintf(&entry_path, "%s/%s", path, p->d_name);\n      if (!entry_path)',
        '      if (asprintf(&entry_path, "%s/%s", path, p->d_name) < 0)')
replace('src/compiler/glsl/lower_jumps.cpp',
        '      bool lower;\n      switch(strength)',
        '      bool lower = false;\n      switch(strength)')
PATCH_MESA_WARNINGS
# The ARM sysroot supplies libdrm, expat and zlib. No distribution root is shipped.
DEPS="$WORK/mesa-lima-deps"
mkdir -p "$DEPS/include" "$DEPS/pkgconfig"
for pc in libdrm expat zlib; do
    input="$SYSROOT/usr/$LIBDIR/pkgconfig/$pc.pc"
    [[ -f "$input" ]] || { echo "Missing ARM sysroot dependency: $pc" >&2; exit 1; }
    sed -e "s|^prefix=.*|prefix=$DEPS|" -e "s|^libdir=.*|libdir=$SYSROOT/usr/$LIBDIR|" "$input" > "$DEPS/pkgconfig/$pc.pc"
done
# Keep distribution libc headers out of the cross compiler's include search.
cp -RL "$SYSROOT/usr/include/libdrm" "$DEPS/include/"
cp -L "$SYSROOT/usr/include/"{xf86drm.h,xf86drmMode.h,libsync.h,expat.h,expat_external.h,zlib.h} "$DEPS/include/"
cp -L "$SYSROOT/usr/include/arm-linux-gnueabihf/zconf.h" "$DEPS/include/" 2>/dev/null || cp -L "$SYSROOT/usr/include/zconf.h" "$DEPS/include/"
cat > "$SOURCE/armhf.ini.new" <<CROSS
[binaries]
c = 'arm-linux-gnueabihf-gcc'
cpp = 'arm-linux-gnueabihf-g++'
ar = 'arm-linux-gnueabihf-ar'
strip = 'arm-linux-gnueabihf-strip'
pkg-config = 'pkg-config'
[host_machine]
system = 'linux'
cpu_family = 'arm'
cpu = 'armv7'
endian = 'little'
[properties]
needs_exe_wrapper = true
pkg_config_libdir = ['$DEPS/pkgconfig']
[built-in options]
c_args = ['-mcpu=cortex-a7', '-mfpu=neon-vfpv4', '-mtls-dialect=gnu']
cpp_args = ['-mcpu=cortex-a7', '-mfpu=neon-vfpv4', '-mtls-dialect=gnu']
c_link_args = ['-Wl,-rpath-link,$SYSROOT/usr/$LIBDIR']
cpp_link_args = ['-Wl,-rpath-link,$SYSROOT/usr/$LIBDIR']
CROSS
BUILD="$WORK/mesa-lima-build"
setup=()
if [[ -f "$BUILD/meson-private/coredata.dat" ]]; then
    if cmp -s "$SOURCE/armhf.ini.new" "$SOURCE/armhf.ini"; then
        setup+=(--reconfigure)
    else
        setup+=(--wipe)
    fi
fi
mv "$SOURCE/armhf.ini.new" "$SOURCE/armhf.ini"
meson setup "${setup[@]}" "$BUILD" "$SOURCE/mesa-$VERSION" --cross-file "$SOURCE/armhf.ini" \
    --prefix=/usr --libdir="$LIBDIR" --buildtype=minsize --strip \
    -Dplatforms= -Dgallium-drivers=lima -Dvulkan-drivers= -Dglx=disabled \
    -Degl=enabled -Dgbm=enabled -Dgles1=disabled -Dgles2=enabled -Dopengl=false \
    -Dglvnd=disabled -Dllvm=disabled -Dvalgrind=disabled -Dlibunwind=disabled \
    -Dzstd=disabled -Dgallium-va=disabled -Dgallium-vdpau=disabled \
    -Dvideo-codecs= -Dbuild-tests=false -Dtools=
ninja -C "$BUILD" -j "${J36_MESA_JOBS:-8}"
DESTDIR="$PREFIX" meson install -C "$BUILD" --no-rebuild
LIB="$PREFIX/usr/$LIBDIR"
arm-linux-gnueabihf-gcc -Os -Wall -Wextra -Werror -I"$PREFIX/usr/include" \
    "$ROOT/tools/mali-render.c" -L"$LIB" -Wl,-rpath-link,"$LIB" \
    -Wl,-rpath-link,"$SYSROOT/usr/$LIBDIR" -lEGL -lGLESv2 -lgbm -o "$OUT/render"
arm-linux-gnueabihf-strip "$OUT/render"
arm-linux-gnueabihf-gcc -Os -Wall -Wextra -Werror -static -s "$ROOT/tools/mfgpower.c" -o "$OUT/mfgpower"
python3 "$ROOT/stage-mali.py" "$PREFIX" "$SYSROOT" "$OUT"
cp "$SOURCE/mesa-$VERSION/docs/license.rst" "$OUT/licenses/Mesa.rst"
printf 'Mesa %s\nSource: https://archive.mesa3d.org/mesa-%s.tar.xz\n' "$VERSION" "$VERSION" > "$OUT/licenses/Mesa-source.txt"
