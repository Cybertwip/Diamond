# 9006W upstream kernel profile

This profile consumes the same moving upstream kernel branch as the J36 Ultra
pipeline. It builds an ARM32 MSM8916 kernel, a new mainline device tree, the
9006W panel driver and upstream board drivers. It does not import the stock
kernel binary, a frozen kernel tree, the downstream 3.10 configuration, or the
old MDSS device tree into a new kernel.

The shared source helper resolves the selected branch for each build. The
manifest records the resulting Git commit, release, configuration, modified
board sources, compiler, compiled objects and final-link evidence. Recording a
resolved commit is build provenance; it does not change the moving branch into
a bundled kernel snapshot.

Board overlays have a managed SHA-256 receipt in their kernel worktree. A later
build updates only missing files, identical files, or files matching the last
managed version. A user edit to an overlay causes the build to stop with its
path before changing source files. Kconfig/Makefile additions preserve the
surrounding source. The build manifest also records a hash of the tracked Git
diff, so a resolved upstream commit is not misrepresented as an untouched tree.

## r21 hardware integration and observed baseline

The user confirmed that r20 boots the Diamond dashboard and provides the USB
shell on the actual Alcatel Onetouch Pixi 7 4G / 9006W. Its live status shows
`/dev/fb0`, a 600×1024 32-bit framebuffer with 2432-byte stride, the Goodix
600×1024 input ranges, and a configured high-speed USB gadget. Those results
supersede the earlier r19/r20 pending-test notes below. r21 retains the working
panel power sequence, framebuffer interface and USB PHY/VBUS connections.

r21 adds source-built WCNSS Wi-Fi support, read-only PM8916 power telemetry,
verified PMIC shutdown preparation, MPU6050 orientation, QDSP6 media audio,
RTC interfaces and the kernel facilities required by the full application
runtime. Compiling these additions does not establish their physical operation.
The r22.2 profile also includes the stock Kionix KXTJ9 alternative on I2C2 at
0x0e: the supplied live log shows that the MPU6050 at 0x68 does not answer.
Both captured variants are described; the UI uses only a successfully bound,
recognized IIO sensor and retains manual landscape selection otherwise.
The original stock DT and the vendor reference source are recorded in
[hardware-evidence.json](hardware-evidence.json); the generated capture and
compiled-DT reports check those facts for each build.

## r22 physical boot recovery

r22 adds the missing physical Volume Up input, using captured TLMM GPIO107,
active-low polarity, a pull-up, 2 mA drive strength and 100 ms debounce.
Volume Down remains the captured PM8916 RESIN input. GPIO108 is the stock
camera-focus entry and is not substituted for Volume Down.

`pm8941-initial-key-state.patch` samples the actual RESIN status when its
input device is opened on this board. Upstream otherwise only processes IRQ
edges, so a key held before the kernel registers the input could be missed.
The new callback serializes with the IRQ handler, reports the current level,
and returns a read error without manufacturing a keypress. Other boards and
the power-key input retain their existing behavior.

The early initramfs handler can therefore recognize both volume keys before
starting the applications, writable data mount or radio services. It uses
the existing EDL restart command after the physical hold/release sequence.
The kernel-side path still requires the kernel, PMIC/GPIO drivers and
initramfs to boot. It does not replace a boot-ROM recovery mechanism for a
corrupt or unbootable BOOT image, and it does not modify the OEM bootloader.
The independent BOOT-tail logger can already have written before init runs.

Capture and compiled-DT checks in `boot_keys.py` reject mismatched key wiring
or a changed TCSR binding. [boot-recovery-evidence.json](boot-recovery-evidence.json)
records the exact stock evidence and the input/readiness interfaces.

## Inputs and generated data

`build.py` accepts `--source`, `--cross-compile`, `--output-dir`, `--stock-boot`,
the required original `--capture`, and `--jobs`. Its `manifest.json` uses
`diamond.alcatel9006w.kernel-build.v1` with `profile: msm8916-mainline`, so the
normal boot-image packager consumes its products. `--panel preferred` is the
default. `--panel hx8279a` or `--panel txd-boe` selects another captured variant
explicitly.

The captured ARM32 stock boot supplies board selection IDs, memory reservations,
panel commands, panel timing, reset delays and a check of the wiring. It does
not supply a runtime kernel or the downstream configuration. The build fails
when the captured board disagrees with the supported 9006W wiring. The new DTB
is wrapped in a freshly generated QCDTv3 using the measured stock selectors.

