# Follow-up r17: persistent boot logs and BusyBox recovery

One cumulative archive: `Diamond_Dual_Board_r17.zip`.
Use [ALCATEL_EMMC_LOGS.md](ALCATEL_EMMC_LOGS.md) for the numbered commands.

The normal Alcatel kernel now compiles a capture-bound pstore/zone console
backend. It logs into the unused final 2 MiB of the original 32 MiB BOOT
partition, verifies the installed image ID and geometry, and replays buffered
messages after the internal eMMC becomes usable. The EDL collector decodes
that tail locally from its existing whole-BOOT read.

`make alcatel-diagnostic` builds a separate BusyBox recovery with the original
stock kernel/QCDT and current helper. Its flash action preserves the log tail.
`mixos-status` verifies and reads saved logs; existing `mixos-target status`
and `mixos-target edl` remain available. No userdata or modem logging partition
is created. Normal J36 sources are unchanged.

An image ID distinguishes builds, not repeated attempts. The saved ring has no
checksum/transaction guarantee, and persistence requires eMMC and a completed
ordinary-context flush. Pre-storage hangs can still leave no new log. This
update adds diagnostics; it does not establish the black-screen root cause.
See [VALIDATION.md](VALIDATION.md) for actual build and test results.

## Historical r16 trace follow-up

---

# Follow-up: Alcatel r16 trace update

The latest validated capture includes `cpuidle.off=1`; its kernel, QCDT,
BusyBox and USB initialization match the preceding capture. The Android
checksum validates. The complete meaningful image hash differs from the
user's earlier local-file hash, so exact equality with that earlier file is
not asserted. The initramfs changed its apps binding and 2,077 dashboard .rodata
bytes; executable code is identical. Actual apps partition contents were not
captured. There is still no Linux startup log.

A read-only review of CPU identities, ACC/SAW addresses, secondary-CPU power
sequences, SPM programming, timer resources and SCM conventions established no
additional board correction. Potential blocking firmware/SPM calls are not
proof of an observed hang and are left unchanged.

The diagnostic error now preserves progress from the existing fixed fingerprint
read: address echo, ACK, decoded bytes, XML and transport counts, and a bounded
pending prefix. This needs only `make tools`; it adds no device operation or
normal flash flag. See [ALCATEL_TRACE.md](ALCATEL_TRACE.md) for four commands and
[VALIDATION.md](VALIDATION.md) for actual checks and limits.

## Historical r16 build update

# Follow-up r16: stock idle policy and retained kernel diagnostics

The cumulative `Diamond_Dual_Board_r16.zip` contains both board targets. The
active repair remains the **Alcatel OneTouch Pixi 7 4G / 9006W / MSM8916**; J36
works and its implementation is preserved.

The user confirmed r15 still fails with a black screen and no tablet USB. The
uploaded capture has a valid Android boot checksum, the actual r15 panel code
and DT, and the expected static BusyBox/dashboard/helper runtime. Inspection
of the actual OEM bootloader's normal handoff found no demonstrated DT/load
address incompatibility. Static evidence cannot locate the execution failure.

A concrete policy gap remains: stock `lpm_levels.sleep_disabled=1` forces WFI,
while the installed mainline kernel ignores that old parameter. The normal
Alcatel build now translates the captured policy to `cpuidle.off=1`. It keeps
the shared upstream build, kernel configuration, DT and runtime. Explicit
complete command-line overrides are still honored without adaptation.

`collect-boot-evidence.py --kernel-log` adds a fixed, read-only diagnostic
attempt to the existing storage evidence capture. It requires the exact known
installed kernel hash, then a matching RAM code fingerprint and static printk
layout before larger reads. It follows no dynamic pointers and requests no
storage writes or reboot. Failed RAM capture is recorded without discarding the
completed storage evidence. Raw files, decoded valid finalized records and the
manifest share one evidence ZIP. DDR retention and log freshness are not assured.

