# Joinet J13 ARMv7 development firmware

The identified J13 reports `gs702c`, ARMv7, VFPv4 and a 32-bit Android ABI.
Diamond builds the [shared touch dashboard](../common/diamond-ui) for two
ARM32 kernels. The [mainline development port](#mainline-kernel) builds Linux
from source with RAM64. The recovery package retains the J13's Linux 3.4.0+
kernel and matched driver modules. The build rejects `ARCHITECTURE=64`.

On the recovery package the owner confirmed dashboard boot, automatic landscape flips and custom splash
display on the tablet. The bootloader takes RGBA splash pixels. The Linux
dashboard corrects the red and blue channels on act_fb. Apps and stock
restore still need hardware tests.
See the [short flash guide](../../docs/build-and-flash.md#joinet-j13).

## Build

The default target builds both packages. For the recovery package, Make
verifies and extracts the [bundled boot inputs](kernel/stock-inputs.zip)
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
downloads uncached tools and packages. The SD service uses the ARMhf
loader, `fuse2fs` and libraries pinned by SHA-256 in
[`card_runtime.py`](../common/card_runtime.py). The build uses `ar` and Python's
XZ support to extract them from the Debian packages in
`build/stage/joinet-j13/card-debs/`. The boot image includes the runtime
and its copyright files, so Storage works without the apps image.

For the PowerVR dashboard, put Clang with ARM support and `ld.lld` on
`PATH`. Run `J13_PVR=1 make joinet-j13 -j16` to require the SGX540 worker.
The default `auto` build uses it when the compiler, linker and stock graphics
inputs are available. `J13_PVR=0` builds a CPU-only dashboard. The worker
uses [ARM32 declarations](runtime/pvr-abi.h) and the tablet's pinned
Bionic and PowerVR libraries. Only set `J13_PVR_INCLUDE` to cross-check
against an external ARM Linux UAPI and Khronos SDK.

The recovery files are published in `build/package/arm/joinet-j13/`.
The optional apps-enabled build shares `build/package/arm/apps.img` with the Pixi 7.
Build receipts and the standalone ramdisk live under
`build/stage/reports/arm/joinet-j13/`. Only a successful package build replaces
the previous package.

| File | Contents |
| --- | --- |
| `boot.img` | Stock ARM kernel with a new Diamond ramdisk. Includes BusyBox, drivers and the touch dashboard. The intended file is `/misc/boot.img`. |
| `../apps.img` | Read-only Linux 3.4-compatible ext4 loop image installed at `/data/diamond/diamond-apps.img`. |
| `splash.img` | Shared 1024 × 600 art rotated 180° for the dashboard's starting position. The J13 `/misc/boot_pic.bin` layout uses a 32-byte header, RGBA pixels, sector padding and an additive checksum. |
| `release.json`, `SHA256SUMS`, `firmware-version.txt` | File destinations, integrity hashes, hardware verification status and version |

By default `make joinet-j13 -j16` publishes boot and splash. This boot discovers
an installed, versioned ARM32 apps image at startup. The native
[Vault app](../../apps/vault/README.md) ships in that image.
Use `make joinet-j13 WITH_APPS=1 -j16` to build and pin the matching apps
image and include the CTW updater. Legacy untagged images require their paired boot.
The older `J13_APPS=1` option still works. Running `make apps -j16`
independently leaves the boot package unchanged.

Use `make joinet-j13-initramfs J13_STOCK=` to build just a standalone ramdisk for an
appropriate BSP with drivers built in. Use `make joinet-j13-boot` to build
the boot image from the selected stock inputs and
`make joinet-j13-diagnostic` to build just the ARM32 diagnostic helpers.
If switching modes, check the current receipts because a standalone
ramdisk build leaves previously generated boot images untouched.

## Mainline kernel

Run `make joinet-j13-kernel` for the standalone port. This target needs no
vendor kernel or captured modules. Linux builds use the ARMhf cross compiler
and device tree compiler. macOS uses the Diamond Multipass VM. The worker
selects Linux 6.12.y through the common kernel cache and records the revision
in `source.json`. The output is under `build/package/arm/joinet-j13-mainline/`.

The development boot container carries a zImage with an appended GS702C
device tree and an independent uncompressed initramfs. The profile uses one
boot CPU, 512 MiB of DRAM, the GIC and Owl timers. It can inherit an active
1024 × 600 boot framebuffer if the register values pass the layout and
memory bounds checks. It includes the [native RAM64 disk](../common/hyperram/README.md).

**Hardware boot and panel handoff remain unverified.** This build lacks the
stock NAND, touch, GPU, radio and power drivers. It has no flash or update
path. Keep the development image separate from the recovery files.
Use `make joinet-j13-package` for just the stock-compatible package.

## Stock recovery

The tablet reports NAND with 8,400 MiB physical and 7,668 MiB logical capacity.
Stock recovery exposes these volumes through its own ADB daemon.

| Volume | Size | Role |
| --- | --- | --- |
| `acta` | 48 MiB | FAT16 with `recovery.img` and `rec_bak.img`. Backup only. |
| `actb` | 48 MiB | FAT16 mounted at `/misc` by Android. Keep `boot.img`, `boot_pic.bin`, modules and settings together. |
| `actd` | 6,456 MiB | Existing ext4 data. Diamond uses a private `.diamond-vault` directory. The optional apps image lives under `/data/diamond`. |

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
until last. Skip apps if the versioned ARM32 image is already installed
or you only want the embedded dashboard. Splash is optional.
Use `--yes` to accept the displayed replacement without prompting.

```sh
./flash joinet-j13 apps
./flash joinet-j13 splash
./flash joinet-j13 diamond
```

The installer checks the USB transport, recovery build, partition sizes,
stock backups, board settings and free space. By default it checks the size
of the temporary upload before renaming the file and unmounting the volume.
With `--verify` it checks SHA-256 before the rename and again after a read-only
remount. Leave USB connected until the command completes. Never write an
image directly over an `act*` device.

Two Diamond boot images may exceed the space on `actb`. When updating
a recognized Diamond build, the installer can stage the smaller stock boot
first. Keep USB connected through **both** steps. With `--verify`, wait for
`Verified actb/boot.img after remount` before rebooting.

When all installations complete, choose **Reboot system now** in recovery. To roll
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
To leave staging room on `actb`, the stock build keeps the dashboard
in `/etc/j13-programs.tar.gz` inside the raw newc archive.
Early init expands it in RAM before starting services. This
retains the installer’s 1 MiB reserve and verified replacement procedure.
PID 1 checks `/proc/version` and the GS702C board before loading the
selected modules. The Android startup scripts are never executed.

| Subsystem | J13 behavior |
| --- | --- |
| Display | Load the Actions display engine, backlight, LCD and framebuffer in stock order. The observed act_fb mode is 1024 × 600, 32 bits per pixel, 4096 bytes per line and 1800 virtual lines. In this mode the CPU renderer swaps the reported red and blue channels because the blue Windows icon appeared yellow. Brightness uses act_pwm_backlight. |
| Touch and keys | Use the native GSLX680 module on I²C 1, address 0x40. The captured evdev interface has ten slots and both axes span 0–2048. The driver owns the board XML transform. Diamond maps evdev to the active framebuffer and offers first-use calibration. Use the ATC260x keypad and on/off switch for hardware controls. |
| Motion | The MC3230 reports X near +60 in normal landscape. The dashboard starts at 180° for positive X and flips to 0° for negative X after a stable half-second. Portrait and flat positions hold the current side. Use Landscape Side for manual control. |
| Power and audio | Load ATC260x power, gauge, clock, codec, sound and headset modules. Report the kernel's measured battery capacity. Route dashboard and app playback to the Actions driver. |
| Camera and HDMI | Both stock camera detection nodes reported GC0309. Load the sensor with the stock dual-camera mask and the camera host. Track HDMI plug state separately from the video output nodes. Camera streaming and external display modes remain untested. |
| PowerVR | Load the matching SGX540 1.12@2701748 modules and start the vendor firmware. The GLES2 worker renders into a shared gralloc buffer, locks the completed frame for reading and copies its rows to act_fb. On the stock three-page layout it alternates between two pages and reserves the original page for the CPU renderer. If import fails, it reads the pbuffer in the driver's preferred format. |
| Wi-Fi | Use the captured SDIO ID `024c:b703`, RTL8703BS module and board map. Settings can scan, join WPA2 Personal (CCMP) or open networks, obtain IPv4 settings by DHCP and disconnect. Wi-Fi credentials stay in RAM. The Bluetooth module loads separately. Wireless association and Bluetooth pairing still need device tests. |

Stock builds load the five captured NAND modules in stock order. The boot helper
checks the board, device number and exact size of `actd` before mounting its
existing ext4 filesystem writable at `/mnt/private` under a root-only parent.
The dashboard keeps calibration, language, display, volume and other preferences
in `.diamond-settings/j13-ui.settings`. Vault keeps its PIN state and encrypted
credentials in the existing `.diamond-vault/vault.bin`. These directories have
mode 0700 and each file has mode 0600. Both directories are outside the media
browser and USB sharing. An SD card is unnecessary. If the mount fails, settings
changes stay in memory and Vault stays unavailable. Diamond never formats
this partition.

The apps helper uses a read-only bind mount of the same filesystem
or a separate read-only mount without journal replay when the private mount
is unavailable. It checks ownership and permissions, rejects incomplete updates,
and validates the ARM32 version tag and filesystem size before mounting the
image read-only on loop0. The flash host checks the local SHA-256 and
verifies the installed copy with `--verify`. Boot skips the full scan.
Missing or incompatible apps leave the embedded dashboard available.
Ordinary app session data remains in RAM.
Check `/run/diagnostics/` for `modules.log`, `storage.log`, `apps.log`,
`usb.log`, `wifi.log`, `powervr.log` and `drivers.json`.

The J13 uses the shared Pixi ARMhf application builder with ARMv7 code
generation and private X11 displays. On this board init exposes the pinned
EGL, GLES2 and gralloc names to the shared Windows graphics bridge. Wine
enables 3D only after an unprivileged SGX rendering test. Qualcomm firmware and the Pixi GPU and
USB services are excluded. Packaging is distinct from launch support.
Media, camera, games and streaming still need hardware validation. The
last three depend on available input, camera and network devices. Android,
Windows and Virtua use private profiles on an initialized ext4 SD card.
Modem functions remain disabled.

### Speaker and wired headphones

The Q88 kernel registers `/dev/actsnd` (14:0) through `atc260x_audio.ko`
and `sndrv.ko`. The J13 boot service checks the kernel, sysfs class and
character device before configuring analog output. It sends interleaved
16-bit stereo at 44.1 kHz and leaves amplifier sequencing and analog
gain to the stock driver. A change in `/sys/class/switch/h2w/state`
reopens playback so the driver samples the jack again. Volume keys
and the dashboard slider adjust digital attenuation. Boot starts at 50%.

With an apps image mounted, J13 overlays the ALSA default output in RAM.
The plug and file plugins convert application audio and send it through
a bounded pipe. Apps receive no direct access to the codec. The dashboard
test works independently of the apps image. This covers playback through
the internal speaker and the wired jack. HDMI audio and recording are outside
this implementation.

To check hardware, select **Settings → Audio output** for a short chime.
Repeat with headphones and check that the speaker goes quiet. Try a media
file, change the volume and unplug the headphones during playback.
The command `/sbin/diamond-target drivers` reports the device, route,
gain and last service error. Check `/run/diagnostics/modules.log`,
`/run/diagnostics/audio.log` and `/run/diagnostics/apps.log` for startup
and routing failures. A successful write confirms driver acceptance only.
Physical output on the J13 still needs verification.

### USB modes and hardware checks

J13 builds with HID start in **Charge Only**. Unlock the dashboard and
open **Settings → USB** to choose a function, or open **Vault** directly.
The menu works before a computer connects. The supervisor loads the
controller on demand and switches functions with the cable in place.
Standard mode uses the stock ACM serial interface for host detection.
On a powered cable with no USB host for 15 seconds, Standard releases
ACM and switches to Charge Only. Debounced cable removal restores
discovery. You can also tap **Exit Charge Mode** to retry immediately.
Vault and Gamepad can start even when that serial interface is unavailable.

* **USB Debug** enables the paired serial diagnostics service. Leave the
  dashboard idle and confirm the matching host name and fingerprint on
  the tablet. Approved computers are stored in the private settings
  directory on internal storage. If that storage is unavailable, approval
  lasts for the current boot. Open **Settings → Restore / Recovery →
  Revoke all debug pairings** and confirm to require fresh approval from
  every computer, including the one connected now. The J13 bridge supports
  diagnostics only.
* **PC Mode** appears when the external `asoc-mmc0.0` slot contains a
  clean ext4 Diamond SD card with a valid public FAT32 `storage/share.img`.
  In Standard and Charge Only, open **Storage → DIAMOND** to browse it.
  Tap **PC Mode** once to let the computer read and write that volume.
  Existing volume labels, including VIRTUA, are preserved. Internal storage,
  the outer ext4 filesystem and private profiles stay off USB.
  Removing or replacing the card cancels sharing. Wait for transfers on
  the computer to finish. Diamond automatically disconnects the volume
  and flushes device writes before shutdown or restart. It cannot flush
  data still cached on the computer. Ejecting on the computer also ends
  sharing. Always eject before unplugging USB or removing the card.
* **Charge Only** disables the USB gadget. Use Settings → USB → Exit Charge
  Mode to restore host detection.
* **Gamepad** uses the touchscreen as an input-only USB HID controller.
  Tap **Exit Gamepad** to return to Standard. J13 has no GIP transport.
* **Vault** uses a separate experimental HID driver. Open the lock tile
  after PIN setup to switch automatically from Standard, Charge Only,
  PC or Debug. The supervisor stops serial service, releases any shared
  card and starts `j13_fido`. Swipe right from the
  left edge or up from the bottom to dismiss the screen. A swipe during
  a passkey or HMAC prompt cancels it. Each approval requires a fresh
  touch. **Stop USB key** requests Standard mode. If a driver fails,
  check the message in Vault and `/run/diagnostics/usb.log`. The USB
  picker remains available for a retry.

Vault uses the controller's DMA-capable EP1 OUT pipe with eight queued
64-byte requests. EP3 IN sends the replies. The optional feature interface
uses EP2 IN. The private `/sys/kernel/j13_fido/activity` attribute reports
the last transfer in the current USB session. Values 0, 1, 2 and 3 indicate
waiting, receipt, reply completion and transfer error respectively.
The dashboard can show this status with older Vault apps images.

Only one IN report owns the transmit buffer at a time. The sysfs writer
waits briefly for the previous report and checks the USB session again
before queuing the next one. The controller does not wake a sysfs writer
waiting for `EPOLLOUT`. Returning `EAGAIN` here can leave older Vault
builds stuck midway through a reply. The driver returns `ETIMEDOUT` if
the endpoint stays busy, and newer Vault builds handle retries directly.

To check a physical connection without enrolling a credential, close any
browser request and open Vault. Use `fido2-token -L` to identify the
Diamond Vault path, then run `fido2-token -I <path>` for that device.
Repeat the query without reconnecting. For a multi-report check, send
a 195-byte CTAPHID PING and verify all four response reports, then repeat
the exchange. Test two sign-ins with the same disposable account.
Leave the stock USB driver running in recovery.

The stock Android gadget lacks a device-side HID function. Clang builds
`j13_fido.ko` and `j13_pad.ko` for the pinned Q88 kernel and USB drivers. The packager checks
the input hashes, ELF layout and kernel symbols. Set `J13_HID=1` to require
both modules or `J13_HID=0` to omit them. The default builds them when Clang is
available. Each module stays unloaded until selected. The ABI was derived
from the captured binaries because the matching kernel sources are absent.
The simulated controller tests cannot verify physical USB enumeration or
the kernel ABI. Use test hardware and keep a recovery path.

### SD storage on the stock kernel

The stock kernel cannot mount ext4 cards with the metadata checksum seed
feature. A single `fuse2fs` worker holds the card exclusively in the
boot mount namespace. It starts read-only without journal replay. Selecting
PC Mode reopens the outer volume for writing and binds only the public
image to the first mass-storage slot. The second slot must be empty.
The helper cannot journal writes. Wait for host transfers to finish.

After an interrupted unmount, the [shared checker](../common/sdcheck/check.go)
runs `e2fsck -fn` in the background on an exclusively opened, read-only
descriptor. It runs only when ext4 reports neither an explicit error nor
a pending journal. The worker checks the card identity and superblock
again before mounting. The result stays in memory until removal or the
first writable mount. Diamond never sets the filesystem state manually.
If a check fails, use a Linux system to inspect the unmounted card.

For a new card, choose **Initialize** on Home or in Storage. The second
confirmation erases every partition on the external SD card. Diamond
creates one ext4 filesystem and a public FAT32 disk at `storage/share.img`
sized to half the available space. It checks the public disk before
enabling PC Mode. Cancelling leaves the card untouched. Reopen Storage
to see the prompt again. Existing ext filesystems, including ones that
need a check, are excluded from this setup flow.

Diamond's read-only FAT reader opens the image for each directory scan.
Host changes appear after the computer flushes them. You can browse files
and use device apps during a transfer.

The app supervisor holds a shared lock while it needs a writable profile. The
worker reopens the same card for writing if necessary and publishes the
mount's device number. The supervisor validates the mount, takes a private
namespace and binds just the selected app's directory. Android uses
`.diamond-android`, Windows uses `.diamond-windows` and Virtua reuses
`.diamond-box86`. The outer volume returns to read-only after the last
client and PC Mode have both released it. A prewarmed Wine server on a
configured card also holds a lease. On shutdown or loss of the card grant,
its supervisor stops the server before releasing that lease.

In Standard or USB Debug mode, a private FAT mount supplies the selected
launcher's inbox. Windows can write to `windows/` for installers that
unpack beside their executable. Android and Virtua have read-only inboxes.
The shared inbox worker flushes FAT and makes its mount read-only before
USB takes the write lock. It continues running when Windows is suspended.
After eject it replaces the cached mount so new opens see host changes.
The boot-time Wine server uses only the private profile. Windows can
continue using its ext4 profile during PC Mode.
Debug status includes the apps
release ID, launcher source and private profile state. A development
`--launcher-preview` directory must include the exact installed release's
`apps-image.json`. By default, it also needs a static ARM32 supervisor
and a static `diamond-windows`. It can also include the matching ARM32
`diamond-app-input` bridge, which uses X11 libraries from that release.
An optional `gles/` directory contains the output of
`device/common/windows-gles/build.sh` for a matched ARMhf apps release.
Add `--launcher-scripts-only` to preview
the Python scripts using the native programs from the installed image.
A mismatched release keeps the installed launcher and reports the mismatch.
The stock kernel rejects launcher bind mounts from the initial root
filesystem. Init unpacks the preview into a private directory on the
`/run` tmpfs. The mounted package directory must be traversable by
the application UID. On a mount failure the helper removes the preview
mounts in reverse order and uses the installed release only if cleanup
succeeds. The USB Debug `storage` command reports the launcher source
and the failed startup step if apps are unavailable.

Windows uses the shared [SD prefix](../common/APP-DEPLOYMENT.md)
under `.diamond-windows/`. At startup, init creates the
private directory `/run/user/65534` on tmpfs for Wine's server files.
Without this directory, Wine can exit with status 1 before creating
`drive_c` or the registry on the J13's FUSE mount.

The ARM32 build strips unused symbols from Wine's built-in Windows
modules before Wine copies them into each new prefix. On build hosts
whose GNU `strip` lacks `pei-i386` support, install
`binutils-mingw-w64-i686` for the same space saving. The staging receipt
records the number of bytes removed in `builtin_symbols_removed_bytes`.

### Live checks

After choosing USB Debug, run the host checks from the project root.

```sh
python3 tools/diamond-debug.py devices
python3 tools/diamond-debug.py pair
python3 tools/diamond-debug.py status
python3 tools/diamond-debug.py services
python3 tools/diamond-debug.py power
python3 tools/diamond-debug.py wifi
python3 tools/diamond-debug.py storage
```

Take two `services` samples a few seconds apart while reproducing a stall.
Compare the CPU ticks, major page faults, blocked tasks, and dashboard
poll, app read and submission times. A static application submits fewer
frames because the dashboard skips unchanged pixels. The last Windows and
Aurora events contain fixed categories and an optional exit code. Guest
log lines, account data and paths remain on the tablet.

`power` shows raw kernel samples, including USB and wall online states,
gauge module status and backlight power when present. The J13 reports
`usb_voltage_now` in mV and battery `voltage_now` in µV. Check the trend
over time. The stock driver can report charging while the tablet still
draws most of the available input power. Locking the screen requests
backlight power-down through `act_pwm_backlight/bl_power`. The factory
driver retains control of USB detection, current limits and temperature
protection. With USB online and the kernel reporting charging, the dashboard
waits for six consecutive one-second zero readings before showing 0% and
three positive readings before leaving it. On battery power it confirms
three zero readings above 3300 mV and shows zero immediately at or below
that threshold. USB Debug always reports the raw readings.
After the panel acknowledges the black lock frame, the dashboard
continues polling for input and power changes without resubmitting
black frames on each status refresh.

Look for `SGX shared RGBA buffer` or `SGX pbuffer readback` in the PowerVR
log to identify the transfer method. The renderer reports `SGX540 GLES2 frame completed`
after the first successful frame.

Leave the rotating Home screen visible for at least five seconds to check
frame timing. The stock driver returns immediately from `FBIO_WAITFORVSYNC`,
so the worker reads `/sys/devices/platform/act_de.1/display/de/vsync_cnt`
before switching to a completed page. The shared-buffer renderer targets
one frame per panel refresh (about 55–56 fps). Once both pages have matching
stationary layers, it can redraw just the 384 × 384 central mesh area or
a 1024 × 384 strip during swipes. Changes outside those areas and app
textures trigger full redraws. The pbuffer fallback targets two refreshes
per frame (about 28 fps).

With asynchronous scanout, the GPU can render into a second buffer while
the display thread copies the previous frame and waits for the panel.
The dashboard allows two outstanding frames and gets an acknowledgment
after each flip. The `SGX asynchronous scanout` line reports which targets
have a second buffer. If only one is available, rendering waits for its
previous flip. If the refresh counter stalls, the worker stops waiting.
Look for `SGX page flips, refresh counter enabled` and the first continuous
sample of 120 intervals in the PowerVR log. It reports the number that
met their target and how many targeted a single panel refresh.
For the average frame rate, compare
the changes in `frames` and `uptime_ms` between two dashboard samples
several seconds apart. Static screens redraw only when needed.

Check for `Vault storage: actd`, then
reboot to check that the local PIN persists. After joining Wi-Fi in Settings,
verify the assigned address on the tablet as well as the reported link.

## Optional Linux 3.4 vendor source

When available, save the tablet's original configuration with
`./flash joinet-j13 kernel-info --config-output build/stage/reports/arm/joinet-j13/stock-arm.config`.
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
