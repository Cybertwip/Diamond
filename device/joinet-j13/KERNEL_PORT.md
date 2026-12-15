# Joinet J13 ARMv7 development firmware

The identified J13 reports `gs702c`, ARMv7, VFPv4 and a 32-bit Android ABI.
Diamond reuses the Pixi 7 touch dashboard and packages the J13's own Linux
3.4.0+ kernel and driver modules. The build rejects
`ARCHITECTURE=64`. The captured kernel uses a legacy board configuration
and has no appended DTB.

The owner confirmed dashboard boot, automatic landscape flips and custom splash
display on the tablet. The bootloader takes RGBA splash pixels. The Linux
dashboard corrects the red and blue channels on act_fb. Apps and stock
restore still need hardware tests.
See the [short flash guide](../../docs/build-and-flash.md#joinet-j13).

## Build

On a fresh checkout, Make verifies and extracts the [bundled boot inputs](kernel/stock-inputs.zip)
into `build/stage/joinet-j13/bundled-stock/`. You can build without a tablet
connected. Save a separate [stock recovery backup](#stock-recovery) before flashing.

```sh
make joinet-j13 -j16
./flash joinet-j13 verify
```

Make prefers a local capture in `firmware/joinet-j13/stock`, then
`build/stage/joinet-j13/stock`. Set `J13_STOCK=/path/to/stock` to choose a
different capture. To collect one over authorized Android ADB, run
`./flash joinet-j13 kernel-info --capture-stock build/stage/joinet-j13/stock`.
Keep personal captures and raw backups local.

Build with Python 3.10+, Pillow, Go and GNU Make. The full app runtime uses
the same Linux worker or macOS Multipass VM as the Pixi 7. The first build
downloads uncached tools and packages.

The board files are published in `build/package/arm/joinet-j13/`.
The optional apps-enabled build shares `build/package/arm/apps.img` with the Pixi 7.
Build receipts and the standalone ramdisk live under
`build/reports/arm/joinet-j13/`. Only a successful package build replaces
the previous package.

| File | Contents |
| --- | --- |
| `boot.img` | Stock ARM kernel with a new Diamond ramdisk. Includes BusyBox, drivers and the touch dashboard. The intended file is `/misc/boot.img`. |
| `../apps.img` | Read-only Linux 3.4-compatible ext4 loop image installed at `/data/diamond/diamond-apps.img`. |
| `splash.img` | Shared 1024 × 600 art rotated 180° for the dashboard's starting position. The J13 `/misc/boot_pic.bin` layout uses a 32-byte header, RGBA pixels, sector padding and an additive checksum. |
| `release.json`, `SHA256SUMS`, `firmware-version.txt` | File destinations, integrity hashes, hardware verification status and version |

By default `make joinet-j13 -j16` publishes boot and splash without NAND
drivers or an apps dependency. Use `make joinet-j13 WITH_APPS=1 -j16`
to include the NAND drivers and pin the matching apps image in the ramdisk.
The older `J13_APPS=1` option still works. Running `make apps -j16`
independently leaves the boot package unchanged.

Use `make joinet-j13 J13_STOCK=` to build a standalone ramdisk for an
appropriate BSP with drivers built in. Use `make joinet-j13-boot` to build
the boot image from the selected stock inputs and
`make joinet-j13-diagnostic` to build just the ARM32 diagnostic helpers.
If switching modes, check the current receipts because a standalone
ramdisk build leaves previously generated boot images untouched.

## Stock recovery

The tablet reports NAND with 8,400 MiB physical and 7,668 MiB logical capacity.
Stock recovery exposes these volumes through its own ADB daemon.

| Volume | Size | Role |
| --- | --- | --- |
| `acta` | 48 MiB | FAT16 with `recovery.img` and `rec_bak.img`. Backup only. |
| `actb` | 48 MiB | FAT16 mounted at `/misc` by Android. Keep `boot.img`, `boot_pic.bin`, modules and settings together. |
| `actd` | 6,456 MiB | ext4 data. The installer stages one apps file under `/data/diamond`. |

Power off and hold **Volume Down** while connecting USB, or press **Power +
Volume Down**. From Android you can also use `adb reboot recovery`. Wait
for `adb devices` to show **recovery** before starting the temporary
administrator session. This recovery uses a different serial from Android.

```sh
adb root
# Wait for the device to reconnect in recovery.
./flash joinet-j13 recovery
```

Save the factory backup once before writing. Skip this step if the verified
backup already exists. Choose a new directory for a second copy and use
`--stock-dir DIR` with subsequent installs to use it.

```sh
./flash joinet-j13 recovery --backup firmware/joinet-j13
(cd firmware/joinet-j13 && shasum -a 256 -c SHA256SUMS)
```

The installer selects a single USB recovery transport from `adb devices -l`.
A wireless Android device can remain connected. If more than one USB
recovery device is present, disconnect the others before proceeding.

The backup checks the whole unmounted boot and recovery volumes against
the captured build, then copies the original boot and splash files for
restore. It skips user data. The stock daemon supports `adb pull` and
BusyBox. It lacks `adb exec-out` and `adb unroot`. Rebooting ends this session.

Check the package offline with `./flash joinet-j13 verify` or add
`--dry-run` to any file command. Run each install separately, leaving boot
until last. Omit apps for a dashboard-only build. Splash is optional.
Use `--yes` to accept the displayed replacement without prompting.

```sh
./flash joinet-j13 apps
./flash joinet-j13 splash
./flash joinet-j13 diamond
```

The installer checks the USB transport, recovery build, partition sizes,
stock backups, board settings and free space. It stages a temporary file
on the destination filesystem, verifies its SHA-256, renames it, unmounts,
then verifies the result from a read-only mount. Leave USB connected until
the command completes. Never write an image directly over an `act*` device.

Two Diamond boot images may exceed the space on `actb`. When updating
a recognized Diamond build, the installer can stage and verify the smaller
stock boot first. Keep USB connected through **both** steps. Wait for
`Verified actb/boot.img after remount` before rebooting.

When all files verify, choose **Reboot system now** in recovery. To roll
back, return with **Volume Down**, run `adb root`, then restore the affected
files. The apps file stays on the data partition.

```sh
./flash joinet-j13 diamond --stock
./flash joinet-j13 splash --stock
```

For offline inspection only, these commands update disposable copies of the
factory FAT volume. Each preserves the original and all sibling files.

```sh
./flash joinet-j13 diamond --prepare-misc firmware/joinet-j13/actb.img local-boot-test.img
./flash joinet-j13 splash --prepare-misc firmware/joinet-j13/actb.img local-splash-test.img
```

## ADFU identification

Power off and hold **Volume Up** while connecting USB, or press **Power +
Volume Up**. Use a normal data cable, PyUSB and libusb. ADFU allows
identification. Use stock recovery for file installation.

```sh
./flash joinet-j13 adfu probe --wait 30
./flash joinet-j13 adfu info
./flash joinet-j13 adfu storage
```

The J13 uses USB `10d6:10d6`, bulk OUT `01` and IN `82`. Inquiry `0xcc`
returned `004341444655445202450000000000000000`. The ROM rejected standard
SCSI inquiry with status 1 and zero data bytes. The storage check stops
there. It cannot supply a partition map or authorize writes.

The framing follows [actions_flash](https://github.com/ilyakurdyukov/actions_flash)
and [actions-adfu](https://github.com/sonigeez/actions-adfu/blob/main/src/actions_adfu/protocol.py).
Other Actions chips can share the response. It establishes communication
only. The stock `adfus.ko` is a Linux module that expects an initialized
kernel and storage stack. It cannot serve as a standalone ROM loader.
The [related Actions Linux driver](https://github.com/LeMaker/linux-actions/blob/7f697bae5f80090b20b4a58ea27ed578411e028f/drivers/usb/gadget/adfuserver.c#L1885-L1910)
also waits for a separate upgrade application to initialize storage.
Do not assume that its Linux update commands are available in the ROM.

## Drivers and startup

The offline builder checks the boot image against [device.json](device.json)
and the driver and firmware inputs against [kernel/stock.json](kernel/stock.json).
It checks ARM module format, kernel vermagic and dependency order. The board
ramdisk must fit the 16 MiB expanded limit recorded in `boot_info.xml`.
To leave staging room on `actb`, the stock build keeps the dashboard and
Vault service together in `/etc/j13-programs.tar.gz` inside the raw newc
archive. Early init expands them in RAM before starting services. This
retains the installer’s 1 MiB reserve and verified replacement procedure.
PID 1 checks `/proc/version` and the GS702C board before loading the
selected modules. The Android startup scripts are never executed.

| Subsystem | J13 behavior |
| --- | --- |
| Display | Load the Actions display engine, backlight, LCD and framebuffer in stock order. The observed act_fb mode is 1024 × 600, 32 bits per pixel, 4096 bytes per line and 1800 virtual lines. In this mode the CPU renderer swaps the reported red and blue channels because the blue Windows icon appeared yellow. Brightness uses act_pwm_backlight. |
| Touch and keys | Use the native GSLX680 module on I²C 1, address 0x40. The captured evdev interface has ten slots and both axes span 0–2048. The driver owns the board XML transform. Diamond maps evdev to the active framebuffer and offers first-use calibration. Use the ATC260x keypad and on/off switch for hardware controls. |
| Motion | The MC3230 reports X near +60 in normal landscape. The dashboard starts at 180° for positive X and flips to 0° for negative X after a stable half-second. Portrait and flat positions hold the current side. Use Landscape Side for manual control. |
| Power and audio | Load ATC260x power, gauge, clock, codec, sound and headset modules. Report the kernel's measured battery capacity and available audio nodes. Stock Android exposed no ALSA cards, so no mixer gains are programmed. |
| Camera and HDMI | Both stock camera detection nodes reported GC0309. Load the sensor with the stock dual-camera mask and the camera host. Track HDMI plug state separately from the video output nodes. Camera streaming and external display modes remain untested. |
| Radio | Load the SDIO core and host, RTL8703BS module and Bluetooth driver. Stage the matching local firmware and board map. The dashboard reports measured link state. Wireless association and Bluetooth pairing remain unverified. |

The full profile adds the five captured NAND modules in stock order.
In parallel with the embedded dashboard, the app helper checks the
board and actd geometry, mounts userdata read-only without journal replay,
and checks the apps file size before mounting it read-only on loop0.
The flash host compares the SHA-256 with the boot image pin and verifies
readback. Boot skips the full scan. Missing or incompatible apps leave the embedded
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
