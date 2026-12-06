# J36 Ultra — MT6592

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
   discovers the private app volume by its MixOS marker, preferring microSD.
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

The release loader is `build/package/j36-ultra/mixos-lk.img`. Optional diagnostic loaders, including `mixos-lk-headless.img`, are in `build/stage/j36-ultra/diagnostics/`. The display-only test produces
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
For a black LCD, use the display-only image in the installation procedure below
and observe whether a steady white screen appears. The display test uses the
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
The bundled MVIIFlash payload clears and reads back both download-request
registers before a normal post-flash watchdog reset. A failed verification
reports an error and cancels the reset. When updating from an older payload,
start the first transfer with `-mtk-feed-reuse=false` so the corrected payload
is loaded. Later transfers in the same session may reuse it.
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

Before installing the replacement, independently verify the live UBOOT and
BOOTIMG locations against the original firmware/partition map and back up the
entire original UBOOT partition. The current scanner's `scatter-fallback`
entries are reference offsets, so they do not establish the live named layout.
For the board with the previously reported reference layout, these commands
are read-only probes:

```sh
build/package/tools/mvii-flash read -root tools -device auto -partitions
build/package/tools/mvii-flash read -root tools -device auto -reuse \
    -address 0x1d40000 -length 0x200
```

Confirm the header, payload length, actual partition boundaries and original
preloader load address before writing LK. After independent verification, read
back and save the full UBOOT and BOOTIMG slots. A failed BOOTIMG transfer can
leave a valid header with incomplete contents. The new LK will reject that
image. Use the BOOTIMG-only flashing instructions below to recover it and
compare the image readback before replacing LK. Keep both original backups.
The source-built loader is installed in UBOOT separately from the kernel
container in BOOTIMG.

Once the live partition map and preloader entry have been independently
confirmed, install the graphical MVII port. The headless image is available for isolating
the kernel handoff if display bring-up fails.
For the reference UBOOT layout, the following example backs up the slot,
stages the loader and checks every byte of the written image:

```sh
UBOOT_OFFSET=0x1d40000 # Set only after confirming the live UBOOT address.
UBOOT_SIZE=0x200000  # Set to the verified live partition size.
IMAGE=build/package/j36-ultra/mixos-lk.img
build/package/tools/mvii-flash read -root tools -device auto \
    -address "$UBOOT_OFFSET" -length "$UBOOT_SIZE" -output original-uboot.img
# Verify the backup and BOOTIMG before continuing. Reconnect in download mode.
build/package/tools/mvii-flash -backend mtk-serial -device auto \
    -image "$IMAGE" -mtk-feed-payload tools/boot/MVIIFlash.bin \
    -mtk-feed-part user -mtk-feed-reuse -raw-offset "$UBOOT_OFFSET" \
    -raw-length minimal -mtk-feed-reboot=false
build/package/tools/mvii-flash read -root tools -device auto -reuse \
    -address "$UBOOT_OFFSET" -length "$(wc -c < "$IMAGE" | tr -d '[:space:]')" \
    -output lk-readback.img
cmp "$IMAGE" lk-readback.img
```

Power-cycle the board after both LK and BOOTIMG compare successfully. Insert
prepared external media for the dashboard. The optional headless loader reports
handoff via UART. MixOS LK images require an explicit UBOOT offset and default
to staging without rebooting. They do not write the legacy MVII diagnostic
boot-status sector.

For emergency recovery only, `LK_STOCK_RECOVERY=1 make lk` packages the local
original firmware backup into `mixos-lk-stock-recovery.img`. See
[firmware provenance](../../MVII/lk/stock/README.md). Its installation uses the
same independently verified UBOOT slot and byte-for-byte readback procedure.

### Resume an interrupted raw read

If a long USB read disconnects, the flasher retains received sectors in a
range-specific `.partial` file. Repeat the exact address, length and output
with `-resume` after reconnecting the same unchanged device in download mode.
For example, for the previously reported boot image length:

```sh
build/package/tools/mvii-flash read -root tools -device auto \
    -address 0x1f40000 -length 0x7fc800 -output boot-readback.img
# Following an interrupted read with a partial file:
build/package/tools/mvii-flash read -root tools -device auto \
    -address 0x1f40000 -length 0x7fc800 -output boot-readback.img -resume
cmp boot-readback.img build/package/j36-ultra/boot.img
```

The resume operation checks samples from both ends of the saved prefix. It
requires the same unchanged device; it does not establish that every prior
sector is still current. Only a complete read replaces the requested output.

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

`make` and `make mali` build the same `mixos-usb.img` using Mesa 24.3.4
with only the Lima driver, EGL, GBM and GLES2. The build uses the existing
ARMhf sysroot at `$J36_WORK_DIR/armhf-chroot` (or `J36_ARM_SYSROOT` in the
Linux build environment). It requires ARMhf libdrm, expat, zlib and libc
development files, an ARM hard-float GCC/G++ cross compiler, Meson, Ninja,
pkg-config, Python Mako/PLY/Jinja2, Bison and Flex. The sysroot is used for
build dependencies and the small runtime ELF closure. Its root filesystem is
never copied to the media image. Kernel-only builds do not require
these Mesa dependencies.

The release always includes the Lima runtime, with framebuffer fallback during GPU startup or recoverable rendering errors. The prior Mali build was confirmed on hardware. Previously built diagnostic images are archived outside the release package. The complete build publishes only the LK and boot image in `build/package/j36-ultra/` and the media image in `build/package/mixos/`. The J36 has two four-core clusters. Release firmware uses the first cluster. Diagnostic builds with `mixos.smp=staged` can also bring up the second cluster. The input driver exposes a debounced EV_SW headphone insertion switch when `j36,headphone-detect-pad` is provided on `gamepad-input`, with `j36,headphone-detect-active-low` for inverted polarity. The pad must already be configured as an input. No GPIO is assigned until the wiring or ACCDET registers are verified.

## Deployment

Run the following from the repository root. Use `make` or its compatibility alias `make mali` for the accelerated release. Use artifacts from the same build
for the boot image and removable media, especially when using Mali kernel modules.

```sh
make             # or: make mali
make tools
(cd build/stage/j36-ultra/artifacts && shasum -a 256 -c SHA256SUMS)
```

### Prepare the USB without flashing it

The same procedure works for a microSD card, including its existing ext4
partition. Use the card reader device shown by `lsblk` (for example
`/dev/mmcblk0p1` or `/dev/sdb1`).

Use an existing writable ext4 partition on a USB pendrive or SD card with sufficient free
space. The current Rust loader supports ext4; FAT32 and exFAT are not supported.
If the medium has no ext4 filesystem, use another ext4 volume or back up its
contents before preparing one separately. No partitioning or formatting is
needed for an existing ext4 volume.

On Linux, identify the removable-media partition (for example `/dev/sdb1`) using:

```sh
lsblk -o NAME,SIZE,FSTYPE,LABEL,MODEL,TRAN,MOUNTPOINTS
```

Replace `/dev/sdX1` below with the actual USB or SD partition. If it is already
mounted, use its existing mount point instead of mounting it again. Mount the
source image read-only and copy its files to the media filesystem:

```sh
IMAGE=build/package/mixos/mixos-usb.img
USB=/dev/sdX1
SRC=/mnt/mixos-source
DST=/mnt/mixos-usb

sudo mkdir -p "$SRC" "$DST"
sudo mount -o loop,ro "$IMAGE" "$SRC"
sudo mount -t ext4 "$USB" "$DST"
sudo mkdir -p "$DST/games" "$DST/system" "$DST/config" "$DST/storage"
# Migrate legacy state before activating the new layout; retain any existing destination.
for pair in 'mixos.settings:config/settings' 'mixos.wifi.conf:config/wifi.conf' 'mixos-share.img:storage/share.img' 'mixos-share.legacy.img:storage/share.legacy.img' 'mixos.expand:storage/expand'; do
    old=${pair%%:*}
    new=${pair#*:}
    if [ -e "$DST/$old" ] && [ ! -e "$DST/$new" ]; then
        sudo mv "$DST/$old" "$DST/$new"
    fi
done
sudo install -m 644 "$SRC/mixos.marker" "$DST/mixos.marker"
sudo cp -a "$SRC/system/." "$DST/system/"
sync
sudo umount "$DST"
sudo umount "$SRC"
```

