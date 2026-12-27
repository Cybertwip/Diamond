#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Copyright (c) 2025-2026 the Diamond project.  MPL-2.0 or GPL-2.0-or-later, at your
# option; see device/j36-ultra/LICENSE for the full text and for what it does not
# cover.
# Incremental J36 Ultra ARMv7 kernel builder. Run inside Ubuntu, normally via
# ./build-j36-ultra.sh on macOS. Builds the kernel and its device modules.

set -Eeuo pipefail

# Every python helper here is run as a script, which writes no bytecode -- but this
# script is also runnable straight out of a checkout on a Linux box, and one stray
# `import' would then leave a __pycache__ in device/j36-ultra.  Build products belong
# in $WORK, not in the tree.
export PYTHONDONTWRITEBYTECODE=1

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)"
WORK="${J36_WORK_DIR:-$HOME/j36-ultra-work}"
# The MVII board sources are vendored in this checkout, so nothing here reaches
# outside it. They used to be rsynced into the VM from a PowerEngine tree on the
# host, which made a Diamond build depend on a sibling repository being present.
DRIVERS="${J36_DRIVERS_DIR:-$ROOT/device/j36-ultra/mvii-board}"
# Both boards resolve source through device/common/kernel_source.py. Its moving
# stable-branch defaults apply unless the shared or legacy override is explicit.
KERNEL_URL="${DIAMOND_KERNEL_URL:-${J36_KERNEL_URL:-}}"
KERNEL_BRANCH="${DIAMOND_KERNEL_BRANCH:-${J36_KERNEL_BRANCH:-}}"
KERNEL_SRC="${DIAMOND_KERNEL_SOURCE:-}"
KERNEL_OUT="$WORK/kernel-build"
MODULE_SRC="$WORK/module-src"
DTB_OUT="$WORK/dtb"
ARTIFACTS="$WORK/artifacts"

log() { printf '\n[build-j36-ultra] %s\n' "$*"; }
die() { printf '\n[build-j36-ultra] ERROR: %s\n' "$*" >&2; exit 1; }

# ── how many compiles run at once ──────────────────────────────────────────────
#
# One number, decided here and used by every build below -- kernel, out-of-tree
# modules, busybox and the emulated armhf dashboard -- so `-j' is something this
# file settles once instead of something each make call rediscovers.  J36_JOBS
# overrides it, which is what a machine that has to stay usable while this runs
# wants:  J36_JOBS=4 ./build-j36-ultra.sh.  Unset, it is the VM's own core count,
# as seen by the Linux worker.
#
# It is expanded HERE, natively, and the literal number is what crosses into the
# armhf chroot.  nproc does work under qemu-arm -- /proc is bound for it, see
# ensure_armhf_chroot -- but a `$(nproc)' written inside a string that is going to
# be re-expanded by a second shell is one escaping mistake away from collapsing to
# a bare `-j', and a bare `-j' is make's "unlimited": it forks a compile for every
# source file at once, which on an emulated toolchain is how a build machine runs
# out of memory rather than how it goes faster.  A literal number cannot do that.
JOBS="${DIAMOND_JOBS:-${J36_JOBS:-$(nproc)}}"
[[ "$JOBS" =~ ^[1-9][0-9]*$ ]] || die "Invalid job count"
export DIAMOND_JOBS="$JOBS" J36_JOBS="$JOBS" CARGO_BUILD_JOBS="$JOBS" CMAKE_BUILD_PARALLEL_LEVEL="$JOBS"

[[ "$(uname -s)" == Linux ]] || die "build-in-vm.sh must run on Linux"
[[ -d "$DRIVERS" ]] || die "MVII J36 Drivers not found: $DRIVERS"

mkdir -p "$WORK" "$ARTIFACTS"

required_tools=(git python3 make gcc bc bison flex dtc fdtget readelf rsync gzip xz
                arm-linux-gnueabihf-gcc arm-linux-gnueabihf-ld arm-linux-gnueabihf-objcopy)
dependency_packages=(bc bison build-essential ccache device-tree-compiler flex
                     gcc-arm-linux-gnueabihf git gzip xz-utils libelf-dev libssl-dev python3 rsync)
if [[ "${1:-}" != --kernel-only ]]; then
    required_tools+=(arm-linux-gnueabihf-g++ modinfo mke2fs e2fsck resize2fs mkfs.fat zstd cmake cpio lz4)
    dependency_packages+=(g++-arm-linux-gnueabihf kmod e2fsprogs dosfstools zstd cmake cpio lz4)
    if [[ "$(python3 "$ROOT/device/common/win32_config.py")" == 1 ]]; then
        required_tools+=(mksquashfs)
        dependency_packages+=(squashfs-tools)
    fi
fi
missing_tools=()
for tool in "${required_tools[@]}"; do
    command -v "$tool" >/dev/null || missing_tools+=("$tool")
