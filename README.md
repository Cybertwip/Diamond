# Diamond — general guide

One source tree supports **J36 Ultra (MediaTek MT6592)** and **Alcatel OneTouch
Pixi 7 4G / 9006W (Qualcomm MSM8916)**. Both current board profiles use ARM32.
This is the maintained guide for normal use, implementation structure and
remaining work. License notices and imported upstream documentation are retained.

## Current source: r22.3.1

`Diamond_Dual_Board_r22_3_1_Source.zip` is the complete cumulative source for
both boards. It is an early source delivery: focused tests and the Alcatel
dashboard ARM build passed; the combined updated kernel build and physical
device tests are pending at packaging time. `VALIDATION_R22_3_1.json` records
the exact scope. Earlier JSON receipts describe their respective revisions.

This update addresses the supplied logs:

- **J36 cached builds:** patch `0012` changes context introduced by `0007`.
  The worker now proves their installed relationship on a temporary copy.
  Repeated builds preserve unrelated edits and still reject damaged or
  partially applied changes. No kernel-cache deletion is required.
- **Alcatel missing graphics:** A306 initialization retained an ARM DMA mapping,
  so private IOMMU attachment returned `-16` and display registration stopped
  before `/dev/fb0`. The narrow Alcatel handoff now covers both MDP5 and A306,
  retaining ownership checks and failure cleanup. A checked migration supports
  existing r22.3 kernel trees and repeated builds.
- **GPU configuration and rotation:** GPU devfreq support is required. The
  accelerometer uses the KXTJ2-1009 binding and checks observed chip ID `0x09`
  before configuration. Captured wiring/mounting are preserved; the dashboard
  accepts its `kxtj21009` IIO name and keeps landscape-only rotation.

The remaining brief **white bar during splash/handoff is under investigation**.
This early ZIP does not claim to resolve that symptom or establish physical
GPU performance, touch accuracy, rotation or service readiness.

## 1. Extract and retain your local inputs

Extract into a new directory so retired guides are not left behind. Keep your
old checkout for local changes and rollback. On macOS, for example:

```sh
mkdir -p "$HOME/Projects/diamond-r22-3-1"
ditto -x -k "$HOME/Downloads/Diamond_Dual_Board_r22_3_1_Source.zip" "$HOME/Projects/diamond-r22-3-1"
cd "$HOME/Projects/diamond-r22-3-1/Diamond"
export DIAMOND_VM="${DIAMOND_VM:-${J36_VM:-darkos-r36}}"
export ALCATEL_INPUT_DIR="$HOME/Projects/Diamond/firmware/alcatel-9006w"
```

Use the actual location of your Alcatel `capture.json`, partition evidence and
`stock-boot.img`. Preserve your existing J36 signing-key configuration
(`J36_UPDATE_KEY`) and ARMhf sysroot (`J36_ARM_SYSROOT` overrides its location
inside the Linux builder). Captures and private keys are not distributed.

Keep the existing Multipass VM and board work directories; this update does
not require a fresh kernel checkout. Linux runs the same workers locally.
The ZIP contains sources, artwork and existing reference inputs, with no newly
built boot/apps images or replacement firmware.

## 2. Build

Run either or both commands from the source root:

```sh
DIAMOND_JOBS=16 make j36-ultra
DIAMOND_JOBS=16 make alcatel-pixi7
```

Plain `make` selects J36; `make alcatel-9006w` is the Alcatel alias. Normal
builds prepare host tools and board runtime inputs. macOS starts the selected
Multipass VM when necessary. Run as your normal user. Building never flashes.

| Board | Flash package | Reports |
|---|---|---|
| J36 Ultra | `build/package/arm/j36-ultra/` | `build/reports/arm/j36-ultra/` |
| Alcatel 9006W | `build/package/arm/alcatel-pixi7/` | `build/reports/arm/alcatel-pixi7/` |

