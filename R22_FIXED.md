# Diamond r22.2 — cumulative source update

This update contains the complete Diamond sources for Alcatel OneTouch Pixi 7
4G / 9006W and J36 Ultra. It retains the earlier r22 boot-key, touch-release,
Microsoft splash, runtime and J36 boot-budget changes. Build the firmware on
your workstation using the normal targets. No built boot/apps images are
included in this delivery.

## Build and install

Extract `Diamond_Dual_Board_r22_2_Source.zip` into a new working directory.
Keep your original Alcatel capture and J36 signing configuration available.
The smaller `Diamond_Shared_Dashboards_r22_2_Source.zip` is a source subset for
reviewing the shared UI and both adapters. It is already included in the full
archive and is not a second board update to apply.

```sh
mkdir -p "$HOME/Projects/diamond-r22-2"
ditto -x -k "$HOME/Downloads/Diamond_Dual_Board_r22_2_Source.zip" "$HOME/Projects/diamond-r22-2"
cd "$HOME/Projects/diamond-r22-2/Diamond"
export ALCATEL_INPUT_DIR="${ALCATEL_INPUT_DIR:-$HOME/Projects/Diamond/firmware/alcatel-9006w}"
export DIAMOND_VM="${DIAMOND_VM:-${J36_VM:-darkos-r36}}"
DIAMOND_JOBS=16 make alcatel-pixi7
```

Use the actual location of your original capture if it differs. For J36:

```sh
DIAMOND_JOBS=16 make j36-ultra
```

There is no need to delete the VM or application dependency caches. The
builders regenerate changed source products. Reusing an old imported kernel
is rejected if it lacks current display and sensor requirements. Do not copy
old boot/apps binaries into the new package.

After a successful build, enter EDL using the method available on the installed
Alcatel image and run:

```sh
./flash alcatel-pixi7 splash --yes
./flash alcatel-pixi7 apps --yes
./flash alcatel-pixi7 diamond --yes --reboot
```

The Microsoft artwork is unchanged, so an already installed Microsoft OEM
splash does not need reflashing. The new kernel and userspace are still required
for panel handoff and touch fixes. Use apps and boot from the same build. Each
command must complete verification before the next.

For J36, the earliest splash and key detector are in the source LK image:

```sh
./flash j36-ultra splash --yes
./flash j36-ultra apps --yes
./flash j36-ultra diamond --yes --reboot
```

The checked partition layouts, original-partition backups and readback
verification remain. See [QUICK_START_R22.md](QUICK_START_R22.md) for inputs
and [FLASHING.md](FLASHING.md) for the flash interface.

## One dashboard implementation

Both board entry points use the same presentation module:

| Source | Role |
| --- | --- |
| `device/j36-ultra/rust/src/shared_dashboard.rs` | Common home carousel, topbar, settings, lists, footer and power overlay |
| `device/j36-ultra/rust/src/bin/dashboard.rs` | J36 input, hardware and service adapter |
| `device/alcatel-9006w/diamond-ui/ui.rs` | Alcatel touch, framebuffer, application and service adapter |
| `device/alcatel-9006w/diamond-ui/radio_status.rs` | Bounded, freshness-checked cellular status for the antenna |

The common home has J36's Games, Media, Firefox, Storage, Settings and Xbox
tiles. Colors, artwork, typography, selection, language picker, settings grid
and SHUTDOWN / REBOOT / SUSPEND overlay come from common code. Neither board
adds a Diamond title or a Power button to the topbar.

Capabilities change controls that need hardware-specific behavior. Alcatel
adds touch hit regions, calibration and opposite-landscape controls. Its
cellular antenna sits immediately left of the battery; selecting it opens the
phone interface. Bars use the modem service's actual signal-quality report.
Missing, stale or unavailable service data remains unknown.

Common presentation does not imply every hardware operation is available.
Alcatel suspend reports unavailable until its resume path is validated.
J36-specific warm boot is not emulated with an unrelated reboot. The battery
indicator retains the actual charging state.

## Touch coordinates and landscape gestures

The coordinate path is:

1. Read actual evdev axis ranges and normalize the controller samples.
2. Apply measured controller-to-native-panel calibration.
3. Apply the inverse of the displayed framebuffer rotation once.
4. Use landscape coordinates for hit regions, gestures, keyboard/gamepad
   overlays and application pointer events.

The controller axes need not share the panel's orientation. A 600 by 1024
range does not prove how X/Y align with the glass. The five-point guide measures
that relationship and reads raw samples independently of any previous mapping.

The new calibration format identifies its coordinate basis. Earlier values
are not silently reinterpreted: the first start requests fresh calibration.
Tap each of the five visible crosses and lift after each tap. The cross
acknowledges contact and waits for release. All five points are checked,
including the two held-out points for each candidate three-point fit.

Display and input transforms change together before polling the next batch.
A finger held during a transform change is canceled and must release; a fresh
finger remains usable. Landscape left/right swipes use displayed X movement.
Vertical gestures do not select neighboring home tiles. Application coordinates
subtract the app titlebar only, after landscape mapping.

The earlier Goodix release handling remains: unchanged ABS values survive
tracking-ID changes, dropped frames resynchronize, and third/fourth/fifth taps
are not discarded by a premature three-point fit. Repeat calibration from
Settings → Touch. Persistent retention requires the writable data service.

## Landscape sensors

The supplied console shows the MPU6050 at 0x68 did not respond. All four
captured stock DT entries also describe a Kionix KXTJ9 alternative at 0x0e,
which the previous mainline board tree omitted.

The profile describes both alternatives and builds their IIO drivers. The
KXTJ9 alias checks the stock-supported IDs before configuration, uses captured
L17/L6 supplies and falling-edge GPIO115, and exports its captured axis matrix.
Userspace requires exactly one recognized bound sensor and its matching matrix.