The root contains `mixos.marker` (with the original version marker), `system/`, `config/`, `storage/` and `games/`. The runtime includes `system/bin/dashboard`, the mixer and audio player, `system/gpu/`, `system/assets/audio/`, drivers and networking. The copy procedure preserves existing games and user state. Add executable statically linked ARMv7 Linux games to the exported FAT share’s `games/` directory.

On macOS, use a Linux machine or Linux VM with access to the physical USB
drive or SD card, or a compatible writable ext4 driver. macOS does not natively mount
ext4 read-write. The image contents can also be extracted without mounting
using `debugfs` from e2fsprogs (`mkdir -p /tmp/mixos-files` followed by
`debugfs -R 'rdump / /tmp/mixos-files' "$IMAGE"`). Copy the extracted files to
the ext4 volume, preserving executable permissions and the GPU directory as
above. No raw image writer is necessary.

### Flash the USB image with automatic expansion

Use a raw image writer to write `mixos-usb.img` to the entire microSD card. This replaces its
existing contents, so back up any files first. Select the removable disk itself,
not a partition or the handheld's eMMC.

With the matching `boot.img` installed on the handheld, insert the SD card and power on. The Rust bootstrap detects the image's
`storage/expand` marker and expands the journaled ext4 filesystem in 256 MiB
steps to the full capacity of the removable disk. Expansion and public-library
creation run in a storage worker after the dashboard starts. On microSD, the
gadget is bound only after the backing volume is complete and synchronized.
Optional GPU and Wi-Fi probes wait for the storage worker to finish. The SD slot uses polling and a conservative
25 MHz bus clock during storage recovery.
The image uses ext4 directly on the disk without a partition table, so no
partition-table changes or external resizing utility are needed.
Keep the medium connected and the handheld powered during expansion. After
completion, the dashboard uses the writable volume for its settings and updates
the Storage browser automatically. Copy games into the public FAT32 `games/`
directory using PC transfer mode.

On later boots, the `expanded-v1` marker skips expansion. An `expanding-v1`
marker resumes from the actual filesystem size. A failed attempt is recorded
as `resize-failed-v1` and retried automatically. For a USB boot disk, mount the raw ext4 disk in Linux and write `whole-disk-v1`
followed by a newline to its `storage/expand` file. Existing partitioned media
and file-copy installations are excluded from automatic expansion. The UART
log reports elapsed time at base-module readiness and dashboard launch.

### PC transfer mode

Boot the updated `boot.img` with an ext4 microSD dashboard. Standard mode is active by default on fresh installations, with Home available during preparation. Select PC mode in Settings to export the public volume. MixOS
automatically expands the SD if needed, reserves half of the available ext4
bytes (rounded down to a sector) for `storage/share.img`, and initializes the
public directories. The SD-backed PC reader starts enumeration after expansion and FAT initialization finish and MixOS has exclusive access to VIRTUA. The controller restarts USB enumeration after cable removal while the
backing LUN stays open. MixOS uses the persistent MBR signature for the USB
serial and adds a signature to older images that lack one. The OTG boost stays
off in PC mode. Existing
FAT32 volumes are relabeled VIRTUA in place. No reboot is required after expansion. It uses a 1 MiB-aligned MBR FAT32 partition
with two FATs, backup boot sector and FSInfo. The backing disk must be at least
36 MiB and fits within the MBR limit of 2 TiB. The share keeps its capacity on
later boots. A legacy 64 MiB unpartitioned share is preserved as
`storage/share.legacy.img` when a new share is created. Copy any needed files from
that backup separately in Linux.