Each package contains matching `boot.img`, `mixos-apps.img`, `release.json` and
`SHA256SUMS`, plus board-specific assets. The splash outputs are `splash.img`
for Alcatel and `mixos-lk.img` for J36. Both use the shared `linux-6.12.y`
acquisition pipeline, with the resolved commit recorded in reports.
`make kernel-refresh` intentionally advances that selection; it is unnecessary
for this fix. `ARCHITECTURE=32` is supported; the `64` selector rejects these
profiles until their ARM64 boot path exists. `make tools` rebuilds host tools.

## 3. Flash matching apps and boot

Start a command, wait for its device-wait message, then connect the selected
board in its working download mode. Ctrl+C cancels the wait. Run the pair for
your board, waiting for successful verification after each command:

```sh
./flash alcatel-pixi7 apps --yes
./flash alcatel-pixi7 diamond --yes --reboot
```

```sh
./flash j36-ultra apps --yes
./flash j36-ultra diamond --yes --reboot
```

`diamond` selects `boot.img`. Use boot and apps from the same build. `--yes`
skips only the typing prompt; validation and readback remain mandatory.
`--reboot` requests normal restart after the final successful write. Omit it
for manual boot. `--dry-run` checks local inputs without USB access.
`./flash list alcatel-pixi7` and `./flash list j36-ultra` list matching devices.

Reboot without image selection or a partition write:

```sh
./flash alcatel-pixi7 --reboot
./flash j36-ultra --reboot
```

Reboot-only still uses the supported board download transport and its
programmer/feed prerequisites; it does not require a completed image package.

## 4. Microsoft splash and startup keys

Install splash separately when its artwork or LK implementation changes:

```sh
./flash alcatel-pixi7 splash --yes --reboot
./flash j36-ultra splash --yes --reboot
```

Run only the command for the connected board. Alcatel uses its dedicated
splash partition; J36 updates source LK/UBOOT. The tool saves the original
partition under `build/backups/<board>/` and requires verified live geometry.
Keep those backups. A refused layout check needs corrected evidence, not a
guessed offset. Normal boot/apps writes do not write splash or LK. Reflashing
splash artwork alone cannot fix Linux GPU initialization.

After installing matching boot code, hold **Volume Up and Volume Down** for
two continuous seconds during startup, then release both when prompted.
Alcatel requests EDL from early Linux; J36 requests BROM from source LK with
an early Linux fallback. The detector makes one request after release and
cancels an unreleased chord. If boot fails before the detector runs, use the
established hardware recovery method. Ordinary USB is needed for the computer
to communicate after mode entry.

## 5. Device checks

Use the actual enumerated Alcatel USB port on macOS:

```sh
python3 -m serial.tools.miniterm --filter direct --eol LF --dtr 1 /dev/cu.usbmodem14301 115200
```

The port suffix may differ; Ctrl+] exits. In the device shell, start with:

```sh
cat /proc/fb
cat /run/diagnostics/boot-phase
cat /run/diagnostics/renderer.json
cat /sys/bus/iio/devices/iio:device*/name
cat /run/diagnostics/services-state.json
cat /run/mixos-radio-status
cat /proc/asound/cards
```

Display registration should expose `msmdrmfb`; renderer diagnostics should
report completed frames. The updated sensor name is `kxtj21009`. Missing files
during application-image verification do not establish later service failure;
check again when that stage completes. `mixos-status` gives the larger snapshot,
saved kernel console and installed image identity when needed.

For display failure, retain GPU/IOMMU/panel binding messages. For services,
collect the specific `/run/diagnostics/<service>.log`: useful names include
`wpa_supplicant.log`, `ModemManager.log`, `firmware.log`, `modem-start.log`,
`app-session-bus.log` and `diamond-audio.log`. Use `/bin/busybox COMMAND` if an
applet link is missing.

