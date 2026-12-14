#!/bin/sh
# Optional per-user installation. The unpacked binary also runs in place.
set -eu
cd "$(dirname "$0")"
data="${XDG_DATA_HOME:-$HOME/.local/share}"
install -Dm755 RAM64 "$data/ram64/RAM64"
install -Dm644 RAM64.png "$data/icons/hicolor/512x512/apps/org.diamond.ram64.png"
mkdir -p "$data/applications"
cat > "$data/applications/org.diamond.ram64.desktop" <<ENTRY
[Desktop Entry]
Type=Application
Name=RAM64
Comment=Compute center
Icon=org.diamond.ram64
Exec="$data/ram64/RAM64"
Categories=Science;Math;
Terminal=false
ENTRY