The generated panel header contains only the selected panel's captured DCS
writes. MDSS packet type 0x05 is translated to a DCS write with one command byte;
the vendor's zero padding is omitted. Packet type 0x15 keeps its command and
parameter bytes. Wait times are preserved. Other packet types are rejected.

The stock preferred-panel phandle selects the short HX8279A initialization
sequence. The stock DT also contains a TXD/BOE variant. The bootloader can make a
different live choice; a static stock boot dump does not prove that live choice.
The selected variant and this uncertainty are recorded in `dt-report.json`.

## Persistent console profile

The normal profile builds `CONFIG_DIAMOND_BOOTLOG`, `CONFIG_PSTORE`,
`CONFIG_PSTORE_ZONE` and `CONFIG_PSTORE_CONSOLE` into the kernel. The generated
header binds the fixed final 2 MiB BOOT tail to the validated original GPT.
`emmc-bootlog.json` is hash-bound into the kernel manifest, and product import
requires the enabled configuration, real driver object and matching report.

The backend verifies the internal SDCC1 eMMC, exact partition identity and
installed Android header, then uses ordinary-context synchronous I/O through
pstore/zone. Its async worker starts at `fs_initcall_sync`; the board-conditional
`pstore-init-early.patch` registers pstore at `fs_initcall` so a private mount can
activate recovery and console replay without PID 1. Other board configurations
retain upstream's late initcall. The original upstream cache stays shared;
patches are applied to the owned Alcatel worktree and recorded in provenance.

r18 corrects the MMC identity check to use the parent disk's device number.
The actual r17 kernel uses `CONFIG_MMC_BLOCK_MINORS=8`, while the validated
BOOT partition is number 23. Linux assigns such a partition the extended
block major (259); the parent MMC disk retains major 179. Checking the child's
major rejected the correct BOOT partition before logger registration. The
new check retains the SDCC1, non-removable, UUID, name and geometry gates.
The regression compiles and executes the actual production predicates with
both legacy and extended partition numbers. The later r18 hardware capture
confirms that this corrected backend activated, saved console messages and
recovered them through EDL. That capture also shows `/init` and apps mounting.
See [bootlog-numbering-evidence.json](bootlog-numbering-evidence.json).

Automatic image assembly adds a unique canonical `diamond.bootlog_id=<32hex>`,
initcall traces, timestamps and a 1 MiB printk ring. The stored-header gate
conservatively requires an unquoted command line and canonical ID spelling.
An explicit command line without an ID is kept verbatim with logging disabled;
unsupported quoted/aliased activation forms fail during packaging. Images may
end at the 30 MiB tail boundary but must not cross it.

The console zone has no checksum or transactional guarantee. There is no raw
panic MMC writer, and no promise of logs before storage or worker progress.
The recovery/EDL readers report freshness and integrity limits separately.
See [ALCATEL_EMMC_LOGS.md](../../../ALCATEL_EMMC_LOGS.md).

## r20 framebuffer device and USB VBUS connection

The r19 capture contains a successful MSM DRM initialization, framebuffer
console and `fb0` registration, HX8279A panel initialization and verified apps
activation. The user reports display output. The saved dashboard log repeatedly
reports `no fb0 device node`, while the exact embedded configuration has
`CONFIG_FB_DEVICE` unset. `CONFIG_DRM_FBDEV_EMULATION` and
`CONFIG_FRAMEBUFFER_CONSOLE` alone do not provide the userspace `/dev/fb0`
character interface.

r20 requires `CONFIG_FB_DEVICE=y` in the actual configuration and product
import. The builder also checks `drivers/video/fbdev/core/fb_chrdev.o` and
`fbsysfs.o`, with `fb_register_chrdev` and `fb_device_create` in the linked
kernel. Manual node creation cannot replace those omitted implementations.
The Alcatel dashboard takes the foreground VT into graphics mode before
unblanking; ordinary/error cleanup restores the mode it changed. The VT guard
does not change printk or persistent logging and does not promise restoration
after an abort or fatal signal. See the
[framebuffer evidence](framebuffer-device-evidence.json) and
[dashboard adapter notes](../diamond-ui/README.md).

The same r19 snapshots show a bound `ci_hdrc.0` gadget, target `ttyGS0`, and
extcon `USB=1`, but UDC state stays `not attached`. The controller did not have
the extcon property already present on its PHY. r20 adds
`extcon = <&pm8916_usbin>` to `&usb`, preserving the same property on
`&usb_hs_phy`. Validation of the compiled DT requires both phandles to resolve
to the expected PM8916 USB input. This supplies the controller's cable-state
path. The subsequent r20 live shell confirms host enumeration. See
[USB VBUS evidence](usb-vbus-dt-evidence.json).

