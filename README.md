# Diamond / MixOS — J36 Ultra and Alcatel Pixi 7

## Current update: r22.3 — Alcatel graphics, touch, radio and display handoff

The cumulative source archive is `Diamond_Dual_Board_r22_3_Source.zip`.
It includes both boards and all earlier changes; no previous ZIP is required.
Follow [QUICK_START_R22.md](QUICK_START_R22.md) to build locally, then flash
from your own generated package. No built boot/apps firmware is attached.

[R22_FIXED.md](R22_FIXED.md) describes the current update and local build steps.
The Alcatel dashboard/spinner now have a native-resolution Freedreno EGL/GBM/KMS
path, with completed page flips and measured renderer diagnostics. The stock
GT967 mounting transform, captured RMTFS memory size, factory Wi-Fi MAC setup,
PolicyKit/device discovery and display handoff are included. The shared spinner
still clears the entire display on both boards. Applications retain their
existing Xvfb software bridge; this is not a claim that every application is
hardware accelerated.

[GRAPHICS_R22_3.md](GRAPHICS_R22_3.md),
[device/alcatel-9006w/TOUCH_R22_3.md](device/alcatel-9006w/TOUCH_R22_3.md), and
[device/alcatel-9006w/mainline/TAKEOVER_R22_3.md](device/alcatel-9006w/mainline/TAKEOVER_R22_3.md)
record the implementation and physical validation limits.
[REBOOT_ONLY_R22_3.md](REBOOT_ONLY_R22_3.md) describes standalone
`./flash alcatel-pixi7 --reboot` and `./flash j36-ultra --reboot`.
[VALIDATION_R22_3.json](VALIDATION_R22_3.json) records the current source checks;
older receipts describe their respective earlier revisions.

r22 adds the held Volume Up + Volume Down shortcut for the Alcatel 9006W EDL
path and J36 Ultra BROM path. The gesture arms after two continuous seconds and
requires release before one reset request. See [BOOT_KEYS_R22.md](BOOT_KEYS_R22.md)
for startup timing, native-key identities and the limits before Linux/LK runs.
The Alcatel SCM fallback is based on its captured stock kernel; physical mode
entry is still a device test.

Microsoft splash artwork is integrated into the normal build for both boards.
The actual original 8 MiB Alcatel splash has now been captured and decoded;
its 512-byte header and 600×1024 raw image match the release packer.
The separate `./flash BOARD splash` command checks the device-specific layout,
preserves the full original partition and verifies the new image. Alcatel uses
a raw dedicated splash partition; J36's earliest source splash is in LK.
A J36 LK write requires live named PMT evidence, never a guessed scatter offset.
See [SPLASH_R22.md](SPLASH_R22.md) and [VALIDATION_R22_2.json](VALIDATION_R22_2.json).

The user confirmed r20 Diamond display and USB shell operation. Expanded r21
radio/audio/power functions and r22 physical button/splash behavior remain
hardware tests. Two-way cellular call audio is not configured and battery
percentage is not fabricated. [ALCATEL_RUNTIME_R21.md](ALCATEL_RUNTIME_R21.md)
retains those runtime details.

## One source package, one shared build pipeline

Start with [BUILD_BOTH.md](BUILD_BOTH.md) for the numbered commands. The single
`Diamond_Dual_Board_r22_3_Source.zip` is cumulative and contains the complete source
checkout; no earlier update ZIP or kernel source archive is needed.

r17 introduced persistent console diagnostics for the Alcatel OneTouch Pixi 7 4G
(9006W/MSM8916). The r18 capture confirmed kernel boot and persistence; r19
additionally confirms display initialization and exposes the dashboard's
missing framebuffer interface separately from the USB connection problem.
The logger is compiled and linked in the normal source kernel, replays buffered
printk messages after storage is available, and writes only a validated 2 MiB
BOOT tail. Each normal packed image has a distinct activation ID. The EDL
evidence collector decodes this tail from its existing full BOOT read.

