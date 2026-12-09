# J36 Ultra — MT6592

The cumulative r14 build uses the shared board pipeline, automatic Multipass
startup, native host-tool preparation and architecture-qualified outputs.
Run `make j36-ultra ARCHITECTURE=32 -j16`; the clean flash package is published
under `build/package/arm/j36-ultra/`, with detailed evidence under
`build/reports/arm/j36-ultra/`. Use `./flash j36-ultra apps` and
`./flash j36-ultra diamond` from the repository root. The unified tool selects
the package's loader and partition bounds and never requests an automatic
reset or reboot. Plain `make` is the same J36 release with Mali/Lima enabled.

This ARMv7 board cannot execute an ARM64 kernel. The common architecture
interface accepts `ARCHITECTURE=32|64`, or `--architecture 32|64` through
`build-device.sh`; an unsupported 64-bit board profile fails before VM startup
or publication. See [BUILD_BOTH.md](../../BUILD_BOTH.md) for the common commands,
[APPS_PACKAGING.md](APPS_PACKAGING.md) for compact images and updater migration,
and [LADYBIRD_COMPATIBILITY.md](LADYBIRD_COMPATIBILITY.md) for the current browser
porting blocker.

## Boot architecture

1. The MT6592 preloader starts the source-built Microsoft MVII LK port. It initializes the board,
   power and display before loading
   `boot.img` from BOOTIMG. The Android/MTK boot header contains
   the ARMv7 Linux zImage, appended board DTB and compressed initramfs.
2. Static Rust PID 1 mounts devtmpfs, procfs and sysfs, loads the PMIC for a
   bounded boot-time charger classification, loads the J36 USB PHY
   before the MediaTek MUSB controller, then loads the mass-storage and input
   drivers in dependency order. The kernel has built-in MMC/SD support; USB
   initialization errors do not prevent SD dashboard discovery.
3. PID 1 starts the Dashboard from `/opt/mixos/bin/dashboard` in BOOTIMG. It
   checks the stock internal ANDROID slot for a compatible apps runtime.
   The embedded Dashboard can open while the card is absent. The Browser
   launcher and factory profile are in BOOTIMG. Its engine and libraries are
   on the private app volume, which stays accessible in both USB modes.
   Dashboard and Wi-Fi settings persist in the existing internal eMMC userdata
   filesystem. PID 1 checks the live partition bounds and ext4 geometry, including
   userdata grown beyond the factory image. On the stock layout it can also use
   the existing internal cache filesystem if userdata cannot be mounted. It
   imports existing MixOS settings once.
   Standard mode begins USB discovery once VIRTUA preparation finishes.
   After the first Dashboard frame, PID 1 gradually brings CPUs 1–3 online
   when the PMIC reports sufficient battery power.
4. The Rust dashboard presents the game library on the 640×480 LK framebuffer.
   The renderer uses CPU-projected and rasterized 3D geometry with no window
   server or external libraries. Home displays five shaded 3D objects that rotate on selection. Games opens the same directory browser used for Media. Navigation, selection, back and launch sounds are generated and bundled with the image.
   To enable Mali rendering, add `mixos.gpu=on` to the kernel command line.
   In Standard mode, init brings up the MFG domain and Lima after storage is ready. The Rust dashboard submits homogeneous clip-space triangles to a GLES2 worker with a depth buffer.
   GBM/EGL render offscreen and copy the result to the existing LK framebuffer.
   CPU rasterization is used if GPU startup or rendering fails or times out.
   The worker has a 10-second startup response timeout and 3-second socket
   write and 2-second read timeouts during rendering. Frame submission and
   renderer startup run outside the input loop.

## Microsoft MVII LK port

