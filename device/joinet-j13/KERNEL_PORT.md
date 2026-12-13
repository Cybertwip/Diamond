# Joinet J13 ARMv7 development firmware

The identified J13 reports `gs702c`, ARMv7, VFPv4 and a 32-bit Android ABI.
Diamond reuses the Pixi 7 touch dashboard and packages the J13's own Linux
3.4.0+ kernel and driver modules from a local capture. The build rejects
`ARCHITECTURE=64`. The captured kernel uses a legacy board configuration
and has no appended DTB.

**Bootloader acceptance and recovery are unverified.** These commands run
offline after capture. The builder never installs the image or writes to
the tablet.

## Build from the tablet

Use an authorized Android ADB connection, Python 3.10+, Go and GNU Make.
The dashboard builder prepares its pinned Rust toolchain for ARMv7 musl.
The first build needs network access for uncached components. Run these
commands from the Diamond root.

```sh
./flash joinet-j13 kernel-info --capture-stock build/stage/joinet-j13/stock
make joinet-j13 ARCHITECTURE=32 -j2
```

Supply `--serial SERIAL` to select one tablet if needed. The read-only
capture requires a new directory. Reuse an existing capture with
`make joinet-j13 J13_STOCK=/path/to/stock`. Keep the stock files and images
containing them local. The checked-in profile contains hashes and module
names. No vendor binaries are included in the source tree.

The builder writes to `build/reports/arm/joinet-j13/`.

| File | Contents |
| --- | --- |
| `initramfs-joinet-j13.cpio.gz` | Deterministic ARM32 newc archive with BusyBox, dashboard, board services and the selected drivers |
| `boot.img` | Legacy Android container with the captured ARM Image and uncompressed Diamond newc, produced when a stock capture is present |
| `*.json` | Checksums, sizes, architecture and verification status for each generated artifact |

Without a stock capture, `make joinet-j13` builds a standalone ramdisk for
an appropriate BSP with drivers built in. Set `J13_STOCK=` to select that
mode explicitly. Use `make joinet-j13-boot` to require a capture and
`make joinet-j13-diagnostic` to build just the ARM32 diagnostic helpers.
If switching modes, check the current receipts because a standalone
ramdisk build leaves previously generated boot images untouched.

## Storage and installation

The stock J13 reports NAND as its boot medium. Its driver reports 8,400 MiB
physical and 7,668 MiB logical. The seven Actions volumes account for all
7,668 MiB. Android assigns 6,456 MiB to `/data` and 48 MiB to the read-only
`/misc` filesystem containing the stock `boot.img`. Use
`./flash joinet-j13 kernel-info` for current free space and
`./flash joinet-j13 partition list` for the logical volume inventory.

**Do not write the generated image directly to an `act*` device.** A raw
write to `actb` would overwrite its filesystem and the other board files.
`./flash joinet-j13 adfu probe` reads USB descriptors only. The development
image is an Android boot image. Installation requires a verified J13 boot
selection and restore path, and ADFU flashing would also require a compatible
Actions loader and firmware package.

## Drivers and startup

The offline builder checks the boot image against [device.json](device.json)
and the driver and firmware inputs against [kernel/stock.json](kernel/stock.json).
It checks ARM module format, kernel vermagic and dependency order. The board
ramdisk must fit the 16 MiB expanded limit recorded in `boot_info.xml`.
PID 1 checks `/proc/version` and the GS702C board before loading the
selected modules. The Android startup scripts are never executed.

| Subsystem | J13 behavior |
| --- | --- |
| Display | Load the Actions display engine, backlight, LCD and framebuffer in stock order. Query fb0 for color channels and offsets. The observed act_fb mode is 1024 × 600, 32 bits per pixel, 4096 bytes per line and 1800 virtual lines. Render by CPU and use act_pwm_backlight for brightness. |
| Touch and keys | Use the native GSLX680 module on I²C 1, address 0x40. The captured evdev interface has ten slots and both axes span 0–2048. The driver owns the board XML transform. Diamond maps evdev to the active framebuffer and offers first-use calibration. Use the ATC260x keypad and on/off switch for hardware controls. |
| Motion | Read MC3230 evdev axes. Manual landscape rotation remains available while the physical interpretation of the stock position code −2 is unverified. |
| Power and audio | Load ATC260x power, gauge, clock, codec, sound and headset modules. Report the kernel's measured battery capacity and available audio nodes. Stock Android exposed no ALSA cards, so no mixer gains are programmed. |
| Camera and HDMI | Both stock camera detection nodes reported GC0309. Load the sensor with the stock dual-camera mask and the camera host. Track HDMI plug state separately from the video output nodes. Camera streaming and external display modes remain untested. |
| Radio | Load the SDIO core and host, RTL8703BS module and Bluetooth driver. Stage the matching local firmware and board map. The dashboard reports measured link state. Wireless association and Bluetooth pairing remain unverified. |

