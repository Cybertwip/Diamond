> Historical r22.1 release notes. The current source-only update is documented in [R22_FIXED.md](R22_FIXED.md).

# Diamond r22.1 Fixed

This cumulative update includes the previous r22 fixes and addresses the Alcatel dashboard, touch, app
startup and audio issues reported with r21, and includes the requested
Volume Up + Volume Down download-mode shortcut for both boards. It also
includes the Microsoft splash implementation validated against the original
Alcatel splash supplied in `evidence(9).zip`.

## Alcatel installation: splash first

Two archives are provided:

- `Diamond_Dual_Board_r22_1_Fixed.zip`: complete source for both boards.
- `Diamond_Alcatel_9006W_r22_1_Fixed_Firmware.zip`: matching, compiled Alcatel
  boot/apps/splash package. It overlays `Diamond/build/package/arm/alcatel-pixi7/`.

On the Mac, extract both into the same new parent directory:

```sh
mkdir -p "$HOME/Projects/diamond-r22-1-fixed"
ditto -x -k "$HOME/Downloads/Diamond_Dual_Board_r22_1_Fixed.zip" "$HOME/Projects/diamond-r22-1-fixed"
ditto -x -k "$HOME/Downloads/Diamond_Alcatel_9006W_r22_1_Fixed_Firmware.zip" "$HOME/Projects/diamond-r22-1-fixed"
cd "$HOME/Projects/diamond-r22-1-fixed/Diamond"
make tools
```

Enter Qualcomm 9008/EDL using the method that works on the currently installed
image. The new shortcut cannot run until the new boot image is installed.
If the Microsoft OEM splash is already installed, skip the `splash` command;
the artwork is unchanged. Install the new apps and boot images together because
their checked release identities changed.

Connect the Alcatel and run each command only after the preceding one completes
and verifies its readback:

```sh
./flash alcatel-pixi7 splash --yes
./flash alcatel-pixi7 apps --yes
./flash alcatel-pixi7 diamond --yes --reboot
```

The first command changes the initial OEM splash. It verifies the live GPT and
OEM bootloader identity, saves the complete original 8 MiB partition, validates
its header, and writes/verifies the 1,843,712-byte image prefix. The remaining
partition bytes are preserved. Backups are under `build/backups/alcatel-pixi7/`.
The first two commands leave the programmer running; the last reboots.

For a splash-only installation, use this instead and stop afterward:

```sh
./flash alcatel-pixi7 splash --yes --reboot
```

No original capture path is needed to install the supplied Alcatel package;
its live partition checks remain mandatory. To build your own package instead,
retain your original `ALCATEL_INPUT_DIR` and run `DIAMOND_JOBS=16 make alcatel-pixi7`
as described in `QUICK_START_R22.md`.

## First boot and touchscreen

The first dashboard start opens five calibration crosses. Tap each cross with
one finger and lift between taps. All five completed taps are collected before any fit is attempted. The
guide tries well-spread triples and checks each against the two independent
remaining points. A cross turns amber on press and explicitly asks for release.
Volume Up retries; Volume Down skips. The actual Alcatel Volume Up input-device
name is now accepted. A transform change with all fingers released no longer
consumes the next new tap. The setup
does not rely on the old touch mapping to reach an on-screen button.

Settings → **Calibrate touch** repeats the process. The normalized transform
is applied before display rotation and is saved with the existing preferences.
Permanent retention depends on the existing data-storage service; a RAM-only
fallback cannot preserve it across a power cycle. The captured stock device
trees all confirm a 600×1024 Goodix range. Calibration can correct orientation
and measured affine offsets; it cannot reconstruct data already clipped by a
controller or driver.

## Microsoft → animated Diamond → dashboard

The Alcatel kernel now disables framebuffer text-console rendering while
retaining the kernel ring buffer, persistent BOOT-tail logger, and independent
USB shell. Automatic boot arguments also stop forcing verbose initcall output.
The MSM driver prepares the same native 600×1024 Microsoft artwork, respecting
the measured 2,432-byte scanline, before its first framebuffer modeset. There
is no later kernel painter that could overwrite userspace.

An early `dashboard --boot-splash` process starts before boot-key polling,
apps verification, and storage setup. It prepares a complete frame before
replacing Microsoft with the shared animated Diamond. The dashboard and
spinner serialize presentation through one lock. The dashboard publishes its
ready marker after its first successful commit while holding that lock, so a
queued spinner frame cannot paint over it.

J36 keeps Microsoft in LK, the decompressor and the kernel. Its live userspace
Diamond renderer is restored. PID1 prepares the full frame and native-format
conversion before requesting handoff; the dashboard publishes readiness under
the same presentation lock. A failed handoff preserves the previous pixels
and can retry.

The updated Alcatel **boot image is required**: userspace alone cannot hide
early text on the old framebuffer-console-enabled kernel. Source tests cannot
establish whether the OEM-to-DRM panel reset produces a brief physical blank;
that timing still requires a tablet test.

## Changes included

