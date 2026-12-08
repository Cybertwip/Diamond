# Diamond / MixOS — J36 Ultra and Alcatel Pixi 7

## One source package, one shared build pipeline

Start with [BUILD_BOTH.md](BUILD_BOTH.md) for the numbered commands. The single
`Diamond_Dual_Board_r9.zip` is cumulative and contains the complete source
checkout; no earlier update ZIP or kernel source archive is needed.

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
The current head of the existing J36 `linux-6.12.y` branch is selected on the
first fetch or explicit refresh. Each build records the resolved commit;
no complete kernel tree is bundled in this ZIP.

| Target | Output |
| --- | --- |
| `make j36-ultra` / plain `make` | `build/package/j36-ultra/` |
| `make alcatel-pixi7` / `make alcatel-9006w` | `build/package/alcatel-pixi7/` |
| `make tools-qualcomm` | `build/package/tools/` |

The J36 release retains its LK, Mali/Lima runtime, apps filesystem and signed
update stages. Its existing ARMhf build sysroot and matching private update key
remain required. See [BUILD_BOTH.md](BUILD_BOTH.md) and the
[J36 documentation](device/j36-ultra/README.md).

The Alcatel target now compiles an upstream ARM32 kernel, new board DT/QCDT,
HX8279A DRM panel driver, upstream Goodix/storage/USB/modem transport drivers,
and the real Diamond dashboard. The initramfs starts the UI alongside an
independent configfs USB shell. `mixos-target edl` checks that the matching
kernel handler is registered before requesting software EDL. The old vendor
3.10 kernel and stock binary are not normal-target fallbacks.

Keep the existing `firmware/alcatel-9006w/` capture, or select it with
`ALCATEL_INPUT_DIR`. The accepted programmer is included at
`device/alcatel-9006w/firehose/prog_firehose.mbn`. The build generates
`rawprogram0.xml` for the actual image and measured boot partition; it needs no
`patch0.xml`. The Go `qdl` tool and `mvii-flash -backend qdl` retain all earlier
Sahara/Firehose and direct-read fixes.

Building never flashes. The new Alcatel mainline port still needs a physical
boot/display/touch/EDL test. Panel rail handoff and charging policy have explicit
limits; a compiled modem transport is not a complete phone service. See the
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
make tools        # build the Go host tools, including the Qualcomm qdl command
make firmware     # compile the local MVIIFlash source
make lk           # compile the Microsoft MVII LK port with Rust and faceted diamond splash
LK_HEADLESS=1 make lk # optional UART-only diagnostic loader
```

J36 release images are published under `build/package/`:

| File | Purpose |
| --- | --- |
| `j36-ultra/boot.img` | MTK LK-compatible BOOTIMG with Standard storage mode and Rust initramfs |
| `j36-ultra/mixos-lk.img` | Source-built Microsoft MVII LK port, Rust Linux handoff and faceted diamond splash |
| `j36-ultra/mixos-apps.img` | Internal apps runtime for the stock 1,200 MiB ANDROID partition |
| `j36-ultra/MVIIFlash.bin` | SRAM payload used by the serial flasher |
| `j36-ultra/update.ctw` | Signed J36 pendrive update containing the boot and apps images |

Published components and `SHA256SUMS` are in `build/package/j36-ultra/`. The Linux builder retains intermediate artifacts in its board work directory; optional host LK diagnostics are in `build/stage/j36-ultra/diagnostics/`. The normal build verifies the checksums before publishing the images. Linux initializes all detected MT6592 CPUs through its SMP entry point. LK secondary-cluster pre-powering is experimental and requires the `mixos.lk_smp=prepare` kernel argument. Startup and applications can use all online CPUs, with adaptive power management after dashboard initialization.

The apps image contains networking, Lima, graphics libraries and packaged applications. A removable microSD supplies the public library. Insert an ext4 card or initialize an unsupported card on the handheld. After two confirmations, MixOS overwrites the entire card, removes every partition and creates one ext4 filesystem across the card. MixOS stores the PC-readable VIRTUA share inside ext4 for transfer to macOS and Windows.

The dashboard opens to Home in both USB modes, with animated focus, page transitions and controller-navigable Games, Media, Browser, Storage and Settings icon menus (Wi-Fi is under Settings), with rotating 3D home icons, a game file browser, a compact status bar and CPU or Mali GLES2 rendering. On first use (or after losing the clock), date/time setup in UTC is required before entering the menus or launching a game. Text entry for secure Wi-Fi automatically opens a QWERTY keyboard with Shift, numbers, symbols, space and delete. Audio output supports automatic routing when Linux exposes a headphone insertion switch. The J36 input driver accepts an optional `j36,headphone-detect-pad` property on `gamepad-input`, with `j36,headphone-detect-active-low` for inverted polarity. It debounces the already configured input without driving it. The actual J36 jack wiring is pending verification; manual speaker/headphone selection remains available. Input is read from nonblocking evdev descriptors; settings, audio, power polling and media discovery run in independent workers. Add
executable, statically linked ARMv7 Linux games to the public USB share's `games/` directory.
Select with the D-pad, launch with A or Start, and return to the library when
the game exits.

## Internal apps installation

For a first installation, flash both `j36-ultra/boot.img` and `j36-ultra/mixos-apps.img`. The dashboard is embedded in the boot ramdisk. For dashboard-only changes, flash just `boot.img`. The installed apps must support the same runtime layout and kernel modules. The apps image replaces the contents of the stock Android system partition. It leaves the partition table, userdata and recovery intact. To retain a copy of Android, back up its system partition before installation. With the handheld in download mode, run the following from the repository root after `make tools`.

```sh
build/package/tools/mvii-flash -backend mtk-serial -device auto \
  -image build/package/j36-ultra/mixos-apps.img \
  -mtk-feed-payload build/package/j36-ultra/MVIIFlash.bin -mtk-feed-part user \
  -mtk-feed-reuse=false -raw-length minimal -mtk-feed-reboot=false
