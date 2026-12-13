#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
set -euo pipefail

board=${1:-}
architecture=${2:-32}
case "$board:$architecture" in
  apps:32|apps:64|alcatel-pixi7:32|alcatel-pixi7:64|j36-ultra:32|joinet-j13:32) ;;
  j36-ultra:64) echo "J36 Ultra only supports ARM32." >&2; exit 2;;
  *) echo "Usage: $0 apps|alcatel-pixi7|j36-ultra|joinet-j13 [32|64]" >&2; exit 2;;
esac
[[ "$(uname -m)" == x86_64 ]] || { echo "Firmware CI requires an x86-64 Linux runner." >&2; exit 1; }
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)

# The existing ART build uses a real ARMhf chroot and its own private mount
# namespace. Hosted Ubuntu runners supply passwordless sudo for these steps.
# Host dependencies come from Ubuntu Noble, not optional runner feeds such as
# packages.microsoft.com. Restrict these invocations without editing APT's
# system sources or bypassing signature checks. Debian sysroots are separate.
ubuntu_sources=/etc/apt/sources.list.d/ubuntu.sources
[[ -s "$ubuntu_sources" ]] || { echo "Missing Ubuntu archive configuration: $ubuntu_sources" >&2; exit 1; }
apt_sources=(-o "Dir::Etc::sourcelist=$ubuntu_sources" -o Dir::Etc::sourceparts=-)
board_build_tools=()
if [[ "$board" == joinet-j13 ]]; then
  board_build_tools+=(libegl-dev libgles-dev linux-libc-dev-armhf-cross)
fi
if [[ "$board" == j36-ultra || "$architecture" == 64 ]]; then
  board_build_tools+=(squashfs-tools)
fi
if [[ "$architecture" == 64 ]]; then
  board_build_tools+=(gcc-aarch64-linux-gnu libc6-dev-arm64-cross)
fi
sudo apt-get "${apt_sources[@]}" update -qq --no-list-cleanup
sudo env DEBIAN_FRONTEND=noninteractive apt-get "${apt_sources[@]}" install -y --no-install-recommends \
  arch-test autoconf automake bc binfmt-support bison build-essential bzip2 ca-certificates \
  ccache clang cmake cpio cryptsetup-bin curl debian-archive-keyring \
  device-tree-compiler dosfstools dpkg-dev e2fsprogs fakeroot flex g++-arm-linux-gnueabihf \
  gcc-arm-linux-gnueabihf git gzip kmod libclang-dev libelf-dev libglib2.0-bin \
  libssl-dev libtool libusb-1.0-0-dev libyaml-dev lld llvm lz4 meson mmdebstrap \
  ninja-build openssl patch pkg-config python3 python3-jinja2 python3-mako \
  python3-pil python3-ply qemu-user-static rsync xz-utils zstd "${board_build_tools[@]}"

qemu_binfmt=/proc/sys/fs/binfmt_misc/qemu-arm
if [[ ! -r "$qemu_binfmt" ]] || ! grep -qx enabled "$qemu_binfmt"; then
  sudo update-binfmts --enable qemu-arm
fi
grep -qsx enabled "$qemu_binfmt" || { echo "The required QEMU ARM binfmt entry is unavailable." >&2; exit 1; }
arch-test armhf || { echo 'QEMU cannot execute Debian ARMhf binaries on this runner.' >&2; exit 1; }
sudo unshare --mount true
df -h "$root"

if [[ "$board" == j36-ultra ]]; then
  rustup target add armv7a-none-eabi
  # Use an isolated authenticated Debian 13 ARMhf root, never the Ubuntu
  # host's packages. This is J36's native X11/Mesa/link sysroot, separate
  # from the APK builder's Debian toolchain/chroot.
  # mmdebstrap runs host APT before chrooting. Use a dedicated directory
  # outside the runner home so _apt can traverse every parent directory.
  bootstrap=$(mktemp -d /tmp/diamond-j36-armhf.XXXXXXXX)
  chmod 0711 "$bootstrap"
  sysroot="$bootstrap/sysroot"
  # _apt needs to read the key itself as well as its download directory.
  # Do not depend on _apt being able to traverse a GitHub checkout.
  keyring="$bootstrap/debian-archive-keyring.gpg"
  install -m 0644 "$root/device/alcatel-9006w/keys/debian-archive-keyring.gpg" "$keyring"
  trap 'rm -f -- "$keyring"' EXIT
  sudo -u _apt test -r "$keyring" || { echo "APT cannot read the pinned Debian keyring." >&2; exit 1; }
  expected=$(PYTHONPATH="$root/device/alcatel-9006w" python3 -c \
    'import application_runtime as r; print(r.archive_keyring()[1]["keyring_sha256"])')
  printf '%s  %s\n' "$expected" "$keyring" | sha256sum -c -
  packages=(
    ca-certificates debian-archive-keyring libc6-dev libgcc-s1 libstdc++6
    dash e2fsprogs ffmpeg fontconfig fonts-dejavu-core fonts-dejavu-extra
    hicolor-icon-theme wpasupplicant dhcpcd-base x11-xkb-utils xfonts-base xkb-data xvfb
    libasound2-dev libdbus-1-dev libdecor-0-0 libdrm-dev libegl1 libexpat1-dev
    libfreetype-dev libgbm1 libgl1 libgl1-mesa-dri libglx-mesa0 libglu1-mesa libgtk-3-0t64
    libmpg123-dev libnss3 libopengl0 libpulse0 libsamplerate0 libsdl2-dev libsodium23 libssl-dev
    libvulkan1 libwayland-client0 libwayland-cursor0 libwayland-egl1
    libx11-dev libxcb-xkb1 libxcursor1 libxdamage-dev libxi6 libxinerama1
    libxkbcommon-x11-0 libxrandr2 libxss1 libxt6t64 libxtst-dev libxxf86vm1
    mesa-vulkan-drivers zlib1g-dev
  )
  include=$(IFS=,; printf '%s' "${packages[*]}")
  sudo mmdebstrap --mode=root --architectures=armhf --variant=apt \
    --keyring="$keyring" --include="$include" --skip=cleanup/apt/lists trixie "$sysroot" \
    'deb https://deb.debian.org/debian trixie main' \
    'deb https://deb.debian.org/debian-security trixie-security main'
  sudo chroot "$sysroot" /bin/true
  # J36's static libsodium helper derives deb-src from this legacy list.
  grep -q '^deb https://deb.debian.org/debian trixie main$' "$sysroot/etc/apt/sources.list"
  sudo install -m 0644 "$keyring" "$sysroot/etc/apt/trusted.gpg.d/diamond-debian-archive.gpg"
  sudo chmod -R a+rX "$sysroot/var/lib/apt/lists"
  for path in usr/sbin/wpa_supplicant usr/sbin/dhcpcd usr/bin/Xvfb usr/bin/xkbcomp \
              usr/include/X11/extensions/XTest.h usr/include/libdrm/drm.h \
              usr/lib/arm-linux-gnueabihf/libcrypto.so.3 \
              usr/lib/arm-linux-gnueabihf/dri/swrast_dri.so; do
    test -s "$sysroot/$path" || { echo "Incomplete J36 ARMhf sysroot: $path" >&2; exit 1; }
  done
  printf 'J36_ARM_SYSROOT=%s\n' "$sysroot" >> "$GITHUB_ENV"
fi