Touch, taps and horizontal swipes share the landscape drawing coordinates.
Install both updated kernel/DT and apps before testing. Release between
calibration targets; Settings can restart calibration. Rotation accepts only
two landscape orientations after stable readings; portrait, flat or ambiguous
readings retain the current landscape orientation.

## 6. Implementation map and maintenance

| Area | Source |
|---|---|
| Shared build, VM and kernel acquisition | `device/common/build.py` |
| Shared dashboard and spinner | `device/j36-ultra/rust/`, `device/common/splash/` |
| J36 worker and patch state | `device/j36-ultra/build-in-vm.sh`, `device/j36-ultra/kernel_patch_state.py` |
| Alcatel kernel, DT and hardware validation | `device/alcatel-9006w/mainline/` |
| Alcatel UI, touch and rotation | `device/alcatel-9006w/diamond-ui/` |
| Alcatel renderer and startup scripts | `device/alcatel-9006w/runtime/` |
| Alcatel diagnostics and services | `device/alcatel-9006w/target-tools/` |
| Unified flash CLI and transports | `tools/` |
| Provenance, inventories and test receipts | `SOURCE_REVISIONS.json`, `ARCHIVE_MANIFEST.json`, `VALIDATION*.json`, `validation/` |

Layout and power-menu code are shared; capabilities add touch/telephony
controls. The spinner clears the entire active display on both boards.
Alcatel's dashboard/spinner have a native-resolution Freedreno path. Ordinary
applications still use the existing Xvfb software bridge; application GPU
acceleration is separate work.

Kernel overlays must support clean, known previous and repeatedly built trees.
Preserve unrelated edits and reject unknown conflicts. Run focused regression
tests and the relevant cross-build. Share an early source ZIP before long
builds so hardware testing can proceed in parallel; record its actual validation
state. Subsequent fixes get a distinct archive name.

For existing J36 compact signed updates, the installed boot verifier must
understand the compact format. Flashing a matching new boot/apps pair is the
direct upgrade path. `J36_APPS_IMAGE_MODE=legacy` can build the legacy-size
update when migrating an older installed verifier. Preserve the original LK
reference used by `LK_STOCK_RECOVERY=1 make lk`; its packer verifies its digest.

## 7. Remaining work

| Area | Next evidence or implementation |
|---|---|
| Missing Alcatel graphics | Build the updated combined kernel and confirm the `-16` bind failure is gone and framebuffer/DRM registers. |
| Remaining white bar | Isolate splash memory ownership, console/cursor writes and handoff timing; compare separately with the GPU initialization fix. |
| GPU smoothness | Measure actual renderer selection, completed page flips, frame timing and native resolution on hardware. |
| Touch/rotation | Verify corners, repeated taps and left/right swipes in both landscape orientations; confirm physical sensor axes. |
| Wi-Fi | Existing source prepares a valid factory/local MAC before `wlan0` goes up; verify scan and connection after services are ready. |
| Modem/audio | Verify stable modem after the captured RMTFS layout correction, actual registration/signal, and the unresolved ALSA CPU-DAI dependency. Two-way call audio remains unfinished. |
| Battery | Present/charging, voltage and temperature were observed. A calibrated capacity percentage is unavailable; preserve honest unknown-capacity presentation. |
| CPU/apps | Alcatel secondary CPUs remain a separate SCM issue. Verify session bus and application startup after services are ready; ordinary application acceleration remains separate. |
| Boot/recovery | Physically confirm splash continuity, full-screen clearing and installed volume-key mode entry on both boards. |

The Alcatel device-tree reference is
<https://github.com/pixi7-lineage/android_device_alcatel_9006W>; exact imported
files are recorded in `device/alcatel-9006w/SOURCE-MANIFEST.json`. Stock capture
and source checks constrain changes but do not replace device tests.
Retired release/how-to guides are removed. Update this guide as normal use or
remaining work changes; retain JSON test and provenance records as evidence.