The original MVII LK stage1 from the OS project initializes the panel and parks
in a diagnostic loop. MixOS now has a freestanding ARMv7 loader in `MVII/lk/`.
The default graphical LK uses the confirmed J36 Ultra board profile in
`device/j36-ultra/mvii-board/`: JD9365, four DSI lanes, RGB888, sync-event
video and the 155-record panel initialization sequence. The PMIC tuples and
GPIO6/112/113 reset and power timings match `generate_dts.py`. The DDP route
uses the LCD initialization from the snapshot's provenance commit, OVL layer 2,
RDMA direct-link, COLOR and DSI, with BLS configured and the mutex released
after acquisition. GPIO90 remains in DISP_PWM mode after scanout, matching
the Linux backlight driver. All required
sources are local; no external OS checkout is needed. It draws a faceted diamond in the 640×480 framebuffer, reads the Android/MTK BOOTIMG,
validates component lengths, checks the embedded SHA-1 image checksum, prepares
Linux ATAGS and transfers control to the appended-DTB ARM zImage. The initramfs
then starts the embedded Dashboard. There is no Android or dual-boot
selection. The MTK-compatible container magic is retained for the Linux image,
which must identify the J36 Ultra and request `rdinit=/init`. USB HDD/SSD
require a compatible USB mass-storage bridge. The preloader remains required.
SHA-1 is an integrity check, not an authenticated boot signature.

Build on the host with Rust's `armv7a-none-eabi` target, Clang, LLD,
llvm-objcopy and Python 3:

```sh
rustup target add armv7a-none-eabi
make lk
# Optional serial-only diagnostic build (no panel initialization)
LK_HEADLESS=1 make lk
# Isolate battery power before display, storage and Linux initialization.
LK_HEADLESS=1 LK_POWER_TEST=1 make lk
# Park on a white OVL background to test the display without framebuffer reads.
LK_DISPLAY_TEST=1 make lk
# Legacy alternate panel profile, for other hardware only.
LK_PANEL=nv3051f make lk
```

The release loader is `build/package/arm/j36-ultra/mixos-lk.img`. Optional diagnostic loaders, including `mixos-lk-headless.img`, are in `build/stage/j36-ultra/diagnostics/`. The display-only test produces
`mixos-lk-display-test.img`; the legacy alternate produces
`mixos-lk-nv3051f.img` and `mixos-lk-nv3051f-display-test.img`.
The power test produces `mixos-lk-power-test.img`. It stays in LK with the
panel disabled and does not load the boot image. Its indicator is red when
the inherited PMIC reports charger input, green when it reports battery-only
operation, and blue when the PMIC link is unreadable. UART logs record the
preloader boot reason, watchdog mode, and separate USBDL and RESET_CTL values
before and after clearing the download request. Both reset registers and the
charger, RTC and retained gauge registers are sampled once per second. The
only charger writes are the normal conditional watchdog service. This diagnostic
does not change current limits, voltage thresholds or battery protections.
After confirming the LK slot and preserving a recovery image, observe whether
the indicator stays green with the cable removed. Restore the release LK after
the test. If the test also loses power, compare with the original LK and boot
image and check the battery supply under load before altering the preloader.
For developer investigation of a black LCD, the display-only image can establish
whether a steady white screen appears once installed through an independently
verified LK recovery workflow. It is not a normal `flash ... diamond` input.
The display test uses the
original Microsoft MVIILoaderLK 128 KiB memory window and cache-disable entry
sequence. It disables OVL memory layers and paints a white ROI background,
with RDMA direct-link scanout to isolate the panel and display path from DRAM.
It skips UART accesses, post-scanout probes, the boot splash and Linux loading.
The test keeps the CPU active after display initialization to isolate power loss
associated with entering WFI. The three indicator LEDs use the measured board
GPIOs (47 red, 48 green, 49 blue), active low. LK initializes all three off,
then selects exactly one color: blue during initialization, green after a
successful display test or immediately before entering Linux, red on failure.
Both normal and diagnostic LK use the
board-reference watchdog initialization and clear the BROM download flag at LK
entry using the Microsoft reset sequence, preserving unrelated reset-control
bits and checking the download bits after the write. A return to BROM before LK entry
cannot be corrected by these routines.
The r14 `flash` interface leaves the device in download mode by default.
Explicit `--reboot` uses the existing normal-boot completion only after all
image ranges pass readback verification. Failed or canceled operations never
request that completion, and automatic recovery resets remain disabled.
A matching resident feed session is reused automatically after
a fresh HELLO exchange; a fresh BROM session loads the package's payload.
Preloader mode requiring a reset is refused with manual-entry guidance.
The preloader header is the MTK `LK` format and entry is `0x81e00000`, taken from
the original MVII LK source. The loader currently uses the reference BOOTIMG
USER address `0x01f40000`, with a 9 MiB limit. A white screen has been observed
on the physical handheld, followed by shutdown. Sustained scanout and Linux
handoff remain to be verified.