Only RAM filesystems are mounted for Diamond state. The image omits NAND,
MMC block storage, ADFU, USB mass storage and the Android app stack. A
reboot discards dashboard settings. Runtime diagnostics are in
`/run/diagnostics/modules.log` and `/run/diagnostics/drivers.json`.

## Optional source kernel

When available, save the tablet's original configuration with
`./flash joinet-j13 kernel-info --config-output build/reports/arm/joinet-j13/stock-arm.config`.
The observed stock kernel did not expose `/proc/config.gz`. A matching
vendor configuration and source tree are still required for this path.
On a Linux build host with the BSP's ARM cross compiler installed, use

```sh
make joinet-j13-kernel J13_KERNEL_SOURCE=/path/to/gs702c-linux-3.4 \
    J13_KERNEL_CONFIG=/path/to/stock-arm.config \
    J13_KERNEL_ARGS="--cross-compile arm-linux-gnueabihf- --jobs 4"
```

This produces a separate development `kernel/zImage` with an embedded
ramdisk. The builder preserves vendor platform selections and verifies
the [ramdisk fragment](kernel/ramdisk.config) after Kconfig processing.
Compile the board drivers into that kernel. The builder rejects combining
new kernels with modules from the stock ABI. A source zImage cannot
replace the captured raw Image in this packaging path.

For a custom BSP that powers the digitizer and already supplies the matching
GSLX680 firmware but has no native touch client, add
`J13_INITRAMFS_ARGS=--touch-fallback` to the source build. This experimental
adapter checks for an unclaimed address, verifies the controller status
and converts [Silead reports](https://github.com/torvalds/linux/blob/master/drivers/input/touchscreen/silead.c)
to Linux type A multitouch through uinput. It sends register pointers
for reads and never programs firmware or resets the controller. It is
disabled in the stock build. Calibration on physical glass is still needed.

## Candidate source trees

The owner supplied `https://github.com/jericho23/linux-atm702x`, branch
`atm702x-3.10-dev`, as a candidate Actions kernel reference. The upstream
README explicitly says the kernel is not currently working and will fail to
build. The stock board string is `atm7051H_demo_q88_hd`. Exact silicon and
physical board revision remain unverified. The stock kernel inventory is in
`device.json`.

## Read-only local source inventory

Run the inventory from the Diamond root.

```sh
git clone --single-branch --branch atm702x-3.10-dev https://github.com/jericho23/linux-atm702x.git ../linux-atm702x
python3 device/joinet-j13/kernel-source-audit.py ../linux-atm702x > j13-kernel-source-report.json
```

The script reads source files and Git revision metadata, without executing
candidate kernel code or contacting the tablet. It reports version, potential
board defconfigs and source references for observed peripherals. Text matches
require inspection of driver code, board registration, dependencies,
clock/regulator definitions and build configuration before compiling.

Prefer an exact board-matched stock BSP, if available. A 3.4-to-3.10 port must
account for the proprietary Actions storage driver, PowerVR SGX540 ABI,
RTL8723CS, GSLX680, MC3230, GC0309, ATC260x, HDMI and framebuffer support. A
shared SoC family does not establish board compatibility.

Other owner-supplied candidate archives (contents unavailable for review):

- https://cloud.mail.ru/public/MSV9/Rk5JtGRQD
- https://cloud.mail.ru/public/CCDF/WWti7ssKZ
- https://drive.google.com/file/d/1nbEfb45S_gRi0bcwyikb33HQ3RyeGp4F/view

Preserve the original archives and record their SHA-256 digests. Do not execute
included binaries or use them to flash the tablet on the basis of filenames.
The existing `adfu-package.py` provides offline inspection of local Actions
compound firmware packages. Consult its `--help` for supported inputs.

## Recovery status

Linux's restart path is distinct from the boot ROM's ADFU protocol. A kernel
source tree alone does not establish a native recovery reboot command. Existing
USB-reset and normal Android diagnostic reboot behavior are unchanged. Firmware
installation remains disabled.