done
if (( ${#missing_tools[@]} )); then
    command -v apt-get >/dev/null || die "Missing build tools: ${missing_tools[*]}. Install them before rebuilding."
    privilege=()
    if (( EUID != 0 )); then
        command -v sudo >/dev/null || die "Missing build tools: ${missing_tools[*]}; sudo is unavailable. Install the matching dependencies, then retry."
        privilege=(sudo)
    fi
    log "Installing missing ARMv7 build tools: ${missing_tools[*]}"
    "${privilege[@]}" apt-get update
    "${privilege[@]}" env DEBIAN_FRONTEND=noninteractive apt-get install -y "${dependency_packages[@]}"
    touch "$WORK/.deps-installed"
fi

# ── the device tree, first, and in here rather than on the workstation ─────────
#
# FIRST, because the generator asserts on the JD9365 record table and on the keypad
# pad mux, and those assertions are the whole reason it parses real MVII driver
# source instead of a frozen JSON.  A pad-mux change that would leave seven keys
# dead on the device should cost a second, not a kernel build -- so this runs before
# the kernel is even cloned.  Nothing here depends on the kernel; only dtc, fdtget
# and python3, which the block above just installed.
#
# IN HERE, because it used to run on the workstation as well, in build-j36-ultra.sh,
# and that copy wrote its three outputs into device/j36-ultra/generated/ -- inside
# the source tree, on the machine that only edits it.  Nothing consumed them: this
# is the run whose output is used, into $WORK/dtb in the VM.  The macOS run only
# dirtied the checkout and demanded dtc and fdtget on a Mac.
log "Regenerating the J36 DTB from the vendored MVII board sources"
J36_DRIVERS_DIR="$DRIVERS" J36_DTB_OUT_DIR="$DTB_OUT" \
    "$ROOT/build-j36-ultra-dtb.sh"

if [[ -n "$KERNEL_SRC" ]]; then
    [[ -f "$KERNEL_SRC/Makefile" ]] \
        || die "resolved kernel source has no Makefile: $KERNEL_SRC"
    [[ "$(git -C "$KERNEL_SRC" rev-parse --is-inside-work-tree 2>/dev/null)" == true ]] \
        || die "resolved kernel source must be an upstream Git worktree: $KERNEL_SRC"
    KERNEL_BRANCH="${KERNEL_BRANCH:-the selected upstream revision}"
    log "Using the shared pipeline's resolved J36 kernel tree: $KERNEL_SRC"
else
    log "Resolving the shared Linux branch in an isolated J36 kernel tree"
    kernel_source_args=(--cache "${DIAMOND_KERNEL_CACHE:-$HOME/diamond-work/kernel-cache}"
                        --work-source "$WORK/kernel-sources")
    [[ -z "$KERNEL_URL" ]] || kernel_source_args+=(--url "$KERNEL_URL")
    [[ -z "$KERNEL_BRANCH" ]] || kernel_source_args+=(--branch "$KERNEL_BRANCH")
    if [[ "${DIAMOND_UPDATE_KERNEL:-${J36_UPDATE_KERNEL:-0}}" == 1 ]]; then
        kernel_source_args+=(--update)
    fi
    python3 "$ROOT/device/common/kernel_source.py" "${kernel_source_args[@]}" \
        > "$WORK/kernel-source.json.new"
    mv "$WORK/kernel-source.json.new" "$WORK/kernel-source.json"
    KERNEL_SRC="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["source_directory"])' "$WORK/kernel-source.json")"
    KERNEL_BRANCH="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["branch"])' "$WORK/kernel-source.json")"
fi

# ── The four changes this build makes to the kernel itself ────────────────────
#
# mtk-sd carries no compatible for MT6592 and refuses to probe without pinctrl;
# linux/0001-mtk-sd-mt6592.patch fixes both, and its header records why neither
# can be worked around from the device tree instead.
#
# linux/0002-drm-mediatek-mt6592.patch is the display half.  The SoC part of it is
# six hunks in two files, because MT6592's DDP is the MT2701/MT8173 generation:
# only the pipeline order and the OVL colour-format numbering are genuinely this
# SoC's own.  Its header records, register by register, what was measured against
# the MVII LK and against the stock 3.4 kernel to prove the rest of the mt2701
# driver data exact.  Everything else that port needs is device tree, not code.
#
# The remaining ten hunks are not the SoC but the board: preserve_lk_state, which
# stops mtk_crtc_atomic_disable() tearing the pipe down, and the OVL boot-layer
# snapshot that hands the panel back afterwards.  The LK lights this panel and no
# cold start exists here, so that teardown was permanent -- one GL client exiting
# cost the display until reboot -- and the "vblank wait timed out on crtc 0" WARN
# was the same event seen from inside the wait.  Sixteen hunks in seven files
# altogether, all of it behind one flag that only mt6592_mmsys_driver_data sets.
#
# linux/0003-musb-mediatek-mt6592.patch configures the MAC after the PHY
# ungates it, selects the J36 role and filters host-only interrupts in PC mode.
# MT6592 uses the same 0x480 BUSCTL layout as the generic MediaTek glue.
# linux/0006-musb-mt6592-charger-detection.patch keeps the active controller
# awake and monitors live VBUS before switching the peripheral pull-up.
#
# linux/0004-usb-phy-generic-no-node-no-vbus.patch is one line of USB cosmetics
# with one board-specific reason to care.  mediatek.c registers a nop xceiv from
# code for every MUSB glue, so that device has no of_node and its "vbus" supply
# can never resolve; the regulator core then refuses to give its dummy to an
# exclusive request and warns about it at KERN_WARNING, which on this board is
# the panel, mid-splash.  The patch asks for the supply only when there is a
# node that could have named one.
#
# linux/0005-arm-mediatek-mt6592-smp.patch is the other seven cores.  Mainline
# platsmp.c knows three MediaTek release protocols and MT6592 is none of them:
# the three SoCs there each hold three secondary keys, which would light four
# cores of eight even if the base address matched, and it does not.  The
# constants the patch adds are transcribed from MediaTek's own MT6592 platform
# sources -- mediatek/platform/mt6592/kernel/core/mt-smp.c in the 3.4.67 ALPS
# trees -- and not extrapolated from the neighbouring SoCs.  The release
# protocol is SRAMROM at 0x10202000: the jump address goes to +0x34, then cores
# 1..3 are woken by writing 0x534c4131, 0x4c415332, 0x41534c33 to +0x38 and
# cores 4..7 by writing 0x534c4134, 0x4c415335, 0x41534c36, 0x534c4137 to +0x3c.
#
# Seven keys is only half of it, because MT6592 is two Cortex-A7 clusters and
# not one eight-core cluster -- an A7 MPCore tops out at four.  Cores 0..3 are
# MP0 and are already powered when the LK hands over; cores 4..7 are MP1 and are
# cold.  So the patch also does the MP1 power-up the vendor's mtcmos code does
# before it writes those last four keys: the cluster rail and its L2 retention
# release, then each of the four core rails with its L1 retention release, then
# the debug block, all through SPM at 0x10006000 behind the 0xb16 project-code
# write that unlocks it.  Coherency is the last step on each side -- clear
# ACINACTM in MCUSYS MP0/MP1_AXI_CONFIG at 0x10200000 and raise the matching
# CCI-400 snoop and DVM bits at 0x10390000, SI4 for MP0 and SI3 for MP1.
#
# Every vendor spin-until-ready loop became a bounded poll that logs and gives
# up, so a wrong bit costs four cores and a KERN_ERR line rather than a hang at
# an unlit screen; maxcpus=4 on the command line skips the MP1 half outright.
# The device tree side is the enable-method in generate_dts.py; neither half
# does anything without the other, so they move together.
#
# Applied idempotently rather than from a stamp file, because this checkout
# persists across runs and a stamp can outlive the tree it describes --
# selecting another upstream revision creates a fresh tree but could leave a stamp
# claiming otherwise. Direct reverse checks recognize independent changes. A
# later dependent patch can alter an earlier patch's context, so the watchdog
# and MUSB pairs also prove the earlier state in an independent temporary copy.
#
# A conflict can also contain developer changes. Preserve the tree and stop;
# refreshing a patch or selecting a new board source container is explicit.
apply_kernel_patch() {
    local patch="$ROOT/device/j36-ultra/linux/$1" what="$2" dependent
    local -a chain=(--patch "$patch")
    [[ -f "$patch" ]] || die "missing kernel patch: $patch"

    if git -C "$KERNEL_SRC" apply --reverse --check "$patch" 2>/dev/null; then
        log "The $what patch is already applied"
        return
    fi

    if ! git -C "$KERNEL_SRC" apply --check "$patch" 2>/dev/null; then
        # Accept any complete, verified prefix of the installed stack.
        # An incremental checkout can predate the last dependent patch.
        for dependent in "${@:3}"; do
            chain+=(--patch "$ROOT/device/j36-ultra/linux/$dependent")
            if python3 "$ROOT/device/j36-ultra/kernel_patch_state.py" \
                --source "$KERNEL_SRC" "${chain[@]}" 2>/dev/null; then
                log "The $what patch is already applied beneath ${*:3} (read-only chain check)"
                return
            fi
        done
        die "$1 neither applies to nor is applied in $KERNEL_SRC; existing changes were preserved. Refresh the patch against $KERNEL_BRANCH or select a new board work directory."
    fi

    log "Applying the $what patch"
    git -C "$KERNEL_SRC" apply "$patch"
}
# Build the RAM64 swap disk and retain zram for older boot environments.
python3 "$ROOT/device/common/hyperram/install.py" "$KERNEL_SRC"

# Preserve Kbuild dependency timestamps when the board overlay is unchanged.
install_kernel_input() {
    local from="$1" to="$2"
    if ! cmp -s -- "$from" "$to"; then
        install -m 644 -- "$from" "$to"
    fi
}

apply_kernel_patch 0001-mtk-sd-mt6592.patch "mtk-sd MT6592"
apply_kernel_patch 0002-drm-mediatek-mt6592.patch "mtk_drm MT6592 display"
apply_kernel_patch 0003-musb-mediatek-mt6592.patch "musb MT6592 USB host"
apply_kernel_patch 0004-usb-phy-generic-no-node-no-vbus.patch "usb_phy_generic VBUS"
apply_kernel_patch 0005-arm-mediatek-mt6592-smp.patch "MT6592 SMP"
apply_kernel_patch 0011-mt6592-cross-cluster-tlb.patch "MT6592 cross-cluster TLB shootdown"
install_kernel_input "$ROOT/device/j36-ultra/linux/mt6592-secondary.S" "$KERNEL_SRC/arch/arm/mach-mediatek/mt6592-secondary.S"
apply_kernel_patch 0006-musb-mt6592-charger-detection.patch "MT6592 runtime USB charger detection" 0013-musb-j36-idle.patch 0014-j36-usb-high-speed.patch
apply_kernel_patch 0013-musb-j36-idle.patch "J36 USB suspend handling"
apply_kernel_patch 0014-j36-usb-high-speed.patch "J36 USB high-speed reconnect and serial batching"
apply_kernel_patch 0007-watchdog-mt6592-preloader-handshake.patch "MT6592 watchdog boot status" 0012-watchdog-mt6592-brom.patch
install_kernel_input "$ROOT/device/j36-ultra/linux/j36_boot_intent.h" "$KERNEL_SRC/drivers/watchdog/j36_boot_intent.h"
apply_kernel_patch 0012-watchdog-mt6592-brom.patch "J36 verified BROM restart"
install_kernel_input "$ROOT/device/j36-ultra/linux/j36_brom.h" "$KERNEL_SRC/drivers/watchdog/j36_brom.h"
apply_kernel_patch 0008-mt6592-gpt-delay.patch "MT6592 boot delay timer"

apply_kernel_patch 0010-xpad-virtua-gip.patch "Virtua wired GIP controller"
apply_kernel_patch 0009-j36-decompress-splash.patch "J36 zImage splash"
for source in j36_decompress_splash.c j36_splash_diamond.h; do
    install_kernel_input "$ROOT/device/j36-ultra/linux/$source" "$KERNEL_SRC/arch/arm/boot/compressed/$source"
done

# The built-in splash passes scanout ownership to /init over sysfs.
# Keep the source in the board tree and update the persistent kernel checkout.
for source in diamond_boot_splash.c j36_splash_diamond.h j36_splash_axes.h; do
    install_kernel_input "$ROOT/device/j36-ultra/linux/$source" "$KERNEL_SRC/init/$source"
done
if ! grep -qxF 'obj-y += diamond_boot_splash.o' "$KERNEL_SRC/init/Makefile"; then
    printf '\nobj-y += diamond_boot_splash.o\n' >> "$KERNEL_SRC/init/Makefile"
fi

# Input must exist during kernel initialization, before PID 1 and the dashboard.
# Keep one shared PMIC transport owner, with the existing DC-only board policy.
for source in j36_mt6592_pmic.c j36_mt6592_pmic.h j36_battery_curve.h j36_mt6592_input.c; do
    install_kernel_input "$ROOT/device/j36-ultra/linux/$source" "$KERNEL_SRC/init/$source"
done
for object in j36_mt6592_pmic.o j36_mt6592_input.o; do
    if ! grep -qxF "obj-y += $object" "$KERNEL_SRC/init/Makefile"; then
        printf '\nobj-y += %s\n' "$object" >> "$KERNEL_SRC/init/Makefile"
    fi
done

# Scope the compiler cache to Kbuild; host tools, boot packaging and the
# application chroot retain their own environments and build outputs.
kernel_make() {
    python3 "$ROOT/device/common/kernel_ccache.py" --arch arm \
        --compiler arm-linux-gnueabihf-gcc -- make -C "$KERNEL_SRC" \
        O="$KERNEL_OUT" ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- "$@"
}

mkdir -p "$KERNEL_OUT"
if [[ ! -f "$KERNEL_OUT/.config" ]]; then
    log "Creating the initial MT6592 ARMv7 kernel configuration"
    kernel_make multi_v7_defconfig
fi

CONFIG="$KERNEL_OUT/.config"
SC="$KERNEL_SRC/scripts/config"
config_y() { "$SC" --file "$CONFIG" -e "$1"; }
config_m() { "$SC" --file "$CONFIG" -m "$1"; }
config_n() { "$SC" --file "$CONFIG" -d "$1" || true; }
config_v() { "$SC" --file "$CONFIG" --set-val "$1" "$2"; }
config_s() { "$SC" --file "$CONFIG" --set-str "$1" "$2"; }

# Core ARMv7/MT6592 boot and stock-LK ATAG + appended-DTB handoff.
for symbol in \
    ARCH_MULTI_V7 ARCH_MEDIATEK MACH_MT6592 OF ATAGS ARM_APPENDED_DTB \
    ARM_ATAG_DTB_COMPAT ARM_ATAG_DTB_COMPAT_CMDLINE_FROM_BOOTLOADER \
    AEABI VFP NEON SMP HOTPLUG_CPU HIGHMEM AUTO_ZRELADDR BLK_DEV_INITRD RD_GZIP \
    DEVTMPFS DEVTMPFS_MOUNT TMPFS PROC_FS SYSFS UNIX MODULES MODULE_UNLOAD \
    INPUT INPUT_EVDEV INPUT_JOYDEV INPUT_MISC INPUT_UINPUT VT VT_CONSOLE FRAMEBUFFER_CONSOLE \
    FB FB_SIMPLE SERIAL_8250 SERIAL_8250_CONSOLE SERIAL_8250_MT6577 \
    SERIAL_OF_PLATFORM EARLY_PRINTK; do
    config_y "$symbol"
done
config_v NR_CPUS 8
config_v SERIAL_8250_NR_UARTS 4
config_v SERIAL_8250_RUNTIME_UARTS 4
config_s LOCALVERSION "-j36"

# BOOTIMG is a fixed 9 MiB partition shared by the kernel and the initramfs.
# multi_v7_defconfig otherwise keeps KERNEL_GZIP, leaving only 1,316,352 bytes
# for the reported r22 ramdisk (whose smallest attempt was 1,505,220 bytes).
# ARM zImage contains its own decoder: LK still loads the same ARM zImage and
# does not need XZ support. Keep all recovery/UI payloads and recover space in
# the kernel instead of increasing the partition bound or dropping modules.
for symbol in KERNEL_GZIP KERNEL_BZIP2 KERNEL_LZMA KERNEL_LZO KERNEL_LZ4 \
              KERNEL_ZSTD KERNEL_UNCOMPRESSED; do
    config_n "$symbol"
done
config_y KERNEL_XZ
# Btrfs pulls in RAID6 even on a single eMMC. Use the kernel's default
# implementation instead of timing every candidate on every cold boot.
config_n RAID6_PQ_BENCHMARK
# Dashboard archive extraction runs 7-Zip in private mount/network namespaces.
config_y NAMESPACES
config_y NET_NS
# The ramdisk packer still chooses the fastest supported codec that fits.
for symbol in RD_GZIP RD_LZ4 RD_XZ RD_ZSTD XZ_DEC_ARM; do
    config_y "$symbol"
done

# CRC32 is `default y' and would very probably be on anyway.  It is asked for
# explicitly because j36_mt6592_wifi's firmware download puts a CRC-32 in every
# 2 KiB chunk header and the boot ROM checks it, so crc32_le() has to resolve at
# insmod time -- and an unresolved symbol there is a module that never loads,
# reported as a Wi-Fi failure with nothing about a CRC in it.
config_y CRC32

# ── The per-CPU timer ─────────────────────────────────────────────────────────
#
# Every boot log this board has produced carries these, once per online CPU:
#
#   Clockevents: could not switch to one-shot mode: dummy_timer is not functional.
#   Could not switch to high resolution mode on CPU 0 .. CPU 7
#
# Eight of each is the proof that all eight cores are up, not evidence that they
# are not -- they are printed by the CPU that could not switch, and there are
# eight of them. What they mean is that the only clockevent this profile had was
# the global MediaTek GPT, which cannot be anybody's per-CPU tick, so each CPU got
# dummy_timer and hrtimers stayed at jiffy resolution with HZ=100. A 5 ms sleep
# was a 10 ms sleep, and every frame deadline in the media player landed on a
# 10 ms boundary.
#
# generate_dts.py now emits an arm,armv7-timer node -- Cortex-A7 has the Generic
# Timer, the vendor kernel simply never used it -- and that comment carries the
# PPI numbers, the 26 MHz rate and the reason for the
# arm,cpu-registers-not-fw-configured property. These are the config symbols the
# node needs; ARM_ARCH_TIMER is what builds the driver, and the two timer options
# are asked for by name rather than assumed from multi_v7_defconfig because they
# are the whole point of adding the node.
#
# All three are harmless if the timer does not probe: the GPT node stays in the
# tree and keeps working exactly as it does today.
for symbol in ARM_ARCH_TIMER HIGH_RES_TIMERS NO_HZ_IDLE; do
    config_y "$symbol"
done

# ── The black screen between the LK's logo and the Diamond splash ───────────────
#
# Preserve the LK framebuffer until the animated userspace splash owns it.
# Kernel diagnostics remain available through the serial console.
# The boot ramdisk is a newc initramfs. No /dev/ram block disks are used.
config_n BLK_DEV_RAM
config_n FRAMEBUFFER_CONSOLE
config_n LOGO

# multi_v7_defconfig enables dozens of unrelated boards. Prune user-selectable
# ARCH/MACH/SOC targets so the zImage plus initramfs fits the fixed 9 MiB slot.
while IFS='=' read -r option _value; do
    symbol="${option#CONFIG_}"
    case "$symbol" in
        ARCH_MULTIPLATFORM|ARCH_MULTI_V7|ARCH_MULTI_V6_V7|ARCH_MEDIATEK|MACH_MT6592)
            ;;
        ARCH_*|MACH_*|SOC_*)
            config_n "$symbol"
            ;;
    esac
done < <(grep -E '^CONFIG_(ARCH|MACH|SOC)_[A-Z0-9_]+=y$' "$CONFIG")
for symbol in ARCH_MULTIPLATFORM ARCH_MULTI_V7 ARCH_MULTI_V6_V7 ARCH_MEDIATEK MACH_MT6592; do
    config_y "$symbol"
done

# Keep this first-stage image below the fixed 9 MiB BOOTIMG partition.
# Each thing that leaves this list leaves it because its bring-up is proven and
# it earned the bytes: storage went first, then NET -- see below -- then DRM, for
# the GPU section further down, then SOUND and SND, for the audio section after
# it, and now USB_SUPPORT, for the USB section after that. A native DSI/display
# driver is still on the outside.
#
# USB_SUPPORT left this list as a menuconfig gate only. It costs nothing on its
# own -- it is the `menuconfig' symbol that makes the whole drivers/usb menu
# visible -- and everything behind it that this board actually loads is =m, on
# the BOOT partition, insmodded from /init only when the command line asks. The
# USB section below turns off the four host controllers and the gadget stack by
# name, because none of them is on this SoC and all four are `default y' under
# some dependency multi_v7_defconfig satisfies.
#
# WLAN and BT stay off, and they are disabled here rather than left out: both
# live inside `if NET' in net/Kconfig and would come back by default once NET is
# on. Both the =y for NET and the "is not set" lines for these are in .config
# before the single olddefconfig below, which is what makes the explicit n stick.
#
# WIRELESS IS NO LONGER IN THIS LIST, and WLAN still is, which looks like a
# contradiction and is not. WIRELESS is the cfg80211/mac80211 menu; WLAN is the
# in-tree driver menu under drivers/net/wireless. This board's radio driver is
# out of tree, built from device/j36-ultra/linux, so it needs the first and none
# of the second -- and the second is a large menu of drivers for hardware that is
# not on this board, every one of which would be built and shipped for nothing.
# The wireless section further down turns CFG80211 on as a module and refuses
# MAC80211 outright: the MT6592 CONSYS part is FULLMAC, its firmware owns the MAC,
# and mac80211 would be some 700 KiB of code with nothing to do.
#
# SCSI USED TO BE IN THIS LIST and is not any more.  It left for one reason: a USB
# disk is a SCSI device.  usb-storage is a SCSI host adapter that speaks Bulk-Only
# Transport, sd_mod is what turns the LUN behind it into /dev/sda, and there is no
# arrangement of the USB menu that reaches a mountable partition without both. So
# the storage section below turns SCSI on as a MODULE and prunes the rest of that
# menu by name; ATA stays refused, because libata is the other thing under SCSI
# and there is no SATA or PATA anywhere on this SoC.
for symbol in \
    WLAN BT ATA \
    DEBUG_INFO DEBUG_KERNEL KALLSYMS LOGO; do
    config_n "$symbol"
done

# ── Storage: the microSD card this kernel is already being loaded from ────────
#
# MSDC1 at 0x11240000 is the microSD slot. That is not a guess: it is the base
# the MVII LK's own mt6592_msdc_sd.c programs to read the card this kernel comes
# off, alongside MSDC0 at 0x11230000 for the eMMC. mmc@11240000 in the generated
# device tree claims it with `mediatek,mt6592-mmc', which the patch above adds to
# mtk-sd. No eMMC node is described, so the card is the only host and its
# partitions land on mmcblk0.
#
# REGULATOR_FIXED_VOLTAGE is not padding. mmc->ocr_avail is assigned in exactly
# one place in the whole MMC core -- drivers/mmc/core/regulator.c, from the vmmc
# regulator -- and mtk-sd never sets it itself. With no driver behind
# vmmc-supply the host advertises no voltage at all, and card init then fails
# with nothing in the log pointing at the reason.
#
# EXT2 because the rootfs this card carries is ext2: setup_partition.sh and
# device/r36-ultra/build-in-vm.sh both set ROOT_FILESYSTEM_FORMAT=ext2, precisely
# so this kernel and the MVII LK can be asked for the same card.  It is its own
# driver, not a mode of ext4 -- `mount -t ext4' does NOT mount an ext2 filesystem
# when EXT2_FS is built separately, which is why /init names ext2 first and why
# leaving this symbol out would produce a card that mounts on a PC and not here.
# EXT4 and BTRFS stay for the cards already in the field, written by the builds
# that came before this one; /init tries all three.
#
# EXFAT and VFAT are not for /init -- they are for BOOT, which the rootfs mounts
# itself, and for whatever the operator plugs into the USB port.  The card is two
# partitions now, and bootstrap_rootfs.sh writes the whole of its fstab as
#
#   LABEL=ROOTFS / ext2 defaults,noatime 0 1
#   LABEL=BOOT /boot vfat defaults 0 0
#
# There is no third line and no nofail on either of these, because there is no longer
# an optional partition to be missing: the login user's home is /home/virtua, a
# directory on the root filesystem, so it is present whenever the root is.  A vfat
# driver this kernel did not have would fail local-fs and take a machine with no
# keyboard driver into emergency mode, which is why VFAT_FS is not optional here.
# EXFAT stays built in for the cards already in the field, whose p3 was made vfat and
# converted to exfat by firstboot, and for USB sticks formatted on a PC.
for symbol in \
    BLOCK BLK_DEV MMC MMC_BLOCK MMC_MTK REGULATOR REGULATOR_FIXED_VOLTAGE \
    EXT2_FS EXT4_FS BTRFS_FS EXFAT_FS VFAT_FS; do
    config_y "$symbol"
done

# ── The other disks: SCSI, as a module, for USB mass storage only ─────────────
#
# A USB stick is a SCSI target.  That is not an analogy: usb-storage registers as
# a SCSI host adapter, wraps SCSI command blocks in Bulk-Only Transport, and
# sd_mod claims the LUN and creates /dev/sda.  Drop any one of the three and the
# port enumerates the device, prints its VID:PID, and produces no block device --
# which reads in a log exactly like a broken cable.
#
# =m FOR ALL THREE, for a reason that has nothing to do with the clock-gate
# argument the rest of this file keeps making.  Here it is simply the 9 MiB
# BOOTIMG budget and the containment that goes with it: scsi_mod, sd_mod and
# usb-storage are ~250 KB together, they are useless without the USB stack that
# is already =m behind j36.usb=1, and they are staged into j36/usb/ and insmodded
# by the same run_usb that loads musb.  A boot without the word loads none of it.
#
# THE PRUNE IS THE POINT OF THE LOOP.  drivers/scsi is one of the largest menus
# in the tree and multi_v7_defconfig turns on a dozen entries in it -- HBA drivers
# for hardware that is not here, the tape and CD-ROM upper layers, the transport
# attribute helpers.  With SCSI refused outright those all fell out for free; with
# SCSI back they would return at their defconfig values, so the allowlist is the
# core, its two hidden helpers, procfs support and sd_mod, and everything else
# that starts with SCSI_ is turned off by name.  Same shape as the USB and HID
# prunes further down, and for the same reason: an allowlist is the only kind of
# list that stays correct across a kernel bump.
#
#   BLK_DEV_SR / CHR_DEV_ST / CHR_DEV_SG are the CD, tape and passthrough upper
#   layers.  None of them is a disk, all three are `default y' under some
#   dependency defconfig satisfies, and sg in particular hands a raw command
#   channel to anything that can open the node.
while IFS='=' read -r option _value; do
    symbol="${option#CONFIG_}"
    case "$symbol" in
        SCSI|SCSI_MOD|SCSI_COMMON|SCSI_DMA|SCSI_PROC_FS) ;;
        SCSI_*) config_n "$symbol" ;;
    esac