`make alcatel-diagnostic` creates a separate recovery package around the exact
original captured kernel and QCDT. `./flash alcatel-pixi7 diagnostic --yes --reboot`
writes its prefix while preserving the log tail. In the recovered tablet shell,
`mixos-status` reads saved logs and `mixos-target edl` requests the existing
stock-kernel EDL restart. The user-tested r20 mainline handler was unavailable. r22 adds the captured
SCM fallback; keep the stock recovery/hardware route until its physical test passes.
The source-built normal target remains the shared upstream pipeline.

Read [ALCATEL_EMMC_LOGS.md](ALCATEL_EMMC_LOGS.md) for the six stages and their
limits. Storage must initialize and complete a flush; absent records do not
prove Linux never ran. The J36 changes also include the checked compression/budget update documented
in [BOOT_BUDGET.md](device/j36-ultra/BOOT_BUDGET.md).

The unified tool retains indefinite waiting, `--yes`, and explicit `--reboot`
after successful write/readback verification. The default remains manual boot.

```sh
make kernel-refresh       # fetch the current head of the shared linux-6.12.y branch
make j36-ultra -j16        # MediaTek MT6592 + the existing J36 runtime
make alcatel-pixi7 -j16    # Qualcomm MSM8916 + the Alcatel Diamond runtime
```

Both targets enter `build-device.sh` and `device/common/build.py`. Linux builds
locally; macOS uses the existing J36-style Multipass Ubuntu builder, default
`darkos-r36`. Set `DIAMOND_VM` to select another shared VM. The pipeline shares
kernel acquisition, host/VM orchestration, checksums and package publication.
Board configurations, drivers, device trees and image formats remain separate.
Make uses `ARCHITECTURE=32|64`; the shared runner uses `--architecture 32|64`.
The default ARM32 profiles publish under `build/package/arm/BOARD/`, and ARM64
has a separate `build/package/arm64/BOARD/` namespace. Both currently supported
board profiles reject `64` before starting work: J36 is ARMv7-only, and the
Alcatel ARM64 boot port has not been implemented. GNU Make does not accept a
custom `--architecture` option directly.
Both normal board targets build native host tools automatically. Alcatel also
prepares or validates its matching static BusyBox. The macOS runner starts the
installed Multipass service and selected VM when needed. It uses the native sudo prompt only for starting the system service;
there is no separate manual startup step. See
[automatic Multipass startup](device/common/MULTIPASS.md).
The current head of the existing J36 `linux-6.12.y` branch is selected on the
first fetch or explicit refresh. Each build records the resolved commit;
no complete kernel tree is bundled in this ZIP.

| Target | Output |
| --- | --- |
| `make j36-ultra` / plain `make` | `build/package/arm/j36-ultra/` |
| `make alcatel-pixi7` / `make alcatel-9006w` | `build/package/arm/alcatel-pixi7/` |
| automatic native `flash` tool | `build/package/tools/` |

The J36 release retains its LK, Mali/Lima runtime, apps filesystem and signed
update stages. Its existing ARMhf build sysroot and matching private update key
remain required. See [BUILD_BOTH.md](BUILD_BOTH.md) and the
[J36 documentation](device/j36-ultra/README.md).

Both boards' compact apps images are sized from their staged content. Their
physical partition layouts are unchanged; J36's apps slot remains 1,200 MiB.
The signed updater supports both
legacy full-size and compact packages. Existing verifiers need the migration
described in [APPS_PACKAGING.md](device/j36-ultra/APPS_PACKAGING.md).
Both boards now carry actual browser/media/application payloads, with board-specific
display and service integration. Image sizes follow the staged bytes and are
not forced to match. Compact images omit the journal for their read-only apps
mount and add no default growth headroom. The old small Alcatel dashboard-only
image is not a measurement of the new complete application payload.
Current Ladybird requires a separate ARM32 engine port; Firefox remains the
working J36 browser. The [source audit](device/j36-ultra/LADYBIRD_COMPATIBILITY.md)
records the blocker rather than claiming an unbuildable replacement.

The Alcatel target now compiles an upstream ARM32 kernel, new board DT/QCDT,
HX8279A DRM panel driver, upstream Goodix/storage/USB/modem transport drivers,
and the real Diamond dashboard. The initramfs starts the UI alongside an
independent configfs USB shell. `mixos-target edl` checks that the matching
kernel handler is registered before requesting software EDL. The old vendor
3.10 kernel and stock binary are not normal-target fallbacks.

