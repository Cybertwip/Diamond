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
sysfs attributes. It reports the kernel, device tree, legacy SoC identity, Android USB gadget,
USB controllers and serial nodes, framebuffer registry, input devices and their
capability bitmaps, backlights, power supplies, and RTCs. Missing attributes are
reported individually and do not stop the remaining inventory. Each attribute
is limited to 64 KiB, and class enumeration and reported results are bounded. Output quotes control
characters so a device name cannot inject terminal commands.

The status command does not open device nodes, mount filesystems, access block
devices, set brightness, bind drivers, or change the USB gadget. Opening an MDSS
framebuffer can itself unblank the display, and opening an input device can
resume it, so this read-only inventory uses no framebuffer/evdev ioctls. Its
sysfs output does **not** establish missing framebuffer color bitfields or
touch axis ranges; those require a separate explicitly requested hardware probe.

The packaged `mixos-status` alias adds the saved eMMC kernel console after that
current-status snapshot:

```sh
mixos-status
```

It reads `/etc/diamond-bootlog.json`, generated from the validated original GPT,
and requires one internal MMC partition whose BOOT name, index, start and size
match. The old stock kernel need not export `PARTUUID`: the helper reads only
the bounded primary-GPT prefix, verifies its captured hash and GPT checksums,
then checks the BOOT UUID before opening the partition. Device nodes are opened
read-only with their major/minor identity checked. The only partition ranges
read are the legacy boot header and the fixed final 2 MiB console area; header
and cursor stability are checked again afterward. It does not mount, write,
erase, reboot, or accept a device path or raw-offset option.

The decoder implements upstream pstore/zone's 12-byte ARM32 console header,
validates signed lengths and ring cursors, restores wrapped byte order, and
escapes terminal controls. A saved `DIAMOND_BOOTLOG_ACTIVE` marker is compared
with the unique `diamond.bootlog_id` in the installed boot header. A recovery
image without that ID reports the saved marker as unbound to the installed
image. Even matching IDs do not identify a particular boot attempt. This
upstream format has no checksum: valid structure cannot exclude torn or stale
payload bytes, and an absent console does not prove that Linux never ran.

`mixos-status --help` performs no reads. Existing `mixos-target status` and
`mixos-target edl` behavior is unchanged.

To request a return to EDL, invoke this separate command **on the tablet**:

```sh
mixos-target edl
```

`mixos-target reboot-edl` remains an accepted alias. Both commands require real
and effective UID 0 and an ARM32 Linux build. The identity guard accepts an exact
`qcom,msm8916` compatible token from `/sys/firmware/devicetree/base/compatible`
or `/proc/device-tree/compatible`. When the running kernel does not export its
device tree, the legacy fallback requires **both** of the following:

| Live evidence | Required value |
| --- | --- |
| SoC ID from `/sys/devices/soc0/soc_id` or `/sys/bus/soc/devices/soc0/soc_id` | Decimal `206` |
| `Hardware` field in `/proc/cpuinfo` | Exact `Qualcomm Technologies, Inc MSM8916` |

The user has now read both of these values on the running tablet: `/sys/devices/soc0/soc_id`
returned `206`, and `/proc/cpuinfo` reported the exact hardware string above.
Those observations validate the fallback's identity inputs on this device;
the updated helper and its EDL roundtrip still need to be run there.

Readable conflicting device-tree or SoC identity is rejected. Generic `Qualcomm`,
`Snapdragon`, or ARMv7 strings alone do not satisfy the fallback. These interfaces
identify the SoC; they do not attest the exact tablet model or prove that a
restart will reach EDL. There is no override flag and no automatic restart.

Kernel support is checked separately from SoC identity. Mainline kernels must
expose `/sys/kernel/diamond_edl/ready` with the exact value
`msm8916-scm-edl-v1`. The board's kernel port creates that read-only attribute
only after its EDL restart handler has registered and its SCM dependency is
available. A missing, unreadable, or unexpected readiness value prevents the
restart request. `status` reports this check without performing a restart.

The specifically inspected vendor kernel `3.10.49-gae251e7`, as reported by
`/proc/sys/kernel/osrelease`, remains supported without the new attribute.
Other kernel releases, including other `3.10.49` builds, require the readiness
interface. This preserves the existing stock diagnostic command while avoiding
an ordinary reboot on an unmodified mainline kernel that ignores `edl`.
Readiness establishes the registered software path; it does not establish a
successful physical EDL roundtrip. A present but invalid readiness attribute
does not fall back to the stock-kernel exception.

The actual stock configuration has `CONFIG_PROC_DEVICETREE` and
`CONFIG_IKCONFIG_PROC` disabled. Its missing `/proc/device-tree` and
`/proc/config.gz` exports are therefore expected; the helper does not require
those exports when the legacy identity checks pass. An embedded configuration
extracted on the computer is source evidence, not a substitute for live identity.

After validation, the implementation calls Linux `sync`, then `reboot` with
its two magic values, `LINUX_REBOOT_CMD_RESTART2`, and the NUL-terminated argument
`edl`. It uses the kernel's normal restart path, with no BusyBox reboot command,
userspace register access, flash image programming, or partition-table changes.
A successful restart does not return. Returned errors are printed; the helper
never claims EDL entry from a successful return alone. Confirm subsequent EDL
enumeration using `qdl list` on the computer, since the USB bus address can change.