done < <(grep -E '^CONFIG_SCSI[A-Z0-9_]*=(y|m)$' "$CONFIG")
for symbol in BLK_DEV_SR CHR_DEV_ST CHR_DEV_SG; do
    config_n "$symbol"
done
config_m SCSI
config_m BLK_DEV_SD

# NTFS3, and it is the one filesystem here that is NOT for this card.  Every
# partition Diamond writes is ext2, vfat or exfat and all three are =y above; this
# is for the disk somebody plugs in, which on any desk with a Windows machine on
# it is NTFS more often than not.  ntfs3 is the in-tree read-write driver (the old
# read-only fs/ntfs was deleted in 6.9, so there is no second option), it selects
# NLS for the UTF-16 name conversion -- nls_base, already =y here, so ntfs3.ko
# carries no modular dependency of its own -- and =m puts it in the same j36/usb/
# payload as the stack that will need it.  The card itself never does.
#
# CONFIG_NTFS_FS HAS TO GO FIRST, and it is not the driver its name suggests.
# 6.10 brought the symbol back after the classic driver was deleted, as a
# compatibility shim for configs carrying it: a tristate whose entire body is
# `select NTFS3_FS'.  multi_v7_defconfig still carries CONFIG_NTFS_FS=y, a select
# forces its target to at least the selecting symbol's value, and =y outranks =m,
# so olddefconfig quietly promoted NTFS3_FS back to built-in and the assertion
# below caught it.  Turning the shim off costs nothing -- it is a name, not code --
# and it is the only way `config_m NTFS3_FS' survives to the end of the file.
config_n NTFS_FS
config_m NTFS3_FS
#
# A dirty volume -- one Windows fast-booted out of rather than shut down -- is
# refused read-write by design.  diamond-automount handles that by falling back to
# a read-only mount rather than forcing it, which is the difference between a
# disk you can read and a filesystem with two owners.

# ── What the shared rootfs's PID 1 needs to exist at all ──────────────────────
#
# The card mounts, switch_root succeeds, and then systemd 257 aborts:
#
#   systemd[1]: Failed to find module 'unix'
#   systemd[1]: Failed to open netlink, ignoring: Function not implemented
#   systemd[1]: Failed to allocate device monitor: Function not implemented
#   systemd[1]: Failed to allocate notification socket: Function not implemented
#   systemd[1]: Assertion '...' failed at src/core/device.c:64, function
#               device_unset_sysfs(). Aborting.
#   systemd[1]: Freezing execution.
#
# ENOSYS from socket(2) three times over. NET was in the disable list above and
# UNIX was in the enable list at the top -- CONFIG_UNIX lives under `if NET', so
# olddefconfig dropped it, along with INET, PACKET, POSIX_MQUEUE and
# SECCOMP_FILTER (which depends on NET as well as HAVE_ARCH_SECCOMP_FILTER).
# systemd cannot open an AF_UNIX notification socket or an AF_NETLINK uevent
# monitor, so its device objects never get a sysfs path, and the assertion that
# every .device unit has one takes PID 1 down with it. Nothing was wrong with the
# storage or the switch_root; the kernel simply had no sockets.
#
# NAMESPACES is here for the same class of reason, found by auditing the shipped
# kernel.config rather than by another boot: it was =n, which also removes
# NET_NS/PID_NS/IPC_NS/UTS_NS, and Debian's own units use PrivateMounts,
# PrivateTmp and ProtectSystem. Those services fail to start without it.
#
# The POSIX_ACL symbols matter because systemd sets ACLs on the journal.
# FS_POSIX_ACL was already y; the per-filesystem ones were not, so the generic
# support was there with nothing able to use it.  EXT2_FS_POSIX_ACL is the one
# that now matters -- the rootfs is ext2 -- and EXT2_FS_XATTR comes with it
# because ext2's ACL support is gated on it in fs/ext2/Kconfig, unlike ext4's,
# which is unconditional.  The btrfs and ext4 entries stay for the cards written
# by earlier builds.
for symbol in \
    NET UNIX INET NAMESPACES USER_NS SYSVIPC IPC_NS EXT2_FS_XATTR EXT2_FS_POSIX_ACL \
    BTRFS_FS_POSIX_ACL EXT4_FS_POSIX_ACL; do
    config_y "$symbol"
done

