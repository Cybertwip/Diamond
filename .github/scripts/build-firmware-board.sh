#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
set -euo pipefail

: "${DIAMOND_PREBUILT_APPS:?download the apps bundle first}"
export DIAMOND_JOBS="$(nproc)"
arch=arm
if [[ "$ARCHITECTURE" == 64 ]]; then arch=arm64; fi
package="build/package/$arch/$BOARD"
busybox="$DIAMOND_PREBUILT_APPS/busybox"
(cd "$DIAMOND_PREBUILT_APPS" && sha256sum -c --quiet SHA256SUMS)
(cd "$busybox" && sha256sum -c SHA256SUMS)
chmod 0755 "$busybox/busybox"
export ALCATEL_BUSYBOX="$busybox/busybox" DIAMOND_CI_BUSYBOX="$busybox/busybox"
python3 device/alcatel-9006w/prepare-busybox.py --arch arm --output "$ALCATEL_BUSYBOX" --check-existing

case "$BOARD" in
  joinet-j13)
    export J13_PVR=1 J13_PVR_INCLUDE="$RUNNER_TEMP/pvr-include"
    mkdir "$J13_PVR_INCLUDE"
    ln -s /usr/include/{EGL,GLES2,KHR} /usr/arm-linux-gnueabihf/include/{asm,asm-generic,linux} "$J13_PVR_INCLUDE/"
    # Use only the checked-in inputs, even if a runner has a local capture.
    make -j"$DIAMOND_JOBS" "$BOARD" J13_STOCK_ROOTS= J13_APPS=1 \
      J13_BUSYBOX_ARGS="--source $ALCATEL_BUSYBOX"
    ./flash joinet-j13 verify --package "$package"
    test -s "$package/stock-boot.img"
    ;;
  j36-ultra|alcatel-pixi7)
    if [[ "$BOARD" == j36-ultra ]]; then
      bash build-device.sh "$BOARD" --architecture "$ARCHITECTURE" --jobs "$DIAMOND_JOBS" --mali --raw-images-only
    else
      make -j"$DIAMOND_JOBS" "$BOARD" ARCHITECTURE="$ARCHITECTURE" WITH_APPS=1
    fi
    python3 device/common/nightly_firmware.py "$BOARD" "$package" --architecture "$ARCHITECTURE" --verify-only
    test ! -e "$package/stock-boot.img"
    ;;
  *) exit 2 ;;
esac
# Fail if any board regenerated the filesystem or copied it into its artifact.
cmp "$DIAMOND_PREBUILT_APPS/apps.img" "build/package/$arch/apps.img"
for name in apps.img diamond-apps.img mixos-apps.img update; do
  test ! -e "$package/$name"
done