Follow [ALCATEL_UPDATE.md](ALCATEL_UPDATE.md): extract, capture the current log,
build Alcatel, then write the new pair if proceeding with the hardware test.
[VALIDATION.md](VALIDATION.md) records actual checks and remaining limits.

## Historical r15 update

The following record preceded the user's failed r15 hardware test. Its successful
source tests did not establish a working physical boot.

# Follow-up r15: Alcatel panel power and bias sequencing

The single cumulative `Diamond_Dual_Board_r15.zip` contains both board targets
and all earlier changes. This update targets the Alcatel OneTouch Pixi 7 4G
(9006W/MSM8916). The user confirmed that J36 works and that the actual r14
Alcatel build still has a black screen and no tablet USB. Rebuild and flash only
Alcatel for this correction; the J36 implementation is unchanged.

The captured stock kernel establishes an external panel power sequence absent
from the mainline port: GPIO119 high, 10 ms, GPIO113 high, GPIO114 high, another
10 ms, then reset and initialization. Shutdown asserts reset and disables
GPIO114, GPIO113 and GPIO119. The mainline panel driver now manages these lines,
preserves their bootloader levels until preparation, and handles partial
initialization and cleanup failures. The compiled device tree is checked against
the captured GPIO identities and polarity. Source evidence is included in
`device/alcatel-9006w/mainline/panel-power-evidence.json`.

This is a verified missing driver lifecycle. Stock continuous-splash and LP11
conditions can skip part of the original takeover sequence, so it does not
prove why r14 failed before exposing USB. The build still compiles the shared
upstream kernel; it retains the working BusyBox binary and all prior ARM ABI,
PLL, PHY, console and compact-image corrections. A source build or simulated
driver test cannot confirm physical boot, panel output or USB enumeration.

Use [BUILD_BOTH.md](BUILD_BOTH.md) for the build commands and
[FLASHING.md](FLASHING.md) for the Alcatel installation and read-only evidence
collection commands. [VALIDATION.md](VALIDATION.md) records the tests and their
limits. The package remains a matching `boot.img` / `mixos-apps.img` pair.

## Historical r14 changes

The following record predates the user's failed r14 hardware test. The user
confirmed kernel `6.12.121`, commit
`9d1a0a88d90ae4f45ec1a123b0a20ffd35ae54e4`, `hx8279a` panel selection and
`console=tty0`; the r14 boot image was 5,771,264 bytes with SHA-256
`c97d1d880caa8b61363bc6a9ad41f3f6303c221bdd457ed0c4804643872d4c36`.
Its local build/test results did not establish a successful physical boot.

# Follow-up r14: content-sized apps, optional reboot and boot-console correction

The single cumulative `Diamond_Dual_Board_r14.zip` contains both board targets
and all earlier changes. Use [BUILD_BOTH.md](BUILD_BOTH.md) for the numbered
rebuild commands and [FLASHING.md](FLASHING.md) for installation.

The user's J36 report confirms that its previous image was already in compact
mode, but remained at the entire 1,258,291,200-byte partition capacity. It held
734,693,390 bytes of regular files and 472,289,280 bytes of free filesystem
space. The previous algorithm created a full-slot filesystem before shrinking
it; that layout could prevent effective compaction. The shared image builder
now starts from the staged contents and allocates metadata for that tree.
Compact internal apps images are read-only and do not need a journal. Legacy
full-size signed-update migration remains available.

Both boards retain the same release filenames and the same filesystem builder.
Their app payloads are still different: J36 includes its existing application
runtimes, while Alcatel contains the dashboard, target helper and BusyBox
utilities. The smaller Alcatel image does not establish that the J36 applications
have been ported or that Ladybird is included. No existing J36 application is
removed by this size correction. See [VALIDATION.md](VALIDATION.md) for the
measured image sizes and the limits of the J36 comparison.

`./flash BOARD diamond|apps --yes --reboot` requests normal boot only after the
image is written and its readback is verified. Use `--reboot` on the last image
write; omit it to retain manual power-on. Indefinite cancellable device waiting,
preparation before discovery, and all package/layout checks remain. Failure or
cancellation before the final reboot request does not request a reboot. An
unconfirmed reboot acknowledgment is reported without replaying the write.