LK and Rust init share an allocation-free faceted diamond renderer. Eight
white and silver faces assemble as display initialization, image reading,
kernel loading, ramdisk loading, verification, Linux entry, device setup
and dashboard launch advance. The caption describes the current phase,
including storage detection. The Linux serial console keeps the framebuffer
cursor disabled. Fatal LK errors display a red heading and a specific error
caption for header, bounds, component, digest, kernel, ATAGS, eMMC I/O or
panic failures. UART0 at 115200 baud (8N1) reports the display and boot stages
even if the LCD cannot start. Display initialization errors and RDMA frame timeouts are logged. The normal
loader attempts to boot Linux anyway. A frame timeout does not establish that
scanout is working.

### Historical bootloader bring-up notes

The source-built LK belongs to UBOOT, separately from the kernel container in
BOOTIMG. Its installation requires independent verification of the live UBOOT
boundary, original preloader entry and complete original UBOOT/BOOTIMG backups.
The historical reader's `scatter-fallback` values were reference offsets, not
proof of a live named partition map. Reference geometry must never substitute
for the actual board's original firmware and measured layout.

The minimal r14 flasher exposes only the board's Diamond boot image and apps
image. It does not install LK, write the preloader, accept arbitrary raw writes
or expose the old reader/reset commands. The former raw-offset examples and
manual reuse options have been retired from this guide. The sole public reboot
option is `--reboot` after verified success. Preserve the
existing compatible bootloader when using the normal commands below.

A failed BOOTIMG transfer can leave a header with incomplete contents; LK
rejects such an image. Rerun the same `flash j36-ultra diamond` command in
manual BROM/download mode. The tool automatically compares and verifies image
ranges, so no resume or reuse option is needed. Wait for complete verified
success before powering on.

For developer recovery, `LK_STOCK_RECOVERY=1 make lk` still packages the local
original firmware backup as `mixos-lk-stock-recovery.img`; see
[firmware provenance](../../MVII/lk/stock/README.md). Diagnostic and original
bootloader artifacts require a separate board-verified recovery procedure.
They are not substitutes for the manifest-selected release `boot.img`.

## Networking build dependencies

The release media build requires an ARMhf sysroot at
`$J36_WORK_DIR/armhf-chroot` (override with `J36_ARM_SYSROOT` in the Linux
build environment). The current build uses the Debian 13 ARMhf packages
`wpasupplicant`, `dhcpcd-base`, `libssl3t64` and their dependencies. The
flash debug service links statically with ARMhf `musl-dev`. The builder
uses the sysroot copy or caches the package from its Debian indexes.
The image includes only the required binaries, ELF libraries and package
copyright notices. Kernel-only builds do not require the networking sysroot.
Wi-Fi scanning, password entry and saved-network reconnection are implemented;
The DHCP client starts after association, uses a bundled IPv4 lease/DNS hook,
and restarts after failure. Physical connectivity and lease acquisition still
require validation.

## Mali-450 build

`make` and `make j36-ultra` build the same `mixos-apps.img` using Mesa 24.3.4
with only the Lima driver, EGL, GBM and GLES2. The build uses the existing
ARMhf sysroot at `$J36_WORK_DIR/armhf-chroot` (or `J36_ARM_SYSROOT` in the
Linux build environment). It requires ARMhf libdrm, expat, zlib and libc
development files, an ARM hard-float GCC/G++ cross compiler, Meson, Ninja,
pkg-config, Python Mako/PLY/Jinja2, Bison and Flex. The sysroot is used for
build dependencies and the small runtime ELF closure. Its root filesystem is
never copied to the media image. Kernel-only builds do not require
these Mesa dependencies.