Connect the PC to an idle OTG port to switch automatically. If an adapter signals host mode while the computer supplies VBUS, the handheld keeps its 5 V output off and displays **Check USB adapter**. MixOS checks for external OTG VBUS between idle scans and confirms a computer when the USB host resets the armed gadget. Selecting Standard with a computer still connected postpones the next
automatic switch until the cable is unplugged. The Storage card displays
`PC MODE / CONNECTED` after USB configuration. Copy games to
`VIRTUA/games`. The gadget reconnects automatically and transient binding
errors are retried in the background. `config/pc-mode.log` records the latest
export status and USB link state. Each powered OTG attachment offers **Charge Only**, **PC Mode**, and **Gamepad**. Select PC Mode to export VIRTUA. Eject the volume before unplugging while the host has outstanding writes. Disconnecting returns the handheld to Standard mode. In Standard mode, MixOS mounts the public FAT partition locally
at `/share`. It contains `games/`, `media/` and `downloads/`. The native ext4
and internal eMMC stay private.

PC mode requires the dashboard to reside on microSD. It can negotiate high-speed
USB and uses DMA for full bulk data packets sent to the computer. Standard mode
starts the OTG host while VIRTUA is being prepared. On a grounded OTG adapter it enables the local 5 V supply after verifying the upstream rail is clear. An externally supplied rail keeps the local boost off. Press Y at the volume list to retry an idle
port. Storage shows USB detection status and lists the
public Library and removable FAT, exFAT, NTFS3 and ext4 volumes. Volumes that
cannot be mounted writable remain available for reading. The boot disk and
internal eMMC are excluded. USB-only boot is attempted if SD discovery fails.
The PMIC attempts a synchronous BC1.2 classification of an already attached charger before MUSB loads, with valid input voltage and VBUS sourcing off. Failed comparator reads are treated as unknown and retried within the early probe window, with the charging watchdog serviced between attempts. The data pins are released before the USB controller initializes. Subsequent plug events retain the conservative 450 mA default until safe runtime classification is supported. The stock-derived board policy permits 1500 mA for classified dedicated and charging downstream ports, with voltage-sag feedback and gradual current increases. A 500 mA USB data port retains the 450 mA hardware step. The PMIC charge-current table ends at 1600 mA, independently of the 5000 mA signed-current telemetry range. Unclassified inputs retain the conservative setpoint and report the source rating as unavailable. A charger rated for 1–3 A does not establish the safe charging current of the board. Physical enumeration, source classification and charging still need hardware verification. The public FAT backing file is passed to the mass-storage module before UDC binding, and controller runtime power management is held active during enumeration.

### Wired gamepad and hubs

Connect the OTG port to a computer with a data cable and highlight **Gamepad** in the connection prompt. GIP is selected initially. X switches between GIP and HID, and A starts the selected protocol. The handheld displays the connection state and sends its buttons, D-pad, triggers and both sticks. In GIP mode, tap **MENU** to switch between the front view and the live input test. Hold **MENU** continuously for five seconds to return to PC mode. In HID mode, **MENU** returns to Settings.

Use **Standard mode** when the handheld is hosting a hub. Storage reports the hub as soon as it enumerates and lists mounted downstream drives. Linux handles compatible controllers on the downstream ports. HDMI mirroring through a USB graphics adapter requires a chipset supported by the bundled Linux `udl` driver. USB-C hubs that route DisplayPort Alt Mode require a DisplayPort source in the handheld hardware.

The SD installation uses compressed RAM swap first and reserves up to 512 MiB of private ext4 space for lower-priority disk swap when capacity permits. **Settings → Device Info** shows total and free swap. The swapfile resides on the system card outside the exported VIRTUA volume.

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