## Build and test

The module has no external dependencies and declares Go 1.23 as its minimum.
Cross-compilation and tests were performed with Go 1.25.5; Go 1.23 itself was
not tested. From this directory:

```sh
go test ./...
go vet ./...
mkdir -p ../../../build/package/arm/alcatel-pixi7
CGO_ENABLED=0 GOOS=linux GOARCH=arm GOARM=7 \
  go build -trimpath -buildvcs=false -ldflags='-s -w' \
  -o ../../../build/package/arm/alcatel-pixi7/mixos-target .
```

Package this executable as `/sbin/mixos-target` in the ARM32 initramfs. No host
runtime library is needed. This directory intentionally does not change the
board's build or init scripts; those call sites select when to package/run it.
Build constraints provide a syscall-free unsupported implementation on other
operating systems and architectures, including ARM64 and desktop Linux/macOS.
Tests inject the restart function; they never invoke the real restart syscall.

## Update a running r6 shell without flashing

The r6 image contains the older helper, whose EDL guard required an exported
device tree. Cross-build the updated helper with the command above. From the
Diamond repository root, validate and transfer it using the existing Python
environment with PySerial:

```sh
python3 device/alcatel-9006w/install-target-helper.py \
  --helper build/package/arm/alcatel-pixi7/mixos-target --dry-run
```

Close Miniterm or any other program holding the tablet's serial port, then run:

```sh
python3 device/alcatel-9006w/install-target-helper.py \
  --port /dev/cu.usbmodem14301 \
  --helper build/package/arm/alcatel-pixi7/mixos-target
```

Use the actual serial port if its name has changed. Dry-run validates the local
static ARM32 ELF and reports its size, SHA-256, and transfer frame count without
importing PySerial or opening USB. Installation requires the working r6 shell
and its BusyBox `base64`, `sha256sum`, and shell `read` support.

The installer checks that `/run` is tmpfs, creates a fresh exclusive
`/run/mixos-helper-<nonce>/mixos-target` destination, and verifies the transferred
bytes. It prints that exact path and a separate `edl` command. Reopen the
serial terminal and use the printed full path; the old `/sbin/mixos-target`
continues to refer to the helper from the boot image. The new binary accepts
`edl` and `reboot-edl` identically. Transfer does not reboot the tablet or replace
its boot image. The RAM copy disappears on restart; rebuilding the boot image
with the updated source packages the new helper for subsequent boots.

## Source evidence and limitations

The user's inspected stock kernel is ARM32 `3.10.49-gae251e7`, with
`CONFIG_MSM_DLOAD_MODE=y` and `CONFIG_POWER_RESET_MSM=y`. Its binary contains
the `edl` command and emergency-download messages. The inspected device tree
does **not** declare a `qcom,msm-imem-emergency_download_mode` region. It contains
the restart-reason region and a second restart-controller resource at
`0x0193d100`, corresponding to the related driver's TCSR boot-mode fallback.
Do not infer an emergency-download IMEM address from other Qualcomm boards.

The user's r6 serial transcript demonstrates an interactive USB shell, successful
`uname -a`, and execution of `/sbin/mixos-target status` on that kernel. The live
command line names the HX8279A panel and the input registry contains `goodix-ts`
at `event5`. This verifies shell and helper execution plus driver registration;
it does not verify rendered UI, touch coordinates, or any phone service.
The r7 helper's EDL roundtrip has not yet been demonstrated on the tablet.

The related kernel source at
[`9f357467cef16b34bae36692f20cc6d51d555a67`](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/tree/9f357467cef16b34bae36692f20cc6d51d555a67)
provides the documented behavior:

- [`include/uapi/linux/reboot.h`](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/include/uapi/linux/reboot.h) defines the Linux reboot magic values and `RESTART2` command.
- [`drivers/power/reset/msm-poweroff.c`](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/drivers/power/reset/msm-poweroff.c) recognizes `edl` in the restart path and prepares emergency download mode.
- [`drivers/soc/qcom/socinfo.c`](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/drivers/soc/qcom/socinfo.c) maps ID `206` to MSM8916, constructs the CPU hardware string, and supplies the SoC attributes.
- [`drivers/base/soc.c`](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/drivers/base/soc.c) registers `soc0` on the SoC bus; [`arch/arm/kernel/setup.c`](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/arch/arm/kernel/setup.c) prints the hardware callback in `/proc/cpuinfo`.
- [`drivers/video/msm/mdss/mdss_fb.c`](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/drivers/video/msm/mdss/mdss_fb.c) explains why opening the framebuffer is excluded from read-only status.

That source is related to, and is not claimed to be the exact source of, the
supplied stock binary. Unit tests and cross-compilation do not establish a
successful EDL roundtrip on physical hardware.

The mainline port uses the vendor SCM emergency-download request (BOOT service,
command `0x10`, arguments `1, 0`) and a PMIC warm reset. It arms SCM at the final
restart stage because upstream `qcom_scm_shutdown()` clears download state
during device shutdown. It makes no guessed IMEM writes and does not substitute
the upstream crash-dump download-mode setting for emergency download. If an
explicit EDL request cannot be armed, its restart handler stops the reset chain;
it does not deliberately fall back to a normal reboot. The mainline hardware
roundtrip still requires validation on this tablet.

SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later. This helper is new project
code using the documented Linux ABI; it contains no copied kernel driver code.