Keep the existing `firmware/alcatel-9006w/` capture, or select it with
`ALCATEL_INPUT_DIR`. Both board packages now contain `boot.img`,
`mixos-apps.img`, `firmware-version.txt`, `release.json` and `SHA256SUMS`, plus
board-specific loader/update assets. Configs, standalone runtime executables
and detailed build reports go under `build/reports/arm/BOARD/`.

Alcatel's apps filesystem includes the compiled dashboard, target helper,
BusyBox, isolated ARMhf application runtime and system services. Boot validates
the complete regular-file and internal-link inventories before activating it
read-only. The embedded dashboard and independent USB console remain available
if the matching apps image cannot be activated. Persistent application data
uses a marked Diamond directory on the verified existing userdata filesystem,
with an explicitly reported RAM fallback; no filesystem is formatted.

Use the unified host tool after building:

```sh
./flash j36-ultra apps --yes
./flash j36-ultra diamond --yes --reboot
./flash alcatel-pixi7 apps --yes
./flash alcatel-pixi7 diamond --yes --reboot
```

Start the command and wait for `Waiting for ...`, then connect the board in
download mode. It waits until the device can be opened; Ctrl+C cancels the wait.
`--yes` skips typing `FLASH`.
Omit it for a confirmation before waiting. Run the pair for your board, using
`--reboot` only on the last write. It requests a normal boot after verified
success. Omit `--reboot` to power on manually. `diamond` selects `boot.img`.
The tool handles loaders and partition geometry; errors and cancellation do not
request a reboot. `--dry-run`
validates local files without USB access. See [FLASHING.md](FLASHING.md).

Building never flashes. The user's r20 test confirms Diamond rendering and a
working USB shell, with Goodix input registered. r21's full application,
network, sound, orientation and shutdown integration is built and checked
offline; those new paths still need a tablet test. Phone control is connected
to the modem service, but two-way call audio and calibrated battery percentage
are not implemented. Mainline software EDL remains unavailable on the tested
secure firmware. See the
[board guide](device/alcatel-9006w/README.md),
[mainline port notes](device/alcatel-9006w/mainline/README.md),
[telephony boundary](device/alcatel-9006w/TELEPHONY.md), and
[validation record](VALIDATION.md).

## Existing J36 Ultra target

MixOS is a compact Linux-based gaming operating system for the MediaTek MT6592
J36 Ultra (ARMv7). Linux supplies the board drivers. A small, static Rust init
process launches the Rust dashboard from BOOTIMG and mounts the internal apps runtime.

## Build

On macOS install Multipass. The builder reuses its default Linux VM; set
`DIAMOND_VM` to select the same existing VM for both boards.
On Linux, install the kernel build dependencies listed in
`device/j36-ultra/build-in-vm.sh`. For the complete image, install Rust with
rustup in the Linux build environment, using the minimal profile.

```sh
make kernel       # ARMv7 Linux zImage, board DTB and kernel configuration
make              # default: the J36 Ultra release with Mali graphics
make j36-ultra     # kernel + LK + boot image + eMMC apps + signed USB update
make tools        # optional explicit rebuild of the unified native flash tool
make firmware     # compile the local MVIIFlash source
make lk           # compile the Microsoft MVII LK port with Rust and faceted diamond splash
LK_HEADLESS=1 make lk # optional UART-only diagnostic loader
```

J36 release images are published under `build/package/`:

| File | Purpose |
| --- | --- |
| `arm/j36-ultra/boot.img` | MTK LK-compatible BOOTIMG with Standard storage mode and Rust initramfs |
| `arm/j36-ultra/mixos-lk.img` | Source-built Microsoft MVII LK port, Rust Linux handoff and faceted diamond splash |
| `arm/j36-ultra/mixos-apps.img` | Internal apps runtime for the stock 1,200 MiB ANDROID partition |
| `arm/j36-ultra/release.json` | Portable board, image, loader and partition manifest |
| `arm/j36-ultra/firmware-version.txt` | Firmware version |
| `arm/j36-ultra/SHA256SUMS` | Checksums of the release files |
| `arm/j36-ultra/MVIIFlash.bin` | SRAM payload used by the serial flasher |
| `arm/j36-ultra/update.ctw` | Signed J36 pendrive update containing the boot and apps images |

