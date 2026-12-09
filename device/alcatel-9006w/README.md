# Alcatel OneTouch Pixi 7 4G / 9006W: r20 dashboard, USB and recovery

`make alcatel-pixi7` uses the same host/VM, upstream-source and publication
pipeline as `make j36-ultra`. It compiles an ARM32 MSM8916 kernel, the board
DT and drivers, the Diamond dashboard and the USB/EDL helper, then packages
`boot.img` and a separate `mixos-apps.img`. The actual tablet is the Alcatel
OneTouch Pixi 7 4G, model 9006W, with Qualcomm MSM8916 (observed SoC ID 206).

## r20: userspace framebuffer interface and USB controller cable state

The r19 hardware capture confirms DRM initialization, the HX8279A panel and
kernel framebuffer console, persistent logs and verified apps activation. The
user reports display output. Diamond's saved log nevertheless repeats
`no fb0 device node`, and no first-frame marker appears. The embedded config
has `CONFIG_FB_DEVICE` unset, so the in-kernel console works without the
userspace framebuffer character interface that Diamond needs.

r20 explicitly enables `CONFIG_FB_DEVICE=y`, validates the resolved config and
requires the compiled `fb_chrdev.o` / `fbsysfs.o` functions `fb_register_chrdev`
and `fb_device_create` in the linked kernel. The Alcatel dashboard takes the
foreground VT into graphics mode before framebuffer unblanking. It restores
the earlier text mode on ordinary exits and returned errors; aborts, fatal
signals and power loss do not have that guarantee. A missing/unsupported VT
on the known stock kernel is accepted. J36's rendering path is unchanged.

The r19 USB snapshots show `configfs.UDC=ci_hdrc.0` and VBUS present, but the
UDC remains `not attached`. The controller now receives the same
`extcon = <&pm8916_usbin>` property already present on the PHY. The compiled DT
checks that both use the observed PM8916 provider. Host enumeration is still
a hardware test. The saved binding snapshot now includes `fb0.dev` and
`fb0.node` so a future capture can distinguish kernel registration from
runtime node creation.

Expected r20 startup is kernel text followed by Diamond once its runtime
succeeds. r20 has not yet been tested on the tablet. Follow the numbered
[current guide](../../ALCATEL_EMMC_LOGS.md), using the cumulative
`Diamond_Dual_Board_r20.zip`, and collect the saved evidence after about two
minutes if either the dashboard or USB fails. The
[r19 evidence report](mainline/r19-hardware-log-analysis.json) records the
actual observations; [VALIDATION.md](../../VALIDATION.md) records the checks
performed on the update.

## Retained r19 display handoff and startup snapshots

The uploaded r18 log proves mainline reaches `/init`, detects eMMC, registers
the persistent console and mounts the apps filesystem. DRM/KMS initialization
has a recorded `-16` failure in the same trace. The ARM32 DMA mapping already owns MDP5's
IOMMU group before MSM attaches its private display domain. r19 adds a checked
handoff for the known board/controller and validates failure cleanup. The
later r19 capture records that handoff, successful DRM initialization and
framebuffer/panel registration; the user reports display output.

The kernel successfully probes USB's PHY, controller and gadget. Three finite
userspace snapshots now save UDC, VBUS, gadget binding and RAM-log fragments to
the persistent console. Those snapshots recovered the separate
framebuffer-device and USB-attachment failures above. See the
[earlier hardware evidence report](mainline/r18-hardware-log-analysis.json).

## r17: persistent eMMC console and recovery

Follow [ALCATEL_EMMC_LOGS.md](../../ALCATEL_EMMC_LOGS.md) for the complete current
workflow. `make alcatel-pixi7` still compiles the mainline source kernel and
matching Diamond apps; it now also builds a bounded pstore console logger and
adds a per-image activation ID. The final 2 MiB of the validated 32 MiB BOOT
partition is reserved, and image builders/flash reject overlap.

`make alcatel-diagnostic` builds a separate stock-kernel BusyBox recovery in
`build/package/arm/alcatel-pixi7-diagnostic`. Flash it with
`./flash alcatel-pixi7 diagnostic --yes --reboot`, then run `mixos-status` at the
tablet shell. The recovery prefix write preserves saved logs; the helper opens
the verified disk/BOOT nodes read-only. `mixos-target edl` remains available.

The EDL collector now decodes saved logs automatically from its existing full
BOOT read. Logs require working eMMC and a completed flush; there is no claim
of panic-safe or pre-storage persistence. Mainline execution and physical log
recovery are confirmed by the r18 capture. The r19 capture adds display
initialization and saved runtime evidence; dashboard and host USB operation
remain the active bring-up work.