| Area | r22 Fixed change |
| --- | --- |
| Dashboard load | Static pages stop redrawing continuously; the background is cached and animation settles after interaction. Input and application polling remain independent of redraw frequency. |
| Framebuffer | Rotation uses tiled, contiguous destination writes; channel conversion uses direct packing or lookup tables. Identical frames skip conversion, framebuffer writes and pan-display commits. |
| Application startup | Xvfb announces readiness through `-displayfd`; the input bridge and session bus are checked before launching the app. Child exits are reported immediately with their actual status. |
| Application errors | The dashboard receives the supervisor's specific error. Separate Xvfb/input/bus logs and bounded persistent excerpts replace an unexplained generic failure. |
| ALSA configuration | The built kernel explicitly includes `CONFIG_SND_PROC_FS=y` and the linked ALSA proc implementation. Imported kernel receipts must also meet the requirement. |
| Audio discovery | The service can identify the real board card through ALSA control-device information, distinguishes a missing proc interface from an unregistered card, and reports remoteproc/APR state. |
| Audio service startup | The watcher starts independently of ModemManager success; it waits for a matching card before changing mixer controls. |
| PHY diagnostics | The exact `runtime_status=unsupported` value is annotated as runtime power management disabled. Bound-driver/USB state and real error values are preserved. |
| Modem discovery | Matches the actual `qcom,msm8916-mss-pil` compatible in the compiled device tree for startup and shutdown. The earlier name mismatch prevented discovery of the real modem remote processor. |
| Boot appearance | Microsoft is the initial frame; a real animated Diamond starts before the slow apps verification and hands off under a presentation lock. Kernel text stays off the panel. |
| Original splash | The supplied actual partition matches the raw 600×1024 OEM format. The Microsoft payload is packaged with the normal release and has a separate, checked flash command. |
| J36 build | Retains the Rust 1.85.1 compatibility fix and now explicitly builds a self-extracting XZ ARM kernel to recover space within the unchanged boot partition. |

## Volume Up + Volume Down: both boards

Hold both volume buttons while powering on. Keep holding until the release
prompt appears, then release both. The detector requires a two-second hold
and a stable release; it makes one request and is inactive during normal
dashboard use.

| Board | Requested mode | Detector location |
| --- | --- | --- |
| Alcatel 9006W | Qualcomm EDL | Early Linux/initramfs before applications and USB gadget startup. Native Volume Up GPIO107 and PM8916 RESIN Volume Down are used. |
| J36 Ultra | MediaTek BROM | Source LK when installed, with an early Linux/PID1 fallback in `boot.img`. |

The Alcatel uses the supported Qualcomm BOOT call when available and the
captured OEM SCM register-write route only when firmware advertises that
service. Unsupported or rejected requests are reported; no reset is forced.
J36 retains input edges across polls and bounds failed LK reset attempts with
verified rollback instead of an endless reset loop.

Detecting the gesture does not require a cable. Connect an ordinary data cable
for the Mac to communicate after entry. An Alcatel kernel that cannot reach
input initialization cannot run this Linux shortcut. A black screen alone
does not establish EDL or BROM; check the host's device listing.

For J36, build from the included source using your existing build inputs and
private signing-key configuration:

```sh
DIAMOND_JOBS=16 make j36-ultra
./flash j36-ultra splash --yes
./flash j36-ultra apps --yes
./flash j36-ultra diamond --yes --reboot
```

The J36 splash action installs `mixos-lk.img`, including the earliest key
detector. It requires a live named PMT confirming the UBOOT partition and saves
its original contents. If that layout cannot be verified, it stops. Installing
the normal `boot.img` supplies the Linux fallback. No prebuilt complete J36
firmware package is claimed by this release.

## J36 boot-slot overflow

The reported build had a **1,316,352-byte ramdisk allowance**, while its smallest
ramdisk was **1,505,220 bytes**: an overflow of **188,868 bytes**. The build
previously inherited gzip kernel compression and tried to fit only by changing
the ramdisk codec.

The updated builder explicitly selects `CONFIG_KERNEL_XZ=y`, verifies that
choice after configuration, and still chooses the fastest supported ramdisk
codec that fits. The 9 MiB partition limit is unchanged, and recovery,
dashboard and module payloads are retained. The build emits `boot-layout.json`
with the real aligned kernel/ramdisk sizes and remaining capacity.

Run the normal full board command above; deleting the VM or app caches is
unnecessary. The new early-userspace build is also 111,304 bytes smaller before
ramdisk compression. The complete J36 kernel/apps build was not executed here,
so its final measured fit is established by your rebuild, not by the generic
compression test. See `device/j36-ultra/BOOT_BUDGET.md`.

## Validation and remaining device work

`VALIDATION_R22_1.json` records this update. `VALIDATION_R22.json` retains the
previous r22 baseline. The current receipt records actual source hashes, compiled products,
tests, package assembly and limits. The Alcatel kernel, dashboard, helper and
supervisor were compiled; the matching boot/apps/splash package was assembled
through the production packers. J36 LK and PID1 were compiled, and the
watchdog change was compiled as an ARM object. No physical device was flashed
or operated during preparation.

The supplied boot log establishes a real remaining performance limit: setting
the secondary CPU boot address failed and only CPU0 came online. It also
reports no GPU device. This update reduces CPU rendering overhead; it does
not claim to enable SMP, GPU acceleration or measured smooth hardware playback.

The same log reports a deferred audio card (`MultiMedia1: error getting cpu
dai name`). The proc interface and service behavior are corrected, but actual
sound playback still depends on successful modem/QDSP6/APR initialization.
The capture did not include the original app-launch stderr. Startup races and
reporting have been corrected; the exact approximate “X server -1” failure
has not been reproduced. This environment blocks AF_UNIX sockets, so complete
live X sessions remain a device test despite ARM execution and dependency checks.

After booting, attempt one app launch and collect:

```sh
mixos-status
cat /proc/asound/cards
cat /run/mixos-audio/status.json
cat /run/diagnostics/boot-keys.log
cat /run/diagnostics/boot-splash.log
tail -n 120 /run/diagnostics/diamond.log
tail -n 120 /run/diagnostics/apps-runtime.log
tail -n 80 /run/diagnostics/xvfb.log
```

The improved persistent logger also retains bounded failed-launch excerpts
for a later `collect-boot-evidence.py --include-splash` capture.