The bounded startup binding record now includes `fb0.dev` and `fb0.node`.
Together with `ui-ready`, the dashboard log, UDC state and extcon state, a new
capture can distinguish kernel character registration, node creation,
dashboard startup and USB attachment. The r20 live shell and user-confirmed
dashboard are the current working baseline; the earlier failure remains
recorded in [r19-hardware-log-analysis.json](r19-hardware-log-analysis.json).

## Retained r19 display DMA ownership and userspace snapshots

The r18 trace reports MDP5 v1.6 and then KMS failure with `-16` (`EBUSY`). The
captured config enables `CONFIG_ARM_DMA_USE_IOMMU`. ARM DMA setup attaches its
initial domain before DRM probes; the exact 6.12.121 MSM driver otherwise tries
to attach a different private domain while that mapping still owns the group.
The 16 ms source delay before address-space creation matches the trace.

`drm-arm32-dma-domain.patch` checks the exact Alcatel/MDP5 identity, current ARM
mapping and a single-device group before releasing the architecture mapping.
It allocates the candidate domain/object first, retains normal IOMMU ownership
checks and refuses unknown owners. KMS allocation failure detaches before
freeing its newly attached domain. This relies on the static on-SoC group not
changing during the separate public group-inspection and legacy detach calls.
The production builder records both patched files and the compiled MSM IOMMU
object. Sixteen tests execute the actual C paths, including the original
`EBUSY` reproduction, references, group guards, failures and retries.
See [drm-dma-domain-evidence.json](drm-dma-domain-evidence.json).

The normal initramfs starts `mixos-startup-log` in the background. At scheduled
delays of 2, 10 and 65 seconds it writes eight bounded records through one
verified `/dev/kmsg` descriptor, preserving per-open rate limits. It includes
USB binding, UDC/extcon/provider state and 160-byte fragments of runtime logs;
control bytes are escaped. It exits after the third checkpoint, never opens
storage and does not configure USB. The kernel's existing pstore console saves
the records. Stock recovery images omit this helper. Leave a normal test boot
running for about two minutes before EDL collection.

The later r19 hardware capture records the mapping release and successful
DRM/framebuffer initialization, followed by panel success. All three userspace
checkpoints are present. It still reports failed CPU boot-address setup and
unavailable SCM EDL support. These are separate, unchanged issues in r20;
use the working stock-kernel recovery shell or hardware EDL route. No
force-legacy-SCM or speculative reset change is included. The original failure
is documented in [r18-hardware-log-analysis.json](r18-hardware-log-analysis.json).

## Hardware mapping and present limits

### Console policy from the working stock-kernel baseline

This board is the Alcatel OneTouch Pixi 7 4G / 9006W. Its earlier BusyBox USB
shell worked with the captured stock kernel. That actual kernel disables both
MSM and HSL debug-console drivers, even though its UART2 DT node says `ok` and
the header contains `console=ttyHSL0`.

The previous mainline port activated a different, synchronous MSM UART console.
Its upstream write loop can wait indefinitely for TX readiness while holding
the UART lock with interrupts disabled; clock-enabling errors are ignored by
its setup helper. This is an unverified boot dependency. It has not been proven
to be the cause of the user's black screen, and unwired pins alone do not prove
that the UART cannot transmit.

r14 disables `CONFIG_SERIAL_MSM_CONSOLE`, leaves UART2 disabled, and removes
`stdout-path`, `linux,stdout-path` and the serial0 alias from this board overlay.
Normal captured bootargs remove MSM/HSL and early-console selections and use
`console=tty0` when no other console remains. `CONFIG_PRINTK`, virtual console
and framebuffer console remain required. Product import independently rejects
an old receipt that restores the hardware UART console. The USB shell still
starts independently of the Diamond UI. No new panel GPIO, memory, CPU startup
or firmware changes are inferred from the absence of USB.

### USB PHY initialization and clock suppliers

r13 explicitly builds `CONFIG_QCOM_A53PLL=y`. The enabled APCS node declares
the A53 PLL as a clock supplier; APCS provides the mailbox used by the RPM
transport, as well as its CPU clock child. A missing PLL initially defers
supplier-linked probes and leaves the CPU clock child unresolved. The kernel's
ten-second deferred-probe fallback may relax some inferred links, so this is
not a claim that every consumer was permanently blocked on the user's tablet.