Published components and `SHA256SUMS` are in `build/package/arm/j36-ultra/`; detailed reports such as `apps-image.json` are in `build/reports/arm/j36-ultra/`. The Linux builder retains intermediate artifacts in its board work directory; optional host LK diagnostics are in `build/stage/j36-ultra/diagnostics/`. The normal build verifies the checksums before publishing the images. Linux initializes all detected MT6592 CPUs through its SMP entry point. LK secondary-cluster pre-powering is experimental and requires the `mixos.lk_smp=prepare` kernel argument. Startup and applications can use all online CPUs, with adaptive power management after dashboard initialization.

The apps image contains networking, Lima, graphics libraries and packaged applications. A removable microSD supplies the public library. Insert an ext4 card or initialize an unsupported card on the handheld. After two confirmations, MixOS overwrites the entire card, removes every partition and creates one ext4 filesystem across the card. MixOS stores the PC-readable VIRTUA share inside ext4 for transfer to macOS and Windows.

The dashboard opens to Home in both USB modes, with animated focus, page transitions and controller-navigable Games, Media, Browser, Storage and Settings icon menus (Wi-Fi is under Settings), with rotating 3D home icons, a game file browser, a compact status bar and CPU or Mali GLES2 rendering. On first use (or after losing the clock), date/time setup in UTC is required before entering the menus or launching a game. Text entry for secure Wi-Fi automatically opens a QWERTY keyboard with Shift, numbers, symbols, space and delete. Audio output supports automatic routing when Linux exposes a headphone insertion switch. The J36 input driver accepts an optional `j36,headphone-detect-pad` property on `gamepad-input`, with `j36,headphone-detect-active-low` for inverted polarity. It debounces the already configured input without driving it. The actual J36 jack wiring is pending verification; manual speaker/headphone selection remains available. Input is read from nonblocking evdev descriptors; settings, audio, power polling and media discovery run in independent workers. Add
executable, statically linked ARMv7 Linux games to the public USB share's `games/` directory.
Select with the D-pad, launch with A or Start, and return to the library when
the game exits.

## Internal apps installation

For a first installation, flash both `arm/j36-ultra/boot.img` and `arm/j36-ultra/mixos-apps.img`. The dashboard is embedded in the boot ramdisk. For dashboard-only changes, flash just `boot.img`. The installed apps must support the same runtime layout and kernel modules. The apps image replaces the contents of the stock Android system partition. It leaves the partition table, userdata and recovery intact. To retain a copy of Android, back up its system partition before installation. Start the command, complete its confirmation and wait for `Waiting for ...`, then connect the handheld in download mode:

```sh
./flash j36-ultra apps
```

The tool validates the package and asks for confirmation before waiting. Once
connected, it checks the live apps partition layout and handles the payload.
An interrupted write stops; rerunning the same command compares existing ranges
and writes the remaining differences. It leaves the device in download mode
unless `--reboot` was requested and verification succeeds.
The apps image fits within the unchanged stock slot; its length follows the
staged content. The matching boot firmware loads apps from eMMC even with the card removed. An ext4 microSD supplies the public Games, Media and Downloads folders. Existing MixOS ext4 cards with a VIRTUA share image also work.

Linux uses compressed RAM first, then a private swapfile on the verified userdata filesystem. It leaves 256 MiB free at allocation and caps disk swap at 3 GiB. The physical stock layout generally permits substantially less. The normal release brings both CPU clusters online after power telemetry is ready. `mixos-debug status` reports the kernel’s present and online CPU lists.

### Flash a dashboard update

With compatible apps installed, start this command and complete its confirmation.
Wait for `Waiting for ...`, then connect the handheld in download mode:

```sh
./flash j36-ultra diamond
```

The tool selects `boot.img` and handles a resident payload automatically. Add
`--reboot` to request normal boot after verification, or manually power it on
after the intended writes finish. No raw offset, payload or reuse switches are
needed.

## USB connection to macOS or Windows

