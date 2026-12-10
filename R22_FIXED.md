# Diamond r22.3 — cumulative source update

This archive contains the complete Diamond sources for Alcatel OneTouch Pixi 7
4G / 9006W and J36 Ultra. It retains the previous r22 fixes and adds the
stock-derived touch, graphics, modem-buffer, Wi-Fi, service and handoff
corrections below. Build the firmware locally. Newly compiled boot/apps images
are excluded from the source delivery.

## What the latest evidence establishes

| Observed result | Correction or implication |
| --- | --- |
| `wlan0` exists but its MAC is all zero; interface UP returns EADDRNOTAVAIL | Set a validated MAC before WPA; use the same board's captured factory file first |
| Modem repeatedly crashes with a 1,441,792-byte RMTFS buffer failure | Replace the inherited 917,504-byte region with the exact stock reservation |
| ModemManager reports a PolicyKit setuid-helper error | Start PolicyKit explicitly as its service account and require bus-owner readiness |
| Modem processor starts but no modem/signal object exists | Enable the stock-supported RPMSG WWAN control driver and prepare actual device discovery before MM probing |
| Battery uevent reports PRESENT=1, Charging, 3.695 V and 24.7°C | Battery detection is already working; show voltage/charging when no capacity gauge exists |
| Touch swipes use the wrong axis and coordinates clip | Apply the exact stock GT967 mounting transform in the kernel before landscape mapping |
| Spinner is enlarged/jagged and CPU-driven | Native vector facets, a hardware-checked Freedreno presentation path and full-screen background |
| White frame during display takeover | Guard the backlight before MDP/DSI takeover and wait for two real frames before restoring it |

The old `Remote processor running` summary was not proof of cellular
registration. The new logs show a repeated modem crash. Signal bars must depend
on a live ModemManager object and a recent actual quality reading.

## Source archives

- `Diamond_Dual_Board_r22_3_Source.zip`: complete project, both boards, host
  flash tool, build scripts, drivers, shared UI and source validation records.
- `Diamond_Shared_Dashboards_r22_3_Source.zip`: focused common UI and adapters,
  GPU worker and related source documentation. It is already included in the
  complete archive and is intended for review/integration, not a separate flash.

## Build, then install matching products

On the Mac:

```sh
mkdir -p "$HOME/Projects/diamond-r22-3"
ditto -x -k "$HOME/Downloads/Diamond_Dual_Board_r22_3_Source.zip" "$HOME/Projects/diamond-r22-3"
cd "$HOME/Projects/diamond-r22-3/Diamond"
export ALCATEL_INPUT_DIR="${ALCATEL_INPUT_DIR:-$HOME/Projects/Diamond/firmware/alcatel-9006w}"
export DIAMOND_VM="${DIAMOND_VM:-${J36_VM:-darkos-r36}}"
DIAMOND_JOBS=16 make alcatel-pixi7
```

Use the actual original-capture directory if different. For J36, retain the
existing signing configuration and run:

```sh
DIAMOND_JOBS=16 make j36-ultra
```

The original stock boot supplied in this conversation matches SHA256
`3ef71674442952d1b7ad1725debec3769406c3edfa9662206b02479d297fce90`.
The touch mounting proof is deliberately tied to that stock image. No private
capture, signing key or full kernel source checkout is included in these ZIPs.
Dependency caches and the existing Multipass VM can be reused.

After the build and entry into the installed device's supported download mode,
these are the splash commands first:

```sh
./flash alcatel-pixi7 splash --yes
./flash j36-ultra splash --yes
```

Run only the command for the connected board. Alcatel uses its dedicated splash
partition; J36 updates source LK and requires the live named PMT checks. The
Microsoft artwork itself is unchanged. If it is already installed on Alcatel,
reflashing that artwork alone cannot fix the new kernel handoff or touch path.

Install apps and boot from the same build:

```sh
./flash alcatel-pixi7 apps --yes
./flash alcatel-pixi7 diamond --yes --reboot
```

Or, for J36:

```sh
./flash j36-ultra apps --yes
./flash j36-ultra diamond --yes --reboot
```

Each command must finish verification before the next. Normal board builds
also prepare their host tool. The J36 feed loader is rebuilt from the current
source and tied to its source fingerprint, so an older bundled loader is not
silently substituted for the new reboot command.

## Reboot only

The requested commands are implemented:

```sh
./flash alcatel-pixi7 --reboot
./flash j36-ultra --reboot
```

They request a normal reboot without selecting or writing a partition image.
The board must be in a supported programmer/download transport, with the
matching programmer or source-built feed loader available. These commands do
not attach to a normal USB serial Linux session. If updating an existing source
checkout with an already-built host executable, run `make tools` first.
See [REBOOT_ONLY_R22_3.md](REBOOT_ONLY_R22_3.md) for details and dry runs.

## Shared dashboard and full-screen graphics

Both boards continue using
`device/j36-ultra/rust/src/shared_dashboard.rs` for the home carousel, topbar,
settings and power overlay. No extra Diamond title or Power button is added
to the Alcatel topbar. Touch and phone capabilities add the controls they need;
the cellular indicator stays immediately left of the battery.

Alcatel's new GLES2/GBM/KMS worker presents at the actual native panel size,
rotating the landscape scene in the vertex shader. It requires a supported
Adreno renderer, uses completed page flips for pacing, and performs no CPU
pixel readback. The spinner uses shared vector facets at output resolution,
requests multisampling and records the actual configuration. Its CPU fallback
also uses native antialiased facets and a cached background.

The shared splash clears the whole visible framebuffer at any aspect ratio
on both boards. Only the artwork retains its proportions. Padding and pixels
outside the visible area remain untouched.