# ── The GPU: DRM core built in, lima built as a module on purpose ──────────────
#
# The MT6592 carries a Mali-450 MP4 and DRM lima drives that generation.  The
# register map is not a guess: the stock kernel's own `struct resource' array,
# read out of its .data at VA 0xc0b71de4, names all eighteen blocks -- Mali_GP at
# 0x13040000 IRQ 234, GP_MMU 0x13043000/235, PP0..PP3 at 0x13048000, 0x1304a000,
# 0x1304c000, 0x1304e000 with 236/238/240/242, their MMUs 0x13044000..0x13047000
# with 237/239/241/243, both L2s at 0x13041000 and 0x13050000, Broadcast 0x13053000,
# DLBU 0x13054000, PP_Broadcast 0x13056000/244 -- and every offset from that base
# matches lima's own mali450 column in lima_device.c block for block.  The device
# tree node generate_dts.py emits carries all of it; that comment has the table.
#
# THE MODULE IS THE WHOLE POINT.  MT6592 power-gates the MFG domain through the
# SPM, and nothing on this boot path un-gates it: the MVII LK has a working
# mfg_power_on(), but its only callers are in the MVII kernel, not in the LK's
# hand-off to Linux.  Reading an unpowered MTK subsystem stalls the AXI bus, so a
# built-in lima would probe during boot and take the board into a watchdog reset
# with nothing in any log to say why -- and it would do that on every boot,
# destroying the serial console, the input bring-up and the fbdoom test with it.
# As a module it is loaded from /init only after tools/mfgpower.c has powered the
# domain and read back the GP and PP product IDs, and only when the command line
# asks for it.  A default boot is byte-identical to the one before this section.
#
# DRM itself is =y rather than =m because lima's helper symbols (DRM_SCHED,
# DRM_GEM_SHMEM_HELPER) are tristate and follow lima to =m, so the core is the
# only piece that has to be resident, and a modular DRM core would mean loading
# four more .ko in a fixed order from a shell that has no modprobe.
#
# ── The display: mtk_drm, modular for the same reason and one more ─────────────
#
# mediatek-drm is the KMS half of the pair: lima renders, mtk_drm scans out, and
# Mesa's kmsro glue needs both card nodes to exist before EGL can present
# anything.  MT6592's DDP is the MT2701/MT8173 generation, so the driver is almost
# entirely reused -- see linux/0002-drm-mediatek-mt6592.patch and the display
# section of generate_dts.py, which between them record every register that was
# measured to prove it.
#
# Four symbols, and every one of them =m:
#
#   DRM_MEDIATEK        mediatek-drm.ko, which contains mtk_dsi
#   MTK_MMSYS           two modules from one symbol, mtk-mmsys.ko and mtk-mutex.ko
#   PHY_MTK_MIPI_DSI    phy-mtk-mipi-dsi-drv.ko, note the -drv
#
# MTK_MMSYS is the one that has to be forced.  It is `default ARCH_MEDIATEK', so
# it is =y in this configuration today and mtk-mmsys is already inside vmlinux --
# invisible only because no node in the old device tree carried a compatible it
# matched.  The moment the display nodes land it would bind at boot, register the
# "mediatek-drm" and "clk-mt2701-mm" platform devices as its children, and the
# claim that a default boot is byte-identical would stop being true.  As a module
# it binds nothing until /init insmods it.
#
# DRM_MEDIATEK_DP and DRM_MEDIATEK_HDMI stay off: neither block exists on this
# SoC, and the HDMI one `select's SND_SOC_HDMI_CODEC.  The prune below takes them
# because the allowlist names DRM_MEDIATEK exactly, not a prefix.
#
# ── DRM_UDL: the third card, and it is not a SoC block at all ──────────────────
#
# The two refusals above are the reason this one needs a paragraph.  MT6592 has
# no HDMI encoder and no DisplayPort, so "HDMI on this board" cannot come from
# the display subsystem -- but it does not have to.  A DisplayLink adapter is a
# USB device that receives compressed framebuffer updates over bulk transfers and
# drives the monitor itself, so the entire path is drivers/usb plus udl.ko, and
# the DDP, the MIPI-TX PHY and mtk_drm are not involved in it at any point.  That
# makes it the one external-display route this SoC can take, and it is =m and
# staged with the USB set below rather than with the display set above.
#
# What it will and will not bind, because this decides whether a given adapter
# works: mainline udl speaks the USB 2.0 DisplayLink protocol -- DL-1x0/DL-1x5,
# the "DisplayLink Graphics Adapter" generation, matched by
# USB_CLASS_VENDOR_SPEC interface class 0xff/0x00/0x00 with a vendor-specific
# descriptor.  DL-3xxx and later are USB 3.0 parts speaking a different protocol
# with no in-tree driver; those need out-of-tree evdi.  This board is USB 2.0
# high-speed and nothing else, so a USB 3.0 adapter has nothing to gain here
# anyway.  At 640x480 the bandwidth question does not arise.
#
# The prune matters more here than in the ARCH loop above: multi_v7_defconfig
# turns on a dozen other DRM drivers, and one of them, DRM_SIMPLEDRM, matches the
# very `simple-framebuffer' node FB_SIMPLE is driving.  Two drivers bidding for
# one panel is a lottery, and simpledrm wins it by calling
# drm_aperture_acquire_from_firmware() and evicting simplefb -- which is the
# working display.  So every DRM_* symbol that is not lima or mediatek is turned
# off, by enumeration rather than by name, and DRM_SIMPLEDRM is then refused
# outright after olddefconfig.  The helper symbols those two `select' are swept up
# by this too; that is harmless, because a selected symbol's value is computed
# from the select and olddefconfig puts them back, and DRM_BRIDGE and
# DRM_PANEL_BRIDGE are `def_bool y' and cannot be turned off at all.
config_y DRM
while IFS='=' read -r option _value; do
    symbol="${option#CONFIG_}"
    case "$symbol" in
        DRM|DRM_LIMA|DRM_MEDIATEK|DRM_UDL) ;;
        DRM_*) config_n "$symbol" ;;
    esac
done < <(grep -E '^CONFIG_DRM_[A-Z0-9_]+=(y|m)$' "$CONFIG")
config_m DRM_LIMA
config_m MTK_MMSYS
config_m PHY_MTK_MIPI_DSI
config_m DRM_MEDIATEK
# Asked for down in the USB section, where its dependency lives; named in the
# allowlist here so this prune does not take it back out again.
# Off, and it is doing real work switched off.
#
# lima registers no CRTC, so for lima there is nothing to emulate; the symbol is
# `default FB' and would otherwise arrive on the back of FB_SIMPLE and drag
# DRM_KMS_HELPER in for nothing.  mediatek-drm does register a CRTC, and leaving
# this off is what keeps the two display paths out of each other's way: with no
# fbdev emulation mtk_drm creates no second /dev/fb, so /dev/fb0 stays simplefb's
# window onto the LK's framebuffer and the console keeps working, and mtk_drm
# programs no register at all until userspace opens /dev/dri/card0 and sets a
# mode.  Loading the modules is therefore visually a no-op.
config_n DRM_FBDEV_EMULATION
# mfgpower reaches the SPM through /dev/mem.  STRICT_DEVMEM may stay on: it
# blocks RAM, not MMIO, and mem.c maps a non-RAM pfn opened O_SYNC as
# pgprot_noncached, which is exactly what a register window needs.
config_y DEVMEM

# ── Audio: the ALSA core, modular, and one driver for the MT6592 AFE ───────────
#
# Until now SOUND and SND were in the disable list above, so this kernel had no
# ALSA core, no /dev/snd and no controlC0 -- which is worth writing down because
# the missing card was mistaken for the `90-alsa-restore.rules:1 GOTO has no
# matching label' warning in the boot log.  That warning is unrelated: it comes
# out of the shared Debian rootfs, whose first two rule lines are early-exit
# GOTOs whose LABEL is in a file udev is not reading here.  It is still there
# after this section; it was never the reason there was no sound.
#
# SOUND=y, everything else =m.  SOUND alone puts soundcore in vmlinux, which is
# ten kilobytes of char-device registration -- the BOOTIMG budget does not
# notice it -- and leaves snd, snd-timer, snd-pcm and our own driver on the vfat
# BOOT partition, loaded from /init only when the command line asks.  Same
# containment as lima and mtk_drm: a boot with no j36.audio word loads nothing,
# binds nothing and is byte-identical to the one before this section.
#
# SND_DUMMY is the load-bearing oddity.  CONFIG_SND_PCM has no prompt of its own
# -- it exists only to be `select'ed by a card driver -- so writing SND_PCM=m
# into .config is silently dropped by olddefconfig, exactly the way CONFIG_UNIX
# was dropped under `if NET' further up, and the assertion below would then fail
# with nothing to point at.  An in-tree card that selects it is the way to ask
# for it, and snd-dummy is the smallest.  It is built and then deliberately not
# staged: nothing in j36/audio/ carries it, so it never loads, never registers
# and never takes card0 from the AFE.
#
# The prune is not optional.  multi_v7_defconfig carries SND_SOC=y and dozens of
# SND_SOC_* codecs behind it, all invisible today only because SND is off; the
# moment SND comes back they would come back with it, every one of them building
# into a kernel whose only sound hardware has no ASoC driver anywhere upstream.
# So the same enumerate-and-disable idiom as DRM above, with an allowlist of
# exactly what this board uses, and an outright refusal of SND_SOC after
# olddefconfig -- because a stray `select SND_SOC_*' from some codec that
# survives would be a silent 300 KiB and a second sound card.
#
# SND_PCM_TIMER is in the allowlist and is not a feature request: SND_PCM's line
# in sound/core/Kconfig is `select SND_TIMER if SND_PCM_TIMER', so pruning this
# one bool -- which is `default y' and matches SND_* like everything else --
# quietly takes snd-timer.ko out of the build, and the assertion below that says
# it must be =m would then fail on a configuration that was otherwise right.
config_y SOUND
while IFS='=' read -r option _value; do
    symbol="${option#CONFIG_}"
    case "$symbol" in
        SOUND|SND|SND_TIMER|SND_PCM|SND_PCM_TIMER|SND_PROC_FS|SND_DRIVERS|SND_DUMMY) ;;
        SOUND_*|SND_*) config_n "$symbol" ;;
    esac
done < <(grep -E '^CONFIG_(SOUND|SND)[A-Z0-9_]*=(y|m)$' "$CONFIG")
config_m SND
config_y SND_DRIVERS
config_m SND_DUMMY
# SND_PROC_FS is kept for one reason: `cat /proc/asound/cards' is the first thing
# anyone reaches for on a board with no aplay, and this initramfs has no aplay.
# It is a few kilobytes inside snd.ko, which is on the BOOT partition.
#
# The rest are dead weight, and named explicitly rather than left to the prune so
# that the intent survives a kernel bump that renames one of them.  Nothing in the
# Diamond rootfs opens /dev/dsp or /dev/sequencer.
for symbol in SND_SUPPORT_OLD_API SND_PCM_OSS SND_MIXER_OSS SND_SEQUENCER \
    SND_VERBOSE_PROCFS SND_DEBUG; do
    config_n "$symbol"
done

# ── USB: one controller, host mode, and everything else refused ────────────────
#
# What is on this SoC, measured rather than assumed.  MT6592 has exactly ONE USB
# controller: a Mentor MUSBMHDRC dual-role core at 0x11200000, with the MediaTek
# U2 PHY at 0x11210800 inside the SIFSLV window at 0x11210000, gated by the PERI
# clock block at 0x10003010 (PDN_CLR) / 0x10003018 (PDN_STA).  There is no EHCI,
# no OHCI and no XHCI anywhere on the die -- which is why all three are refused
# below rather than merely left alone, and why every "add USB" instinct that
# starts with USB_EHCI_HCD would produce a kernel that binds nothing.
#
# The evidence that host mode works on this hardware is the stock Android kernel:
# it carries drivers/misc/mediatek/usb20/ driving the same core, with usbhid and
# hid-generic built alongside.  Mainline's equivalent is USB_MUSB_MEDIATEK, which
# has been in-tree since 5.4 and is the MT2701/MT8173-generation glue -- the same
# reuse argument as mtk_drm above.
#
# HOST ONLY, and that is a deliberate narrowing.  The core is dual-role and the
# board's port is an OTG port, but dual-role means a role switch driven by an ID
# pin this bring-up has never read, and the PHY has no sequence that releases the
# role override -- both of MTK's are overrides that pin it.  So USB_MUSB_HOST is
# the mode and dr_mode = "host" is in the device tree, and the role is decided at
# power-on rather than by how the ID pin floats.
#
# VBUS is sourced, which is new.  It is a GPIO on this board and not the MT6322
# boost the MVII note assumed: the stock Android kernel's mt_usb_set_vbus() sets
# pad 15 to mode 0 and drives it high, and j36_mt6592_usb_phy.ko now does the
# same off j36,drvvbus-pad, and holds it there -- charging arrives on a separate
# DC inlet with no data lines in it, so the port has nothing to arbitrate.
# So a bus-powered hub enumerates.  It is NOT free, and the cost landed on the
# gauge rather than on the port: CHRIN is one pin and it is on this net, so a pad
# held up for the whole uptime holds the PMIC's charger comparator up with it and
# an unplug is invisible.  j36_mt6592_pmic.ko answers that by measuring the pin
# instead of trusting the bit -- see the vbus_sourcing note in the help text, and
# j36.usb=automeasure for the board where measuring is not enough.  The other cost
# is that
# the 5 V is a boost off VBAT, which on this PMIC is the system node -- with no
# cell fitted that is the rail the class-D amp already proved can be pulled under
# the undervoltage lockout, so j36.usb=novbus exists and a self-powered hub is
# still the safer arrangement.  DEVCTL bits 3|4 report whether VBUS is present,
# which is how to tell which of the two is actually carrying the port.
#
# MT6592 uses the Inventra DMA engine. Use it for aligned high-speed gadget
# reads and Standard-mode bulk transfers. Host interrupt endpoints use PIO.
#
# =m for the whole set, for the third time in this file and for the same reason:
# an APB access to a clock-gated MediaTek peripheral does not fault, it HANGS THE
# BUS.  A built-in musb would probe at boot, before anything has ungated PERI,
# and take the board into a watchdog reset with nothing in any log.  As modules
# they are on the BOOT partition and /init insmods them only for j36.usb=1.  The
# same containment as lima, mtk_drm and the AFE: a default boot loads none of it.
#
# GENERIC_PHY is the one =y here, because it has to be: it is bool, phy-core is
# what j36_mt6592_usb_phy.ko registers into, and mediatek.c reaches the PHY with
# devm_of_phy_get_by_index().  It is a few kilobytes of class registration.
config_y USB_SUPPORT
while IFS='=' read -r option _value; do
    symbol="${option#CONFIG_}"
    case "$symbol" in
        USB|USB_SUPPORT|USB_COMMON|USB_PHY|USB_HID|USB_ROLE_SWITCH) ;;
        USB_MUSB_HDRC|USB_MUSB_MEDIATEK|USB_MUSB_HOST) ;;
        USB_ANNOUNCE_NEW_DEVICES|USB_DEFAULT_PERSIST) ;;
        USB_STORAGE) ;;
        USB_*) config_n "$symbol" ;;
    esac
