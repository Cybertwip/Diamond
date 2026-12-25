#!/bin/sh
set -eu
cd "$(dirname "$0")/../../.."
src=RAM64/HyperLauncher/macos
work=build/stage/hyperram
out=build/package/hyperram
bundle="$out/Hyper64.app"
contents="$bundle/Contents"
mkdir -p "$work" "$contents/MacOS" "$contents/Helpers" "$contents/Frameworks" "$contents/Resources"
cp "$src/Info.plist" "$contents/Info.plist"
cp "$src/../portable/hyperram.h" "$src/../tests/Client.c" "$contents/Resources/"
xcrun swift -module-cache-path "$work/cache" "$src/Icon.swift" "$src/../HyperRAM.svg" \
    "$contents/Resources/HyperRAM.icns" "$work/HyperRAM.png"
compile() {
    xcrun clang -arch x86_64 -arch arm64 -mmacosx-version-min=14.0 -std=gnu11 -O2 -Wall -Werror -fno-builtin "$@"
}
lib="$contents/Frameworks/HyperRAM.dylib"
helper="$contents/Helpers/Exhaust"
compile -dynamiclib -fvisibility=hidden -lcompression -install_name @rpath/HyperRAM.dylib \
    "$src/Pool.c" "$src/Allocator.c" -o "$lib"
compile "$src/Exhaust.c" -o "$helper"
for arch in x86_64 arm64; do
    xcrun swiftc -target "$arch-apple-macos14" -swift-version 5 -O -parse-as-library \
        -module-cache-path "$work/cache" -import-objc-header "$src/Shared.h" \
        "$src/Session.swift" "$src/Launcher.swift" "$src/App.swift" -o "$work/Hyper64-$arch"
done
xcrun lipo -create "$work/Hyper64-x86_64" "$work/Hyper64-arm64" -output "$contents/MacOS/Hyper64"
for item in "$lib" "$helper" "$bundle"; do
    codesign --force --sign - --timestamp=none "$item"
done
codesign --verify --deep --strict "$bundle"
ditto -c -k --keepParent "$bundle" $out/Hyper64-macOS.zip
echo "Built $bundle and $out/Hyper64-macOS.zip"