Enable **USB Debug** in Settings from either storage mode. The saved preference starts the bridge whenever you choose PC Mode. If a computer already has VIRTUA open through ordinary mass storage, eject VIRTUA and reconnect the cable when Settings prompts you. Connect the OTG port to the computer. Each new powered connection asks for a mode. The firmware exposes a CDC ACM serial port alongside VIRTUA. The flash Dashboard can serve live diagnostics with the app card removed. In Device Info, “Service ready” means the device-side process is running. “configured” in USB link means the host completed enumeration. Turn off USB Debug to stop diagnostics while keeping VIRTUA available. Selecting Standard mode ends the PC session and restores OTG host operation.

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
fitted battery. Recover only the BOOTIMG slot using the procedure below and
the rebuilt `boot.img` or a verified backup of a previously working BOOTIMG.
The LK and removable-media contents can be preserved. For further isolation,
`boot-novbus.img` disables OTG power sourcing, Wi-Fi and GPU initialization.
Use microSD for that diagnostic. Battery-free operation is unverified; do not
remove the battery to test a boot-looping device.

### CPU diagnostics

For the reported scheduler stack corruption, `boot-1cpu.img` and `boot-4cpu.img`
provide the same kernel with `maxcpus=1` and `maxcpus=4` respectively. Install
either in BOOTIMG using the procedure below to isolate SMP and second-cluster
bring-up. Stack protection remains enabled. The root cause is unconfirmed.

### Flash the J36 Ultra

The handheld requires the compatible MT6592 preloader and the MixOS MVII LK
port described above. Flash
`boot.img`, which includes Linux, the board DTB and the Rust bootstrap, to
**BOOTIMG only** on the internal eMMC. Its stock USER offset is `0x1f40000`
and capacity is `0x900000` (9 MiB). The standalone `zImage` is not an LK boot
image. Keep the bundled `tools/boot/MVIIFlash.bin` for flashing and recovery.

1. Charge the handheld, power it off, remove the dashboard media and
   connect it to the host with a data-capable USB cable in MTK BROM/preloader
   download mode. On macOS, the flasher uses libusb directly and discovers the
   device even when no `/dev/cu.usbmodem*` node exists. Disconnect other MediaTek
   devices. On Linux, identify the port with `ls /dev/ttyACM*` and substitute
   the actual path for `PORT` below.

2. Read the partition map and back up the original BOOTIMG:

   ```sh
   PORT=auto  # macOS; on Linux set the actual /dev/ttyACM* path
   build/package/tools/mvii-flash read -root tools -device "$PORT" -partitions
   build/package/tools/mvii-flash read -root tools -device "$PORT" -reuse \
       -part BOOTIMG -output j36-original-bootimg.bin
   ```

   The reader checks the disk header, verifies the observed USER capacity
   (0xe9000000 bytes on the tested board), and probes the legacy PMT at capacity
   minus 1 MiB (0xe8f00000 on that board), three nearby candidate locations,
   and the legacy MBR at 0x380000 if needed. A single CMD17 response with
   R1 `OUT_OF_RANGE` (bit 31, e.g. `0x80000900`) is expected when confirming
   the capacity boundary. There is no exhaustive disk scan. An unsupported
   or missing PMT is reported explicitly and reference offsets are marked
   `scatter-fallback`. The command also prints the boot image header at
   the discovered or reference BOOTIMG offset.

   To inspect the expected BOOTIMG header directly without scanning the map:

   ```sh
   build/package/tools/mvii-flash read -root tools -device "$PORT" -reuse \
       -address 0x1f40000 -length 0x800
   ```

   A valid Android boot header begins with `ANDROID!`. The raw read and named
   partition backup use bounded 64 KiB transfers.

   Verify that BOOTIMG is at `0x1f40000` with size `0x900000` and that the
   backup is 9 MiB. If the map reports `scatter-fallback`, independently
   confirm the original device's partition layout before proceeding. Stop if
   the mapping differs or the backup fails. Keep the backup somewhere safe.
   If the resident payload is lost, reconnect in download mode and retry the
   read without `-reuse`. On Linux, update `PORT` if its serial path changes.