## Retained r16 idle policy and historical RAM reader

The user confirmed r15 still produces a black screen and no tablet USB. The
actual installed image has its intended panel fix, QCDT and BusyBox runtime.
The OEM normal boot handoff and early memory ranges show no demonstrated image
layout defect. At that revision no live kernel trace identified the failing
stage; the newer r18/r19 evidence above supersedes that limit.

The captured stock `lpm_levels.sleep_disabled=1` forces WFI-only idle. Mainline
has no handler for that parameter but can discover standalone power collapse
through CPU power-domain idle-state phandles. The normal Alcatel command-line
adapter now adds one effective `cpuidle.off=1` for this stock policy. Explicit
complete `--cmdline` overrides bypass adaptation. This does not bypass SPM
probe or its SCM warm-boot-address setup, and is not proof of the boot cause.
See [idle-policy-evidence.json](mainline/idle-policy-evidence.json).

The older optional `collect-boot-evidence.py --kernel-log` path verifies the
installed kernel hash and fixed RAM fingerprint/layout before reading the static
printk ring. The tested programmer returned no kernel bytes. That historical
attempt remains available, but r17 uses persistent eMMC logs with the normal
collector invocation. See [the current guide](../../ALCATEL_EMMC_LOGS.md) and
[validation record](../../VALIDATION.md).

## Retained r15 panel power and bias sequence

The user confirmed that r14, using kernel commit
`9d1a0a88d90ae4f45ec1a123b0a20ffd35ae54e4` / `6.12.121`, the `hx8279a` panel
profile and `console=tty0`, still produces a black screen and no tablet USB.
The MediaTek J36 is working and is not the target of this correction.

The actual captured stock kernel maps panel power to GPIO119, positive bias to
GPIO113 and negative bias to GPIO114, all active high. Its power-on path enables
119, waits 10 ms, enables 113 then 114, waits 10 ms, then proceeds to reset.
Its power-off path disables 114, 113 and 119 after reset. r15 implements this
previously missing lifecycle without changing the J36 profile or replacing the
source-built kernel. GPIO acquisition preserves the bootloader's initial levels
until the panel preparation path takes control.

The stock continuous-splash/LP11 conditions can skip part of the original
takeover path. Therefore the missing implementation is established, but it is
not proof of the observed first-boot failure or absent USB. The later r19 capture
confirms the HX8279A path initializes, and the user reports display output.
The known-working BusyBox is retained. The numbered
[Alcatel update guide](../../ALCATEL_UPDATE.md) includes the exact
build/flash commands and a read-only `collect-boot-evidence.py` command to
capture the installed boot image and OEM aboot if display and USB remain absent.

## Retained r14 console correction

The earlier stock-kernel BusyBox diagnostic image booted and exposed a working
USB shell. The user reports that the new r13 mainline build still leaves the
backlight on, the screen black and no tablet USB interface. The working BusyBox
binary is retained; that failure was not traced to BusyBox.

The actual captured stock kernel has both `CONFIG_SERIAL_MSM` and
`CONFIG_SERIAL_MSM_HSL` disabled. The new port had activated an upstream UART
kernel console through its config, device-tree stdout and rewritten bootargs.
That console's transmit loop has no timeout and can block kernel logging with
interrupts disabled if the UART is unavailable. This is a concrete potential
blocker, not a confirmed device-side diagnosis.

r14 disables that console, leaves UART2 inactive and clears both DT stdout
properties. Normal bootargs select the virtual console instead of converting
`ttyHSL0` to `ttyMSM0`. Kernel logs stay in the printk ring; the framebuffer
console and independently started USB shell remain. The source builder and
product importer enforce this policy. Shared source-kernel compilation remains
the default, and no stock kernel is substituted.

The new optional `--reboot` flag requests normal boot after readback verification.
Use it on the final image command; without it, manual power-on remains the default.

## Retained r13 USB and clock corrections

The user confirmed that r12, with the corrected ARM32 ABI and the recorded
6.12.121 source revision, still produced no tablet USB interface. The next audit
found a missing A53 PLL provider used by the APCS mailbox/clock node, malformed
USB PHY property encoding, and a zero-offset terminator in the PHY driver that
skipped all captured tuning writes.

r13 builds the PLL provider, encodes the four PHY pairs as exactly eight bytes,
and patches the PHY loop to use a pair count. The source builder checks the
actual compiled DT and linked PLL object. The independent USB startup window
is now 60 seconds, allowing dependent drivers to probe without racing the old
ten-second deadline. Its elapsed wait is recorded in the RAM boot log.