The captured PHY tuning is encoded as one eight-byte DT array:

```text
00 44 01 62 02 24 03 13
```

The first byte of each pair is an offset from ULPI register 0x80; the resulting
register/value pairs are 0x80/0x44, 0x81/0x62, 0x82/0x24 and 0x83/0x13.
The old comma-separated expression applied `/bits/ 8` only to the first pair,
producing 26 bytes. The source-owned `usb-phy-init-seq.patch` also replaces the
upstream zero-address sentinel with a pair count, since offset zero is valid.
It rejects odd-length data and retains the existing write/reset order.

The build checks the actual compiled DT bytes, hashes the patch/resulting
source, and verifies the PLL and PHY driver objects in the final link.
Regression tests compile the production DTS expression and actual patched PHY
functions, with hardware access stubbed. Physical tuning and USB operation are
not established by those checks.

### ARM32 runtime ABI

The explicit profile is based on `allnoconfig`, so runtime compatibility must
be selected as deliberately as board drivers. It requires `CONFIG_ARM_THUMB`,
`CONFIG_KUSER_HELPERS` and `CONFIG_COMPAT_32BIT_TIME`. The packaged dashboard
has a Thumb entry, and the packaged BusyBox/Go helper use legacy ARM futex,
nanosleep and clock_gettime syscalls. The builder checks the options before
compiling and checks the final `System.map` handlers against `sys_ni_syscall`.
Product import and image assembly also reject missing runtime requirements.

These checks were added in r12 after the previous built kernel exposed those
incompatibilities. They establish compatibility of the compiled kernel's
interfaces, not successful execution on this tablet.

### Drivers and wiring

| Function | Mainline implementation | Validation boundary |
| --- | --- | --- |
| ARM32 CPU/SMP and clock | Upstream `ARCH_QCOM`, MSM8916 SMP include, QCOM SPM and A53 PLL | r19 executes on the boot CPU; secondary-CPU setup reports failure and remains unresolved. |
| Display | MSM DRM MDP5/DSI, 28 nm LP PHY, custom HX8279A panel, fbdev emulation and character interface | User-confirmed r20 dashboard boot; actual framebuffer dimensions/stride observed through the USB shell. r21 preserves the working display path. |
| Backlight | PM8916 LPG/PWM, MPP4, `pwm-backlight` | Exposed through `/sys/class/backlight/backlight`; brightness operation needs hardware validation. |
| Touch | Upstream Goodix GT967, I2C5 address 0x5d, IRQ117/reset12, L17 | r20 exposes event2 with X 0..599, Y 0..1023 and ten slots. r21 gesture/application interaction requires the new userspace test. The vendor DT provides no VDDIO regulator reference. |
| eMMC/SD | Upstream MSM SDHCI, PM8916 supplies | r18 detects internal eMMC, saves the console and mounts apps; SD operation remains untested. |
| USB console | ChipIdea UDC, captured USB PHY values, PM8916 extcon, configfs ACM | Working r20 shell and configured high-speed UDC observed; retained in r21. |
| Wi-Fi | Pronto remoteproc, WCNSS control and WCN36xx/mac80211 | Enabled with captured supplies, GPIOs and fixed memory; same-device signed firmware/NV are staged read-only. Association/DHCP remain device tests. |
| Modem | Q6V5 MSS, SMD/RPMSG, QRTR, BAM-DMUX, remote filesystem memory | Full runtime stages matching firmware and starts rmtfs with private NV copies before modem startup and ModemManager. Radio registration, calls/SMS/data and voice audio are separate device checks. |
| Battery and charging | Board-scoped PM8916 policy, captured TCP032B2 limits and calibrated VADC | Exposes measured voltage, ID, temperature and PMIC charge state. Enables charging only with matching live ID, valid sensors, host USB budget and verified protections. No capacity estimate; physical charging requires a device check. |
| Power-off | Board-scoped PM8916 prepare/readback handler plus upstream PS_HOLD | Programs shutdown type 4 with the OEM delay and readback before permitting PS_HOLD deassertion. No EDL dependency; actual shutdown/USB-connected behavior needs testing. |
| Orientation | MPU6050 at I2C2/0x68 or stock Kionix KXTJ9 at I2C2/0x0e, using upstream IIO drivers with a checked KXTJ9 alias | Each exports its own captured mount matrix. Exactly one recognized, bound sensor may select the two landscape sides; physical operation still needs a device check. |
| Media audio | Upstream QDSP6/APR PCM, primary/tertiary MI2S and internal MSM8916/PM8916 codecs | Enabled card model `Diamond-Pixi7`; requires running OEM modem/APR. Playback/capture and in-call voice routing are not inferred from a successful build. |
| RTC | Existing PM8916 RTC, sysfs/device/proc interfaces and `RTC_HCTOSYS` | Reads valid rtc0 time at boot; unset hardware time still needs network synchronization. |