3. Flash the new boot image using the stock BOOTIMG offset:

   ```sh
   build/package/tools/mvii-flash -backend mtk-serial -device "$PORT" \
       -image build/package/j36-ultra/boot.img \
       -mtk-feed-payload tools/boot/MVIIFlash.bin \
       -mtk-feed-part user -mtk-feed-reuse \
       -raw-offset 0x1f40000 -raw-length minimal \
       -mtk-feed-reboot=false
   ```

   Check the printed destination and transfer length before accepting the
   flasher's confirmation prompt. The length is the image size rounded up to
   512 bytes and must fit inside BOOTIMG. Do not use the full boot-chain bundle
   or flash the preloader, LK or other partitions. Keep the cable connected
   until the tool reports success.

   Connect the J36 Ultra directly to the host if a USB hub causes repeated
   preloader detection or transport errors. The flasher writes bounded 512 KiB
   transactions over one resident payload. After a USB drop, it first tries
   to re-establish the feed protocol with a fresh HELLO response, then falls
   back to a clean payload if necessary and retries the current transaction.
   If retries are exhausted, the error reports the completed byte count.

   Do not boot a partially flashed image. Re-enter download mode and repeat
   the command above with the additional `-mtk-feed-resume` flag. This compares
   every range with the original image, skips ranges whose actual eMMC bytes
   already match, rewrites mismatches and reads back the newly written ranges.
   The flag requires a raw BOOTIMG write with `-mtk-feed-reboot=false`.
   It does not depend on the acknowledged byte count from an earlier run.

   If the log repeatedly reports `MTK mode: preloader, BL version: 0x01`,
   the target has yet to enter BROM. The flasher waits 1.2 seconds after the
   watchdog reset, then polls for USB re-enumeration for up to two minutes.
   Transient preloader connections are released without repeating the reset
   or disabling their watchdog. The recovery log prints USBDL and RESET_CTL
   register readbacks before reset and if the preloader returns, when readable.
   If recovery fails, disconnect USB and fully power off the
   board, then reconnect in BROM download mode. On macOS, use the following
   command to check recovery before starting another flash:

   ```sh
   build/package/tools/mvii-flash -device auto -mtk-reset-to-brom
   ```

   This recovery command performs no eMMC writes. Wait for confirmation
   that the target is in BROM mode (BL `0xfe`), then rerun step 3. If the
   target still enters preloader, use the device's documented BROM entry
   procedure or explicitly select the legacy MediaTek Download Agent (DA).
   The DA can communicate with a stock preloader without resetting to BROM.
   Supply a compatible MT6592 loader and, if required for DRAM initialization,
   the original preloader from your exact board using `-preloader`.

   ```sh
   DA=/path/to/MTK_AllInOne_DA_mt6590.bin
   build/package/tools/mvii-flash -backend mtk-serial -device auto \
       -image build/package/j36-ultra/boot.img \
       -da-loader "$DA" \
       -raw-offset 0x1f40000 -raw-length minimal
   ```

   On Linux, replace `auto` with the detected VCOM device. The DA path
   checks the stock BOOTIMG slot bounds, probes the eMMC before writing,
   and reads back the complete transfer for SHA256 verification. It leaves
   the board in download mode. DA compatibility and DRAM initialization
   must be confirmed on the physical device; if either fails, stop and
   retain the original board firmware. A successful DA readback can be
   used in place of the separate native-feed readback in step 4.

4. Read back and compare the flashed image before booting:

   ```sh
   IMAGE=build/package/j36-ultra/boot.img
   LENGTH=$(wc -c < "$IMAGE" | tr -d '[:space:]')
   build/package/tools/mvii-flash read -root tools -device "$PORT" -reuse \
       -address 0x1f40000 -length "$LENGTH" -output j36-bootimg-readback.bin
   cmp "$IMAGE" j36-bootimg-readback.bin
   ```

   If necessary, reconnect in download mode (update `PORT` on Linux) before reading.
   A successful `cmp` produces no output. After verification, power off the
   device, disconnect the host, insert the prepared microSD card or connect the USB pendrive
   through OTG and power on. If recovery is required, reconnect in download mode and use
   the same BOOTIMG-only flash command with `-image j36-original-bootimg.bin`
   after verifying the original backup and partition mapping.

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
make kernel
make
make mali
(cd build/stage/j36-ultra/artifacts && shasum -a 256 -c SHA256SUMS)
```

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