These are verified source/product corrections, but the user's r13 test still
failed to produce display or USB. The host's indefinite download
wait is separate from this bounded target-side USB discovery window.

## Runtime ABI retained from r12

The actual r11 kernel disabled Thumb execution although the dashboard entry is
Thumb-2, and omitted the legacy 32-bit time/futex syscalls called by BusyBox and
`mixos-target`. r12 enables `ARM_THUMB`, `KUSER_HELPERS` and
`COMPAT_32BIT_TIME`. It checks their resolved configuration and verifies that
the linked futex, nanosleep and clock_gettime handlers are real implementations,
not aliases of `sys_ni_syscall`. Import and boot packaging enforce the runtime
configuration independently of a product manifest's declared requirements.

The corrected kernel and matching boot/apps pair were built through the normal
shared pipeline. These r12 checks removed verified software blockers without
establishing hardware success at that revision. The later r18/r19 captures
now confirm kernel/init execution and apps activation. Rebuild and install
both images from the same package; [the validation record](../../VALIDATION.md)
separates current source checks from hardware observations.

## Shared build

Start with [the numbered build guide](../../BUILD_BOTH.md). The single cumulative
source ZIP contains both board targets and the unified Go `flash` tool. There is
no complete kernel checkout or prebuilt kernel in it. The normal target consumes
the moving `linux-6.12.y` branch already used by the J36 pipeline. Apply this
Alcatel correction through the normal target:

```sh
make alcatel-pixi7 ARCHITECTURE=32 -j16
```

No J36 rebuild is needed for this Alcatel-only update. `make kernel-refresh`
remains available when deliberately advancing the shared upstream source;
the exact resolved commit is recorded in the build reports.

The default packages are `build/package/arm/j36-ultra/` and
`build/package/arm/alcatel-pixi7/`. Detailed evidence is published separately in
`build/reports/arm/j36-ultra/` and `build/reports/arm/alcatel-pixi7/`.
Host tools remain in `build/package/tools/`; use the repository's `./flash`
launcher. Normal board builds prepare the native host tools automatically,
and the Alcatel build prepares or validates its matching BusyBox automatically.
`make alcatel-9006w` is an alias; plain `make` remains the J36 release with
Mali/Lima enabled. The board kernels, drivers, boot layouts and flash protocols
remain separate even though orchestration and upstream revision are shared.
The architecture interface accepts `ARCHITECTURE=32|64` (or
`./build-device.sh alcatel-pixi7 --architecture 32`), but this implemented Alcatel
profile is ARM32. Selecting 64 stops with an unsupported-profile error before
starting a VM or publishing an ARM32 image in an ARM64 directory.

## Host and VM behavior

Linux builds locally. On macOS, the shared runner uses Multipass with Ubuntu
24.04, default VM `darkos-r36`; `DIAMOND_VM` selects another shared builder.
The runner starts the Multipass service and VM when they are needed. macOS may
ask for the sudo password when its service needs starting. It preserves J36's
established `/home/ubuntu/j36-ultra-work` and uses a separate
Alcatel stage, with a shared Git object cache. Each board gets its own worktree
for the resolved commit. A refresh preserves modified older worktrees rather
than resetting them. Managed Alcatel overlay files and J36 patches refuse
unknown conflicting changes.

Transfers use unique run directories. Board locks cover compilation and
publication. The package is copied back only after complete checksum and
source/capture/image validation. The clean package and its reports are published
as a matching pair. A completed new release replaces both output directories,
while the preceding pair is retained under the board stage's
`previous-releases/`. A failed publication restores the preceding pair.

The Mac VM flow is covered by mocked command/transfer tests. Actual compilation
for this revision was performed on Linux; a real Mac VM run was not performed
in this workspace. See [VALIDATION.md](../../VALIDATION.md).

## Captured inputs

Keep the existing `firmware/alcatel-9006w/`, or set `ALCATEL_INPUT_DIR` to the
original capture directory. The normal target requires:

- `capture.json` and its referenced primary/backup GPT dumps.
- The complete matching `stock-boot.img` partition backup.
- A matching static ARM BusyBox, prepared or checked by `make alcatel-pixi7`.

The builder rechecks GPT CRCs, file hashes and capacity. Stock supplies load
addresses, QCDT selectors, wiring, panel data and memory reservations. It does
not supply the normal target's runtime kernel, kernel configuration or mainline
DT. Build failure never falls back to a stock or vendor kernel.

