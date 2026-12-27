#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Build the Linux dashboard with --features alcatel-9006w, then run
# bash docs/render-dashboard.sh path/to/dashboard [YYYY-MM-DD].
# Requires ffmpeg with libx264, ImageMagick 7 and libwebp’s img2webp.
set -euo pipefail

dashboard=${1:?pass the path to the Linux dashboard binary}
status=(--preview-phone on --preview-status "${2:-$(date -u +%F)} 10:08 UTC")
images="$(dirname "$0")/images"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$images/dashboard-loops"

# Use the modem-equipped home_tiles() order. IDs 7 and 8 are reserved
# for old Android and Windows shortcuts. Their apps now open from Virtua.
tiles=(0:virtua 10:neogeo 1:media 11:books 12:vault 2:storage 3:settings 4:xbox 5:alice 6:phone 9:camera)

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
    if [[ $mode == --render-carousel-loop ]]; then
        [[ ${#frames[@]} == $((12 * ${#tiles[@]})) ]] || {
            echo "Update the preview tile list to match the Home carousel." >&2
            return 1
        }
        # Finish the lap on Virtua, then show the recorded GTK collection.
        # Preserve the 16 fps dashboard timing and deliver a silent browser MP4.
        magick "$images/virtua-launcher.webp" -coalesce -alpha off -depth 8 ppm:- |
            ffmpeg -nostdin -v error -framerate 16 -i "$dir/%04d.ppm" \
                -f image2pipe -vcodec ppm -framerate 16 -i pipe:0 \
                -filter_complex '[0:v]setsar=1,tpad=stop_mode=clone:stop_duration=0.625[a];[1:v]scale=1280:720:flags=lanczos,setsar=1[b];[a][b]concat=n=2:v=1:a=0[v]' \
                -map '[v]' -an -c:v libx264 -pix_fmt yuv420p -crf 16 -preset medium -threads 4 \
                -movflags +faststart "$work/dashboard-carousel.mp4"
        ffmpeg -nostdin -v error -i "$dir/0001.ppm" -frames:v 1 -update 1 "$work/dashboard-controller.png"
    fi
}

mkdir "$work/dashboard-loops"
animate dashboard-carousel --render-carousel-loop 0
for tile in "${tiles[@]}"; do
    animate "dashboard-loops/${tile#*:}" --render-tile-loop "${tile%:*}"
done
"$dashboard" --render-preview /dev/stdout --preview-page settings "${status[@]}" |
    ffmpeg -nostdin -v error -f image2pipe -vcodec ppm -i pipe:0 -frames:v 1 -update 1 "$work/settings-touch.png"

# The first frame of each tile loop is lossless and has the label centered.
# Three large cells followed by two rows of four fill the contact sheet.
cards=()
for tile in "${tiles[@]}"; do
    cards+=("$work/dashboard-loops/${tile#*:}.webp[0]")
done
magick -background '#07101a' -bordercolor '#07101a' \
    \( "${cards[@]:0:3}" -crop 464x464+408+136 +repage -resize 472x472 -border 4 +append \) \
    \( "${cards[@]:3:4}" -crop 464x464+408+136 +repage -resize 352x352 -border 4 +append \) \
    \( "${cards[@]:7:4}" -crop 464x464+408+136 +repage -resize 352x352 -border 4 +append \) \
    -append -quality 94 "$work/dashboard-mesh-collection.webp"
cp "$work/dashboard-mesh-collection.webp" "$images/"
cp "$work/dashboard-loops/"*.webp "$images/dashboard-loops/"
cp "$work"/dashboard-carousel.{webp,mp4} "$work/dashboard-controller.png" "$work/settings-touch.png" "$images/"
