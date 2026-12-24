#!/bin/bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Cross-build the offscreen Android GLES2 backend in a reusable Linux cache.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$1" "$2"
work="$(realpath "$1")"
out="$(realpath "$2")"
cd "$work"
checkout() {
    local tree="$1" source="$2" revision="$3"
    if [ ! -e "$tree/.git" ]; then git init -q "$tree"; fi
    if ! git -C "$tree" cat-file -e "$revision^{commit}" 2>/dev/null; then
        git -C "$tree" fetch --depth=1 "$source" "$revision"
    fi
    # Build from immutable snapshots, even if the cached tree was edited.
    mkdir -p "source/$tree"
    git -C "$tree" archive "$revision" | tar -xf - -C "source/$tree"
}
checkout gl4es https://github.com/ptitSeb/gl4es.git 806c8089e60c2a266588f2580a4a3d90452c7b6d
checkout libhybris https://github.com/libhybris/libhybris.git 7079712a42ea2754adf747e70c6cc75764c8596e
(cd source/gl4es && patch --batch -p1 < "$here/pbuffer.patch")
# Debian's libc.so linker script uses absolute paths under /lib and /usr/lib.
# Both CMake and the direct libhybris links must resolve them inside the SDK.
sysroot=${GL_SYSROOT:-}
sdk_flags=()
if [[ -n "$sysroot" ]]; then
    headers="$sysroot/usr/include"
    libs="$sysroot/usr/lib/arm-linux-gnueabihf"
    sdk_flags=("--sysroot=$sysroot" "-L$libs" "-Wl,-rpath-link,$libs")
else
    # Standalone builds can supply just X11 headers and libraries.
    headers=${GL_HEADERS:-"$work/dev/usr/include"}
    libs=${GL_LIBS:-"$work/libraries"}
fi
export CC=arm-linux-gnueabihf-gcc
arch=(-march=armv7-a -mfpu=neon -mfloat-abi=hard)
# Debian splits libc headers between usr/include and its multiarch directory.
# Keep math.h and bits/* from the same SDK for both GL4ES and libhybris.
includes=(-I"$headers/arm-linux-gnueabihf" -I"$headers")
cmake -S source/gl4es -B build-pbuffer -GNinja -DCMAKE_SYSTEM_NAME=Linux \
    -DCMAKE_SYSTEM_PROCESSOR=arm -DCMAKE_SYSROOT="$sysroot" -DCMAKE_BUILD_TYPE=MinSizeRel -DNOX11=OFF \
    "-DCMAKE_C_FLAGS=${includes[*]} ${arch[*]}" "-DCMAKE_SHARED_LINKER_FLAGS=-L$libs -Wl,-rpath-link,$libs"
cmake --build build-pbuffer -j "${JOBS:-4}"
arm-linux-gnueabihf-strip --strip-unneeded -o "$out/libGL.so.1" source/gl4es/lib/libGL.so.1
cd source/libhybris/hybris
mkdir -p "$work/include/cutils"
touch "$work/include/config.h" "$work/include/android-config.h"
echo 'typedef struct native_handle{int version,numFds,numInts; int data[0];} native_handle_t;' > "$work/include/cutils/native_handle.h"
opts=("${arch[@]}" "${sdk_flags[@]}" -D_GNU_SOURCE -fPIC -Os -I"$work/include" -Iinclude -Icommon "${includes[@]}"
      -DNO_RUNTIME_PROPERTY_CACHE -DWANT_LINKER_JB '-DLINKER_PLUGIN_DIR="/volumes/gl"')
arm-linux-gnueabihf-g++ "${opts[@]}" -std=gnu++11 -c common/dso_handle_counters.cpp -o "$work/dso.o"
common=(common/{hooks,hooks_shm,strlcpy,strlcat,logging,native_handle,sysconf,legacy_properties/properties,legacy_properties/cache}.c)
linker=(common/jb/{dlfcn,linker,linker_environ,linker_format,rt}.c common/strlcpy.c)
"$CC" "${opts[@]}" -shared -s -Wl,-z,defs,-soname,libhybris-common.so "${common[@]}" "$work/dso.o" \
    -lstdc++ -ldl -lpthread -lrt -o "$out/libhybris-common.so"
"$CC" "${opts[@]}" '-DDEFAULT_HYBRIS_LD_LIBRARY_PATH="/volumes/driver/system/vendor/lib/egl:/volumes/driver/system/vendor/lib:/volumes/driver/system/lib:/volumes/driver"' \
    -DHAVE_ARM_TLS_REGISTER -DANDROID_ARM_LINKER -DLINKER_DEBUG=0 -shared -s "${linker[@]}" -o "$out/jb.so"
# Only generate GLES2 core calls. libhybris uses pcs("aapcs") for calls
# into the Android library, including glClearColor and uniform setters.
sed -e '/#include "..\/egl\/ws.h"/d' -e '/(glesv2, glReadBuffer,/,$d' \
    -e '/^HYBRIS_LIBRARY_INITIALIZE/c extern void *glesv2_handle; extern void hybris_glesv2_initialize(void);' \
    glesv2/glesv2.c > "$work/gles2.c"
"$CC" "${opts[@]}" -s -shared -Wl,-Bsymbolic-functions,-z,defs,-soname,android.so,-rpath,/volumes/gl \
    "$work/gles2.c" "$here/android-egl.c" -L"$out" -lhybris-common -ldl -o "$out/android.so"
"$CC" "${opts[@]}" -s -Wl,-rpath,/volumes/gl,-rpath-link,"$out" "$here/check.c" \
    -L"$out" -l:android.so -o "$out/check"
{
    cat "$work/source/gl4es/LICENSE" /usr/share/common-licenses/Apache-2.0
    for f in "${common[@]}" "${linker[@]}" common/dso_handle_counters.cpp glesv2/glesv2.c; do
        echo "libhybris/hybris/$f"
        sed -n '1,/^ *\*\//p' "$f"
    done
} > "$out/NOTICE"