For a first capture only, from a fresh EDL session:

```sh
./flash list alcatel-pixi7
make alcatel-prepare ALCATEL_DEVICE=usb:BUS:ADDR:IFACE
make alcatel-pixi7 ARCHITECTURE=32 -j16
```

Replace the placeholder with the current USB ID printed by `flash list`.
The launcher and capture target build missing native tools. Capture is read-only;
it reads both GPTs and stock boot, and never writes storage or reboots the tablet.
Existing captures are preserved. The programmer previously accepted by this
unit is `firehose/prog_firehose.mbn`; its SHA-256 is recorded in the included
provenance. Capture defaults to the observed programmer's raw-first read framing
and still requires the final Firehose response. `make alcatel-busybox` remains
available as a maintenance target; it is no longer a separate required build step.

## Build stages and board profile

The Linux board hook `build-diamond.py` receives the prepared upstream checkout
from the shared runner and invokes `mainline/build.py`. It resolves the explicit
mainline ARM32 profile, installs the board overlay, compiles zImage/DT/drivers,
checks selected configuration symbols and compiled ARM objects, and verifies
their function symbols in the final vmlinux. A fresh QCDTv3 preserves the
measured bootloader selector tuples. The build records the Git revision,
overlay hashes, tracked diff, compiler and product hashes.

The panel defaults to the capture's preferred phandle. If device testing shows
that the bootloader selects the other captured variant, choose it explicitly:

```sh
make alcatel-pixi7 -j16 ALCATEL_ARGS='--panel txd-boe'
```

`--panel hx8279a` and `--panel preferred` are also accepted. No panel variant
is guessed from a failed transfer or a black screen.

The dashboard is the actual shared Diamond Rust renderer/assets built with the
Alcatel entry feature for static ARMv7 musl. It queries fbdev geometry, stride,
color layout and evdev ranges at runtime, taking graphics ownership of the
foreground VT before unblanking. Mainline PMIC Power/RESIN inputs are
recognized alongside Goodix touch. Brightness uses the unique upstream PWM
backlight, with the observed legacy LED path retained for diagnostic builds.

Init mounts proc/sys/RAM filesystems, creates device nodes, starts the configfs
ACM console, verifies the apps filesystem and independently supervises the
Diamond UI. A display failure
therefore does not intentionally remove the shell. The mainline console
adapter selects the unique Qualcomm ChipIdea UDC and shares the existing
interactive tty handling. The default mainline bootarg adaptation removes
hardware MSM/HSL and early-console selection and chooses `console=tty0` if no
other console was requested. Unrelated captured arguments remain. An explicit
manual `--cmdline` override remains caller-controlled.

## Products

The clean flash package is `build/package/arm/alcatel-pixi7/`. Both boards share
the same five primary filenames, with the necessary loader added for this board:

| File | Purpose |
| --- | --- |
| `boot.img` | Source-built kernel, new QCDT, USB shell and embedded fallback Diamond dashboard. |
| `mixos-apps.img` | Compact ext4 filesystem with the compiled Alcatel dashboard, target helper and static BusyBox utilities. |
| `firmware-version.txt` | Board and compiled kernel release identification. |
| `release.json` | Portable release identity, image hashes, captured boot/system bounds, programmer identity and GPT binding. |
| `SHA256SUMS` | Checksums for the complete portable package. |
| `prog_firehose.mbn` | Matching OEM programmer used by the Qualcomm backend. |

`build/reports/arm/alcatel-pixi7/` contains the detailed build inputs and evidence:
kernel configuration/manifests, DT and driver reports, dashboard and helper
receipts, `boot.img.json`, `apps-build.json`, `apps-image.json`,
`apps-runtime.conf`, generated rawprogram provenance and shared-source records.
Its own `SHA256SUMS` and `release-binding.json` bind the reports to the clean
package. The flash tool uses the portable package without requiring paths into
the build stage or these reports.

Full-package kernel manifests are build evidence; their relative intermediate
paths refer to the kernel stage. `make alcatel-kernel` instead exports a
self-contained kernel product manifest and every file it references into the
reports output. A kernel-only release has no boot/apps images; the preceding
complete release is retained in `previous-releases/`.

`make alcatel-diagnostic` retains the explicit captured-stock USB diagnostic
package under `build/package/arm/alcatel-pixi7-diagnostic/` and its reports
under `build/reports/arm/alcatel-pixi7-diagnostic/`. The lower-level
`build-alcatel-9006w.sh` still accepts explicit binary/ramdisk inputs; reports
distinguish those origins from the normal source build. The old `kernel/` and
`linux/` vendor profiles are historical development references, not normal
build inputs.