The Alcatel is the OneTouch Pixi 7 4G, model 9006W, with MSM8916. Its working
stock-kernel BusyBox console remains the comparison baseline. The r13 mainline
image still produced a lit black screen and no tablet USB. r14 removes the
physical UART console newly enabled by the mainline port; the known-working
stock kernel did not compile that console. The upstream UART console contains
an unbounded transmit wait, making it an unnecessary early-boot dependency.
This is a source-level correction, not a confirmed diagnosis of the physical
failure. Kernel logging, framebuffer console and independent USB console support
remain enabled, and the normal build still compiles the shared upstream kernel.
Hardware boot, display and USB must be tested on the tablet.

## Historical r13 changes

The following record predates the user's failed r13 hardware test. Its compile
and packaging results did not establish physical boot success. Its default
no-reboot behavior is retained, with the explicit r14 option described above.

# Follow-up r13: wait for download mode and correct USB initialization

The single cumulative `Diamond_Dual_Board_r13.zip` contains both board targets
and all earlier changes. [BUILD_BOTH.md](BUILD_BOTH.md) and
[FLASHING.md](FLASHING.md) provide the current commands.

The normal host write commands now prepare the image, then wait indefinitely
for a usable download connection. `--yes` skips the `FLASH` prompt. Without it,
confirmation happens before waiting, so neither typing nor large-image hashing
consumes J36's short download window. Ctrl+C cancels waiting. The tool retains
package/board/live-layout/readback checks and never requests an automatic reset
or reboot. Device absence before a session is retried; a write transaction that
may already have changed storage is not automatically replayed.

The user also confirmed that r12 still left the Alcatel black with no tablet
USB interface, despite the correct source revision and ARM32 ABI. r13 adds the
missing A53 PLL provider and corrects two verified USB PHY defects: a mixed-width
DT expression encoded 26 bytes instead of eight, and a zero-offset terminator
skipped all four captured tuning writes. Both source and compiled-product
checks cover these changes. The target's independent USB discovery window is
now 60 seconds, with elapsed wait logging, allowing dependent driver probes to
finish beyond the previous ten-second deadline.

The earlier CPU/boot-header/decompression audit found no demonstrated reason
to change load addresses, SMP method or PSCI. Panel power/bias and live panel
selection remain hardware questions. No physical r13 boot success is claimed.

## Historical r12 changes

The following record describes the ABI correction that preceded the user's
failed r12 hardware test. Those valid corrections remain included in r13.

# Follow-up r12: correct the Alcatel ARM32 runtime ABI

The single cumulative `Diamond_Dual_Board_r12.zip` contains both board targets,
all earlier changes, the OEM programmer and the numbered build/flash guides.
Use [BUILD_BOTH.md](BUILD_BOTH.md) and [FLASHING.md](FLASHING.md).

The user reported a black screen and no tablet USB interface after flashing
the r11 boot/apps pair and manually power-cycling. Hardware recovery then
returned the tablet to Qualcomm `05c6:9008`, confirmed by `./flash list`.

The audit found two verified kernel/runtime incompatibilities in the actual
r11 products. `CONFIG_ARM_THUMB` was disabled although the compiled dashboard
has a Thumb-2 entry. `CONFIG_COMPAT_32BIT_TIME` was also disabled, leaving the
legacy futex, nanosleep and clock_gettime handlers used by BusyBox and the Go
helper as `sys_ni_syscall` aliases. In particular, failed BusyBox sleeps can
collapse the wait for the asynchronously probed USB controller. That is a
plausible cause of missing USB, not a confirmed device-side diagnosis.

r12 explicitly enables both options and the standard `CONFIG_KUSER_HELPERS`
ABI. Build-time checks verify their resolved values and real linked syscall
implementations. Product import and boot packaging independently reject an
incompatible runtime configuration, including old receipts that omit the
requirements. A separate reporting fix preserves the captured panel's name;
the prior name error did not affect the generated panel commands.

