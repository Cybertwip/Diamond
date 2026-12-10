#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Read-only inventory. Run from macOS/Linux. No root, remount, recovery or flash.
set -euo pipefail
args=()
if [[ $# -gt 1 ]]; then echo "Usage: $0 [ADB device selector]" >&2; exit 2; fi
if [[ $# -eq 1 ]]; then args=(-s "$1"); fi
[[ $(adb "${args[@]}" get-state) == device ]] || exit 1
adb "${args[@]}" shell 'echo "=== BOARD ==="
for p in ro.product.manufacturer ro.product.model ro.product.device ro.product.board ro.board.platform ro.hardware ro.boot.hardware ro.soc.manufacturer ro.soc.model ro.product.cpu.abi ro.product.cpu.abilist ro.build.version.release ro.build.version.security_patch ro.boot.bootloader; do echo "$p=$(getprop "$p")"; done
cat /proc/version
for p in ro.build.display.id ro.build.id ro.build.version.incremental ro.product.name ro.product.cpu.abi; do echo "$p=$(getprop "$p")"; done
cat /proc/cpuinfo | grep -v "^Serial"
cat /proc/meminfo
cat /proc/partitions
echo "=== DISPLAY ==="
wm size; wm density; dumpsys display
ls -l /sys/class/drm /sys/class/graphics /dev/dri /sys/class/switch
for d in /sys/class/drm/card*-*; do echo "$d"; cat "$d/status" "$d/modes" 2>/dev/null; done
echo "=== CAMERAS AND FEATURES ==="
pm list features
ls -l /dev/video* /dev/media* /dev/v4l-subdev* /sys/class/video4linux
for d in /sys/class/video4linux/video*; do echo "$d"; cat "$d/name" 2>/dev/null; done
dumpsys media.camera | grep -i -e "camera id" -e "facing" -e "orientation" -e "device version" -e "hardware level" -e "resolution" -e "stream configuration"
echo "=== AUDIO AND INPUT ==="
cat /proc/asound/cards /proc/asound/pcm /proc/bus/input/devices
ls -l /sys/bus/iio/devices
echo "=== BUS DEVICES AND BOUND DRIVERS ==="
for b in platform i2c spi sdio usb; do echo "BUS $b"; for d in /sys/bus/$b/devices/*; do [ -d "$d" ] || continue; echo "$d"; cat "$d/modalias" 2>/dev/null; readlink "$d/driver" 2>/dev/null; done; done
echo "=== DEVICE TREE ==="
for d in /sys/firmware/devicetree/base /proc/device-tree; do [ -d "$d" ] || continue; tr "\000" "\n" < "$d/model"; tr "\000" "\n" < "$d/compatible"; find "$d" -name compatible 2>/dev/null; break; done
echo "=== HDMI AND SENSOR DETAILS ==="
for d in /sys/class/switch/hdmi /sys/class/switch/hdmi_plug /sys/class/switch/hdmi_audio; do echo "$d"; cat "$d/state" 2>/dev/null; done
for d in /sys/class/graphics/fb*; do echo "$d"; cat "$d/name" "$d/virtual_size" "$d/bits_per_pixel" "$d/stride" 2>/dev/null; done
for d in /sys/class/power_supply/atc260x-battery; do cat "$d/present" "$d/status" "$d/capacity" "$d/voltage_now" "$d/temp" 2>/dev/null; done
cat /proc/mounts | grep -e "^/dev/block/act" -e "^/dev/act"
ls -l /dev/block/act* /sys/class/block/act* 2>/dev/null
echo "=== EXPOSED LOGICAL STORAGE GEOMETRY ==="
cat /proc/mtd 2>/dev/null
for d in /sys/class/block/act*; do
  [ -d "$d" ] || continue
  echo "$d"
  for f in size start partition; do
    if [ -r "$d/$f" ]; then echo "$f=$(cat "$d/$f")"; fi
  done
done
echo "=== STORAGE / POWER / USB ==="
ls -l /dev/block/by-name /dev/block/platform/*/by-name /sys/class/mmc_host /sys/class/power_supply /sys/class/remoteproc /sys/class/udc /sys/class/usb_role
true'
