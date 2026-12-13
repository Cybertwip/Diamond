#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# The application image was already authenticated by apps-mount. Expose its
# two Adreno CP blobs through the kernel's standard firmware search directory.
# OEM radio firmware and calibration keep their independent measured mounts.
set -eu
BB=/bin/busybox
ROOT=/opt/diamond/runtime
$BB tr '\000' '\n' </proc/device-tree/compatible | $BB grep -qx 'alcatel,9006w' || exit 1
[ -f "$ROOT/opt/diamond/gpu-firmware.json" ] || exit 1
$BB mkdir -p /lib/firmware/qcom
for name in a300_pfp.fw a300_pm4.fw; do
    source=$ROOT/usr/lib/firmware/qcom/$name
    [ -f "$source" ] && [ ! -L "$source" ] || exit 1
    size=$($BB stat -c '%s' "$source")
    case "$size" in ''|*[!0-9]*) exit 1;; esac
    [ "$size" -ge 4 ] && [ "$size" -le 1048576 ] || exit 1
    target=/lib/firmware/qcom/$name
    if [ -e "$target" ]; then
        $BB cmp -s "$source" "$target" || exit 1
    else
        $BB cp "$source" "$target"
        $BB chmod 644 "$target"
    fi
done
printf '%s\n' 'adreno-a300-cp-firmware' >/run/diamond-gpu-firmware-ready
printf '%s\n' 'Adreno A300 command-processor firmware ready; GPU renderer still requires a successful hardware context and page flip.'
