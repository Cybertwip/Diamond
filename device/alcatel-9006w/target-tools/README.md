# Alcatel target helper

`mixos-target` is a small static **ARM32 Linux** binary for the 9006W initramfs.
It is run inside the tablet's diagnostic shell. The computer continues to use
`qdl` for its separate USB EDL connection.

## Commands

```sh
mixos-target --help
mixos-target status
```

No arguments print help. `status` reads only explicitly selected procfs and
sysfs attributes. It reports the kernel, device tree, legacy Android USB gadget,
USB controllers and serial nodes, framebuffer registry, input devices and their
capability bitmaps, backlights, power supplies, and RTCs. Missing attributes are
reported individually and do not stop the remaining inventory. Each attribute
is limited to 64 KiB and each class listing to 64 entries. Output quotes control
characters so a device name cannot inject terminal commands.

The status command does not open device nodes, mount filesystems, access block
devices, set brightness, bind drivers, or change the USB gadget. Opening an MDSS
framebuffer can itself unblank the display, and opening an input device can
resume it, so this read-only inventory uses no framebuffer/evdev ioctls. Its
sysfs output does **not** establish missing framebuffer color bitfields or
touch axis ranges; those require a separate explicitly requested hardware probe.

To return to EDL, invoke this separate command **on the tablet**:

```sh
mixos-target reboot-edl
```

This command requires real and effective UID 0, an ARM32 Linux build, and an
exact `qcom,msm8916` compatible token in the live device tree. This compatibility
guard establishes the SoC family, not an exact model or a successful hardware
test. It accepts the device tree exposed at either
`/sys/firmware/devicetree/base` or `/proc/device-tree`; the supplied stock tree's
model is `Qualcomm Technologies, Inc. MSM 8916 MTP`, so an Alcatel marketing
name is not required. There is no override flag and no automatic restart.

The implementation calls Linux `reboot` with its two magic values,
`LINUX_REBOOT_CMD_RESTART2`, and the NUL-terminated argument `edl`. It does not
invoke BusyBox `reboot`, reset registers, or write device partitions. A successful
restart does not return. Returned errors are printed; the helper never claims
EDL entry from a successful return alone. Confirm subsequent EDL enumeration
using `qdl list` on the computer, since the USB bus address can change.

## Build and test

The module has no external dependencies and declares Go 1.23 as its minimum.
Cross-compilation and tests were performed with Go 1.25.5; Go 1.23 itself was
not tested. From this directory:

```sh
go test ./...
go vet ./...
mkdir -p ../../../build/package/alcatel-9006w
CGO_ENABLED=0 GOOS=linux GOARCH=arm GOARM=7 \
  go build -trimpath -buildvcs=false -ldflags='-s -w' \
  -o ../../../build/package/alcatel-9006w/mixos-target .
```

Package this executable as `/sbin/mixos-target` in the ARM32 initramfs. No host
runtime library is needed. This directory intentionally does not change the
board's build or init scripts; those call sites select when to package/run it.
Build constraints provide a syscall-free unsupported implementation on other
operating systems and architectures, including ARM64 and desktop Linux/macOS.
Tests inject the restart function; they never invoke the real restart syscall.

## Source evidence and limitations

The user's inspected stock kernel is ARM32 `3.10.49-gae251e7`, with
`CONFIG_MSM_DLOAD_MODE=y` and `CONFIG_POWER_RESET_MSM=y`. Its binary contains
the `edl` command and emergency-download messages, and its device tree contains
the emergency-download region.

The related kernel source at
[`9f357467cef16b34bae36692f20cc6d51d555a67`](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/tree/9f357467cef16b34bae36692f20cc6d51d555a67)
provides the documented behavior:

- [`include/uapi/linux/reboot.h`](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/include/uapi/linux/reboot.h) defines the Linux reboot magic values and `RESTART2` command.
- [`drivers/power/reset/msm-poweroff.c`](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/drivers/power/reset/msm-poweroff.c) recognizes `edl` in the restart path and prepares emergency download mode.
- [`drivers/video/msm/mdss/mdss_fb.c`](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/drivers/video/msm/mdss/mdss_fb.c) explains why opening the framebuffer is excluded from read-only status.

That source is related to, and is not claimed to be the exact source of, the
supplied stock binary. Unit tests and cross-compilation do not establish a
successful EDL roundtrip on physical hardware.

SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later. This helper is new project
code using the documented Linux ABI; it contains no copied kernel driver code.