The corrected source kernel, dashboard/helper and matching boot/apps pair were
built through the same shared pipeline. The normal targets still prepare tools
and BusyBox, start Multipass when needed, and publish separate board packages.
Rebuild Alcatel and install both newly paired images with the compact flash
commands. No automatic reboot is added. Physical boot, USB and display still
need testing; the live panel selection and panel power/bias handoff remain
unverified. See [VALIDATION.md](VALIDATION.md) for exact results.

## Historical r11 changes

The following r11 record predates the user's black-screen report and the r12
ABI correction. Its original successful compile/package results did not prove
that the image could boot on the tablet.

# Follow-up r11: one flash tool and matching image packages

The single cumulative `Diamond_Dual_Board_r11.zip` contains both board targets
and all earlier source changes. [BUILD_BOTH.md](BUILD_BOTH.md) gives numbered
build commands; [FLASHING.md](FLASHING.md) gives the four-step installation guide.

Both normal Make targets prepare native host tools automatically. Alcatel also
prepares or validates its static BusyBox. The shared upstream kernel pipeline,
architecture selection and automatic Multipass startup are retained.

`./flash j36-ultra diamond|apps` and `./flash alcatel-pixi7 diamond|apps`
replace the previous normal qdl/mvii-flash recipes. Image, loader, layout,
resident-session handling and no-reset behavior are internal. The only optional
controls are device selection, package selection and a USB-free dry run. Each
write asks for confirmation and never automatically resets or reboots.

Both release directories now have the same core layout: `boot.img`,
`mixos-apps.img`, `firmware-version.txt`, `release.json` and `SHA256SUMS`, plus
necessary board loader/update assets. Detailed build evidence lives separately
under `build/reports/arm/BOARD/`. J36's intermediate `sd-root` symlinks no longer
enter the release inventory check, fixing the attached final packaging error.
Published packages still reject links and special files. Dead Make jobserver
FDs are not forwarded into child builds.

Alcatel's new apps image contains its compiled dashboard/helper/BusyBox payload
and is bound to the actual captured system partition. Its boot verifies a
matching UUID, release and file manifest before a read-only mount; embedded UI
and USB remain available on failure. Installing apps replaces stock Android
system. This change does not add the J36 browser/media/game runtime or functional
telephony services. See `VALIDATION.md` for measured results and physical-test
limits.

## Historical revisions

Everything below describes earlier revisions. Old package paths and low-level
flash commands are preserved for investigation, not current installation.

# Follow-up r10: architecture paths, automatic VM startup and compact apps

The cumulative r10 source ZIP contains both board targets and all earlier host
protocol fixes. Read [BUILD_BOTH.md](BUILD_BOTH.md) for the current numbered
commands. `make j36-ultra` and `make alcatel-pixi7` share host/VM orchestration,
upstream kernel selection and verified publication, with separate outputs in
`build/package/arm/j36-ultra/` and `build/package/arm/alcatel-pixi7/`.

Use `ARCHITECTURE=32|64` with Make or `--architecture 32|64` with the shared
runner. The current full board profiles reject 64 before building: J36 is ARMv7
hardware and the Alcatel ARM64 boot/runtime port is unfinished. Native host tools
remain in `build/package/tools/`. On macOS, a target needing Multipass now starts
the installed service and selected VM as needed, with native sudo prompts only
for service startup. The build itself runs as the normal user.

J36 apps images now contain a compact ext4 filesystem with recorded geometry.
Signed compact CTW02 updates require the new verifier; an existing r9/original
verifier needs one `J36_APPS_IMAGE_MODE=legacy` CTW01 migration build first.
See [APPS_PACKAGING.md](device/j36-ultra/APPS_PACKAGING.md). Firefox remains:
current Ladybird cannot build unchanged for ARM32. The source-level evidence
and the unfinished browser-port work are recorded in
[LADYBIRD_COMPATIBILITY.md](device/j36-ultra/LADYBIRD_COMPATIBILITY.md).