## Read-only apps runtime

The generated boot image pins the captured `system` partition's start and size,
the new filesystem UUID, the apps release identifier and the manifest hash.
At boot, the mount helper finds a unique non-removable eMMC partition named
`system` through sysfs, checks its geometry and block-device identity, and reads
that node's filesystem UUID. It mounts ext4 at `/run/mixos-apps` with
`ro,noload,nodev,nosuid`, verifies the release metadata and every listed apps
file, then binds the verified `/opt/mixos` tree read-only over the embedded UI.
It rejects links, special files, missing/extra files and existing conflicting
mounts. It neither repairs nor formats a filesystem.

The USB console starts before this check. Missing, old or damaged apps leave
the embedded ramdisk dashboard and `/sbin/mixos-target` available; details are
logged to `/run/diagnostics/apps.log`. Apps discovery waits at most five seconds
for the measured device. Hash checking follows discovery while USB remains
independent. This apps image contains the implemented Alcatel programs, without
the J36 browser, media or game ports.

## Flash with the unified tool

**`flash alcatel-pixi7 apps` overwrites the captured stock Android `system`
partition. The project capture supplies stock boot and GPT backups, not a
stock system backup. Restoring stock boot alone does not restore Android after
writing the Diamond apps image.** Preserve the original system image or a
verified complete stock recovery package before choosing that installation.

Start the write command and wait for `Waiting for ...`, then enter EDL with
`mixos-target edl` in the working stock-kernel recovery shell or the existing
hardware method. Mainline SCM EDL is unavailable in the tested firmware.
Connect one tablet; the write command waits indefinitely for it.
The list command only shows devices currently present:

```sh
./flash list alcatel-pixi7
./flash alcatel-pixi7 apps --yes
./flash alcatel-pixi7 diamond --yes --reboot
```

Run the `diamond` write only after the `apps` write reports verified success. `--yes` skips
typing `FLASH`; without it, confirmation happens before device waiting. All
package, board, layout and readback checks remain. Ctrl+C cancels waiting.
The tool handles Sahara versus an already
running Firehose session, validates both live GPT copies against the capture,
writes only the selected named partition and checks the complete written range
by readback. It takes the image, programmer and geometry from this package.
No programmer, XML, raw offset or reuse arguments are needed.

Use `--reboot` on the final write to request normal boot after verification,
or omit it and turn the tablet off and on manually after both images succeed.
The tool does not request a reboot on failed verification or cancellation.
If a transfer is interrupted, keep the device in
download mode and rerun the same command before booting.
`./flash alcatel-pixi7 diamond --dry-run` validates the local package and
describes its operation without accessing USB.
The old standalone `qdl` and `mvii-flash` commands are retired from the normal
interface. No fastboot path is assumed.

## EDL and present hardware limits

The command in the tablet shell is `mixos-target edl`. Mainline's ordinary
PS_HOLD restart driver does not implement that command, so this port includes
an explicit MSM8916 SCM/warm-reset patch and a kernel readiness ABI. The helper
requires the exact registered ABI before issuing the syscall. The observed
stock `3.10.49-gae251e7` path remains the narrow legacy exception. Readiness
proves registration and software dependencies, not a physical EDL roundtrip.

The latest r19 capture confirms kernel, init, eMMC, display initialization and
verified apps activation. It still reports
`SCM EDLOAD call is unavailable; EDL stays disabled`, so mainline's EDL readiness
ABI remains unavailable on this tested firmware. Use the working stock-kernel
recovery shell or hardware EDL method. Secondary-CPU setup also fails early;
r20 leaves these SCM/SMP paths unchanged. The new framebuffer and USB changes
still require a tablet test. Charging and BMS drivers compile,
but their DT nodes stay disabled pending battery/policy work.
Goodix VDDIO is unspecified in the captured vendor description. These are
concrete first-boot limits, not successful hardware claims.

The Alcatel runtime provides Diamond navigation, display/touch handling,
brightness, RAM settings, orientation, device status and an EDL action. It does
not include a complete radio manager, operational calls/SMS/data, Wi-Fi/audio
services, or the J36 browser/media/game ports. See [mainline/README.md](mainline/README.md)
and [TELEPHONY.md](TELEPHONY.md).

Use the matching package and the numbered commands in
[BUILD_BOTH.md](../../BUILD_BOTH.md). Keep the original stock backups and the
working hardware EDL route for failures before the shell starts. Older image
hashes and sector counts do not carry forward to a newly compiled image.
