# Alcatel 9006W / Qualcomm adaptation

This directory adds a separate Qualcomm device build and installation path to
Diamond. It includes the complete requested Android device tree, driver selection
configuration for an exact vendor kernel, a stock-header-aware boot packer,
a diagnostic Linux initramfs, and tools to turn observed partition geometry into
Firehose XML. It never runs the J36 MT6592 driver build or adds MTK payload headers.

## What the supplied tree establishes

The source snapshot is pinned to
[`pixi7-lineage/android_device_alcatel_9006W`, commit `39d036f2db2686803bc8a8aaa5ab842ece0e8514`](https://github.com/pixi7-lineage/android_device_alcatel_9006W/tree/39d036f2db2686803bc8a8aaa5ab842ece0e8514).
`SOURCE-MANIFEST.json` records SHA-256 hashes for every imported file.

| Source | Declared configuration |
| --- | --- |
| `upstream/board/qcom-platform.mk` | MSM8916, ARM64, Cortex-A53; ARM32 secondary userspace |
| `upstream/board/kernel.mk` | External `kernel/alcatel/msm8916`; `cyanogenmod_9006W_defconfig`; uncompressed kernel; separate DT, dtbTool v2 |
| `upstream/board/kernel.mk` | Base `0x80000000`; ramdisk offset `0x01000000`; tags offset `0x100`; 2,048-byte pages |
| `upstream/rootdir/etc/fstab.qcom` | By-name partitions, ext4 system/data/cache/persist, eMMC boot/recovery |
| `upstream/board/qcom-wlan.mk` | qcwcn/WCNSS Android WLAN integration |

These are **source declarations, not verified measurements of a 9006W**. The
README still describes an Idol 3/MSM8939. Vendor init still selects 6045 variants,
and the partition/display/calibration data may also come from that donor. Even
the ARM64 choice must be checked against the actual kernel. Android userspace ABI
alone does not establish kernel architecture; record `adb shell uname -m` and
inspect the stock boot kernel.

`profile.json` preserves that distinction. Its legacy partition sizes are never
used as flash offsets or default capacities. A candidate signed programmer is
included at `firehose/prog_firehose.mbn`; its certificate/HWID evidence and full
signature verification are documented in that directory. The user's subsequent
9006W trace completed Sahara and received a Firehose configure ACK for target
8916/eMMC. The subsequently supplied primary/backup GPT and full stock boot
backup now pass binary hash, CRC, and geometry checks. The actual stock kernel
is ARM32 Linux 3.10.49 with separate QCDT v3; the donor ARM64 declaration above
does not override that evidence. See [r5 bring-up notes](BRINGUP.md).
Kernel source, board DTBs,
and complete Android proprietary HALs are not bundled. The imported touchscreen
and WLAN data remain reference files; they are not automatically installed onto
a potentially different board.

## Quick start: capture the stock kernel, then build

The plain `make alcatel-9006w -j16` target now discovers this board's input
directory. It reuses the device's actual stock kernel and device-tree payload,
then builds the diagnostic ramdisk. It does not require a vendor kernel checkout
or a C cross compiler for this path. Go 1.23+ cross-builds the small static target
helper without external module downloads. Run these steps from the repository root:

```sh
make tools-qualcomm
build/package/tools/qdl list

# Substitute the exact current ID printed by qdl list.
make alcatel-prepare ALCATEL_DEVICE=CURRENT_USB_ID \
  ALCATEL_CAPTURE_ARGS='--debug --read-mode direct'

# Prepare BusyBox for the inspected stock kernel architecture.
make alcatel-busybox
make alcatel-pixi7 -j16
```

`alcatel-pixi7` is an alias for `alcatel-9006w`. The explicit BusyBox preparation
step verifies the pinned official static ARMv7l download and records its
provenance. It does not execute the downloaded ARM binary on the host. For an
ARM64 stock kernel, supply a compatible local static binary with
`python3 device/alcatel-9006w/prepare-busybox.py --source /path/static-busybox`;
that local-input option is also available for ARM32. The normal image build does
not initiate a network download.

If you already have a validated capture and BusyBox, keep them and run only
`make alcatel-pixi7 -j16`. Repeating `alcatel-prepare` deliberately refuses to
overwrite the existing backup. The r5 make target includes USB console startup
and `/sbin/mixos-target` in the regenerated ramdisk. Direct `build.py` callers
can add `--with-target-tools` or supply `--target-helper /path/mixos-target`.
Use `GO=/path/to/go` with make or `--go /path/to/go` with the Python builder.

`alcatel-prepare` uploads the programmer into RAM and reads the actual primary
GPT, backup GPT, and boot partition. It issues no storage writes. It stores
`stock-boot.img`, `capture.json`, and both GPT backups under
`firmware/alcatel-9006w/`. The capture validates GPT CRCs and matching geometry,
then records hashes of the captured files. Keep that directory as your device
backup. USB IDs can change after reconnecting; an empty USB serial is acceptable
when the explicit bus/address/interface selector is used.

The bundled programmer was observed to send read data without an initial XML
ACK. Use `--read-mode direct` for that behavior; the helper forwards it to every
read, preserves the exact requested bytes, and still requires a terminal ACK.
For an already-running Firehose session, add `--firehose` to the capture
arguments. For a fresh entry with `adb reboot edl`, omit `--firehose` so the
programmer is uploaded first. Other programmers that send the opening ACK use
the default `--read-mode standard`. See [the current retry instructions](../../FOLLOW_UP.md).

The build validates the capture again, checks the stock boot hash, and uses the
measured boot partition capacity. It never treats an image's byte length or the
imported Android tree's donor partition sizes as measured capacity. It infers
ARM32 versus ARM64 from the stock kernel and rejects a BusyBox of the other
architecture. The output is `build/package/alcatel-9006w/boot.img` and its JSON
report. A completed host build does not establish bootloader acceptance or
working display/input drivers.

The default input directory is deliberately limited to this board. Alternate
locations and explicit inputs are supported:

```sh
make alcatel-9006w ALCATEL_INPUT_DIR=/path/to/9006w-capture -j16
make alcatel-9006w ALCATEL_ARGS='--stock-boot /path/stock-boot.img --busybox /path/static-busybox --partition-size VERIFIED_BYTES'
```

`ALCATEL_INPUT_DIR`, `ALCATEL_CAPTURE`, `ALCATEL_STOCK_BOOT`,
`ALCATEL_BUSYBOX`, `ALCATEL_RAMDISK`, `ALCATEL_KERNEL_SOURCE`,
`ALCATEL_KERNEL_IMAGE`, `ALCATEL_DT_IMAGE`, `ALCATEL_TARGET_HELPER`, and `ALCATEL_PARTITION_SIZE`
are equivalent environment defaults for their matching options. An explicit
option overrides its corresponding environment value. Use either a prebuilt
`--ramdisk` or `--busybox`; the latter rebuilds the runtime on every invocation
so changes to BusyBox or `runtime/init` are included. Existing staged ramdisks
are accepted only when selected explicitly with `--ramdisk`, because they have
no reliable binding to the currently captured kernel architecture.

If no capture/stock kernel or runtime is available, the target reports the
missing inputs and preparation command, then exits unsuccessfully without
creating a boot image. The Android device-tree snapshot alone is insufficient
to produce a device kernel.

## Driver and runtime integration

`build.py` either preserves the captured stock kernel or builds a caller-supplied
vendor kernel with its exact device defconfig. Source builds merge
`linux/mixos.config`, `linux/msm8916-drivers.config` and
`linux/msm8916-modem.config`, then verify every required symbol after
`olddefconfig`. They include the downstream storage, USB, power, display/GPU,
WLAN/audio and internal-modem interfaces described in [TELEPHONY.md](TELEPHONY.md).
All 66 requested symbols were validated against the actual pinned kernel's
Kconfig; `linux/KCONFIG-VALIDATION.json` records that evidence. The actual board
device tree and vendor touchscreen selections remain authoritative.

`driver-config-report.json` records resolved driver symbols for a source build.
For stock/prebuilt images, a bounded IKCONFIG extractor now records the actual
embedded configuration when present, staged as `observed-kernel.config`.
`configuration_available` means values are observed; `configuration_validated`
retains its narrower meaning that the source build satisfies the requested
fragments. Observing the stock configuration never claims fragments were
applied. Images without IKCONFIG still report unknown selections. Freshly installed modules
from a source build are included in its BusyBox ramdisk; modules from an older
build are not reused. Stock-kernel packaging retains compiled drivers without
claiming to inject new ones. A compatible radio userspace stack and matching
firmware are still needed for calls, SMS and mobile data. No J36 GPIO, PMIC,
MMC, display, or flash addresses are transplanted.

The separate `runtime/init` mounts virtual kernel filesystems, creates a RAM-backed
`/dev` when devtmpfs is absent, runs `mdev`, logs block/framebuffer/input information,
and configures the stock Android gadget's ACM tty for a USB shell. It preserves
the exported USB vendor/product IDs and does not select modem or mass-storage
functions. Boot logs are under `/run/diagnostics`; `/sbin/mixos-target status`
reads a fixed set of procfs/sysfs attributes. Internal storage
is not mounted automatically. `mixos.modules=module1,module2` can explicitly load
matching kernel modules; `mixos.root=/dev/...`, `UUID=...`, or `PARTUUID=...` can
select a prepared root filesystem, initially mounted read-only, then handed to
its `/sbin/init`. UUID support depends on the supplied BusyBox build.

This is an executable board bring-up path. Diamond's J36 dashboard, gamepad,
graphics acceleration, audio policy, storage service, and power management have
not been claimed to work on the Alcatel. That requires the actual board drivers
and physical validation.

The earlier UART-only diagnostic shell was insufficient for the actual stock
configuration: `CONFIG_SERIAL_MSM_HSL`, `CONFIG_VT`, and `CONFIG_DEVTMPFS` are
disabled, while `CONFIG_USB_G_ANDROID` and `CONFIG_USB_F_ACM` are built in.
The r5 runtime addresses that mismatch. Its USB enumeration, shell, and explicit
EDL restart still require a hardware boot test; they do not establish bootloader
acceptance of a modified ramdisk. See [BRINGUP.md](BRINGUP.md) before testing.

## 1. Capture identity and measured partition geometry

With Android or a suitable recovery exposing ADB:

```sh
python3 device/alcatel-9006w/probe-device.py \
  --serial YOUR_ADB_SERIAL --output build/alcatel-device.json
```

The probe uses `getprop`, `uname`, by-name symlinks, and `/sys/class/block`. It
does not run `adb root`, `su`, or any device write. If sysfs or by-name access is
unavailable, it records that limitation instead of inventing a partition map.
Use the exact matching OEM XML or a recovery that can read those paths.

The JSON's `start_sector_512` and `num_sectors_512` use Linux's 512-byte sysfs
units. Logical sector size is recorded separately; the XML generator converts
the units correctly. It supports eMMC USER (`mmcblk0`) and refuses to infer UFS
LUNs or eMMC boot hardware partitions.

## 2. Preserve the actual device kernel and boot layout

Keep a verified stock boot backup from this exact device. Inspect and optionally
extract it without writing to hardware:

```sh
python3 device/alcatel-9006w/create-boot-image.py \
  --stock-boot /path/stock-boot.img --inspect

python3 device/alcatel-9006w/create-boot-image.py \
  --stock-boot /path/stock-boot.img \
  --extract build/stage/alcatel-9006w/stock
```

Extraction produces `zImage`/`zImage-dtb` for ARM32 or `Image`/`Image-dtb` for
ARM64, the original ramdisk, an inspected header report, and `dt.img` when the
stock image contains a separate QCDT. Reusing those exact kernel/DT components
lets the diagnostic ramdisk use the device's real Linux drivers before a vendor
kernel build is available.

The packer recognizes ARM zImage and uncompressed ARM64 Image payloads, requires
the replacement to match the stock architecture, preserves actual load
addresses/page size/board name, checks component bounds and partition capacity,
and rebuilds the legacy SHA-1 image identifier. For separate DT layouts it
validates QCDT v1/v2/v3 tables. For stock v0 appended layouts it accepts an already
joined kernel or an explicit matching raw DTB. Modern header v1+ images, MTK
wrappers, and unsupported second stages are rejected. For ARM64, the declared
kernel memory footprint is included in load-range overlap checks; ARM32
decompression memory needs remain a vendor-kernel compatibility requirement.

Modified images do not retain a valid OEM authentication signature. The device's
existing bootloader must permit booting the resulting image. SHA-1 here is an
image identifier, not secure-boot authentication.

## 3. Build a diagnostic ramdisk

Supply a statically linked BusyBox matching the **actual kernel architecture**:

```sh
python3 device/alcatel-9006w/build-initramfs.py \
  --busybox /path/static-arm-busybox --arch arm \
  --output build/stage/alcatel-9006w/initramfs.cpio.gz
```

Use `--arch arm64` with an ARM64 build where appropriate. ELF architecture and
the absence of a dynamic interpreter are checked. Optional `--modules` accepts
the contents of a matching `lib/modules` directory; optional `--firmware` accepts
verified firmware files. Neither option selects the unverified donor blobs by
default. The archive uses deterministic gzip/newc metadata.

## 4. Build the kernel when its source is available

On a Linux builder with the compiler supported by that vendor kernel:

```sh
bash build-alcatel-9006w.sh \
  --kernel-source /path/exact-device-kernel --arch arm \
  --defconfig YOUR_WORKING_DEVICE_DEFCONFIG \
  --cross-compile /path/toolchain/bin/arm-eabi- \
  --kernel-only
```

Select `--arch arm64` and a corresponding AArch64 compiler only if verified.
The imported Android tree declares `cyanogenmod_9006W_defconfig`, but the related
[`pixi7-lineage/android_kernel_alcatel_msm8916` source at
`9f357467cef16b34bae36692f20cc6d51d555a67`](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/tree/9f357467cef16b34bae36692f20cc6d51d555a67)
actually contains `arch/arm/configs/lineage_9006w_defconfig` with
`CONFIG_ARM=y` and `CONFIG_ARCH_MSM8916=y`. The builder discovers that target
when the checkout is placed at `kernel/alcatel/msm8916` or selected using
`--kernel-source`. It considers only the known 9006W config names and requires
explicit selection if they are ambiguous; it never selects the ARM64 Idol 3
defconfig as a fallback. This source has not been compiled or boot-tested as
part of this adaptation. Verify its board support before replacing a working
stock kernel. A source checkout may be obtained separately:

```sh
git clone --branch cm-13.0 --depth 1 \
  https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916.git \
  kernel/alcatel/msm8916
git -C kernel/alcatel/msm8916 rev-parse HEAD
bash build-alcatel-9006w.sh \
  --kernel-source kernel/alcatel/msm8916 \
  --arch arm --defconfig lineage_9006w_defconfig \
  --cross-compile /path/to/supported/toolchain/bin/arm-eabi- \
  --kernel-only
```

The revision inspected above is recorded so later source changes can be checked.
`--kernel-target zImage-dtb` or `Image-dtb` selects a vendor combined-image target;
`--dtb-target EXACT_BOARD.dtb` adds a known make target. Do not build a donor
board's DTB under the 9006W name. A separate QCDT must be built using the vendor's
matching dtbTool/board-ID workflow; this repository does not guess its selection
IDs. Modules and the resolved kernel config are staged alongside the kernel.

The kernel builder does not download an arbitrary kernel or install packages.
It calls the selected compiler and `make`, and fails if mandatory runtime config
cannot be satisfied. A vendor kernel that lacks `olddefconfig` needs its own
Kconfig tooling adaptation before this workflow can run.

## 5. Package using actual stock geometry

For an ARM32 stock kernel with an appended DTB, for example:

```sh
bash build-alcatel-9006w.sh \
  --kernel-image build/stage/alcatel-9006w/stock/zImage-dtb \
  --stock-boot /path/stock-boot.img \
  --ramdisk build/stage/alcatel-9006w/initramfs.cpio.gz \
  --partition-size VERIFIED_BOOT_PARTITION_BYTES
```

For a separate-DT stock image, add
`--dt-image build/stage/alcatel-9006w/stock/dt.img`. For a new kernel without an
appended DTB on an appended-layout board, supply the exact `.dtb` with
`--dt-image`. The default command line is preserved from stock; `--cmdline`
replaces it explicitly. The diagnostic ramdisk needs the boot path to execute
`/init` (normally `rdinit=/init`). If stock command-line policy prevents that,
provide a corrected complete line based on the actual stock configuration.

The output is `build/package/alcatel-9006w/boot.img` plus a JSON build report.
The root `make alcatel-9006w ALCATEL_ARGS='...'` target invokes the same builder.
Generated outputs can be rebuilt in place and are replaced atomically. Packaging
rejects output or metadata paths that alias supplied stock, kernel, ramdisk,
DT, probe, or image inputs, including symlinks and hardlinks. Stock extraction
requires an empty destination directory.

## 6. Generate and validate the Firehose program

Place the desired images below the XML's directory. The helper supports explicit
`boot`, `system`, and `recovery` mappings and writes only the image's sector
extent, within the observed partition:

```sh
python3 device/alcatel-9006w/generate-rawprogram.py \
  --probe build/alcatel-device.json --expected-serial YOUR_ADB_SERIAL \
  --image boot=build/package/alcatel-9006w/boot.img \
  --output build/package/alcatel-9006w/rawprogram.xml
```

It checks serial identity against the snapshot, unique labels, integer geometry,
disk bounds, alignment, overlapping selected partitions, regular image files,
and image capacity. It records hashes and observation provenance next to the
XML. It never supplies donor partition offsets. Expand sparse images using
`simg2img` before this helper; the Go qdl backend separately supports OEM sparse
rawprogram XML. Never use the J36 `mixos-apps.img` as an Alcatel system image.

Build and detect Qualcomm EDL using the Go host tools:

```sh
make tools-qualcomm
build/package/tools/mvii-flash -backend qdl -list
build/package/tools/mvii-flash -backend qdl \
  -programmer /path/accepted-OEM-programmer.mbn \
  -rawprogram build/package/alcatel-9006w/rawprogram.xml \
  -storage emmc -dry-run
```

After inspecting that plan and selecting the same device, removing `-dry-run`
and adding `-yes` starts the requested write. `-device usb:BUS:ADDR:IFACE` or the
USB `-serial` selector distinguishes multiple EDL devices; an EDL USB serial is
not necessarily the Android ADB serial. BootROM's `05c6:9008` USB identity alone
does not prove the model, partition map, or programmer compatibility.

The Go qdl reader can back up a range with the same compatible programmer:

```sh
build/package/tools/qdl read -programmer /path/accepted-OEM-programmer.mbn \
  -start-sector ACTUAL_START -num-sectors ACTUAL_COUNT \
  -sector-size 512 -physical-partition 0 -output boot-backup.img
```

Use the actual logical sector size and converted values from the probe/OEM map.
The bundled programmer candidate and its validation evidence are under
`device/alcatel-9006w/firehose/`. Confirm that the actual unit accepts it before
relying on it for capture or flashing; public matching identifiers and a valid
signature do not establish on-device acceptance. None of these tools bypasses
secure boot or OEM programmer authentication.

## Validation performed

```sh
python3 -m unittest discover -s device/alcatel-9006w/tests -v
bash -n build-alcatel-9006w.sh
sh -n device/alcatel-9006w/runtime/init
```

The tests cover legacy header layout and digest, ARM/ARM64 matching, appended
DTB/QCDT bounds, load-range overlap, partition limits, unit conversion, geometry
identity/overlap failures, static executable checks, and newc encoding. Build
regressions also cover stock-kernel/QCDT discovery, ARM32/ARM64 BusyBox mismatch,
rebuilding after BusyBox changes, explicit selection of staged ramdisks, missing
input diagnostics, candidate ambiguity, and outer `make -jN` propagation. They are
host-side protocol/format tests. An actual vendor kernel build and on-device
boot, screen, input, charging, radio and storage operation remain untested.

Format reference: [Qualcomm LK boot image header](https://android.googlesource.com/kernel/lk/+/qcom-dima-8x74-fixes/app/aboot/bootimg.h).