Both normal targets consume the moving J36 `linux-6.12.y` branch. The Alcatel
profile builds a new ARM32 mainline DT and drivers, configfs USB console and
Diamond UI. No vendor kernel snapshot is included or silently reused. Local
captures remain required for measured board/layout data. Hardware boot of this
new upstream-kernel port is untested; see [VALIDATION.md](VALIDATION.md).

## Historical revisions

The remaining material records the earlier bring-up. Old target behavior,
image hashes and flash sector counts do not describe r10.

# Follow-up r8: source-built kernel and Diamond startup

`make alcatel-pixi7` / `make alcatel-9006w` now enter the full source build:
pinned ARM32 kernel and board drivers, regenerated Pixi QCDT, static Rust
Diamond dashboard, independent USB shell, and software EDL helper. The command
also creates boot-only `rawprogram0.xml` and a complete hash/provenance package.
On Intel macOS it uses an isolated Multipass Ubuntu builder. First-build
compiler/source downloads are explicit; capture files are preserved.

Read [DIAMOND_R8.md](device/alcatel-9006w/DIAMOND_R8.md) for current build,
installation and boot-check commands. `make alcatel-diagnostic` keeps the older
captured-stock diagnostic build available by explicit choice. The low-level
`build-alcatel-9006w.sh` is still a packaging/diagnostic interface; the new
normal entry is `build-alcatel-diamond.sh`.

The Diamond UI runs from the boot ramdisk with RAM settings. Kernel drivers
are compiled; application runtimes, radio management, Wi-Fi connection and
full audio services remain separate unfinished work. The exact r8 validation
results and hardware boundary are in [VALIDATION.md](VALIDATION.md).

## Historical r7 and earlier notes

The following sections preserve the earlier investigation. Their descriptions
of the default Make target apply to those revisions; use the r8 guide above
for the current full source build. Prior boot-image hashes and sector counts
must not be reused for r8.

## Follow-up r7: return to EDL from the working tablet shell

The new user log confirms a working r6 root shell and execution of the static
`mixos-target status` helper on ARM32 Linux 3.10.49-gae251e7. A subsequent
read-only command confirmed `/sys/devices/soc0/soc_id` is `206` and the
`/proc/cpuinfo` Hardware field is `Qualcomm Technologies, Inc MSM8916`.

The requested tablet command is now:

```sh
mixos-target edl
```

`reboot-edl` remains an alias. The helper checks architecture, root and MSM8916
identity, syncs filesystems, and issues one Linux `RESTART2` request with `edl`.
This fixes the old helper's requirement for exported device-tree files, which
this actual stock kernel does not provide. The new legacy path requires both
confirmed identity values and rejects conflicting readable DT or SoC data.
It does not use an arbitrary force option, physical register writes, or a
BusyBox `reboot` argument. Physical EDL entry is not yet confirmed for r7;
confirm it with the Mac's `./build/package/tools/qdl list` after the request.

There is no need to flash just to try the new command. The supplied
`device/alcatel-9006w/install-target-helper.py` transfers a static ARM helper
through the already working serial shell into a fresh directory on `/run`'s
tmpfs. It checks frame acknowledgements, byte count and SHA-256 before making
the uploaded file executable. It does not execute the helper or reboot.
Close Miniterm before running the installer, then reconnect and run the exact
`/run/.../mixos-target edl` command it prints. The old `/sbin/mixos-target` in
the running r6 ramdisk is unchanged. See
[BRINGUP.md](device/alcatel-9006w/BRINGUP.md) for the complete sequence.

The updated `make alcatel-pixi7` includes the new helper in `/sbin` so the short
command persists after installing that boot image. The separate r7 device
bundle contains the prebuilt helper, RAM installer, diagnostic boot image and
matching boot-only XML for this measured tablet. The new image has 17,136
512-byte sectors; it must use its own XML. The existing programmer is unchanged,
and no patch XML or GPT update is involved.

Status now reads the configured `ttyGS0` directly, reports the legacy identity,
and avoids reading the write-only `acm_transports` attribute. The log also shows
the HX8279A panel selection and a registered Goodix input device at `event5`.
Those observations do not establish a rendered Diamond dashboard or usable
telephony. The runtime remains diagnostic; UI and phone userspace are not
included. An EDL command requires the diagnostic kernel and shell to be running.

