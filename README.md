# Diamond — general guide

One source tree supports **J36 Ultra (MediaTek MT6592)** and **Alcatel OneTouch
Pixi 7 4G / 9006W (Qualcomm MSM8916)**. Both current board profiles use ARM32.
This is the maintained guide for normal use, implementation structure and
remaining work. License notices and imported upstream documentation are retained.

## Current source: r22.3.2

`Diamond_Dual_Board_r22_3_2_Source.zip` contains the cumulative sources for both
boards, including the shared dashboard. This is the requested source checkpoint
before a new full firmware build. Focused host tests, production shader checks
and selected ARM ABI checks are recorded in `VALIDATION_R22_3_2.json`; full builds
of this exact revision and physical device tests remain pending. Earlier JSON
receipts describe their own revisions and are not evidence of a current build.
No newly built boot, apps or replacement firmware images are included.

The current changes cover portable device models, private APT caches, stable
font inputs, shared Wi-Fi/battery controls, touch and controller navigation,
notification delivery, Alice SMS and SIM contacts. Prior J36 patch-stack and
ramdisk-budget fixes and the Alcatel A306/MDP5 IOMMU correction are retained.
The user reports that the white handoff bar is gone; its display-ownership fix
is preserved. Hardware frame rate, radio readiness and audio are still subject
to the checks below.

## 1. Extract and build

Extract into a fresh directory so retired guides are not left behind. Keep
local changes and signing keys from your previous checkout separately. On macOS:

```sh
mkdir -p "$HOME/Projects/diamond-r22-3-2"
ditto -x -k "$HOME/Downloads/Diamond_Dual_Board_r22_3_2_Source.zip" "$HOME/Projects/diamond-r22-3-2"
cd "$HOME/Projects/diamond-r22-3-2/Diamond"
export DIAMOND_VM="${DIAMOND_VM:-${J36_VM:-darkos-r36}}"
DIAMOND_JOBS=16 make j36-ultra
DIAMOND_JOBS=16 make alcatel-pixi7
```

Run either board command or both. Plain `make` selects J36; `make alcatel-9006w`
is the Alcatel alias. Keep the existing Multipass VM and board work directories.
macOS starts the selected VM when necessary; Linux runs the same workers locally.
Run as your normal user. Building does not flash a device.

Preserve your existing J36 signing configuration (`J36_UPDATE_KEY`) and ARMhf
sysroot configuration (`J36_ARM_SYSROOT`). Normal Alcatel builds now consume the
bundled `device/alcatel-9006w/device.json`; no personal `capture.json`, GPT dump
or stock boot image is needed. `ALCATEL_INPUT_DIR` is no longer a source of
mandatory stock firmware for this default path. Package downloads and BusyBox
preparation still require the configured build dependencies and network access.

| Board | Flash package | Reports |
|---|---|---|
| J36 Ultra | `build/package/arm/j36-ultra/` | `build/reports/arm/j36-ultra/` |
| Alcatel 9006W | `build/package/arm/alcatel-pixi7/` | `build/reports/arm/alcatel-pixi7/` |

A successful build produces matching `boot.img`, `mixos-apps.img`, `release.json`
and `SHA256SUMS`, plus board-specific files. Splash outputs are `splash.img`
for Alcatel and `mixos-lk.img` for J36. Both use the shared `linux-6.12.y`
acquisition pipeline, with the resolved commit recorded in reports.
`make kernel-refresh` intentionally advances that selection. `ARCHITECTURE=32`
is supported; `64` rejects these profiles until an ARM64 boot path exists.
`make tools` rebuilds the host tools.

APT uses caches inside its build work directory, including both package index
cache files. Normal builds check the committed font assets and do not regenerate
`device/j36-ultra/assets/ui/font.a8`. If intentionally updating the source font,
use `generate-localized-font.py --update-source`; `--output-dir` supports separate
output. A failed font check should be investigated, not hidden with Git flags.

## 2. Device database and compatibility

