#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# The boot ramdisk owns the hardware helpers. Their shared libraries live
# in the common ARMhf filesystem mounted read-only by init.
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
work=$1
init=$2
sdk=$3
artifacts=$4
system="$init/usb/system"
mkdir -p "$system"/{bin,assets/audio,gpu,network/bin} "$init/usb/config/debug-files"
ln -s /run/diamond-apps/opt/diamond/runtime "$system/apps"
ln -s /run/diamond-apps/opt/diamond/runtime "$init/opt/diamond/runtime"
ln -s /run/diamond-apps/etc/diamond-apps-board "$init/usb/diamond-apps.marker"
ln -s /usb/system/apps/usr/bin/7zz "$system/bin/7zz"
ln -s /usb/system/apps/usr/bin/diamond-music "$init/opt/diamond/bin/music-player"
ln -s /opt/diamond/bin/app-runner "$system/bin/app-runner"
for directory in gpu network; do
    ln -s /usb/system/apps/usr/lib/arm-linux-gnueabihf "$system/$directory/lib"
done
ln -s lib/gbm "$system/gpu/gbm"
for tool in dhcpcd wpa_supplicant; do
    ln -s "/usb/system/apps/usr/sbin/$tool" "$system/network/bin/$tool"
done

stage_modules() {
    python3 "$root/stage_modules.py" "$work/kernel-build" "$work/module-src" "$system/$1" "${@:2}"
}
stage_modules modules j36_mt6592_pmic j36_mt6592_backlight j36_mt6592_audio
stage_modules wifi-modules j36_mt6592_wifi
stage_modules gpu/modules lima
stage_modules gamepad-modules libcomposite usb_f_hid usb_f_fs
stage_modules display-modules udl
stage_modules camera-modules uvcvideo
stage_modules ethernet-modules r8152 asix ax88179_178a cdc_ether cdc_ncm
cp -a "$root/firmware" "$system/firmware"
python3 "$root/generate-ui-sounds.py" "$system/assets/audio"

libs="$sdk/usr/lib/arm-linux-gnueabihf"
cc=(arm-linux-gnueabihf-gcc --sysroot="$sdk" -mcpu=cortex-a7 -mfpu=neon-vfpv4
    -Os -mthumb -s -Wall -Wextra -Werror -I"$sdk/usr/include" -I"$sdk/usr/include/arm-linux-gnueabihf"
    -L"$libs" -Wl,-rpath-link,"$libs")
helper() {
    "${cc[@]}" -Wl,--dynamic-linker=/usb/system/apps/usr/lib/arm-linux-gnueabihf/ld-linux-armhf.so.3 \
        -Wl,--disable-new-dtags,-rpath,/usb/system/apps/usr/lib/arm-linux-gnueabihf \
        "$root/tools/$1.c" -o "$2" "${@:3}"
}
for tool in mixer ui-sound diamond-mirror gamepad-usb; do
    helper "$tool" "$system/bin/$tool" -pthread
done
helper wifi-psk "$system/network/bin/diamond-psk" -lcrypto
helper dhcp-hook "$system/network/dhcp-hook"
helper mfgpower "$system/gpu/mfgpower"
helper mali-render "$system/gpu/render" -lEGL -lGLESv2 -lgbm
helper app-runner "$init/opt/diamond/bin/app-runner" -lX11 -lXtst -lXdamage -lXfixes
helper volume-label "$init/opt/diamond/bin/volume-label" -lblkid
"${cc[@]}" -I"$sdk/usr/include/SDL2" "$root/examples/usb-debug/hello.c" -o "$artifacts/debug-hello" -lSDL2 -lX11