## Earlier r6 console fix (historical)

The evidence below describes the state before the working r6 log above.

The user's Mac now reports `Diamond 9006W diagnostic`, USB `18d1:0001`, on the
port that disappears when the tablet is unplugged. The custom initramfs has
therefore reached gadget configuration. A working interactive shell has not
yet been observed: Miniterm opens the port but receives no banner or response.

The r5 target-side `stty` requests 115200 and refuses to start the shell if
`stty` returns an error. The reviewed related vendor `u_serial` initializes the
tty to 9600 and provides no `set_termios` callback; the Linux tty fallback keeps
the old hardware-rate fields. BusyBox 1.31 checks the settings after applying
them and rejects that mismatch. This explains a concrete path from successful
USB enumeration to an endless retry before the first banner. It is a
source-supported diagnosis, not a recovered live boot log from the tablet.

r6 omits the target-side speed request, retains an open read/write tty descriptor
while configuring and serving the shell, and attaches the known tty using
BusyBox `setsid -c`. Initial console output is short; full logs remain available
under `/run/diagnostics`. The Mac terminal may still use 115200: the failed
operation was the target's `stty`, not the host terminal's baud setting.

The standalone host `device/alcatel-9006w/console-probe.py` requires no interactive
keypresses. After closing other serial terminals, run:

```sh
python3 device/alcatel-9006w/console-probe.py \
  --port /dev/cu.usbmodem14301 --send-shell-probe
```

Substitute the current port name if it changes. The probe records USB identity,
bounded serial reads/writes, and best-effort carrier status. It sends only a
newline, `uname -a`, and a fixed marker when explicitly requested. It installs
nothing and does not change the tablet image. Without `--send-shell-probe`,
it sends no payload. Its fake-serial tests do not establish hardware success.

With the existing validated stock capture and BusyBox, rebuild the updated
source with `make alcatel-pixi7`, followed by `make alcatel-rawprogram`.
Neither command flashes. The separately supplied `9006w-r6/boot.img` is a
prebuilt candidate for the already measured device, paired with its own
`rawprogram0.xml`. A patch XML is not required. Do not substitute an older
rawprogram when the new image's sector count differs.

Installing the corrected startup requires an EDL connection. The diagnostic
ACM port is not an EDL interface, and the diagnostic image provides no ADB
service. The existing `mixos-target reboot-edl` helper requires a functioning
tablet shell. The host probe cannot request that action or return the tablet
to EDL. Preserve the original full stock boot and GPT backups.

The kernel, device tree, modem firmware and static target helper are unchanged
by this console correction. The runtime still does not include the Diamond
dashboard or operational telephony userspace. The r6 console fix requires a
hardware test even though the earlier custom runtime now enumerates over USB.

## Earlier r5 runtime and captured-device validation

The supplied GPT backups, full stock boot backup, and r4-generated boot image
have now been inspected as binary files. Both GPT copies validate and agree;
the old generated image preserved the stock ARM32 kernel and QCDT byte for byte.
The measured boot partition is 65,536 sectors of 512 bytes (32 MiB), beginning
at sector 400,480 on LUN 0. These measurements belong to this captured device;
the build continues to validate the capture instead of hardcoding them.

The embedded stock configuration exposed a concrete problem with the old runtime:
`CONFIG_DEVTMPFS=n`, `CONFIG_VT=n`, and `CONFIG_SERIAL_MSM_HSL=n`, despite the
stock command line naming `ttyHSL0`. A successful host build did not provide a
working console. The stock kernel does include legacy Android USB ACM support.

r5 adds a RAM-backed `/dev` with `mdev`, boot/kernel logs, and a supervised USB
serial shell through `android_usb/android0` using the tty-only ACM transport.
It preserves the kernel-exported USB identifiers. A static Go target helper
provides bounded `status` reads and an explicitly requested `reboot-edl` action.
Nothing resets the tablet automatically or mounts internal filesystems by default.