Automatic rotation permits only the two landscape sides. Stable gravity is
required; portrait, flat, ambiguous and invalid readings retain the current
landscape. Missing sensors leave manual selection available. Build and synthetic
IIO tests do not prove which sensor is fitted or that it has bound on the tablet.

## Microsoft splash and the white flash

The initial Linux framebuffer contains the same native Microsoft image before
its first display commit. Framebuffer text-console rendering is disabled;
kernel diagnostics remain in the ring buffer, saved BOOT tail and USB shell.
The animated Diamond starts before slow application-image verification.

The panel driver checks whether the bootloader left HX8279A active: expected
reset/power/bias levels and a successful DCS power-mode read are required. On
success it adopts the running panel without pulsing reset or replaying display-on.

If a cold start is needed, the driver disables the backlight before reset and
initialization. It waits for two observed frame boundaries before DRM restores
the backlight. Failed backlight guarding or missing scanout cannot enable a
lit uninitialized frame. The existing spinner/dashboard lock prevents a late
splash frame from overwriting the dashboard's first frame.

These changes address the identified reset and illumination ordering in source.
Uninterrupted physical pixels across the OEM-to-DSI/MDP handoff still require a
device boot; this update does not claim that measurement.

## Apps, firmware and audio

Two independently reproduced runtime defects are addressed:

- BusyBox 1.31 rejects `timeout -k`. Firmware startup uses supported
  `timeout -s KILL 30` and preserves the real remoteproc result.
- Without an mdev policy, a device scan could restore root-only basic device
  permissions. The old supervisor inherited those inodes, preventing the
  unprivileged D-Bus daemon from opening `/dev/null`. The initramfs now includes
  the pseudo-device policy; the supervisor creates independent, validated basic
  device nodes for the application namespace.

D-Bus startup waits for its complete inherited-descriptor readiness message
and correctly owned socket. Failures preserve bounded stderr beside Xvfb and
input-bridge diagnostics. The actual packaged ARM D-Bus reproduced a status-1
`/dev/null` permission failure in a controlled fixture; the user's particular
crash still lacks its own daemon stderr.

Modem startup matches the real `qcom,msm8916-mss-pil` node. The previous match
could report an absent modem despite `4080000.remoteproc` being present.
Firmware and same-device Wi-Fi calibration still come from read-only OEM
partitions. Audio waits for the real QDSP6/APR card; no dummy card conceals a
deferred probe. Headphone routing uses actual ZERO/Switch enums with checked
rollback.

Status v6 reports boot phase, UI readiness, bound IIO sensors, radio status and
charging policy. It distinguishes application-image verification from services
that attempted startup and failed. USB PHY `runtime_status=unsupported` means
runtime power management is disabled, not by itself a connection failure.

## PM8916 charging

The board policy uses the captured TCP032B2 100 kΩ / 3240 mAh / 4.20 V profile,
matching the reported battery-ID resistance. It checks measured ID, thermistor,
PMIC state and host USB current budget before enabling charging. Unsupported
batteries and invalid readings remain disabled. The generic charging driver
remains disabled so there is only one policy owner.

The board charging evidence and tests record register values, thermal limits
and USB-budget behavior. `charging_policy` and `charger_registers` expose the
selected policy and actual readback. The dashboard reports actual charger
status. It does not infer a percentage from terminal voltage, or present a
programmed battery-current setting as measured total USB input current.

This version uses USB gadget power grants, so a dedicated wall charger without
such a grant remains disabled; BC1.2/DCP detection is not implemented. It also
leaves battery recovery below the captured 3.45 V cutoff to the stock charging
environment. The maximum 450 mA value is programmed IBAT, not a measurement
of total USB current. Physical charging and thermal behavior remain unverified.

## Earlier r22 fixes retained

Hold Volume Up and Volume Down for two seconds during startup, then release
both, to request supported Alcatel EDL or J36 BROM. Existing readiness checks
and bounded single-request behavior remain. See [BOOT_KEYS_R22.md](BOOT_KEYS_R22.md).

J36 selects a self-extracting XZ ARM kernel and checks the aligned kernel/ramdisk
against the unchanged 9 MiB BOOTIMG partition. It tries supported ramdisk codecs
and records the actual budget. The reported overrun was 188,868 bytes. A full
J36 rebuild establishes final fit; the declared partition size was not enlarged.
See [BOOT_BUDGET.md](device/j36-ultra/BOOT_BUDGET.md).

## Validation and first device check

[VALIDATION_R22_2.json](VALIDATION_R22_2.json) records current tests and actual ARM
compile results. Previous receipts are historical; their packed-image hashes
do not describe newly supplied firmware. No physical device was attached or
flashed during this update.

After installing your build, complete fresh calibration, then test horizontal
and vertical swipes, edge taps and an app pointer in both landscape positions.
`mixos-status` should identify format v6 / r22.2 and show current boot phase and
sensor state.

```sh
mixos-status
cat /run/diagnostics/boot-phase
cat /sys/class/power_supply/pm8916-battery/device/charging_policy
cat /proc/asound/cards
tail -n 80 /run/diagnostics/firmware.log
tail -n 80 /run/diagnostics/modem-start.log
tail -n 80 /run/diagnostics/app-session-bus.log
```

The bus log exists only once an application reaches that startup stage. Current
evidence still shows one running CPU after SCM secondary-CPU setup fails and
no registered GPU. Those remain real performance limits: this update does not
claim repaired SMP or GPU acceleration. Media audio, cellular service, charging,
sensor binding and seamless splash timing require hardware confirmation.
