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
used as flash offsets or default capacities. This adaptation does not include an
OEM Firehose programmer, kernel source, board DTBs, or complete Android
proprietary HALs. The imported touchscreen and WLAN data remain reference files;
they are not automatically installed onto a potentially different board.

## Driver and runtime integration

`build.py` builds a caller-supplied vendor kernel with its exact device defconfig.
`linux/mixos.config` requests initramfs, devtmpfs, ext4, eMMC block access, evdev,
and console support, then checks the resulting configuration after `olddefconfig`.
It preserves the vendor's Qualcomm display, PMIC, USB, input, audio, and WLAN
driver choices. `driver-config-report.json` records known driver symbols selected
by that build. No J36 GPIO, PMIC, MMC, display, or flash addresses are transplanted.

The separate `runtime/init` mounts virtual kernel filesystems, prints block,
framebuffer, and input information, and opens a console shell. Internal storage
is not mounted automatically. `mixos.modules=module1,module2` can explicitly load
matching kernel modules; `mixos.root=/dev/...`, `UUID=...`, or `PARTUUID=...` can
select a prepared root filesystem, initially mounted read-only, then handed to
its `/sbin/init`. UUID support depends on the supplied BusyBox build.

This is an executable board bring-up path. Diamond's J36 dashboard, gamepad,
graphics acceleration, audio policy, storage service, and power management have
not been claimed to work on the Alcatel. That requires the actual board drivers
and physical validation.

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
The source tree's unverified default defconfig is `cyanogenmod_9006W_defconfig`.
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
No supplied repository contains the required signed programmer. None of these
tools bypasses secure boot or OEM programmer authentication.

## Validation performed

```sh
python3 -m unittest discover -s device/alcatel-9006w/tests -v
bash -n build-alcatel-9006w.sh
sh -n device/alcatel-9006w/runtime/init
```

The tests cover legacy header layout and digest, ARM/ARM64 matching, appended
DTB/QCDT bounds, load-range overlap, partition limits, unit conversion, geometry
identity/overlap failures, static executable checks, and newc encoding. They are
host-side protocol/format tests. An actual vendor kernel build and on-device
boot, screen, input, charging, radio and storage operation remain untested.

Format reference: [Qualcomm LK boot image header](https://android.googlesource.com/kernel/lk/+/qcom-dima-8x74-fixes/app/aboot/bootimg.h).