The r15 panel driver manages GPIO119 (power), GPIO113 (positive bias), and
GPIO114 (negative bias). A read-only analysis of the actual captured stock
kernel recovered the missing sequence: enable the panel regulators, raise
GPIO119, wait at least 10 ms, raise GPIO113 then GPIO114, wait at least 10 ms,
and perform the existing captured reset and DCS initialization. On power-off,
it asserts reset, lowers GPIO114, GPIO113, then GPIO119, and releases the
regulator references. The source proof, hashes, decoded call addresses and
delay calculation are recorded in `panel-power-evidence.json`.

All four GPIO descriptors are acquired with `GPIOD_ASIS`, so probing does not
lower rails that the bootloader left active. Direction changes are checked;
partial initialization errors trigger reverse cleanup, and failed cleanup is
retried without taking duplicate regulator references. The compiled DT must
contain all three active-high GPIOs on the MSM8916 TLMM controller before the
builder can package it. Sleep-command failure does not skip physical shutdown.

This completes an evidenced missing power sequence. It is not proof of the
black screen's cause: stock continuous-splash/LP11 handling can retain the
bootloader's setup. The later r18 log identifies a KMS/IOMMU failure rather
than a printed DCS error. The r19 capture subsequently records successful DRM
and panel initialization, and the user reports display output. The snapshots
identify the userspace framebuffer interface and USB state addressed in r20.

The mode is 600×1024, four-lane RGB888, 60 Hz, with captured horizontal totals of
760 pixels and vertical totals of 1056 lines. The derived pixel clock is
48,153,600 Hz (DRM represents it as 48,154 kHz). Physical panel dimensions are
not guessed.

### Radio firmware and calibration

`/sbin/mixos-firmware` validates the board, nonremovable eMMC, capacity, complete
captured primary GPT prefix and each partition's measured name/start/size.
It mounts OEM `modem` as read-only FAT and `persist` as read-only ext4 with
journal replay disabled. Only bounded PIL firmware files and this device's
WCNSS NV file enter the firmware view under `/run/mixos-firmware/files`.
The loader sets the kernel firmware search path to that view; it does not
modify either OEM filesystem or use an imported device-tree repository's NV
blob. Missing calibration is an explicit Wi-Fi failure.

`mixos-firmware start` prepares firmware and starts WCNSS. `modem-start` also
requires the root service manager's live rmtfs readiness marker and process;
it does not start the modem during generic firmware preparation. The shared
supervisor supplies the remote-filesystem service, QRTR, ModemManager and
network services. A running remote processor does not itself prove an
associated wireless interface or a registered cellular modem.

The compiled WCNSS uses the measured fixed peripheral reservation
`0x8bd00000 + 0x600000`, replacing the upstream dynamic reservation without
reserving it twice. Its L7/S3/L9/L5 supply connections and GPIO40..44 five-wire
interface are checked against all four stock DT entries. `qcom,wcn3620` is the
MSM8916 RF reference selection consistent with those supplies; live RF chip
identity still requires hardware evidence. Bluetooth and camera bring-up are
not implemented by this profile.

### Captured-cell charging, battery telemetry and power-off

The board driver creates `pm8916-battery` and `pm8916-usb` under
`/sys/class/power_supply`. `voltage_now` is measured in microvolts and `temp`
is measured in tenths of a degree Celsius. Battery presence, charging/USB
state and thermal health come from PMIC status bits. The parent device
exposes `battery_id_microvolts`, `battery_id_ohms`,
`battery_therm_millivolts`, `charging_policy`, `charger_registers`, and
boot/reset reasons. For example:

```sh
cat /sys/class/power_supply/pm8916-battery/device/charging_policy
cat /sys/class/power_supply/pm8916-battery/device/charger_registers
cat /sys/class/power_supply/pm8916-battery/temp
cat /sys/class/power_supply/pm8916-battery/status
```