External apps retain their private Xvfb/XWD software bridge. The dashboard
releases GPU scanout while those apps run. This release does not claim that
Firefox, streaming/video decode or every application is hardware accelerated.
[GRAPHICS_R22_3.md](GRAPHICS_R22_3.md) gives the renderer and ownership details.

## Stock-correct touch and landscape-only rotation

The supplied stock GT967 configuration has raw dimensions **1024 × 600**. The
stock model-specific driver swaps X/Y and inverts raw X. The previous DT
incorrectly described raw dimensions as 600 × 1024, so part of the useful range
was clipped and calibration could not recover it.

The new mainline DT uses raw 1024 × 600, inversion before swapping, and exposes
native portrait input ranges X=0…599 / Y=0…1023. The UI applies its landscape
transform exactly once, then uses the result for hit targets, swipes and app
pointer events. A physical horizontal swipe therefore changes the landscape X
coordinate used by the common carousel.

Calibration version `v3-kernel-native-panel` discards old v1/v2 matrices and
requests five crosses once. Tap and release each cross. The same sparse-axis,
slot reuse and third-tap fixes remain. Install the matching new kernel/DT and
UI together; replacing only the UI cannot repair the earlier kernel clipping.

Automatic orientation remains limited to the two landscapes. Captured MPU and
Kionix alternatives are included; ambiguous or absent sensor readings retain
the current landscape. Rotation transactions wait for actual GPU release and
new-frame presentation before changing input coordinates. They suppress held
or queued contacts during that transition.
See [TOUCH_R22_3.md](device/alcatel-9006w/TOUCH_R22_3.md).

## Microsoft splash and white-flash handling

The kernel prepares the native Microsoft artwork before its initial display
commit. Framebuffer text-console rendering is disabled while diagnostic logs
remain available. The backlight guard now executes before MDP clock/timing and
IOMMU takeover, covering the interval that occurs before panel `prepare()`.
Both retained-panel and cold-start paths require two observed frames before
restoring illumination.

The Microsoft frame is kept while the verified GPU runtime becomes ready.
Spinner/dashboard release is acknowledged explicitly; a prepared CPU buffer
alone is not treated as proof that an old GPU scanout has disappeared.

A brief dark interval is possible in the current cold controller takeover.
An OEM flash that happens before Linux begins is outside the kernel guard;
Alcatel aboot is not replaced by this change. Physical seamlessness still needs
a device boot. See
[TAKEOVER_R22_3.md](device/alcatel-9006w/mainline/TAKEOVER_R22_3.md).

## Wi-Fi, modem, audio and battery

The OEM board code reads its factory Wi-Fi address from
`/tctpersist/data/param/macaddr`. The new setup reads the matching captured
partition read-only, validates a nonzero unicast address, applies it before
WPA and checks the sysfs readback. An already valid interface address is kept.
Any local fallback is labeled as such rather than represented as factory data.

The exact stock RMTFS region is **0x86680000 / 0x160000**, ending at
0x867e0000. It combines the two inherited slices; it does not grow into RFSA or
MPSS memory. The compiled DT validator checks the size, client and lack of
overlap. Modem startup requires this live contract and exposes failure instead
of allowing the previous rapid automatic recovery loop.

RPMSG WWAN control is now built and linked for the stock-supported control
channels. The private runtime explicitly supervises PolicyKit, prepares udev
properties for actual modem control/data ports, and waits for real service
readiness before ModemManager probing. Authorization stays enabled; the
stripped setuid activation helper is not re-enabled.

QDSP6/APR audio depends on the modem/DSP remaining up. The corrected remote
storage buffer addresses the confirmed crash that can prevent those services
from appearing. Audio now keeps useful dependency/error status; it does not
create a dummy ALSA card. Card registration, playback and cellular call audio
remain separate hardware checks. Two-way call audio routing is not claimed.

Your battery uevent already proves a detected, charging battery. With no valid
capacity gauge, the UI shows the measured voltage and charging indication
(for the supplied reading, approximately **+3.70 V**). It does not infer a
percentage from loaded battery voltage. The previous captured PM8916 charging
policy is retained; this update changes its presentation, not cell limits.

## Earlier r22 changes retained

Volume Up + Volume Down held for two seconds, followed by release, requests the
supported Alcatel EDL or J36 BROM path once. See [BOOT_KEYS_R22.md](BOOT_KEYS_R22.md).
The J36 kernel/ramdisk packer retains its checked XZ path and the unchanged boot
partition budget; see [BOOT_BUDGET.md](device/j36-ultra/BOOT_BUDGET.md).
BusyBox-compatible firmware timeouts, private D-Bus device-node permissions,
application readiness checks and independent USB diagnostics remain included.

## Verification after your build

The short checks for this revision are:

```sh
cat /run/diagnostics/renderer.json
cat /run/mixos-splash-release
cat /run/diagnostics/touch-input.log
cat /sys/class/net/wlan0/address
cat /run/diagnostics/services-state.json
cat /run/diagnostics/modem-health.json
cat /run/mixos-radio-status
cat /proc/asound/cards
cat /run/mixos-audio/status.json
```

A nonzero Wi-Fi MAC alone does not establish association; a running remoteproc
alone does not establish registration. Renderer `presenting` plus completed
frames, actual service states, fresh signal data and a real ALSA card provide
separate evidence. If a file is absent, preserve that fact in any report.

[VALIDATION_R22_3.json](VALIDATION_R22_3.json) contains the final current-source
compile/test receipt. Older receipts are historical. No physical tablet was
attached or flashed during source validation, and no measured device FPS or
seamless OEM-to-Linux handoff is claimed. The earlier SCM single-CPU bring-up
issue and software application bridge remain performance limitations.