MixOS keeps its native ext4 filesystem private. Fresh installations boot into Standard mode. Select PC Mode in the powered USB attachment dialog to export the public library. The Storage card reports CONNECTED when the PC configures the USB gadget. Unplugging returns the device to Standard mode. Reconnecting opens a new selection dialog. Standard mounts the public Library locally and detects drives connected through an OTG host adapter. The Library contains `games/`, `media/` and `downloads/`. See the [PC transfer instructions](device/j36-ultra/README.md#sd-library-and-pc-transfer-mode).

Tap Power to blank the screen and pause the game. Tap Power again to resume. Hold Power for one second to open the shutdown, reboot and suspend menu. Hardware suspend-to-RAM and PC charging/enumeration require device testing.

If the handheld repeatedly loses power during startup, use a charged fitted battery and disconnect OTG accessories. Essential PMIC initialization begins independently of the first dashboard frame, with a bounded initial telemetry wait. Optional GPU/Wi-Fi probes are deferred if telemetry is unavailable. Automatic PC export waits for the optional hardware stage and retries transient connection failures in the background. For further isolation, the archived `boot-novbus.img` supports microSD boot without sourcing OTG power or starting Wi-Fi or Mali. PMIC initialization precedes optional services. Red indicates charging or an unconfirmed battery state in the Dashboard, and blue requires a confirmed Full status.

A USB wake after shutdown or a crash opens the charging screen in LK. Restart boots directly into MixOS. A power-button start opens MixOS on battery or with DC attached. A short Power press wakes the parked display. To start from the charging screen, release Power and hold it for two seconds. A confirmed charge below 15% keeps the device charging. Charging and boot reason detection require physical validation. See the device README for BOOTIMG recovery.

## Install on the J36 Ultra

1. Run `make` or `make j36-ultra` for the accelerated release and native host flasher.
2. Install the matching BOOTIMG and apps image on eMMC. The [board flashing guide](device/j36-ultra/README.md#flash-the-j36-ultra) covers the stock BOOTIMG slot and loader.
3. Boot the handheld. Insert a microSD for games, media and downloads.

## Pendrive updates and recovery

After installing firmware with the matching update verifier, copy `build/package/arm/j36-ultra/update.ctw` to the root of a USB storage volume and plug it into OTG. An original/r9 verifier needs one full-size migration package built with `J36_APPS_IMAGE_MODE=legacy make j36-ultra` before it can accept compact CTW02 updates; see [the migration steps](device/j36-ultra/APPS_PACKAGING.md). On the Dashboard, press **A** to restart and install. Keep the drive attached and power stable through the second restart. The release directory also contains the matching raw `boot.img` and `mixos-apps.img`.

Hold **both volume buttons during power-on** to open recovery, including when the internal apps filesystem is damaged. Use D-pad Up/Down and A to choose Pendrive Update, Restore Settings, Factory Reset Device or Restart. The two reset operations ask for confirmation separately from installation. Recovery resides in BOOTIMG. An interrupted BOOTIMG write may require the existing serial flasher.

The package is a Linux ROMFS with an Ed25519-signed J36 manifest appended. Recovery pins the public key from `device/j36-ultra/resources/update-public.pem`, verifies the complete ROMFS and checks signed SHA-256 block hashes during each slot write and readback. The apps slot is verified before BOOTIMG is written. USB updates target only these two stock slots. Pairings, dashboard preferences and internal Files reside in userdata. Build signing uses `~/Library/Application Support/PowerEngine/Licensing/keys/diamond-j36-update.pem`, or the path specified by `J36_UPDATE_KEY`. Keep a private backup of that key. Only its public half belongs in the source tree.

See [host tools](tools/README.md) for the utility source and firmware details.
The earlier Mali build passed ARM dynamic-loader dependency checks under QEMU and was confirmed on hardware; the revised dashboard, USB recovery and power controls still require physical validation. See the device README for build
dependencies and GPU bring-up.

## Credits and licensing

See [LICENSES.md](LICENSES.md) and [device/j36-ultra/LICENSE](device/j36-ultra/LICENSE).
The J36 port uses Linux, Rust, musl and vendored MVII board data, with their
respective licenses and attribution.