The previous implementation only monitored these peripherals; it could not
start charging. The r22.2 policy accepts the captured `tcp032b2_3240mah`
profile only when the **live** ID is 95,000–105,000 Ω. The user's reported
100,000 Ω matches its nominal ID. This ±5% eligibility window is a
conservative software choice, not a claim about OEM resistor tolerance.
The three other captured profiles remain available as evidence and never
select this policy. The generic LBC and VM-BMS drivers remain disabled so
there is one charging owner. No voltage-to-percentage estimate or synthetic
`capacity` is exported.

All four captured stock DT entries must agree on the profile, charger
limits and ADC wiring before the build accepts them. VBAT uses absolute
microvolts with a 1:3 prescale. BAT_ID and BATT_THERM use ratiometric
millivolts with a 1:1 prescale and 2000 µs settling. The thermistor channel
has the captured vendor scale-function 1: the board policy interpolates
the exact 83-point `adcmap_btm_threshold` from the device's GPL ADC driver.
Out-of-table voltages produce unknown temperature and disable charging.
The table and register evidence are recorded in
[charging-policy-evidence.json](charging-policy-evidence.json).

| Policy condition | Result |
| --- | --- |
| Valid profile, 10°C ≤ temperature < 45°C | At most 4.20 V target and 450 mA programmed IBAT setting |
| 0°C < temperature < 10°C, or 45°C ≤ temperature < 55°C | Captured cool/warm limits: 4.10 V and at most 360 mA |
| Temperature ≤ 0°C or ≥ 55°C, invalid sensor/ID, absent USB/battery, PMIC thermal/charge fault, or unverified register state | Disable charging; show the reason |
| Cell voltage below captured 3.45 V cutoff | Disable charging; deep-cell recovery is left to the stock charging environment |
| Cell voltage reaches the current target | Disable and hold until a real unplug; leaving a derated zone may allow the normal target |
| 232 minutes since first successful enable in the USB session | Disable; the software timeout includes paused and suspended time |

The host-selected USB gadget configuration requests 500 mA. The ChipIdea
callback supplies the actual accepted budget; reset, suspend and disconnect
replace it with their corresponding lower budget. An initial or unknown
budget is zero. IBAT is rounded down in 90 mA steps, bounded by that budget
and the temperature limits above. A dedicated charger with no USB gadget
budget cannot enable this policy; BC1.2/DCP detection is not implemented.
The vendor driver treats IBAT as covering system plus battery demand, but
this update does **not** establish or measure a total USB input-current
limit. `programmed_ibat_ma` describes the register setting only. A busy
tablet can consume available power without increasing battery charge.

Before any ADC dependency can defer probe, the driver confirms charging is
disabled. It then programs the captured 4.225 V safety ceiling, 1.44 A
hardware IBAT ceiling, enabled hot/cold protection, BAT_ID presence
detection, VIN_MIN and the 232-minute hardware timer. The captured VIN_MIN
request of 4225 mV quantizes to 4200 mV using the vendor register formula.
The operational target stays below those ceilings. It does not disable
thermal comparators, watchdog or end-of-charge protection, and refuses a
preexisting comparator override. Every active poll verifies the protection,
target-current, target-voltage and control registers. It does not restart
the hardware timer on each poll. A register error latches charging off;
the diagnostic state distinguishes confirmed disable from unknown control.
USB callbacks only update a budget and queue work; sleeping ADC/SPMI
operations remain in the worker. Suspend and removal cancel that worker
and confirm disable.

These source checks, fault-injection tests and ARM compilation do not prove
physical charging or total USB draw. Confirm the measured temperature,
policy reason, live register values and actual battery status on the tablet.

The power-off handler is independent from the optional SCM EDL path. On a
real `POWER_OFF` request it clears the PM8916 PS_HOLD enable bit, waits the
OEM's minimum 500 µs, selects type 4, re-enables the bit, and reads both fields
back. Its final guard blocks PS_HOLD if preparation failed. Registration
publishes `/sys/kernel/diamond_poweroff/ready` with
`pm8916-verified-poweroff-v1`; this is the userspace/kernel ABI, not a claim
that the tablet has already passed a shutdown test. The userland power menu
uses this readiness check and the actual power-off syscall after stopping
services. It does not substitute a reboot.

The OEM hardware long-hold policy is retained: the captured power key has a
10256 ms first timer, a 2000 ms second timer and reset type 7. A normal menu
request can power off; continuing to hold the hardware key into that emergency
sequence remains a hard reset. No guessed charger wake or MediaTek registers
are written.

### Orientation, media audio and runtime facilities