`device/<board>/device.json` holds reviewed model facts, not a firmware dump.
The Alcatel model includes the Android boot-header fields, selected board/panel
variants, storage layout, established bootloader compatibility and battery
reference data. J36 currently records its established LK load addresses and
BOOTIMG capacity; its existing live identity and PMT handling remains in use.

Models do not contain a unit serial, disk GUID, partition UUID, MAC address or
per-unit RF calibration. For Alcatel, the host validates both live GPT copies,
header/array checksums, all 36 model partition records and the established OEM
aboot hash before writing an image. Runtime mounts also require live board,
SoC, eMMC and complete-layout validation. A different revision or layout needs
reviewed evidence and an explicit model update; do not edit offsets to force
acceptance.

The explicit legacy capture workflow is retained for development and original
recovery work:

```sh
make alcatel-pixi7 ALCATEL_ARGS="--capture /absolute/path/to/capture.json"
```

That path still requires the matching validated capture files. A custom reviewed
portable model can be selected with `ALCATEL_ARGS="--device /absolute/path/to/device.json"`.
The two input modes cannot be mixed. Portable builds disable the capture-bound
persistent BOOT-tail writer; ordinary runtime diagnostics remain available.
The legacy stock-kernel diagnostic target still requires its original inputs.
OEM modem/Wi-Fi firmware and calibration needed at runtime are sourced read-only
from the same device, not transplanted from another unit's capture. The ZIP
retains the required pinned Alcatel Firehose transport programmer, J36 Wi-Fi
ROM patches and compiled artwork. Unused stock bootloader/analysis images and
unused Alcatel vendor calibration/touch blobs are excluded. The old prebuilt
`tools/boot/MVIIFlash.bin` is also excluded: normal J36 builds produce its loader
from source; legacy low-level feed-payload commands need that built payload.

## 3. Flash matching apps and boot

Start the command, wait for its device-wait message, then connect the selected
board in its established download mode. Ctrl+C cancels the wait. Run the pair
for your board, waiting for successful verification after each command:

```sh
./flash alcatel-pixi7 apps --yes
./flash alcatel-pixi7 diamond --yes --reboot
```

```sh
./flash j36-ultra apps --yes
./flash j36-ultra diamond --yes --reboot
```

`diamond` selects `boot.img`. Use boot and apps from the same build. `--yes`
skips only the typing prompt; layout validation and image readback remain
mandatory. `--reboot` requests normal restart after the successful write;
omit it for manual boot. `--dry-run` checks local inputs without USB access.
`./flash list alcatel-pixi7` and `./flash list j36-ultra` list matching devices.

Reboot without selecting or writing an image:

```sh
./flash alcatel-pixi7 --reboot
./flash j36-ultra --reboot
```

Reboot-only uses the board's supported download transport and its existing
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
Normal apps/boot writes do not update splash or LK. Splash artwork alone does
not repair a Linux GPU initialization failure.

After installing matching boot code, hold **Volume Up and Volume Down** for two
continuous seconds during startup, then release both when prompted. Alcatel
requests EDL from early Linux; J36 requests BROM from source LK with an early
Linux fallback. The detector makes one request after release and cancels an
unreleased chord. If boot fails before it runs, use the established hardware
recovery method. USB is needed for subsequent computer communication.

The Microsoft image is retained until the display owner can present its next
frame. The Diamond clear covers the actual active screen, including widescreen
landscape geometry. Normal console/cursor writes are suppressed during handoff;
errors remain available through diagnostics.

## 5. Dashboard, input and battery

The two boards share the dashboard layout, power-menu drawing, Wi-Fi list and
battery-meter code. Alcatel uses native dashboard Wi-Fi controls rather than
opening a separate window for the basic scan/connect flow. Service calls run
on workers; stale service snapshots are shown as unavailable. The session and
system buses use supervised services without relying on a setuid activation
helper on the runtime's `nosuid` mount.

