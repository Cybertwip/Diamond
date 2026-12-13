# Joinet J13 ARMv7 development firmware

The identified J13 reports `gs702c`, ARMv7, VFPv4 and a 32-bit Android ABI.
Diamond reuses the Pixi 7 touch dashboard and packages the J13's own Linux
3.4.0+ kernel and driver modules from a local capture. The build rejects
`ARCHITECTURE=64`. The captured kernel uses a legacy board configuration
and has no appended DTB.

**Bootloader acceptance and NAND recovery remain unverified.** The build
does not install images. Android ADB is used for stock capture and diagnostics
only. The firmware commands use the Actions ADFU USB interface.

## Build from the tablet

Use an authorized Android ADB connection for the first capture, Python
3.10+ with Pillow, Go and GNU Make. Full builds use Linux or the same
Multipass worker on macOS as the Pixi 7. The app runtime needs the ARMhf
toolchain, e2fsprogs and shared Debian and Android build dependencies.
The dashboard builder prepares its pinned Rust toolchain for ARMv7 musl.
The first build needs network access for uncached components. Run these
commands from the Diamond root.

```sh
./flash joinet-j13 kernel-info --capture-stock build/stage/joinet-j13/stock
make joinet-j13 -j16
./flash joinet-j13 verify
```

Supply `--serial SERIAL` to select one tablet if needed. The read-only
capture requires a new directory. Reuse an existing capture with
`make joinet-j13 J13_STOCK=/path/to/stock`. Keep the stock files and images
containing them local. The checked-in profile contains hashes and module
names. No vendor binaries are included in the source tree.

The complete release is published in `build/package/arm/joinet-j13/`.
Build receipts and the standalone ramdisk live under
`build/reports/arm/joinet-j13/`. Only a successful package build replaces
the previous package.

| File | Contents |
| --- | --- |
| `boot.img` | Stock ARM kernel with a new Diamond ramdisk. Includes BusyBox, drivers and the touch dashboard. The intended file is `/misc/boot.img`. |
| `diamond-apps.img` | Read-only Linux 3.4-compatible ext4 loop image for `/data/diamond/diamond-apps.img`. The Pixi system partition layout does not apply. |
| `splash.img` | Shared 1024 × 600 landscape art in the observed `/misc/boot_pic.bin` layout, with a 32-byte header, four-byte pixels, sector padding and additive checksum. Panel orientation and channel order still need a boot test. |
| `release.json`, `SHA256SUMS`, `firmware-version.txt` | File destinations, integrity hashes, hardware verification status and version |

Use `make joinet-j13 J13_APPS=0` to publish a smaller boot and splash
package with no NAND drivers or apps dependency. It replaces the entire
previous package so an old apps image cannot be paired with the new boot.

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

**Do not write the generated images directly to `act*` devices.** The
stock `actb` FAT volume also contains modules, panel settings and board
configuration. The apps file belongs on the data filesystem. The J13
system volume has only 768 MiB.

Check the local package without connecting the tablet.

```sh
./flash joinet-j13 diamond --dry-run
./flash joinet-j13 apps --dry-run
./flash joinet-j13 splash --dry-run
```

For recovery detection, power the J13 off, hold Volume Up and connect
a USB data cable. Install PyUSB and libusb on the host. The first
command below reads descriptors. The second sends the Actions inquiry
and validates the response and status.

```sh
./flash joinet-j13 adfu probe --wait 30
./flash joinet-j13 adfu info
```

The observed device uses USB `10d6:10d6`, bulk OUT `01` and IN `82`.
Its 18-byte response to inquiry `0xcc` was
`004341444655445202450000000000000000` (contains `CADFUDR`).
The framing follows [actions_flash](https://github.com/ilyakurdyukov/actions_flash)
and [actions-adfu](https://github.com/sonigeez/actions-adfu/blob/main/src/actions_adfu/protocol.py).
Other Actions chips can share the response. It establishes communication
only. The stock `adfus.ko` is a Linux module that expects an initialized
kernel and storage stack. It cannot serve as a standalone ROM loader.
The [related Actions Linux driver](https://github.com/LeMaker/linux-actions/blob/7f697bae5f80090b20b4a58ea27ed578411e028f/drivers/usb/gadget/adfuserver.c#L1885-L1910)
also waits for a separate upgrade application to initialize storage.
Do not assume that its Linux update commands are available in the ROM.

`./flash joinet-j13 diamond --yes`, `./flash joinet-j13 apps` and
`./flash joinet-j13 splash` check the package and recovery response,
then return an error before uploading anything. A compatible GS702C
loader, verified logical file access, backup and restore are still needed.
There is no Android installation fallback. Keep the boot and apps files
together because the ramdisk verifies the complete apps digest.

If a full stock FAT backup is available, mtools can prepare a **local copy**
for inspection. The following operations require the captured stock boot
and splash hashes, verify both files after replacement, and preserve the
input. They never open USB. A stock file capture alone lacks this volume.

```sh
./flash joinet-j13 diamond --prepare-misc stock-actb.img local-boot-test.img
./flash joinet-j13 splash --prepare-misc stock-actb.img local-splash-test.img
```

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

The full profile adds the five captured NAND modules in stock order.
In parallel with the embedded dashboard, the app helper checks the
board and actd geometry, mounts userdata read-only without journal replay,
and checks the apps file size and SHA-256 before mounting it read-only
on loop0. Missing, changed or incompatible apps leave the embedded
dashboard available. Settings and app session data remain in RAM.
See `/run/diagnostics/modules.log`, `/run/diagnostics/apps.log` and
`/run/diagnostics/drivers.json`.

The J13 uses the shared Pixi ARMhf application builder with ARMv7 code
generation and software display. Qualcomm firmware and the Pixi GPU and
USB services are excluded. Packaging is distinct from launch support.
Media, camera, games and streaming still need hardware validation. The
last three depend on available input, camera and network devices. Android
and Box86 require a writable ext4 SD volume, which the J13 does not yet
mount. Modem functions remain disabled.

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
source tree alone does not establish a native recovery reboot command. The
inquiry uses no USB reset and leaves the device in recovery.
