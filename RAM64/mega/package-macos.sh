#!/bin/sh
set -eu
cd "$(dirname "$0")"
root=$(cd ../.. && pwd)
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$root/build/stage/ram64-mega/cargo}"
out="$root/build/package/ram64/mega"
mkdir -p "$out" "$CARGO_TARGET_DIR"
cargo build --release --locked
bundle="$out/RAM64.app"
contents="$bundle/Contents"
mkdir -p "$contents/MacOS" "$contents/Resources"
install -m 755 "$CARGO_TARGET_DIR/release/ram64-lab" "$contents/MacOS/ram64-lab"
cat > "$contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleName</key><string>RAM64</string>
<key>CFBundleExecutable</key><string>ram64-lab</string>
<key>CFBundleIdentifier</key><string>com.cybertwip.ram64</string>
<key>CFBundleIconFile</key><string>RAM64.icns</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>1.0.0</string>
<key>CFBundleVersion</key><string>2</string>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
mkdir -p "$CARGO_TARGET_DIR/Panel.iconset"
for size in 16 32 128 256 512; do
    for scale in 1 2; do
        pixels=$((size * scale))
        suffix=''
        if [ "$scale" = 2 ]; then suffix='@2x'; fi
        file="$CARGO_TARGET_DIR/Panel.iconset/icon_$(printf '%sx%s%s' "$size" "$size" "$suffix").png"
        sips -z "$pixels" "$pixels" assets/ram64.png --out "$file" >/dev/null
    done
done
# ICNS accepts the PNG payloads directly, including retina variants.
perl -e '
    my @types = qw(icp4 ic11 icp5 ic12 ic07 ic13 ic08 ic14 ic09 ic10);
    my $chunks = "";
    local $/;
    for my $size (16, 32, 128, 256, 512) {
        for my $scale ("", "\@2x") {
            open my $file, "<:raw", "$ENV{CARGO_TARGET_DIR}/Panel.iconset/icon_${size}x${size}$scale.png" or die $!;
            my $data = <$file>;
            $chunks .= pack("a4N", shift @types, length($data)+8) . $data;
        }
    }
    print pack("a4N", "icns", length($chunks)+8), $chunks;
' > "$contents/Resources/RAM64.icns"
cp docs/wiring*.pdf "$contents/Resources/"
codesign --force --sign - "$bundle"
codesign --verify --strict "$bundle"
echo "$bundle is ready."