The release always includes the Lima runtime, with framebuffer fallback during GPU startup or recoverable rendering errors. The prior Mali build was confirmed on hardware. Previously built diagnostic images are archived outside the release package. The complete build publishes the LK, boot and apps images, flasher payload and signed update in `build/package/arm/j36-ultra/`. The J36 has two four-core clusters. Release firmware starts both clusters in sequence once PMIC telemetry permits. `J36_APP_SMP=mp0` selects a four-core diagnostic build. The input driver exposes a debounced EV_SW headphone insertion switch when `j36,headphone-detect-pad` is provided on `gamepad-input`, with `j36,headphone-detect-active-low` for inverted polarity. The pad must already be configured as an input. No GPIO is assigned until the wiring or ACCDET registers are verified.

## Deployment

Run the following from the repository root. Use `make` or `make j36-ultra` for
the accelerated release. Normal builds compile the native host tools as part
of the command; a separate `make tools` step is unnecessary. macOS starts the
required Multipass service and VM automatically and may prompt for sudo when
the service needs starting. Use the boot and apps images from the same release
for installation.

```sh
make j36-ultra ARCHITECTURE=32 -j16
(cd build/package/arm/j36-ultra && shasum -a 256 -c SHA256SUMS)
```

Both boards use the same primary package filenames. The J36 directory contains:

| File | Purpose |
| --- | --- |
| `boot.img` | Compiled kernel/DT and embedded Diamond bootstrap; selected by `flash j36-ultra diamond`. |
| `mixos-apps.img` | Compact ext4 apps runtime; selected by `flash j36-ultra apps`. |
| `firmware-version.txt` | Release version identification. |
| `release.json` | Portable board, kernel, image, loader and partition binding. |
| `SHA256SUMS` | Checksums for the complete clean package. |
| `MVIIFlash.bin` | Board feed payload selected automatically by `flash`. |
| `mixos-lk.img` | Source-built LK artifact for separately validated bootloader bring-up. |
| `update.ctw` | Signed release update for the existing device updater. |

The kernel, DT and driver reports, image receipts, source identity, dashboard
intermediates and other build evidence are in `build/reports/arm/j36-ultra/`.
Reports have their own checksums and `release-binding.json`; the portable
flash package does not depend on paths into these reports or the VM stage.
Publication replaces the package/reports pair only after complete validation,
and retains the previous pair under the board stage's `previous-releases/`.
The equivalent Alcatel target follows the same layout and automatically
prepares its matching BusyBox as part of `make alcatel-pixi7`.

### SD library and PC transfer mode

The handheld boots from eMMC with an empty SD slot. Insert an ext4 microSD for Games, Media and Downloads. For an unsupported card, the dashboard shows its label and total capacity. Press A to continue and Y to confirm a full-card wipe, or B to keep all files. Initialization erases every addressable sector, including all partitions and the space between them. MixOS issues native SD erase commands in aligned ranges and checks the edges of each range against the card’s advertised erased value. Cards without working native erase support use kernel zero-fill. Keep the card inserted until formatting finishes. MixOS creates one ext4 filesystem directly on the whole card and prepares the PC-readable VIRTUA share inside it.

Choose PC Mode in the USB attachment dialog to give the computer exclusive access to VIRTUA. The SD is ext4. The PC-readable FAT32 volume lives in `storage/share.img` inside it. Standard mode mounts that volume at `/share`. OTG disks are discovered independently.

Debug deployments and their manifests live on the removable SD. The handheld can receive and launch them while a computer owns the FAT volume, then publish them under VIRTUA Games when local access resumes. New cards reserve about half their capacity for VIRTUA. On older cards the firmware can resize the offline VIRTUA volume. It verifies both FATs and the directory tree, copies live data into a smaller image, and publishes that image atomically. The original volume stays in place if validation fails or there is insufficient workspace. Device restore clears earlier internal deployments and keeps the SD intact.

### Signed release updates

