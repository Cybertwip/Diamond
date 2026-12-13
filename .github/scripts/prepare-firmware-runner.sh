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
if [[ "$architecture" == 64 ]]; then
  board_build_tools+=(squashfs-tools gcc-aarch64-linux-gnu libc6-dev-arm64-cross)
fi
sudo apt-get "${apt_sources[@]}" update -qq --no-list-cleanup
sudo env DEBIAN_FRONTEND=noninteractive apt-get "${apt_sources[@]}" install -y --no-install-recommends \
  arch-test autoconf automake bc binfmt-support bison build-essential bzip2 ca-certificates \
  ccache clang cmake cpio cryptsetup-bin curl debian-archive-keyring \
  device-tree-compiler dosfstools mtools dpkg-dev e2fsprogs fakeroot flex g++-arm-linux-gnueabihf \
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
fi