With your existing valid capture and BusyBox, rebuild with:

```sh
make alcatel-pixi7 -j16
make alcatel-rawprogram
```

The first command now cross-builds the target helper with Go 1.23+ as well as
regenerating the runtime. `GO=/path/to/go` selects the compiler. An explicit
`--target-helper PATH`/`ALCATEL_TARGET_HELPER` can supply an already-built static
binary. A caller-selected `--ramdisk` is preserved as an explicit override and
does not receive automatic helper injection.

The driver report now extracts embedded IKCONFIG and distinguishes observed
stock driver selections from source-fragment validation. Stock compiled drivers
are retained. This is still a diagnostic image: it does not include Diamond's
dashboard or an operational telephony userspace stack.

Do not treat successful packaging as permission to write boot. The candidate's
layout is checked, but bootloader acceptance, USB enumeration and a return to
EDL still require hardware evidence. An in-kernel EDL command cannot recover a
failure that prevents the kernel from starting. Keep the original full stock
boot and GPT backups. [BRINGUP.md](device/alcatel-9006w/BRINGUP.md) documents the
console commands and the remaining test boundary.

## Earlier r4 protocol update (retained)

The sections below record the read-protocol correction and capture workflow.
The supplied capture has since validated; there is no need to repeat a completed
capture or overwrite the existing backup merely to apply r5.

This revision includes the user's requested programmer location:

```text
device/alcatel-9006w/firehose/prog_firehose.mbn
```

The file is unchanged and has SHA-256
`9da07dbe925d832a93a9aae02b7a3f1837adce443f8af4833d38d65c606c74c4`.
Its certificate chain, signed segment hashes and image signature have been
verified. Its hardware/signing-root identity matches a published 9006W-2ATBUS1
report. See the adjacent validation report for source provenance and limits.

## What the latest device trace establishes

The user's r3 trace completed the programmer transfer with END_OF_IMAGE status
zero, followed by DONE status zero. Firehose then returned a configure ACK with
`TargetName="8916"`, `MemoryName="eMMC"`, a host-to-target payload of 8192 and a
target-to-host payload of 4096. The programmer was accepted and was running.

The subsequent read returned binary bytes containing `EFI PART`, followed by a
`Finished sector address 0` XML log. The reader incorrectly waited for an initial
XML ACK and routed the disk bytes through its XML parser. No complete backup
was accepted. The partial file is not a validated GPT capture.

r4 adds explicit `-read-mode direct` for this response sequence. It consumes
exactly the requested sector bytes without trimming zeros/whitespace or looking
inside them for XML. It then requires the final XML ACK before reporting success
or publishing the backup. The generic default remains `standard`, which expects
the initial raw-mode ACK. Programming still requires its initial ACK.

