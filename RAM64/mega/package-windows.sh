#!/bin/sh
set -eu
cd "$(dirname "$0")"
root=$(cd ../.. && pwd)
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$root/build/stage/ram64-mega/cargo}"
out="$root/build/package/ram64/mega"
mkdir -p "$out" "$CARGO_TARGET_DIR"

target=x86_64-pc-windows-gnu
export CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER="${CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER:-x86_64-w64-mingw32-gcc}"
cargo build --release --locked --target "$target"

src=$PWD
cd "$out"
folder=RAM64-Windows-x64
exe="$folder/RAM64.exe"
mkdir -p "$folder/docs" "$folder/firmware/RAM64"
install -m 755 "${CARGO_TARGET_DIR:-target}/$target/release/ram64-lab.exe" "$exe"
cp "$src/docs/wiring.pdf" "$src/docs/wiring-es.pdf" "$folder/docs/"
cp "$src/hardware/firmware/RAM64/RAM64.ino" "$folder/firmware/RAM64/"
awk '{ sub(/\r$/, ""); printf "%s\r\n", $0 }' "$src/windows/README.txt" > "$folder/README.txt"

# Create a fresh archive with only the intended files, even after repeat builds.
stage=$(mktemp -d "$CARGO_TARGET_DIR/windows-zip.XXXXXX")
trap 'rm -f "$stage/release.zip"; rmdir "$stage"' EXIT
zip -q -X "$stage/release.zip" "$exe" "$folder/README.txt" \
    "$folder/docs/wiring.pdf" "$folder/docs/wiring-es.pdf" \
    "$folder/firmware/RAM64/RAM64.ino"
unzip -tq "$stage/release.zip"
mv "$stage/release.zip" "$folder.zip"
echo "$folder.zip is ready."