done < <(grep -E '^CONFIG_USB[A-Z0-9_]*=(y|m)$' "$CONFIG")
# The HID menu gets the same treatment and for a plainer reason: multi_v7_defconfig
# turns on around eighty vendor HID drivers, every one of them a module this build
# would compile and this card would never stage.  hid-generic is what binds a mouse
# and a keyboard -- it claims any HID device no specific driver wanted -- so this
# sweep takes everything down and the four drivers this board actually wants are
# named again below.  Down and back up rather than an allowlist here, because the
# value matters as much as the symbol: several of the vendor drivers arrive from
# multi_v7_defconfig as =y, and an allowlist would have kept them at =y and put
# them in vmlinux, where the 9 MiB BOOTIMG budget is.
while IFS='=' read -r option _value; do
    symbol="${option#CONFIG_}"
    case "$symbol" in
        HID|HID_SUPPORT|HID_GENERIC) ;;
        HID_*) config_n "$symbol" ;;
    esac
done < <(grep -E '^CONFIG_HID[A-Z0-9_]*=(y|m)$' "$CONFIG")
config_y HID_SUPPORT
# The J36 has no onboard PCI or platform Ethernet MAC. multi_v7_defconfig
# otherwise spends part of BOOTIMG on those drivers. USB NICs have their
# own menu and select the MII/PHY helpers they actually use.
config_n ETHERNET
config_m USB
config_m USB_NET_DRIVERS
config_m USB_RTL8152
config_m USB_USBNET
config_m USB_NET_CDCETHER
config_m USB_NET_CDC_NCM
config_m USB_NET_AX8817X
config_m USB_NET_AX88179_178A
config_y USB_ANNOUNCE_NEW_DEVICES
config_y USB_DEFAULT_PERSIST
config_y USB_PHY
config_m NOP_USB_XCEIV
config_y GENERIC_PHY
config_m USB_MUSB_HDRC
config_n USB_MUSB_HOST
config_m USB_GADGET
config_y USB_MUSB_DUAL_ROLE
config_m USB_MASS_STORAGE
config_m USB_G_ACM_MS
config_m USB_CONFIGFS
config_y USB_CONFIGFS_F_HID
config_y USB_CONFIGFS_F_FS
"$SC" --file "$CONFIG" --set-val USB_GADGET_STORAGE_NUM_BUFFERS 8
config_y BLK_DEV_LOOP
# The Win32 guest stays lossless inside the original ANDROID ext4 partition.
config_y SQUASHFS
config_y SQUASHFS_ZSTD
config_y MAGIC_SYSRQ
# Keep fatal kernel records through the warm reset used to archive them.
config_y PSTORE
config_y PSTORE_RAM
config_y PSTORE_CONSOLE
config_n PANIC_ON_OOPS
"$SC" --file "$CONFIG" --set-val PANIC_TIMEOUT 5
config_n MUSB_PIO_ONLY
config_y USB_INVENTRA_DMA
config_m USB_MUSB_MEDIATEK
config_m USB_ROLE_SWITCH
config_m HID
config_m USB_HID
config_m HID_GENERIC

# ── USB gamepads ─────────────────────────────────────────────────────────────
#
# This is a games console with one USB port, so the pad somebody plugs into it is
# not an accessory, it is the second controller.  hid-generic alone does not get
# there, and the reason is different for each of the three families:
#
#   Xbox        NOT HID AT ALL.  The 360 pad's interface is vendor class 0xFF
#               with a proprietary report format, and the One/Series pads speak
#               GIP over the same kind of interface.  hid-generic never sees
#               them because usbhid never claims them; xpad is a usb_driver of
#               its own that matches the vendor interface directly.  Without it
#               the pad enumerates, lights up, and produces no input device.
#   PlayStation HID, but not usefully.  A DualShock 3 stays silent until
#               something sends it the 0xF2 feature report, which hid-sony does
#               in probe and hid-generic does not, so a DS3 on hid-generic is a
#               device node that never reports an event.  A DualShock 4 or a
#               DualSense does report under hid-generic, with the axes in the
#               wrong places and the touchpad and battery missing; hid-playstation
#               is what lays them out the way Documentation/input/gamepad.rst
#               says, which is the layout everything downstream expects.
#   Nintendo    a Switch Pro pad needs a handshake and a baud-rate change before
#               it leaves its initial mode, and hid-nintendo is what performs it.
#               It is here as much for the third-party pads as for Nintendo's own:
#               8BitDo and the rest present as Switch Pro, as Xbox 360, or as
#               plain HID depending on which mode the little switch is in, so
#               these three drivers plus hid-generic is what makes all four modes
#               of one popular pad work instead of three of them.
#
# All =m and all in the j36/usb/ payload, for the same reason as the rest of it:
# they hang off usbcore, and usbcore may not exist before /init has ungated PERI.
# They are loaded when the pad is not plugged in, which is the normal arrangement
# -- each one registers a driver and binds nothing until a device turns up.
#
# Force feedback is on for all four.  It costs ff-memless, which is around six
# kilobytes of module shared by every one of them, and it is the difference
# between a pad that rumbles in a game and a pad that has a motor in it.
#
# INPUT_JOYSTICK is a menuconfig gate and not a driver: it makes the
# drivers/input/joystick menu visible so that JOYSTICK_XPAD can be asked for.
# Everything else behind it is `default n' and stays off; the assertion further
# down is what keeps a future defconfig bump from quietly filling that menu.
config_y INPUT_JOYSTICK
config_m JOYSTICK_XPAD
config_y JOYSTICK_XPAD_FF
#
# THE LED CLASSES ARE A DEPENDENCY AND NOT A FEATURE, which is the least obvious
# line in this section and the one that decides whether it builds at all.  All
# three HID pad drivers have a hard `depends on' an LED class -- hid-sony and
# hid-nintendo on LEDS_CLASS, hid-playstation on LEDS_CLASS_MULTICOLOR, because
# a DualSense's light bar is an RGB device -- and a `depends on' that is not met
# is not an error, it is a symbol that silently cannot be set.  So without these
# three lines the config_m below would be dropped by olddefconfig and the whole
# section would fail at the assertion with a message about pads and nothing about
# LEDs.  They are the class cores only; no LED driver is turned on by them, and
# this board has no LED to drive.
config_y NEW_LEDS
config_y LEDS_CLASS
config_y LEDS_CLASS_MULTICOLOR
config_y CPU_FREQ_GOV_POWERSAVE
config_m HID_SONY
config_y SONY_FF
config_m HID_PLAYSTATION
config_y PLAYSTATION_FF
config_m HID_NINTENDO
config_y NINTENDO_FF
# The mass-storage class driver.  Its two dependencies are settled elsewhere --
# USB is =m two lines up, SCSI is =m in the storage section -- and =m is the only
# value it could take anyway with both of them modular.  See that section for why
# SCSI came back at all.
config_m USB_STORAGE
# Enumerated UVC webcams use the existing MUSB host role. Keep the V4L2
# core and its capture dependencies on the apps image, not BOOTIMG.
# No onboard sensor/ISP, other USB-capture families or webcam buttons.
config_m MEDIA_SUPPORT
config_y MEDIA_SUPPORT_FILTER
config_y MEDIA_CAMERA_SUPPORT
config_y MEDIA_USB_SUPPORT
config_m VIDEO_DEV
config_m USB_VIDEO_CLASS
for symbol in MEDIA_PLATFORM_SUPPORT MEDIA_SUBDRV_AUTOSELECT MEDIA_ANALOG_TV_SUPPORT \
    MEDIA_DIGITAL_TV_SUPPORT MEDIA_RADIO_SUPPORT MEDIA_SDR_SUPPORT MEDIA_TEST_SUPPORT \
    USB_GSPCA USB_VIDEO_CLASS_INPUT_EVDEV; do
    config_n "$symbol"
done
# The USB->HDMI half.  DRM_UDL is asked for here rather than in the DRM section
# because its dependency is USB, not the display block -- `depends on DRM && USB
# && MMU'.  DRM is =y, USB is =m, so =m is the only value it can take, which is
# also the value that keeps it off the 9 MiB image and out of a default boot.
config_m DRM_UDL
# Named refusals, one line of reasoning each:
#
#   USB_EHCI/OHCI/  no such block on MT6592.  Left to the prune they would be
#   XHCI_HCD        off anyway; refused by name so that a kernel bump which makes
#                   one of them `default y' fails the build instead of adding a
#                   host controller driver for hardware that does not exist.
#   USB_DWC2/DWC3/  the same, for the three other IP cores an ARM defconfig
#   CHIPIDEA        commonly carries.  This SoC has MUSB and only MUSB.
#   USB_UAS         the OTHER mass-storage protocol, and the one entry here that
#                   is a judgement rather than absent hardware.  UAS is worth
#                   having when the controller can queue and stream -- this one
#                   is MUSB in its host role, where every byte crosses on the
#                   CPU and there is nothing for command queueing to overlap.
#                   What it would add is uas's quirk table and a second protocol
#                   that has to be blacklisted per enclosure when it misbehaves.
#                   usb-storage drives the same devices with BOT.
for symbol in USB_EHCI_HCD USB_OHCI_HCD USB_XHCI_HCD \
    USB_DWC2 USB_DWC3 USB_CHIPIDEA USB_UAS; do
    config_n "$symbol"
done

# ── Swap, and the only device this board can put it on ────────────────────────
#
# 946 MiB of usable RAM, one microSD card, and a browser whose smallest useful
# footprint is most of a Firefox.  Until this section existed there was no swap at
# all: CONFIG_SWAP arrives =y from multi_v7_defconfig and nothing ever called
# swapon, so this board's entire answer to running out of memory was the OOM
# killer, every time, with no warning and no degraded mode in between.
#
# WHY NOT A SWAP FILE ON THE CARD.  It is the obvious answer and it is wrong here
# three times over.  The rootfs is shared with the R36S and NOTHING ON IT IS
# WRITTEN -- that is the invariant this whole card is built on -- and a swap file
# is a written file.  The only other partition is 300 MiB of somebody's data.  And
# a random 4 KiB read off this card costs a few hundred microseconds against the
# few microseconds an lz4 page costs, on flash with a finite erase count that swap
# is the single most effective way to spend.  A handheld that swaps to its own boot
# medium is slower than one that does not swap at all, and it wears the card out
# doing it.
#
# RAM64 exposes a sparse 16x swap disk. The driver limits compressed backing
# independently and init activates it before starting lower-priority disk swap.
#
# =y AND NOT =m, which is the opposite of the rule every driver in this file
# follows.  There is no modprobe on this rootfs: modules are staged into
# /opt/diamond/j36/<word>/ and busybox-insmodded by /init behind a cmdline word, off
# a partition /init has to find first.  Swap wants to exist before anything has
# allocated, which is before that search has even started, so the one payload that
# cannot be a payload is this one.  zram and zsmalloc together are on the order of
# 30 KiB of text.
config_y SWAP
config_y DIAMOND_RAM64
config_y HIBERNATION
config_y CRYPTO_LZ4
config_y HIBERNATION_COMP_LZ4
config_y ZRAM
config_y ZSMALLOC