The compatibility behavior is independently corroborated by the `skipresponse`
read path in [bkerler/edl](https://github.com/bkerler/edl/blob/master/edlclient/Library/firehose.py).
The Go implementation remains independent and does not invoke that tool. Its
capture helper forwards `--read-mode direct` to every GPT/boot read.

## Rebuild once and retry the read

The source ZIP excludes generated host executables. Existing executables in
your working copy therefore still contain the earlier protocol implementation
until you rebuild them:

```sh
make tools-qualcomm
```

If the tablet is still in the session that returned the successful Firehose
configure ACK, keep the resident programmer and use `-firehose`. With only this
one Qualcomm EDL device connected, `auto` rejects multiple matches and avoids
reusing an old USB address:

```sh
./build/package/tools/qdl read \
  -device auto -wait 0 \
  -firehose -read-mode direct \
  -storage emmc -max-payload 8192 -timeout 15s -debug \
  -start-sector 0 -num-sectors 2 -sector-size 512 \
  -output 9006w-gpt-header-r4.bin
```

Alternatively, replace `auto` with the current `usb:BUS:ADDRESS:INTERFACE` from
`list`. The address can change on every reconnection. `-wait 0` scans once; the
protocol exchanges still have their separate 15-second timeout.

If the tablet has restarted since that successful configure, return it to
Android, wait for `adb devices` to show `device`, and run `adb reboot edl`.
For that fresh EDL session replace only `-firehose` with
`-programmer ./device/alcatel-9006w/firehose/prog_firehose.mbn`; retain
`-read-mode direct`. The two options serve different purposes: `-firehose`
selects an already-running programmer, while `-read-mode direct` selects the
read response format. Never combine `-programmer` with `-firehose`.

The command reads two sectors. On success it reports `Completed read: 1024
bytes` and `Backup complete` with a SHA-256 after the terminal ACK. Preserve an
existing backup or partial file and choose a new output filename when necessary.
If it fails, retain the complete debug trace and the partial file.

The r2 protocol fixes remain included: self-closing command XML, startup-log
draining, and bounded retries of silent configure probes. A successful Sahara
DONE alone is not proof that Firehose is running; the user's subsequent ACK is
the evidence of startup. The r3 status diagnostics remain included. No automatic
reset, mode switch or storage retry has been added.

## Capture the real layout and build

After a successful short read, Firehose remains running. Complete the capture:

Replace `CURRENT_USB_ID` below with the ID printed by `qdl list` in that same
session; the capture helper deliberately requires an explicit device.

```sh
make alcatel-prepare ALCATEL_DEVICE=CURRENT_USB_ID \
  ALCATEL_CAPTURE_ARGS='--firehose --debug --read-mode direct'
make alcatel-busybox
make alcatel-pixi7 -j16
make alcatel-rawprogram
```

For a fresh EDL connection, omit `--firehose` from the capture arguments and
retain `--read-mode direct`.
The preparation helper reads and validates both complete GPT copies and the
stock boot partition; it does not assume that a 64-sector prefix contains the
whole GPT. It retains backups in `firmware/alcatel-9006w/` and refuses to replace
an existing capture.

The no-argument board build now discovers these files, extracts the device's
actual stock kernel/DT, prepares the diagnostic ramdisk, and uses the measured
boot partition capacity. It requires no kernel cross compiler for stock reuse.
Missing inputs produce an actionable report rather than the original argparse
error. `make alcatel-9006w` remains an alias-equivalent board entry point.

The resulting files are:

- `build/package/alcatel-9006w/boot.img`
- `build/package/alcatel-9006w/boot.img.json`
- `build/package/alcatel-9006w/rawprogram0.xml`
- `build/package/alcatel-9006w/rawprogram0.xml.json`
- `build/stage/alcatel-9006w/driver-config-report.json`

The XML describes only the existing boot partition, binds the image to the
captured stock boot and measured capacity, and preserves the GPT. It requires
no `patch0.xml`; omit `-patch`. No fabricated stock XML pair is included in this
archive. A full stock restore still needs a matching complete firmware package.

## Driver and telephony scope

The source build applies the runtime, MSM8916 board, and MSM8916 modem
configuration fragments. All 66 requested options were checked with the real
pinned kernel's Kconfig tools. The profile includes storage, USB, power,
display/GPU, WLAN/audio, modem lifecycle, SMD/QMI, RMNET and DSP audio transport.
Source-built modules are staged separately for that build and included with
its BusyBox runtime. Stock reuse preserves the existing compiled drivers and
reports their actual embedded configuration when available; absent IKCONFIG
remains unknown. No fragments are claimed to be applied to a prebuilt kernel.

The diagnostic image does not implement a complete radio userspace stack.
Working calls, SMS and mobile data require compatible radio services, the
device's signed modem firmware and persistent state, and hardware testing.
See [TELEPHONY.md](device/alcatel-9006w/TELEPHONY.md). No donor radio/NV data is
installed by the build or capture helpers.

## J36 build naming

```sh
make                 # J36 Ultra, with Mali graphics
make j36-ultra -j16   # explicit spelling of the same default build
```

`j36-ultra` replaces the old `mali` target name. Both default and explicit
invocations propagate the requested parallel job count to the J36 builder.
