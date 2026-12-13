#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Build the Linux dashboard with --features alcatel-9006w, then run
# bash docs/render-dashboard.sh path/to/dashboard [YYYY-MM-DD].
# Requires ffmpeg and libwebp's img2webp.
set -euo pipefail

dashboard=${1:?pass the path to the Linux dashboard binary}
status=(--preview-phone on --preview-status "${2:-$(date -u +%F)} 10:08 UTC")
images="$(dirname "$0")/images"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$images/dashboard-loops"

# Stable tile IDs follow HOME_LABELS. The carousel itself follows home_tiles().
tiles=(games media storage settings xbox alice phone android windows camera neogeo books)

animate() {
    local name=$1 mode=$2 selection=$3
    local dir="$work/${name##*/}"
    mkdir "$dir"
    "$dashboard" "$mode" /dev/stdout --preview-select "$selection" "${status[@]}" \
        --width 1280 --height 720 --preview-controller on |
        ffmpeg -nostdin -v error -f image2pipe -vcodec ppm -framerate 16 -i pipe:0 \
            -c:v copy -f image2 "$dir/%04d.ppm"

    # Preserve static text and signal colors exactly. Alternate 62/63 ms for 16 fps.
    local frames=("$dir"/*.ppm) args=(-loop 0 -lossless -d 62 "$dir/0001.ppm" -lossy -q 80)
    local i
    for ((i=1; i<${#frames[@]}; i++)); do
        args+=(-d "$((62 + i % 2))" "${frames[i]}")
    done
    img2webp "${args[@]}" -o "$work/$name.webp"
}

mkdir "$work/dashboard-loops"
for id in "${!tiles[@]}"; do
    animate "dashboard-loops/${tiles[id]}" --render-tile-loop "$id"
done
animate dashboard-carousel --render-carousel-loop 0
"$dashboard" --render-preview /dev/stdout --preview-page settings "${status[@]}" |
    ffmpeg -nostdin -v error -f image2pipe -vcodec ppm -i pipe:0 -frames:v 1 -update 1 "$work/settings-touch.png"

cp "$work/dashboard-loops/"*.webp "$images/dashboard-loops/"
cp "$work/dashboard-carousel.webp" "$work/settings-touch.png" "$images/"