# THE COMPRESSOR, AND WHY TWO SPELLINGS ARE ASKED FOR AND THREE ARE BUILT.
#
# Linux 6.12 replaced zram's crypto-API dependency with backends of its own, so the
# symbol that turns lz4 on is ZRAM_BACKEND_LZ4 here and was CRYPTO_LZ4 before it.
# Both spellings are set, because scripts/config does not validate a symbol against
# Kconfig -- it writes the line, and olddefconfig drops the one this tree does not
# have.  The assertion after olddefconfig reads the one thing that exists in both
# schemes: ZRAM_DEF_COMP, a string, which is the algorithm name zram actually
# initialises with, so it proves the backend was selected AND that it is the
# default rather than merely available.
#
# lz4 IS THE DEFAULT AND NOT zstd, and on a faster machine it would be the other
# way round.  zstd gets close to 3:1 against lz4's 2:1, which over 768 MiB of swap
# is 260 MiB of RAM instead of 380.  But every page swapped back IN is decompressed
# on the core that faulted, and on a 1.4 GHz Cortex-A7 with no crypto extensions
# that is roughly 25 us for lz4 against something over 100 for zstd.  Swap-in
# latency is what a person experiences as the window not coming back, and reclaim
# runs in kswapd where a slow compressor turns into a stall on every allocation.
# The fast one wins the default on this SoC.
#
# zstd is built anyway, and it is the reason this block is three lines longer than
# it needs to be: it is the one lever left if Firefox still runs out on this board,
# and pulling it is
#
#     swapoff /dev/zram0
#     echo zstd > /sys/block/zram0/comp_algorithm
#     mkswap /dev/zram0 && swapon /dev/zram0
#
# rather than a kernel rebuild in a VM.  It costs on the order of 100 KiB in a boot
# partition with about two and a half megabytes of slack, and if that slack ever
# runs out this is the first line in this file to delete.
config_y ZRAM_BACKEND_LZ4
config_y ZRAM_BACKEND_LZO
config_y ZRAM_BACKEND_ZSTD
config_y CRYPTO_LZ4
config_y CRYPTO_ZSTD
config_n ZRAM_DEF_COMP_LZORLE
config_y ZRAM_DEF_COMP_LZ4

# Named refusals, one line of reasoning each:
#
#   ZSWAP           a compressed cache in FRONT of a swap device, which is this
#                   same idea one layer up.  With zram as the device underneath it
#                   would compress a page into a zpool and then compress it again
#                   on the way out -- two allocators, two ratios, one page saved.
#                   zswap is for a machine with a real disk behind it to write back
#                   to; this one has nowhere to write back to at all.
#   ZRAM_WRITEBACK  the other half of that, from zram's side: it hands idle or
#                   incompressible pages to a backing block device, and the only
#                   block device on this board is the SD card the section above
#                   refuses to swap to.
#   ZRAM_MULTI_COMP recompress idle pages with a second, slower algorithm.  A real
#                   feature, and it needs a userspace daemon marking pages idle
#                   which this image does not have; without one it is dead code.
#   ZRAM_MEMORY_    a debugfs table of every stored page.  It selects
#   TRACKING        ZRAM_TRACK_ENTRY_ACTIME, which puts a timestamp in every
#                   entry's metadata -- a per-page cost, on the board with the
#                   least memory, for a file nothing on it reads.
for symbol in ZSWAP ZRAM_WRITEBACK ZRAM_MULTI_COMP ZRAM_MEMORY_TRACKING \
    ZRAM_TRACK_ENTRY_ACTIME; do
    config_n "$symbol"
done

# ── The power supply class, for the PMIC ──────────────────────────────────────
#
# =y and not =m, which is the opposite of the rule everything else in this file
# follows, and the reason is that this is a class rather than a driver.  It
# registers no hardware, touches nothing at boot and costs a few kilobytes; what
# it provides is /sys/class/power_supply and the registration entry points that
# the built-in j36_mt6592_pmic driver links
# against.  A modular class would mean a second file in load.order for no gain
# and one more thing to get out of order.
#
# It is asked for by name rather than left to arrive by dependency because
# nothing else in this configuration selects it.  multi_v7_defconfig gets it
# from battery and charger drivers for boards that are not this one, so a future
# ARCH prune taking those out would take the class with them, and the failure
# would surface as a PMIC module that builds fine and fails to insmod with
# unresolved symbols on the board.
config_y POWER_SUPPLY
config_y RTC_CLASS

# ── The backlight class, for the BLS driver ───────────────────────────────────
#
# Same argument as POWER_SUPPLY above, one word at a time: a class, not a driver,
# =y so that j36_mt6592_backlight.ko has one fewer line in load.order, and named
# explicitly because nothing in this configuration selects it on purpose.  It
# does usually arrive anyway -- half the DRM panel drivers in multi_v7_defconfig
# select it for boards that are not this one -- and that is precisely the kind of
# accidental dependency that disappears under a prune, taking
# /sys/class/backlight and the dashboard's brightness slider with it.
config_y BACKLIGHT_CLASS_DEVICE

# ── Wireless: cfg80211 and nothing above it ───────────────────────────────────
#
# The MT6592's connectivity subsystem is on the die, not on an SDIO bus, and it
# is FULLMAC: the firmware owns the MAC. It beacons, ACKs, retries, does its own
# rate control and does the CCMP once j36_mt6592_wifi.ko hands it a key. What
# crosses the AHB HIF is a command, an event, a whole 802.11 management frame or
# an Ethernet frame -- so the driver is a cfg80211 driver, and there is nothing
# for mac80211 to do.
#
# That is worth being explicit about, because "wifi needs CFG80211 and MAC80211"
# is the shape of the answer for a softmac part and it is wrong here by about
# 700 KiB of code in a boot partition with roughly two and a half megabytes of
# slack. MAC80211 is refused below rather than merely not enabled, so a future
# defconfig bump cannot bring it back by dependency.
#
# =m and not =y for both, because they are only needed once the radio module
# loads and both are staged behind j36.wifi in load.order. RFKILL is asked for
# rather than inherited: cfg80211 does not select it, it says `depends on RFKILL
# || !RFKILL', which is Kconfig for "either build me modular too, or leave rfkill
# out entirely". Naming it =m alongside CFG80211=m satisfies that in the
# direction that keeps a real rfkill switch instead of the no-op stubs, which is
# what NetworkManager reads before it will bring a radio up.
config_y WIRELESS
config_m CFG80211
config_m RFKILL
# multi_v7_defconfig enables this core independently of the WLAN driver menu;
# hiding that menu alone leaves its inherited =m selected. The board's CONSYS
# driver needs cfg80211, not the softmac core.
config_n MAC80211
# The regulatory domain this driver uses is a custom one compiled into the
# module -- 2.4 GHz at 20 dBm, the intersection of every domain it hands the
# firmware itself -- so no regulatory.db is loaded and none needs signing. This
# is off for size and not for taste: it is `default y' and it selects
# SYSTEM_DATA_VERIFICATION, which is the X.509 parser, PKCS#7 and the asymmetric
# key infrastructure, all built IN rather than modular, for a database this image
# does not ship.
config_n CFG80211_REQUIRE_SIGNED_REGDB
# Off deliberately: power save is a firmware-side decision on this part, made
# through INDICATE_PM_BSS_CONNECTED once the DTIM period is known, and a default
# from cfg80211 would be a second opinion about the same radio.
config_n CFG80211_DEFAULT_PS
# Wireless Extensions is the pre-nl80211 ioctl interface. wpa_supplicant on this
# rootfs is built with the nl80211 backend and NetworkManager talks to
# wpa_supplicant, so nothing here uses it.
config_n CFG80211_WEXT
config_n CFG80211_DEBUGFS

kernel_make olddefconfig
if grep -qxF 'CONFIG_RAID6_PQ_BENCHMARK=y' "$CONFIG"; then
    die "J36 must not benchmark RAID6 during startup"
fi
# Normal staged startup must be able to online both four-core clusters.
for required in CONFIG_SMP=y CONFIG_HOTPLUG_CPU=y CONFIG_NR_CPUS=8; do
    grep -qxF "$required" "$CONFIG" || die "MT6592 full-core configuration missing: $required"
done

# olddefconfig re-derives every symbol from its dependencies, so it has the last
# word on all of the above; the checks come after it, not before. MMC_MTK is
# asserted =y and not =m on purpose: a module for the driver that mounts the
# filesystem the modules live on cannot be loaded.
#
# MEDIATEK_WATCHDOG is in the list as the reboot path, not as a watchdog
# feature: it is the only thing that registers a restart handler on this SoC, and
# without it `reboot' ends in "Reboot failed -- System halted". It arrives from
# multi_v7_defconfig rather than from a config_y here, which is exactly the kind
# of symbol a future ARCH prune would take out silently. The two NLS charsets go
# with EXFAT_FS and VFAT_FS: exfat's default iocharset is utf8 and vfat's
# codepage is 437, and a mount whose charset is missing fails as surely as one
# whose filesystem is.
#
# This list is the real fix for the systemd freeze, not the NET=y above. UNIX was
# already in the enable list and had been silently dropped for being under `if
# NET' while NET was in the disable list -- a config_y whose result nothing
# checked. So everything PID 1 cannot start without is asserted here, including
# the symbols that come along by dependency: if a future prune takes NET out
# again, or turns SECCOMP off, the build fails here instead of the board
# freezing at 15 s with the reason four screens up.
#
# DEVMEM is what mfgpower reaches the SPM through.
for required in MACH_MT6592 ARM_APPENDED_DTB ARM_ATAG_DTB_COMPAT \
                KERNEL_XZ RD_GZIP RD_LZ4 RD_XZ RD_ZSTD XZ_DEC_ARM \
                FB_SIMPLE SERIAL_8250_MT6577 BLK_DEV_INITRD MODULES \
                MMC MMC_BLOCK MMC_MTK REGULATOR_FIXED_VOLTAGE \
                EXT2_FS EXT4_FS BTRFS_FS EXFAT_FS VFAT_FS \
                NLS_UTF8 NLS_CODEPAGE_437 \
                WATCHDOG WATCHDOG_CORE MEDIATEK_WATCHDOG \
                NET UNIX INET SECCOMP_FILTER NAMESPACES NET_NS PID_NS SYSVIPC IPC_NS \
                CGROUPS FHANDLE INOTIFY_USER SIGNALFD TIMERFD EPOLL \
                DEVTMPFS DEVTMPFS_MOUNT TMPFS TMPFS_XATTR TMPFS_POSIX_ACL \
                PROC_FS PROC_SYSCTL SYSFS SWAP DIAMOND_RAM64 HIBERNATION HIBERNATION_COMP_LZ4 ZRAM ZSMALLOC \
                EXT2_FS_XATTR EXT2_FS_POSIX_ACL BTRFS_FS_POSIX_ACL \
                DRM DEVMEM SOUND POWER_SUPPLY BACKLIGHT_CLASS_DEVICE WIRELESS \
                USB_SUPPORT USB_PHY GENERIC_PHY HID_SUPPORT INPUT_JOYSTICK \
                INPUT_EVDEV INPUT_JOYDEV INPUT_MISC INPUT_UINPUT \
                NEW_LEDS LEDS_CLASS LEDS_CLASS_MULTICOLOR CPU_FREQ_GOV_POWERSAVE \
                USB_MUSB_DUAL_ROLE BLK_DEV_LOOP SQUASHFS SQUASHFS_ZSTD USB_INVENTRA_DMA USB_ANNOUNCE_NEW_DEVICES; do
    grep -q "^CONFIG_${required}=y$" "$CONFIG" || \
        die "required kernel option CONFIG_${required}=y was not selected"
done

# Module compression has to be OFF, and it is asserted as an absence rather than as
# a symbol because of a Kconfig change this build tripped over. Up to 6.11 the
# choice had a MODULE_COMPRESS_NONE member and asserting =y on it worked; 6.12's
# kernel/module/Kconfig replaced that with a plain `config MODULE_COMPRESS' bool
# that the GZIP/XZ/ZSTD choice now depends on, so MODULE_COMPRESS_NONE no longer
# exists as a symbol at all and the old assertion could never pass -- it failed on
# a kernel that was configured exactly right.
#
# Rust /init loads uncompressed modules through init_module. Compression would
# rename installed modules and invalidate the load.order filenames.
if grep -q "^CONFIG_MODULE_COMPRESS=y$" "$CONFIG"; then
    die "CONFIG_MODULE_COMPRESS=y came back after olddefconfig; Rust init requires uncompressed .ko files"
fi