Touch hit targets use the same landscape coordinates as drawing. Footer
Confirm/Back controls are touchable; Settings and clipped information lists
scroll. Controller button hints appear only when a real controller is detected,
and update on connection/removal. Touchscreen, power-key and virtual proxy
input devices do not count as gamepads. Physical USB gamepad input remains
supported. Release between calibration targets; Settings can restart touch
calibration. Rotation accepts the two landscape orientations after stable
accelerometer readings; portrait or ambiguous readings retain the current one.

Both top bars use a battery outline, fill, charging symbol and the same bands:

| Reported charge | Meter color |
|---|---|
| 80–100% | Blue |
| 50–79% | Green |
| 20–49% | Yellow |
| 0–19% | Red |

When a valid capacity is supplied, its percentage accompanies the meter. The
Alcatel evidence currently supplies present/charging, voltage and temperature,
but no capacity. It therefore shows an unknown-capacity meter with charging
state, not a fabricated percentage or `+3.71V`. Voltage remains in Device Info.
Stock OCV tables are preserved as reference data; a loaded terminal-voltage
reading alone is not treated as calibrated state of charge.

The Alcatel renderer uses native geometry, GPU multisampling where supported,
and KMS page-flip pacing. Software frame deadlines no longer cap animation at
25/30 FPS, and the GPU path avoids an additional software delay after vblank.
A mismatched EGL surface is rejected rather than displaying a cropped frame.
These changes do not establish physical 60 FPS; check the actual renderer and
completed-frame diagnostics. Ordinary applications still use the existing
Xvfb software bridge; accelerating those applications is separate work.

## 6. Phone, Alice, contacts and notifications

On Alcatel, Phone remains reachable when the modem is unavailable. Alice is the
SMS application, with the new colored Wonderland artwork on a textured 3D
icon. Current cellular actions require a ready modem, SIM and supported
ModemManager capabilities; an unavailable service is not represented as a
successful call or message.

Phone and Alice share the SIM contact chooser. Selecting a contact can populate
a call or SMS recipient; sending remains an explicit action. Contacts and their
name-resolution cache live in RAM and on the SIM, not in an internal address
book. A changed SIM identity clears the cache. Caller/sender names come from
that live cache; unmatched or ambiguous numbers remain numbers. The private
SMS inbox retains messages and numbers without persisting a duplicate contact
name database.

Classic SIM EF-ADN reading and appending to empty slots are implemented. USIM
PBR reading is supported; complex association metadata is read-only until its
write path is implemented. Extended-number records are never silently dialled
as truncated numbers. Locked or unsupported SIMs report their limitation.
No PIN guessing or automatic write retry is performed.

Contact import/export is limited to a verified removable SD card. Use its
reserved `.Diamond-contacts` directory for vCards. The contact picker lists
those files, previews an import, then requires an explicit Import action.
Both dashboard file browsers exclude this directory even when hidden files
are enabled. USB storage, internal eMMC and a general filesystem chooser are
not supported contact-transfer destinations. SIM and SD operations still need
physical-device validation.

Settings → **Notifications** provides **Alert** and **None**. The background
service collects incoming SMS/call events independently of the foreground app.
Alert shows actionable banners; None suppresses banner presentation. Incoming
calls expose Answer/Decline. Alice notifications offer a small inline reply
editor; sending is explicit, and a call can interrupt the editor without
silently submitting or discarding its draft. Contact names are resolved when
presented. Action identifiers prevent automatic repetition after an ambiguous
transport result.

Managed app/game paths preserve the underlying application while presenting
the notification overlay and quarantine input so the same tap/button does not
also activate the game. J36 managed input uses private gamepad proxies; these
forward buttons and axes, not rumble. Arbitrary static native programs that
bypass the runner and own DRM/framebuffer directly cannot yet receive a
composited overlay; their notifications remain queued until the dashboard or
supported presentation path returns. This is not yet a universal compositor.

## 7. Diagnostics and implementation map

Use the actual enumerated Alcatel USB serial port on macOS:

```sh
python3 -m serial.tools.miniterm --filter direct --eol LF --dtr 1 /dev/cu.usbmodem14301 115200
```

The suffix may differ; Ctrl+] exits. Useful initial device checks:

```sh
cat /proc/fb
cat /run/diagnostics/boot-phase
cat /run/diagnostics/renderer.json
cat /run/diagnostics/services-state.json
cat /run/mixos-radio-status
cat /proc/asound/cards
```

Retain the relevant logs rather than repeating the full dump each time:
`wpa_supplicant.log`, `ModemManager.log`, `firmware.log`, `modem-start.log`,
`app-session-bus.log` and `diamond-audio.log` under `/run/diagnostics/`.
`mixos-status` supplies the larger snapshot. A saved BOOT-tail console exists
only in the explicit, capture-bound logging mode. Use `/bin/busybox COMMAND`
if an applet link is missing. Missing files during apps-image verification do
not establish a later service failure; check after that stage completes.

| Area | Source |
|---|---|
| Shared build, VM and kernel acquisition | `device/common/build.py` |
| Model database and Alcatel validation | `device/*/device.json`, `device/alcatel-9006w/device_profile.py` |
| Shared dashboard, battery, notifications and artwork | `device/j36-ultra/rust/`, `device/j36-ultra/assets/ui/` |
| Shared splash | `device/common/splash/` |
| J36 worker and patch state | `device/j36-ultra/build-in-vm.sh`, `device/j36-ultra/kernel_patch_state.py` |
| Alcatel kernel and DT | `device/alcatel-9006w/mainline/` |
| Alcatel UI, touch, rotation and native Wi-Fi | `device/alcatel-9006w/diamond-ui/` |
| Alcatel Phone/Alice, contacts and service backend | `device/alcatel-9006w/applications/` |
| Alcatel renderer and startup | `device/alcatel-9006w/runtime/` |
| Alcatel diagnostics and service supervision | `device/alcatel-9006w/target-tools/` |
| Unified flash CLI | `tools/` |
| Provenance and validation | `SOURCE_REVISIONS.json`, `ARCHIVE_MANIFEST.json`, `VALIDATION*.json`, `validation/` |

Kernel changes must support clean, known previous and repeatedly built trees,
preserving unrelated edits and rejecting unknown conflicts. J36's `0007`/`0012`
installed-state check does not require deleting the kernel cache. Existing
compact signed updates require a matching installed verifier; a new boot/apps
pair is the direct upgrade. `J36_APPS_IMAGE_MODE=legacy` remains available when
migrating an older verifier. Preserve the original LK reference needed by the
explicit `LK_STOCK_RECOVERY=1 make lk` workflow.

## 8. Remaining work and next checkpoint

This ZIP is the checkpoint requested before the following new work. Do not
interpret these items as completed by this archive:

- Keep volume changes inside an overlay without closing applications; log
  missing-audio errors without displaying them as system alerts.
- Continue the Alcatel sound-card/CPU-DAI investigation and two-way call audio.
- Expose Phone and Alice consistently on devices without a physical modem,
  with unavailable cellular actions ready for future service adapters.
- Add a bottom-to-top touch gesture for the J36 MENU/pause-menu behavior.
- Continue physical Alcatel dashboard/spinner performance and visibility work.

The full build of this exact source, physical touch/rotation, managed-app
notifications, SIM/SD transfers, Wi-Fi association and stable modem/signal
reporting still need device validation. The earlier RMTFS layout correction and
valid Wi-Fi MAC preparation are preserved; they do not prove radio readiness.
An antenna question mark must not be replaced with invented bars. Alcatel
secondary-CPU SCM bring-up and a calibrated battery capacity source remain
open, as does general application GPU acceleration.

The original device-tree reference is
<https://github.com/pixi7-lineage/android_device_alcatel_9006W>; imported file
provenance is in `device/alcatel-9006w/SOURCE-MANIFEST.json`. Update this guide as
normal use or remaining work changes. Retain JSON receipts as evidence rather
than adding more release-specific guides.