```

The flasher verifies the live MBR and Android slot in EBR1 before writing. For an interrupted apps write, add `-mtk-feed-resume` to compare ranges and verify repaired ranges. The complete apps filesystem occupies the 1,200 MiB slot at `0x05000000`. The matching boot firmware loads apps from eMMC even with the card removed. An ext4 microSD supplies the public Games, Media and Downloads folders. Existing MixOS ext4 cards with a VIRTUA share image also work.

Linux uses compressed RAM first, then a private swapfile on the verified userdata filesystem. It leaves 256 MiB free at allocation and caps disk swap at 3 GiB. The physical stock layout generally permits substantially less. The normal release brings both CPU clusters online after power telemetry is ready. `mixos-debug status` reports the kernel’s present and online CPU lists.

### Flash a dashboard update

With the v1 apps runtime installed and the handheld in download mode, use the BOOTIMG slot for dashboard changes.

```sh
build/package/tools/mvii-flash -backend mtk-serial -device auto \
  -image build/package/j36-ultra/boot.img \
  -mtk-feed-payload build/package/j36-ultra/MVIIFlash.bin -mtk-feed-part user \
  -mtk-feed-reuse=false -raw-offset 0x1f40000 -raw-length minimal \
  -mtk-feed-reboot=true -yes
```

If the flash payload is already running from the preceding flash step, use `-mtk-feed-reuse`.

## USB connection to macOS or Windows

MixOS keeps its native ext4 filesystem private. Fresh installations boot into Standard mode. Select PC Mode in the powered USB attachment dialog to export the public library. The Storage card reports CONNECTED when the PC configures the USB gadget. Unplugging returns the device to Standard mode. Reconnecting opens a new selection dialog. Standard mounts the public Library locally and detects drives connected through an OTG host adapter. The Library contains `games/`, `media/` and `downloads/`. See the [PC transfer instructions](device/j36-ultra/README.md#sd-library-and-pc-transfer-mode).

Tap Power to blank the screen and pause the game. Tap Power again to resume. Hold Power for one second to open the shutdown, reboot and suspend menu. Hardware suspend-to-RAM and PC charging/enumeration require device testing.

If the handheld repeatedly loses power during startup, use a charged fitted battery and disconnect OTG accessories. Essential PMIC initialization begins independently of the first dashboard frame, with a bounded initial telemetry wait. Optional GPU/Wi-Fi probes are deferred if telemetry is unavailable. Automatic PC export waits for the optional hardware stage and retries transient connection failures in the background. For further isolation, the archived `boot-novbus.img` supports microSD boot without sourcing OTG power or starting Wi-Fi or Mali. PMIC initialization precedes optional services. Red indicates charging or an unconfirmed battery state in the Dashboard, and blue requires a confirmed Full status.

A USB wake after shutdown or a crash opens the charging screen in LK. Restart boots directly into MixOS. A power-button start opens MixOS on battery or with DC attached. A short Power press wakes the parked display. To start from the charging screen, release Power and hold it for two seconds. A confirmed charge below 15% keeps the device charging. Charging and boot reason detection require physical validation. See the device README for BOOTIMG recovery.

## Install on the J36 Ultra

1. Run `make` or `make j36-ultra` for the accelerated release,
   then run `make tools` to build the host flasher.
2. Install the matching BOOTIMG and apps image on eMMC. The [board flashing guide](device/j36-ultra/README.md#flash-the-j36-ultra) covers the stock BOOTIMG slot and loader.
3. Boot the handheld. Insert a microSD for games, media and downloads.

## Pendrive updates and recovery

After installing firmware with the update verifier once, copy `build/package/j36-ultra/update.ctw` to the root of a USB storage volume and plug it into OTG. On the Dashboard, press **A** to restart and install. Keep the drive attached and power stable through the second restart. The release directory also contains the matching raw `boot.img` and `mixos-apps.img`.

Hold **both volume buttons during power-on** to open recovery, including when the internal apps filesystem is damaged. Use D-pad Up/Down and A to choose Pendrive Update, Restore Settings, Factory Reset Device or Restart. The two reset operations ask for confirmation separately from installation. Recovery resides in BOOTIMG. An interrupted BOOTIMG write may require the existing serial flasher.

The package is a Linux ROMFS with an Ed25519-signed J36 manifest appended. Recovery pins the public key from `device/j36-ultra/resources/update-public.pem`, verifies the complete ROMFS and checks signed SHA-256 block hashes during each slot write and readback. The apps slot is verified before BOOTIMG is written. USB updates target only these two stock slots. Pairings, dashboard preferences and internal Files reside in userdata. Build signing uses `~/Library/Application Support/PowerEngine/Licensing/keys/diamond-j36-update.pem`, or the path specified by `J36_UPDATE_KEY`. Keep a private backup of that key. Only its public half belongs in the source tree.

See [host tools](tools/README.md) for the utility source and firmware details.
The earlier Mali build passed ARM dynamic-loader dependency checks under QEMU and was confirmed on hardware; the revised dashboard, USB recovery and power controls still require physical validation. See the device README for build
dependencies and GPU bring-up.

## Credits and licensing

See [LICENSES.md](LICENSES.md) and [device/j36-ultra/LICENSE](device/j36-ultra/LICENSE).
The J36 port uses Linux, Rust, musl and vendored MVII board data, with their
respective licenses and attribution.