# The zram compressor, asserted through the string rather than through either of
# the two symbols that could have produced it.  ZRAM_BACKEND_LZ4 is 6.12's spelling
# and CRYPTO_LZ4 was the one before it; both are set above and only one of them
# exists in any given tree, so neither can be grepped for on its own.  This is the
# value zram passes to zcomp_create() at init, it is written by Kconfig from
# whichever choice member survived, and "lzo-rle" here means the default was left
# alone and every swapped page is being compressed by the slower-ratio fallback
# instead of by the algorithm this board was tuned for.
#
# ZRAM_BACKEND_ZSTD is deliberately NOT asserted.  It is the runtime escape hatch
# described in the swap section, not a requirement -- a tree that spells it
# differently should cost the escape hatch and not the build, and section 7 of
# diamond-log.txt dumps comp_algorithm so the board says which ones it really has.
grep -q '^CONFIG_ZRAM_DEF_COMP="lz4"$' "$CONFIG" || \
    die "CONFIG_ZRAM_DEF_COMP is not \"lz4\" after olddefconfig; zram would come up on lzo-rle, and on a Cortex-A7 the compressor is the whole difference between swap that helps and swap that stalls"

# =m and not =y, and the difference is the whole design: see the GPU section.
# lima's two tristate helpers are asserted alongside it because they are what
# `select' produces at module scope, and a lima.ko whose dependencies were built
# into vmlinux instead would still load -- it is the modules-not-built case that
# is silent, leaving /init with a load.order naming files that do not exist.
for wanted_module in DRM_LIMA DRM_SCHED DRM_GEM_SHMEM_HELPER; do
    grep -q "^CONFIG_${wanted_module}=m$" "$CONFIG" || \
        die "CONFIG_${wanted_module}=m was not selected; lima must be a module because the MFG power domain is gated until /init runs mfgpower"
done

# The display set, and =m matters here for a different reason: these bind real
# device tree nodes, so a =y among them takes the panel on every boot whether the
# card carries the payload or not. MTK_MMSYS is the one to watch -- it is
# `default ARCH_MEDIATEK' and comes back as =y from any olddefconfig that has
# forgotten the config_m above.
for wanted_module in DRM_MEDIATEK MTK_MMSYS PHY_MTK_MIPI_DSI; do
    grep -q "^CONFIG_${wanted_module}=m$" "$CONFIG" || \
        die "CONFIG_${wanted_module}=m was not selected; the mtk_drm display path must be modular so the default boot binds none of it"
done

# The ALSA core, and the reason this list exists at all is SND_PCM: it has no
# prompt, so it cannot be asked for directly, and if the SND_DUMMY select above
# ever stops reaching it the build has to fail here rather than produce an
# initramfs whose load.order names a snd-pcm.ko that was never built. All three
# =m, because that is what puts them on the BOOT partition instead of in the
# 9 MiB image.
for wanted_module in SND SND_TIMER SND_PCM SND_DUMMY; do
    grep -q "^CONFIG_${wanted_module}=m$" "$CONFIG" || \
        die "CONFIG_${wanted_module}=m was not selected; the ALSA core must be modular and SND_PCM has no prompt of its own, so it only arrives by select (SND_DUMMY is what selects it here)"
done

# SND_SOC is a refusal and not a preference. multi_v7_defconfig turns it on with
# dozens of SND_SOC_* codecs behind it, none of which is this board -- there is no
# MT6592 ASoC driver anywhere upstream, which is why j36_mt6592_audio.ko is a
# native ALSA card instead. =m is refused along with =y: the ASoC core registers
# nothing by itself, but a codec that came back with it can bind a node.
for refused in SND_SOC; do
    if grep -qE "^CONFIG_${refused}=(y|m)$" "$CONFIG"; then
        die "CONFIG_${refused} came back after olddefconfig; MT6592 has no ASoC driver upstream and the SND_SOC_* set behind this symbol is hundreds of kilobytes of codecs for other boards"
    fi
done

# cfg80211 and rfkill, both modular, both staged behind j36.wifi. Asserted
# because CFG80211 is `default n' with no prompt-free path to it from anything
# else in this configuration -- nothing selects it here -- so a lost config_m is
# a wifi module that builds and then fails to insmod with unresolved symbols on
# the board, which is the same symptom as three other faults.
for wanted_module in CFG80211 RFKILL; do
    grep -q "^CONFIG_${wanted_module}=m$" "$CONFIG" || \
        die "CONFIG_${wanted_module}=m was not selected; j36_mt6592_wifi.ko links against cfg80211 and both must be modules so they land on BOOT rather than in the 9 MiB image"
done

# MAC80211 is a refusal, and this is the one that is easy to get wrong in the
# helpful direction. The MT6592 CONSYS radio is FULLMAC -- its firmware owns the
# MAC, and j36_mt6592_wifi.ko is a cfg80211 driver with no ieee80211_hw anywhere
# in it -- so mac80211 has nothing to do here and would be some 700 KiB of it.
# =m is refused along with =y for the same reason DRM_SIMPLEDRM is: /init loads
# modules by filename from a text file, and a stray one is a loadable one.
for refused in MAC80211; do
    if grep -qE "^CONFIG_${refused}=(y|m)$" "$CONFIG"; then
        die "CONFIG_${refused} came back after olddefconfig; the MT6592 CONSYS part is fullmac and its driver never registers an ieee80211_hw"
    fi
done

# Off on purpose, and worth failing over. WLAN is the in-tree driver menu, and
# this board's radio driver is out of tree -- everything behind that symbol is
# hardware that is not here. BT is the Bluetooth stack, which nothing on this
# image talks to yet.
for refused in WLAN BT; do
    if grep -q "^CONFIG_${refused}=y$" "$CONFIG"; then
        die "CONFIG_${refused}=y came back after olddefconfig; the wifi driver is out of tree and nothing here needs the in-tree menus"
    fi
done

# DRM_SIMPLEDRM binds `simple-framebuffer' -- the same node FB_SIMPLE is driving
# and the only working display on this board -- and evicts the incumbent when it
# does. Either value is a refusal, including =m, because /init loads modules by
# filename from a text file on a FAT partition and a stray one would be loadable.
for refused in DRM_SIMPLEDRM; do
    if grep -qE "^CONFIG_${refused}=(y|m)$" "$CONFIG"; then
        die "CONFIG_${refused} came back after olddefconfig; it claims the same simple-framebuffer node as FB_SIMPLE and would take the panel"
    fi
done

# Neither block is on this SoC. DRM_MEDIATEK_HDMI additionally `select's
# SND_SOC_HDMI_CODEC, which is how a display driver quietly turns into an audio
# subsystem in an image with a fixed partition and 2.5 MiB of slack.
for refused in DRM_MEDIATEK_HDMI DRM_MEDIATEK_DP; do
    if grep -qE "^CONFIG_${refused}=(y|m)$" "$CONFIG"; then
        die "CONFIG_${refused} came back after olddefconfig; MT6592 has neither block"
    fi
done

# The USB set, and the two entries that are not obvious are the load-bearing ones.
#
# NOP_USB_XCEIV has no relationship to this board's PHY and is required anyway:
# USB_MUSB_MEDIATEK's Kconfig line is `depends on NOP_USB_XCEIV', and mediatek.c
# calls usb_phy_generic_register() unconditionally in probe. Without it the glue
# does not build at all, and the failure reads as "USB_MUSB_MEDIATEK was not
# selected" with nothing to say why -- so it is asserted next to the thing that
# needs it.
#
# USB_ROLE_SWITCH is the same shape: `select USB_ROLE_SWITCH' in the same Kconfig
# entry, roles.ko at module scope, and mtk_musb_probe registers a switch even in
# host mode. It is in the load order for that reason and not because anything
# here changes role.
#
# DRM_UDL is asserted here rather than with the display set because the reason it
# can exist is USB=m. If USB ever goes back to =y this assertion still passes; if
# USB goes away, this is the line that says the external display went with it.
for wanted_module in USB USB_COMMON USB_GADGET USB_MASS_STORAGE USB_G_ACM_MS USB_MUSB_HDRC USB_MUSB_MEDIATEK \
                     USB_NET_DRIVERS USB_RTL8152 USB_USBNET USB_NET_CDCETHER USB_NET_CDC_NCM USB_NET_AX8817X USB_NET_AX88179_178A \
                     NOP_USB_XCEIV USB_ROLE_SWITCH HID USB_HID HID_GENERIC \
                     DRM_UDL; do
    grep -q "^CONFIG_${wanted_module}=m$" "$CONFIG" || \
        die "CONFIG_${wanted_module}=m was not selected; the USB stack must be modular because an APB access to the clock-gated MUSB window hangs the bus, so nothing may probe before /init has ungated PERI"
done

# The pad drivers, asserted as their own list because they fail one at a time and
# silently: a missing xpad is not a build error, it is an Xbox pad that enumerates
# on the port and never appears in /dev/input, three months after anyone read this
# file.  ff-memless is in the list because the three FF bools above only `select'
# it -- if a Kconfig bump ever renames one of them, rumble would disappear with
# nothing else changing.
#
# =m for the same reason as everything else in the USB payload, and the check is
# for =m specifically: at =y they would be in vmlinux, inside the 9 MiB BOOTIMG
# budget, and binding on a bus that /init has not ungated yet.
for wanted_module in JOYSTICK_XPAD HID_SONY HID_PLAYSTATION HID_NINTENDO \
                     INPUT_FF_MEMLESS; do
    grep -q "^CONFIG_${wanted_module}=m$" "$CONFIG" || \
        die "CONFIG_${wanted_module}=m was not selected; USB gamepads need xpad for Xbox, hid-sony and hid-playstation for PlayStation and hid-nintendo for Switch-mode pads, all modular and staged into j36/usb/"
done

# Nothing else in drivers/input/joystick, and this is the guard that makes turning
# INPUT_JOYSTICK on safe.  That symbol is a menuconfig gate: switching it on makes
# some forty drivers visible, for analogue gameport sticks, serial devices, and a
# dozen arcade and racing-wheel interfaces that have no port on this board to
# arrive through.  All of them are `default n' today, so the gate costs nothing
# today -- and a defconfig bump that changed one of those defaults would otherwise
# add a module to the payload with nobody noticing.
while IFS='=' read -r option _value; do
    symbol="${option#CONFIG_}"
    case "$symbol" in
        JOYSTICK_XPAD|JOYSTICK_XPAD_FF|JOYSTICK_XPAD_LEDS) ;;
        *)
            die "CONFIG_${symbol} came back after olddefconfig; INPUT_JOYSTICK is on for xpad alone and this board has no gameport, no serial port and no wheel"
            ;;
    esac
done < <(grep -E '^CONFIG_JOYSTICK_[A-Z0-9_]*=(y|m)$' "$CONFIG")

# The mass-storage half, asserted as its own list because it fails as a set and in
# a way that is hard to read on the board: SCSI without BLK_DEV_SD enumerates a
# target and creates no /dev/sda, BLK_DEV_SD without USB_STORAGE creates the upper
# layer with no host adapter under it, and either arrangement produces a port that
# lights the stick's LED and mounts nothing.  =m for all four for the reason in the
# storage section -- the 9 MiB budget, and the same containment as the rest of the
# USB payload.
#
# NTFS3_FS is in this list rather than with the filesystems above because it is
# part of the same payload and shares its fate: it is staged into j36/usb/ and
# insmodded by run_usb, so a build that produced the disk stack without it would
# mount every plugged-in disk except the ones people actually carry.
for wanted_module in SCSI BLK_DEV_SD USB_STORAGE NTFS3_FS; do
    grep -q "^CONFIG_${wanted_module}=m$" "$CONFIG" || \
        die "CONFIG_${wanted_module}=m was not selected; external USB disks need scsi_mod, sd_mod, usb-storage and ntfs3 together, all modular, staged into j36/usb/"
done

for wanted_module in MEDIA_SUPPORT VIDEO_DEV USB_VIDEO_CLASS VIDEOBUF2_CORE VIDEOBUF2_V4L2 VIDEOBUF2_VMALLOC; do
    grep -q "^CONFIG_${wanted_module}=m$" "$CONFIG" || \
        die "CONFIG_${wanted_module}=m was not resolved; the UVC capture stack must stay on the apps volume"
done
if grep -qE '^CONFIG_(MEDIA_PLATFORM_SUPPORT|USB_GSPCA|USB_VIDEO_CLASS_INPUT_EVDEV)=(y|m)$' "$CONFIG"; then
    die "Camera support must not enable an unverified platform camera, a non-UVC USB family, or webcam input buttons"
fi