All four stock DT entries describe two possible accelerometers. The MPU6050
at 0x68 uses the exported mount matrix `1,0,0; 0,-1,0; 0,0,-1`, derived from
the captured `Portrait Down Back Side` placement and the vendor P6 transform.
The Kionix KXTJ9 at 0x0e uses `0,1,0; 1,0,0; 0,0,-1`, directly derived from
the stock axis-map and negate properties. Its VDD/VIO supplies are L17/L6,
and its falling-edge interrupt is GPIO115. The new upstream IIO alias checks
WHO_AM_I against the stock driver's supported IDs 0x05, 0x07 and 0x08 before
writing configuration registers; unrelated parts are rejected.

Raw samples remain unrotated. Userspace verifies the matching exported matrix,
converts measured axes to gravity, and permits only the two landscape sides.
Flat, portrait, inconsistent, missing or ambiguous sensor readings retain the
current landscape; they never force a portrait layout. A stable reading is
required before changing sides. This provides driver and userspace support;
the supplied log only proves that the old MPU6050-only probe failed, not which
sensor will bind on this tablet. Manual landscape selection remains available.

The stock sound card specifies the internal codec and primary MI2S, with
9.6 MHz master clock and the PM8916 microphone paths. r21 uses the upstream
`msm8916-modem-qdsp6.dtsi` transport and reserves LPASS to QDSP6 so that direct
CPU audio cannot compete for it. The board does not import the Idol3 external
amplifier settings. The card's media route and actual ALSA control-name rules
are recorded in [audio-routing-evidence.json](audio-routing-evidence.json).
Digital volume exposes ALSA values 0..124; 84 is 0 dB, and userspace caps its
range at that point. Speaker/headphone/microphone operation requires live
validation. QDSP6 media support does not implement or prove modem in-call
voice routing.

The source profile explicitly enables proc sysctl, SysV IPC, POSIX queues,
mount/user/PID/IPC/UTS/network namespace support, seccomp/filter, uinput and
joystick input for the full application runtime. RTC interfaces expose the
already-present PM8916 clock. The actual MSM8916 `qcom,prng` node uses the
upstream Qualcomm RNG driver; Linux 6.12.121 deliberately does not credit this
older PRNG as a true entropy source. Its compatible/quality are not overridden.
The runtime's entropy daemon and normal kernel entropy gating remain necessary.

## Explicit EDL restart

`edl.patch` adds the board-specific `CONFIG_POWER_RESET_MSM_EDL` path. It uses
the vendor MSM8916 SCM BOOT service 0x10 with arguments `(1, 0)` for the exact
`edl` restart command when that secure call is available. r22 also implements
the OEM fallback when that call is unavailable: an SCM-mediated IO write of
`1` to the captured TCSR resource at `0x0193d100`. Both the captured stock
binary and the related GPL reset driver establish this fallback. The same
address is supplied by upstream `qcom,dload-mode` as TCSR + `0x6100`.

Selection requires the 9006W/MSM8916 compatible pair, that exact validated
address and advertised SCM IO-write support. Readiness checks do not write
TCSR. The supported BOOT method takes precedence, and failure of a selected
method is not hidden by trying another method during final reset. The
generic crash-dump download-mode arguments remain distinct. SCM convention
detection is unchanged; the observed SMC32 selection is not forced to a
legacy ABI.

The prepare notifier selects a warm reset before the PM8916 power-key notifier
programs the PMIC. The final SCM request runs in the restart handler, after
`qcom_scm_shutdown()` would otherwise clear download mode, immediately before
PS_HOLD deassertion. No guessed emergency-download IMEM address is written.
The captured 9006W DT does not contain that optional vendor resource.

The driver publishes `/sys/kernel/diamond_edl/ready` with the token
`msm8916-scm-edl-v2` only when a supported SCM method, the bound PM8916
warm-reset provider and the restart handlers are established. The adjacent
read-only `method` attribute names `boot-call` or `tcsr-io-write`. The target
command checks readiness. This means the software path registered; an EDL
roundtrip still requires a physical tablet test. Failed explicit EDL arming
stops the restart chain instead of silently converting the request to an
ordinary reboot. The r21 PMIC poweroff preparation is retained; the r22.2
captured-cell charging policy is documented above.

The r19 hardware log reports `SCM EDLOAD call is unavailable; EDL stays disabled`,
and r21 retained that single-method implementation. r22 addresses the
demonstrated missing OEM fallback. The checked `edl-v1-to-v2.patch` migration
allows the normal build to update a previously managed r21 kernel worktree;
it preflights the complete canonical result before changing existing files.
Fresh and repeated builds are also checked. Secondary-CPU initialization is
not changed by this recovery update.