Follow the [pendrive update and recovery instructions](../../README.md#pendrive-updates-and-recovery) to install from USB or enter the recovery menu with both volume buttons.

### Wired gamepad and hubs

Connect the OTG port to a computer with a data cable and highlight **Gamepad** in the connection prompt. GIP is selected initially. X switches between GIP and HID, and A starts the selected protocol. The handheld displays the connection state and sends its buttons, D-pad, triggers and both sticks. In GIP mode, tap **MENU** to switch between the front view and the live input test. Hold **MENU** continuously for five seconds to return to PC mode. In HID mode, **MENU** returns to Settings.

Use **Standard mode** when the handheld is hosting a hub. Storage reports the hub as soon as it enumerates and lists mounted downstream drives. Linux handles compatible controllers on the downstream ports. HDMI mirroring through a USB graphics adapter requires a chipset supported by the bundled Linux `udl` driver. USB-C hubs that route DisplayPort Alt Mode require a DisplayPort source in the handheld hardware.

Compressed RAM swap has priority 100. Disk swap has priority 10 and uses verified internal userdata, leaving 256 MiB free when allocated. **Settings → Device Info** shows total and free swap.

### Settings and clock

Use the D-pad or keyboard arrows to navigate the Home carousel. The Xbox sphere pulses when selected. Open Games or Media to browse folders in the same list layout as Storage. Games opens Linux ARM executables in the selected folder. Both explorers offer Downloads and mounted removable drives.

Media streams from the public FAT volume in PC mode and opens local files in Standard mode. Audio plays at 48 kHz stereo. Video presentation follows the audio clock. Use the D-pad to focus playback controls, A to activate a control and B to close the player.

For a high-resolution MP4, `build/package/tools/mixos-media movie.mp4 --directory /Volumes/VIRTUA/media` creates a 640×480-bounded companion beside the original, preserving its aspect ratio and limiting video to 30 fps. The tool uses FFmpeg and FFprobe on the computer. Opening the original uses its companion when the stored source length and sampled contents match. A missing or stale companion plays the original.

Inside a Storage volume, highlight a file or folder and press Y to open Copy,
Cut, Paste and Delete. Navigate to the destination folder before choosing
Paste. Pendrives appear automatically.

Browser runs Firefox ESR from the private application volume in PC and Standard modes. It fills the display, resizes above the on-screen keyboard and returns to full height on dismissal. The left stick moves the pointer, A clicks and B right-clicks. Y opens the address keyboard, X opens text entry. With the keyboard open, Select toggles Shift, holding Select locks it, and Start presses Done. MENU opens the application controls. Downloads go to the public downloads folder when the Library is mounted locally.

On the Dashboard, Enter selects, Esc goes back and Tab opens the available options or app manager. While an app is in the foreground, it receives the USB keyboard directly. Press **Command+M** or **Windows+M** to open app management. The handheld **MENU** button also opens app management.

**Settings → Restore** offers two resets, each with two confirmations. Settings resets Dashboard preferences. Device also clears saved networks, paired computers, browser profiles and internal Files, then returns to setup after restarting. Both keep the VIRTUA library. Warm Boot defaults to On.

Press A, B, X or Y to change the boot diamond's color while the kernel loads.
The panel frame interrupt drives the early LK animation. The ARM decompressor advances the diamond as it consumes gzip input. The Linux splash
worker then targets 60 Hz during kernel initialization. Move either stick up to
enlarge the diamond or down to shrink it. LK, Linux and PID 1 pass on the last
rotation angle, zoom and tint at each display handoff.

On first use and whenever the system clock is invalid, the dashboard requires
UTC date/time setup before the menus and game launches become available. Use
Left/Right to choose a field, Up/Down to edit it and A to continue. The clock
is applied to the running system and saved to the RTC when available. A failed
RTC write is reported; a clock lost at the next boot prompts again. The setup
flag is stored with settings via atomic replacement and filesystem sync. If
settings storage is unwritable, the configured clock is usable for that session
and the dashboard reports the persistence failure. A completed setup can be
edited later in Settings > Date / Time (B cancels).

Wi-Fi refreshes the network list when scans complete and keeps scanning after
you leave the panel. Selecting a secure network opens a mobile-style QWERTY keyboard. Use the
D-pad to focus keys and A to type, Shift for uppercase, 123 for digits and
symbols, X to delete, Y to reveal/hide the password and B to cancel. Select
DONE to connect after entering at least eight characters. All printable ASCII
characters are available across the three keyboard pages.

Volume keys show the global volume overlay. Audio Output cycles through Auto,
Speaker and Headphones. Auto queries a Linux `SW_HEADPHONE_INSERT` evdev switch
or `HEADPHONE` extcon state and routes audio on insertion/removal, including
while games run. The current J36 driver has no verified ACCDET or GPIO jack
sensor, so Auto reports the unavailable sensor and uses its saved fallback
route until a supported driver exposes detection. Manual routing remains
available. Physical jack detection requires hardware validation.

### Power menu

Tap Power for screen-off standby, and tap again to wake. The current game
process group is paused and charging and USB services remain available. Hold
Power for about one second to open the Shutdown, Reboot or Suspend menu. You can
also open it from Settings > Power. Use Up/Down to choose, A to confirm and B to
cancel. With the menu open, release Power and hold it again for two seconds to
request shutdown. True suspend-to-RAM requires a verified PMIC wake
interrupt. Shutdown and reboot close the USB gadget before syncing and
unmounting storage, without rewriting a live LUN or requiring PC interaction.
Host writes that have not reached the device cannot be recovered; safely ejecting
on the PC beforehand remains preferable. Shutdown completes the kernel power-off sequence whether DC is connected or unplugged. Both LK and Linux wait for the power key to be released before cutting the rail.

A short Power press in the Dashboard blanks the display and pauses the foreground application. Press a controller or keyboard key to see the battery gauge for 15 seconds. Power returns to Home. A paused application is available in Recent Apps.

### Power-cycle recovery

An interrupted startup marker enables CPU recovery for one boot and is consumed
immediately. Storage initialization remains active during recovery. A normal
startup clears its marker after the first dashboard frame, including the setup screen.
Manual shutdown and reboot also clear it.
LK reports fatal errors over UART. Init logs a Dashboard crash and relaunches it on the framebuffer. Two consecutive unsuccessful relaunches during startup trigger a controlled shutdown. Linux saves panic records in ramoops. The next Linux boot archives the
records on microSD and opens the Dashboard in recovery mode.

The J36 preloader checks the live power key at cold startup. On a battery
start, LK checks the RTC power hold before drawing the splash and restores it
if the latch is clear. Linux sets the stock kernel-init flag during watchdog
probe so the preloader can clear its failure counter after a hardware reset.

A USB charger wake after shutdown or a crash opens the charge park screen in LK, including a watchdog reset while the cable is attached. Selecting Restart writes a one-use request that LK consumes before loading Linux. This also applies when Warm Boot is enabled. A power-key start opens MixOS on battery or with DC attached. In charge park, release Power and hold it for two seconds to start. A confirmed reading below 15% keeps the device charging. Removing the charger while parked powers it off.

### USB debug bridge

Enable **USB Debug** in Settings from either storage mode. The saved preference starts the bridge whenever you choose PC Mode. Changing USB Debug starts or stops the paired service on the existing USB connection. An open VIRTUA volume keeps its mount. Connect the OTG port to the computer. Each new powered connection asks for a mode. The firmware exposes a CDC ACM serial port alongside VIRTUA. The flash Dashboard can serve live diagnostics with the app card removed. In Device Info, “Service ready” means the device-side process is running. “configured” in USB link means the host completed enumeration. Turn off USB Debug to stop diagnostics while keeping VIRTUA available. Selecting Standard mode ends the PC session and restores OTG host operation.

Run these commands from the project root on macOS or Linux. The client uses OpenSSH’s `ssh-keygen` for its dedicated Ed25519 identity. Windows also needs Python, pyserial and OpenSSH Client.

```sh
python3 tools/mixos-debug.py devices
python3 tools/mixos-debug.py pair
python3 tools/mixos-debug.py status
python3 tools/mixos-debug.py kernel --follow
python3 tools/mixos-debug.py browser --follow
```

The handheld displays the computer name and a short fingerprint of its public key. Compare the fingerprint with the terminal, then press **Y** on the handheld to trust the computer or **B** to deny it. Use `pair --name "Studio Mac"` to choose the display name. MixOS remembers the public key in internal preferences and asks the computer to sign a fresh challenge for each connection. With internal storage offline, approval lasts for the current boot. Run `unpair` to revoke this computer. The host private key stays under the user's MixOS debug configuration directory.

The commands `power`, `usb`, `pc-log`, `media`, `dashboard-crash`, and `last-kernel` expose additional read-only diagnostics. Logs return up to 64 KiB per snapshot. Use `--port` to select between multiple handhelds. Follow mode reconnects after a cable interruption. LK has its own bootloader console.

BOOTIMG includes the USB bridge service. An existing writable MixOS microSD with the private X11 app runtime can be used for transfers and app deployment. Use `push LOCAL REMOTE` for a file or a directory tree, including empty directories. The contents of a local directory go directly inside REMOTE. Use `pull REMOTE LOCAL` to retrieve an exchange file. Remote paths are relative to the private exchange on the MixOS system volume. Apps see it at `/tmp/bridge-files`.

In Power Engine, select the paired Virtua device and press **Play**. The editor builds the current project, selects its Linux export template using the device architecture, installs the app and follows its output. Interactive debugging uses the same deployment path. The J36 Ultra reports ARMv7 hard-float.

From the command line, deploy a single ARMv7 ELF with `deploy EXECUTABLE APP_ID` or a directory with `deploy DIRECTORY APP_ID --exec relative/path/to/program`. The bridge validates the executable before publishing the package. The Dashboard starts it in the package directory under the unprivileged X11 runtime. Absolute paths, traversal and symbolic links are rejected during package transfer. A running package retains its files until it closes.

The release includes an X11 demo and sample data in `examples/usb-debug`. These commands transfer the directory, install its executable, launch it, and follow both output streams. The demo displays both sticks and live button states through SDL GameController, and prints button presses to the paired terminal. Use MENU, Command+M or Windows+M to open app management.

```sh
tools/mixos-debug pair
tools/mixos-debug push examples/usb-debug demo-files
tools/mixos-debug deploy examples/usb-debug demo --exec hello --run --follow
```

Pass literal launch arguments with repeated `--arg=VALUE` options. Apps can read `MIXOS_DEBUG_APP_ID` and `MIXOS_EXCHANGE`. Use `run demo --follow` to launch the installed app again and `logs demo` to read its latest output. Standard output and standard error reach the corresponding terminal streams. A follower keeps its launch ID and byte offsets across USB reconnects. `devices --json` reports each Virtua as Linux ARMv7 hard-float, including its numeric firmware version, serial number and pairing status. `app-status APP_ID --json` reports the running PID and latest exit code. `stop APP_ID` asks the Dashboard to close the selected app. The Dashboard retains up to eight launches in memory with 64 KiB per stream.

Once the handheld displays the message, retrieve the result.

```sh
tools/mixos-debug pull result.txt result.txt
cmp examples/usb-debug/expected-result.txt result.txt
```

The demo writes its result after X11 displays the message. The bridge checks each file's length and CRC32. A successful upload replaces the destination atomically. `status` reports LK load time, Linux time to the first Dashboard frame, and the settings volume. The boot packer measures the ramdisk against the remaining bytes in the 9 MiB BOOTIMG slot and reports the selected compression.

If startup repeatedly loses power, disconnect OTG accessories and use a charged,
fitted battery. The normal `flash j36-ultra diamond` action rewrites and verifies
only the release BOOTIMG; LK and removable-media contents are preserved. The
historical `boot-novbus.img` diagnostic disables OTG power sourcing, Wi-Fi and
GPU initialization and is a developer artifact outside the normal release
selection. Battery-free operation is unverified; do not remove the battery to
test a boot-looping device.

### CPU diagnostics

For the reported scheduler stack corruption, `boot-1cpu.img` and `boot-4cpu.img`
provide the same kernel with `maxcpus=1` and `maxcpus=4` respectively to isolate
SMP and second-cluster bring-up. These historical developer artifacts are
outside the manifest-selected release; the minimal flasher does not accept
an arbitrary image override. Stack protection remains enabled. The root cause
is unconfirmed.

### Flash the J36 Ultra

The handheld must already have its compatible MT6592 preloader and the MixOS
MVII LK port described above. `diamond` selects this release's Android/MTK
`boot.img` for BOOTIMG; `apps` selects `mixos-apps.img` for ANDROID. The tool
checks the MT6592 identity and supported board bounds, and checks the live
MBR/EBR apps-slot mapping before an apps write. The standalone `zImage` and
`mixos-lk.img` are not inputs to these normal actions.

1. Build the release with `make j36-ultra ARCHITECTURE=32 -j16`. Keep its
   `release.json`, checksums and loader beside the images. The root launcher
   builds the native tool if it is missing.

2. Start the write command and wait for `Waiting for ...`, then connect one J36
   in its verified manual BROM/download mode. The command waits indefinitely;
   Ctrl+C cancels. An already
   running matching feed session is detected automatically. On macOS the
   backend uses libusb and does not need a serial device node; on Linux it
   selects the unique matching MediaTek serial interface. Run:

   ```sh
   ./flash list j36-ultra
   ./flash j36-ultra apps --yes
   ./flash j36-ultra diamond --yes --reboot
   ```

3. Run the second write only after the first reports success. `--yes` skips
   the `FLASH` prompt; omit it for confirmation before device waiting. Image
   hashing and copying finish before waiting as well. The tool supplies the
   package's payload, checked partition offset and minimal image length.
   It compares the target ranges, skips matching data, writes changed ranges
   and verifies them by readback. There are no user-supplied raw offsets,
   payload arrays, reuse/resume flags or reboot options.

4. Use `--reboot` on the final image to request normal boot after verified
   success. Omit it to turn the device off and on manually. Failed verification
   and cancellation do not request a reboot. A failed write is not automatically
   replayed. If a connection is interrupted, keep the image
   unbooted, reconnect the same device in its verified download mode and rerun
   the same command. Package and readback checks remain mandatory with `--yes`.

If the device presents preloader mode that would require a reset to enter
BROM, the command stops with manual-entry instructions. It does not silently
change to a different loader or reset another USB device. Disconnect other
MediaTek devices when automatic selection reports an ambiguous match.

For a local package check without opening USB, run:

```sh
./flash j36-ultra apps --dry-run
./flash j36-ultra diamond --dry-run
```

See [FLASHING.md](../../FLASHING.md) for the small shared interface and the
Alcatel Qualcomm equivalent. The former standalone `mvii-flash` and `qdl`
command recipes are not part of the r14 workflow.

### Runtime notes

The device mounts the selected medium read-only; store game save data through an explicitly
provided writable storage location if your games need it.

Use a fitted battery when sourcing VBUS from the J36 OTG port. The MT6592 USB
PHY holds the charger comparator while sourcing VBUS. For a self-powered hub,
the kernel command-line option `mixos.usb=novbus` sets the PHY's VBUS parameter
to zero. The default is host VBUS enabled for a directly connected pendrive.
Use trusted removable media and games, as the current minimal runtime runs them with
system privileges.

## Build and validation

```sh
make j36-ultra ARCHITECTURE=32 -j16
(cd build/package/arm/j36-ultra && shasum -a 256 -c SHA256SUMS)
(cd build/reports/arm/j36-ultra && shasum -a 256 -c SHA256SUMS)
```

`make kernel` is an optional kernel-only development build. It publishes
compiled evidence in the reports directory and a nonflashable release manifest
with no boot/apps images in the package directory. The preceding complete
release remains archived under `previous-releases/`; rebuild the normal target
before using its normal flash commands.

The Linux builder retains the existing MT6592 patches and compiles its J36
modules. Media packaging verifies ARM ELF headers, absence of a dynamic
interpreter, the dependency closure and load order, the BOOTIMG size and ext4
filesystem consistency. The Rust programs are under `rust/`. No third-party
Cargo dependencies are required.

`mvii-board/` contains the vendored board data and provenance. The
`sync-mvii-board.sh` utility can refresh it from a compatible external source
directory supplied using `J36_DRIVERS_DIR`. The original Power Engine firmware
source tree is no longer required for a MixOS build. Board-only diagnostic
sources in `tools/` are kept for hardware bring-up and do not ship in the
minimal image.

The build checks the release image with e2fsck and SHA-256 verification.
The image includes the Mesa 24.3.4 GBM backend and its ARM library
closure, verified with the bundled dynamic loader under QEMU. Real hardware
boot, controller behavior, GPU acceleration and game compatibility are pending
on-device testing.