# No host controller driver may come back, because there is no host controller on
# this SoC to drive -- MT6592 has one MUSB core and nothing else. =y and =m are
# both refusals: /init loads modules by filename from a text file, so a stray one
# is loadable, and a built-in one binds at boot.
#
# MUSB supports either fixed host or fixed peripheral mode, selected by DT.
for refused in USB_EHCI_HCD USB_OHCI_HCD USB_XHCI_HCD USB_DWC2 USB_DWC3 \
               USB_CHIPIDEA; do
    if grep -qE "^CONFIG_${refused}=(y|m)$" "$CONFIG"; then
        die "CONFIG_${refused} came back after olddefconfig; MT6592 has exactly one USB core (MUSB at 0x11200000) and it is driven by MUSB"
    fi
done

# The storage refusals, kept apart from the list above because the reasons are
# different in kind.  ATA is absent hardware.  USB_UAS is a choice -- see the USB
# section for why BOT is the protocol on a PIO-only controller.  The three upper
# layers are drivers for device classes nobody is going to plug into a handheld,
# and CHR_DEV_SG additionally exports a raw SCSI command channel.
for refused in ATA USB_UAS BLK_DEV_SR CHR_DEV_ST CHR_DEV_SG; do
    if grep -qE "^CONFIG_${refused}=(y|m)$" "$CONFIG"; then
        die "CONFIG_${refused} came back after olddefconfig; SCSI is on for USB mass storage only and the rest of that menu stays off"
    fi
done

# And the NTFS compatibility shim on its own, because it fails in a way none of
# the lists above would name.  It is not a driver and it is not absent hardware:
# it is a bare `select NTFS3_FS' left behind for configs that still spell the old
# symbol, and multi_v7_defconfig is one of those.  At =y it drags ntfs3 into
# vmlinux -- past the 9 MiB BOOTIMG budget's back, and out of the j36/usb/ payload
# where run_usb expects to find it.  The assertion is here so that a kernel bump
# putting it back cannot silently undo the config_n in the storage section.
if grep -qE '^CONFIG_NTFS_FS=(y|m)$' "$CONFIG"; then
    die "CONFIG_NTFS_FS came back after olddefconfig; it is a compatibility alias that selects NTFS3_FS and its =y from multi_v7_defconfig is what forces ntfs3 built-in"
fi

# Print the whole DRM set rather than trusting the assertions above to have named
# everything that matters. This is the line to read when a kernel bump changes
# what `select' pulls in. MTK_ and PHY_MTK_ are in the same line because the
# display path spans three directories and its Kconfig symbols do not share a
# prefix -- mediatek-drm is useless without mtk-mmsys, mtk-mutex and the MIPI-TX
# PHY, and none of those three is a DRM_ symbol.
log "DRM configuration: $(grep -E '^CONFIG_(DRM|MTK_|PHY_MTK_).*=(y|m)$' "$CONFIG" | tr '\n' ' ')"

# The same for sound, and for the same reason: the prune above is an allowlist, so
# this line is where anything a kernel bump adds behind SND shows up. A short line
# -- SOUND=y and four =m -- is the expected shape; a long one means a codec came
# back and the allowlist needs a look.
log "Sound configuration: $(grep -E '^CONFIG_(SOUND|SND)[A-Z0-9_]*=(y|m)$' "$CONFIG" | tr '\n' ' ')"

# And for the SCSI menu, which is the newest allowlist in this file and therefore
# the one most likely to be wrong.  The expected shape is short: SCSI=m, its two
# hidden helpers, SCSI_PROC_FS and BLK_DEV_SD=m.  Anything else on this line is a
# driver for hardware that is not in this handheld.
log "Storage configuration: $(grep -E '^CONFIG_(SCSI|BLK_DEV_SD|BLK_DEV_SR|CHR_DEV_|USB_STORAGE|NTFS)[A-Z0-9_]*=(y|m)$' "$CONFIG" | tr '\n' ' ')"

log "Building the incremental ARMv7 kernel and its symbol table"
# `modules' is not optional here even though this configuration selects almost no
# in-tree modules.  It is the target that runs modpost over vmlinux.o and writes
# $KERNEL_OUT/Module.symvers, and the out-of-tree J36 input adapter below is
# resolved against that file.  Building only zImage leaves it absent, and modpost
# then reports every core symbol the adapter uses -- __platform_driver_register,
# devm_kmalloc, memset, __aeabi_unwind_cpp_pr0 -- as "undefined!".
kernel_make -j"$JOBS" zImage modules

# Kbuild runs modpost in two passes and the first one writes vmlinux.symvers: the
# vmlinux exports alone, which is exactly what an external module needs.  If the
# second pass produced nothing because this tree has no modules of its own, that
# first-pass output is still the right symbol table to link against.
if [[ ! -s "$KERNEL_OUT/Module.symvers" && -s "$KERNEL_OUT/vmlinux.symvers" ]]; then
    cp "$KERNEL_OUT/vmlinux.symvers" "$KERNEL_OUT/Module.symvers"
fi
[[ -s "$KERNEL_OUT/Module.symvers" ]] || \
    die "the kernel build produced no Module.symvers; an out-of-tree module cannot be resolved against it"

# ── The one mistake this layer exists to prevent ──────────────────────────────
#
# The other half of this repository builds an aarch64 kernel for the RK3326, the
# two boot chains now share an SD card, and an MT6592 is ARMv7.  The MVII LK
# refuses an arm64 payload at the last moment by reading the arm64 boot magic at
# offset 0x38 -- see sd_kernel_is_armv7() in mvii_lk_main.c.  Run that same test
# here, on the build machine, where "no" is a build failure rather than a board
# that silently fell back to the eMMC.
blob_le32() { od -An -t x4 -j "$1" -N 4 "$2" | tr -d ' \n'; }

verify_arm_elf() {
    local file="$1" what="$2" header
    header="$(readelf -h "$file")" || die "could not read the ELF header of $what"
    grep -q 'Class:.*ELF32' <<<"$header" || die "$what is not a 32-bit ELF object"
    grep -q 'Machine:.*ARM' <<<"$header" || die "$what is not an ARM ELF object"
}

# The LK's byte tests, on the raw binary the LK will actually read.
verify_armv7_kernel() {
    local file="$1" what="$2" size
    size="$(stat -c %s "$file")"
    (( size >= 64 )) || die "$what is too short to be a kernel"
    [[ "$(blob_le32 0x38 "$file")" != 644d5241 ]] || \
        die "$what carries the arm64 boot magic at 0x38; this SoC is ARMv7"
    [[ "$(blob_le32 0x24 "$file")" == 016f2818 ]] || \
        die "$what carries no zImage magic at 0x24"
}

# The LK's own load windows: kernel 24 MiB at 0x80008000, device tree 256 KiB at
# 0x83000000, initramfs 96 MiB at 0x84000000.  A payload that does not fit is
# rejected by sd_read_into() at boot, so reject it here instead.
fits_in() {
    local file="$1" limit="$2" what="$3" size
    size="$(stat -c %s "$file")"
    (( size <= limit )) || \
        die "$what is $size bytes and the LK load window is $limit bytes"
}

ZIMAGE="$KERNEL_OUT/arch/arm/boot/zImage"
[[ -s "$ZIMAGE" ]] || die "zImage was not produced"
verify_arm_elf "$KERNEL_OUT/vmlinux" "the kernel"
verify_armv7_kernel "$ZIMAGE" "the zImage"
fits_in "$ZIMAGE" $((0x01800000)) "the zImage"
log "Verified a 32-bit ARMv7 zImage: $(stat -c %s "$ZIMAGE") bytes"

log "Building the out-of-tree J36 modules: the panel, the AFE, the USB PHY, the backlight, the framebuffer exporter and the radio"
mkdir -p "$MODULE_SRC"
rsync -a --delete "$ROOT/device/j36-ultra/linux/" "$MODULE_SRC/"
kernel_make M="$MODULE_SRC" -j"$JOBS" modules
KERNEL_RELEASE="$(kernel_make -s kernelrelease)"
for builtin in j36_mt6592_pmic j36_mt6592_input; do
    grep -Eq "(^|/)init/${builtin}\.ko$" "$KERNEL_OUT/modules.builtin" || die "$builtin was not built into the kernel"
done
# The panel module is not part of the initramfs and not part of a default boot; it
# is staged with the rest of the mtkdrm payload further down.  It is built here
# because it is in the same M= directory, and checked here because a missing .ko
# would otherwise surface as a load.order line that names a file that is not there.
PANEL_MODULE="$MODULE_SRC/j36_jd9365_panel.ko"
[[ -s "$PANEL_MODULE" ]] || die "panel module was not produced"
verify_arm_elf "$PANEL_MODULE" "the panel module"
# Likewise the AFE adapter: staged with the audio payload, never in the initramfs.
# It is the one out-of-tree module that links against symbols the kernel only
# exports when the ALSA core is configured, so a missing .ko here usually means
# the sound section above lost SND rather than that this file failed to compile.
AUDIO_MODULE="$MODULE_SRC/j36_mt6592_audio.ko"
[[ -s "$AUDIO_MODULE" ]] || die "audio module was not produced"
verify_arm_elf "$AUDIO_MODULE" "the audio module"
# And the USB PHY, staged with the usb payload.  It loads before musb_hdrc,
# because it is the only hook that runs before musb touches 0x11200000 -- and an
# APB read of that window while PERI still gates it hangs the bus rather than
# faulting.  A missing .ko here would put musb_hdrc first in load.order, so check
# it at build time.  usbcore now sorts ahead of both (the PHY calls
# usb_for_each_dev to tell a charger from a device), which changes nothing: the
# window belongs to musb and usbcore does not touch it.
USB_PHY_MODULE="$MODULE_SRC/j36_mt6592_usb_phy.ko"
[[ -s "$USB_PHY_MODULE" ]] || die "USB PHY module was not produced"
verify_arm_elf "$USB_PHY_MODULE" "the USB PHY module"
# And the backlight, which rides along in the same power payload.  It is the only
# module here that the user can see working without reading a log: it is what puts
# /sys/class/backlight/j36-backlight on the board, and therefore what the
# dashboard's Display page writes to.  Worth failing the build over for the same
# reason as the PMIC -- a missing .ko is a load.order line naming a file that is
# not there, discovered as a brightness slider that does nothing.
BACKLIGHT_MODULE="$MODULE_SRC/j36_mt6592_backlight.ko"
[[ -s "$BACKLIGHT_MODULE" ]] || die "backlight module was not produced"
verify_arm_elf "$BACKLIGHT_MODULE" "the backlight module"
# And the dma-buf exporter over the LK's framebuffer carveout, staged with the
# mtkdrm payload.  It is the only module here that imports a symbol namespace --
# dma_buf_export and friends are EXPORT_SYMBOL_NS_GPL into DMA_BUF -- so if this
# line ever fires, look above it for a modpost "uses symbol ... but does not
# import it" rather than for a compile error.  A missing .ko is discovered on the
# board as `eglprobe -z' saying /dev/j36fb does not exist, which reads like the
# device tree is wrong when it is not.
FBMEM_MODULE="$MODULE_SRC/j36_fbmem.ko"
[[ -s "$FBMEM_MODULE" ]] || die "framebuffer dma-buf module was not produced"
verify_arm_elf "$FBMEM_MODULE" "the framebuffer dma-buf module"
# And the radio, staged as its own wifi payload.  It is the only module here built
# from more than one translation unit -- main, consys, wmt, hif, cmd, net -- and
# the only one that links against another of these modules rather than against
# the kernel alone: the PMIC exports the two wrapper accessors it needs, because
# the WACS2 bridge has one owner.  Both facts are why a missing .ko is worth
# failing over and not worth guessing about.  If this line ever fires, read the
# modpost output above it: an undefined j36_pmic_pwrap_* is the PMIC having been
# dropped from this same M= directory, not the radio failing to compile.
WIFI_MODULE="$MODULE_SRC/j36_mt6592_wifi.ko"
[[ -s "$WIFI_MODULE" ]] || die "Wi-Fi module was not produced"
verify_arm_elf "$WIFI_MODULE" "the Wi-Fi module"
fits_in "$DTB_OUT/mt6592-j36-ultra.dtb" $((0x00040000)) "the device tree"

cp "$ZIMAGE" "$ARTIFACTS/zImage"
cp "$DTB_OUT/mt6592-j36-ultra.dtb" "$ARTIFACTS/"
cp "$CONFIG" "$ARTIFACTS/kernel.config"
cat "$ZIMAGE" "$ARTIFACTS/mt6592-j36-ultra.dtb" > "$ARTIFACTS/zImage-j36-ultra"
if [[ "${1:-}" != --kernel-only ]]; then
    "$ROOT/device/j36-ultra/build-usb.sh" "$WORK" "$ARTIFACTS" "${1:-}"
fi