## Verification

The build fails if requested configuration options do not resolve, if the
embedded IKCONFIG differs from the build configuration, if required drivers
have no ARM32 object and final-link function, or if the new DT selectors differ
from the capture. `kernel_products.load_products()` verifies the resulting
manifest and file hashes before the boot-image packager accepts them.

The builder also reads `_text` and `_end` from the built `vmlinux`, including
the BSS region in the kernel's memory footprint. It binds that size to the
captured physical kernel address and rejects a span that reaches into the
captured ramdisk start. The `kernel_memory` manifest record supplies that
footprint to the final packager, which checks it against the actual new ramdisk
interval. This check does not establish bootloader relocation behavior or
validate the decompressor's additional workspace.

The command decoder and capture-to-mainline translation have focused tests:

```sh
ALCATEL_TEST_STOCK_BOOT="$PWD/firmware/alcatel-9006w/stock-boot.img" \
python3 device/alcatel-9006w/mainline/test_captured.py -v
```

Set `ALCATEL_TEST_MAINLINE_DTB` to the build's `board.dtb` to add the compiled-DT
wrapping check. No tests communicate with a tablet or flash storage.

`python3 device/alcatel-9006w/mainline/test_panel_power.py -v` compiles the
actual panel driver against a host-side GPIO/regulator/DSI fixture and injects
failures to check transition order, cleanup and reference accounting. This
checks software behavior; it does not simulate the physical display.

The r21 validation build used Linux 6.12.121 at
`9d1a0a88d90ae4f45ec1a123b0a20ffd35ae54e4`, selected solely for reproducible
validation of the existing source pipeline. It produced 37 final-linked
driver proofs and passed 118 mainline checks, including the actual stock/DT,
PMIC failure/readback harness and final framebuffer ELF tests. Eight additional
radio tests cover the generated capture profile and the production shell
firmware view, including missing/conflicting NV and path escapes. No test
communicated with the tablet. The recorded kernel RAM span is 14,624,080 bytes,
ending at `0x80dfa550`, leaving 2,120,368 bytes before the stock ramdisk start
`0x81000000`; the packager checks the actual image intervals again.

## Source references

The upstream equivalents used for this port can be inspected in the moving
stable branch:

- [ARM32 MSM8916 wrapper](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/arch/arm/boot/dts/qcom/qcom-msm8916-samsung-grandmax.dts?h=linux-6.12.y)
- [ARM32 MSM8916 SMP setup](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/arch/arm/boot/dts/qcom/qcom-msm8916-smp.dtsi?h=linux-6.12.y)
- [MSM8916 SoC DT](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/arch/arm64/boot/dts/qcom/msm8916.dtsi?h=linux-6.12.y)
- [PM8916 supply connections](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/arch/arm64/boot/dts/qcom/msm8916-pm8916.dtsi?h=linux-6.12.y)
- [Goodix GT9xx binding](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/Documentation/devicetree/bindings/input/touchscreen/goodix.yaml?h=linux-6.12.y)
- [ChipIdea MSM glue](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/drivers/usb/chipidea/ci_hdrc_msm.c?h=linux-6.12.y)
- [Q6V5 modem remoteproc](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/drivers/remoteproc/qcom_q6v5_mss.c?h=linux-6.12.y)
- [WCNSS remoteproc](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/drivers/remoteproc/qcom_wcnss.c?h=linux-6.12.y)
- [WCNSS firmware/NV transport](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/drivers/soc/qcom/wcnss_ctrl.c?h=linux-6.12.y)
- [PM8916 VADC driver](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/drivers/iio/adc/qcom-spmi-vadc.c?h=linux-6.12.y)
- [MSM8916 QDSP6 audio wiring](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/arch/arm64/boot/dts/qcom/msm8916-modem-qdsp6.dtsi?h=linux-6.12.y)
- [Internal analog codec](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/sound/soc/codecs/msm8916-wcd-analog.c?h=linux-6.12.y)
- [Qualcomm PRNG/TRNG distinction](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/drivers/crypto/qcom-rng.c?h=linux-6.12.y)
- [Vendor Pixi2_7_TMO board reference](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/tree/9f357467cef16b34bae36692f20cc6d51d555a67/arch/arm/boot/dts/pixi2_7_tmo)

The panel data used in a build is identified by the stock boot SHA-256 and the
captured command-property SHA-256 values in that build's report. The vendor
reference is evidence for bindings and wiring; it is not the kernel source
selection for this pipeline.
