# Qualcomm / Alcatel 9006W adaptation

## Current r15 workflow

Use [BUILD_BOTH.md](BUILD_BOTH.md) for the single cumulative source archive and
[FLASHING.md](FLASHING.md) for the normal flash commands. Both board builds
prepare the native `flash` tool automatically; Alcatel also prepares BusyBox.

```sh
make alcatel-pixi7 -j16
./flash list alcatel-pixi7
./flash alcatel-pixi7 apps --yes
./flash alcatel-pixi7 diamond --yes --reboot
```

Each board now publishes `boot.img`, `mixos-apps.img`, `firmware-version.txt`,
`release.json` and `SHA256SUMS` under `build/package/arm/BOARD/`, plus necessary
loader/update files. Detailed configuration, XML and build reports live under
`build/reports/arm/BOARD/`. No standalone qdl command is required.

`diamond` writes the boot image; `apps` writes the apps image to the captured
system partition, replacing stock Android system. Alcatel checks both live GPT
copies against the package capture and verifies readback. It uses the validated
OEM programmer and recorded read framing internally. `--yes` skips the prompt.
`--reboot` on the final write requests normal boot after verified success. Omit
it for manual power-on. A failed or canceled operation does not request a reset.

The Alcatel apps filesystem contains the currently implemented compiled Diamond
dashboard, target helper, BusyBox and utilities. Its matching boot image verifies
and mounts it read-only, retaining an embedded UI/USB fallback. J36 browser,
media/game ports and a telephony service stack remain outside this Alcatel payload.
The shared moving kernel pipeline is retained. r15 completes the Alcatel panel
power/bias GPIO lifecycle from actual captured-stock evidence. J36 is unchanged.
See [VALIDATION.md](VALIDATION.md) for actual build/test results and hardware limits.

## Historical protocol and low-level interface reference (through r10)

The material below records the original port and developer interfaces. Its
standalone qdl/mvii-flash recipes and flags are not the normal r15 user interface.
Use the compact `flash` commands above for current releases.


The current r10 source package includes Qualcomm EDL flashing, the OEM programmer,
both board ports and the common J36 build pipeline. Follow the numbered
[BUILD_BOTH.md](BUILD_BOTH.md) guide for the single cumulative ZIP.
`make j36-ultra` and `make alcatel-pixi7` use the moving `linux-6.12.y` source
cache and publish to `build/package/arm/j36-ultra/` and
`build/package/arm/alcatel-pixi7/`. Plain `make` retains J36 with Mali/Lima enabled.
The shared runner accepts `--architecture 32|64`; Make uses `ARCHITECTURE=32|64`.
The current full board profiles support 32 only and reject 64 before building.
Installed macOS Multipass services and the selected VM now start automatically
when a build needs them; native sudo prompts handle service-start privileges.

Both source kernels and the complete Alcatel package were compiled and checked
for r9; r10 adds host/package changes and their regression checks without changing
those kernel profiles. For the exact distinction between new and historical tests,
see [VALIDATION.md](VALIDATION.md). The new Alcatel mainline kernel has not yet
been booted on the physical tablet. Its normal build uses
`device/alcatel-9006w/mainline/`, while the older pinned 3.10 tools remain as
historical/explicit diagnostic support. No kernel source snapshot is bundled.

The included signed Firehose programmer completed Sahara upload and Firehose
configuration on this user's unit; the actual GPT and stock boot capture were
subsequently validated. Its signed segments and public provenance are recorded
beside the binary. This observation does not establish compatibility with other
models merely carrying the Pixi name.

## Source revisions

| Component | Repository | Pinned revision |
| --- | --- | --- |
| Diamond baseline | https://github.com/Cybertwip/Diamond | `9b9acdfdc8cd9075d6c49e324506450102600cd8` |
| Alcatel device tree | https://github.com/pixi7-lineage/android_device_alcatel_9006W | `39d036f2db2686803bc8a8aaa5ab842ece0e8514` (`cm-13.0`) |
| Qualcomm qdl reference | https://github.com/qualcomm/qdl | `0dfd7f490581d9b9a1e794dd53c9e8dc55b4a731` |
| Pixi2-7 TMO signed programmer | https://github.com/programmer-collection/alcatel | `16dec5ec2bac1900f4c410d2e7c72a2df8945759` |

The requested SSH device-tree URL was cloned using its equivalent public HTTPS
URL. The full imported device tree is under `device/alcatel-9006w/upstream/`.
The Qualcomm implementation is Go code under `tools/internal/qdl/`; it does not
execute the original C `qdl` program or depend on an installed `qdl` binary.
Only the USB transport uses a small cgo/libusb binding.

## What changed

| Area | Implemented behavior |
| --- | --- |
| Discovery | Qualcomm VID `05c6`, EDL interface class/subclass/protocol and actual bulk endpoints; PID is not assumed to be only `9008` |
| Target selection | Explicit USB ID or serial; auto selection rejects multiple matching interfaces |
| Sahara | HELLO negotiation, 32/64-bit image reads, requested-range validation, image completion and the legacy single-image DONE-pending quirk |
| Firehose | Payload negotiation, eMMC/UFS CLI selection, program, XML erase, DISK patches, read and reset |
| Images | Raw data, final-sector zero padding, Android sparse RAW/FILL/DONT_CARE/CRC32 chunk parsing; sparse holes are preserved |
| Preflight | XML parsing, all referenced files and ranges, overflow checks, unsupported-operation rejection, plan integrity and changed-file checks |
| CLI | `mvii-flash -backend qdl`, `mvii-flash qdl`, and the standalone Go `qdl` command share one engine |
| GUI | Qualcomm tab with programmer/XML pickers, device selection, offline validation, confirmation, cancellation and logs |
| Board support | Shared upstream source build with MT6592 and MSM8916 profiles, a fresh mainline Pixi DT and panel/USB/input/modem transport drivers, capture-bound boot packer and XML, Diamond runtime, explicit diagnostic profile, and read-only EDL GPT/boot capture |

This is a port of qdl's ordinary single-programmer block-storage flashing path.
It does not provide full upstream command compatibility. See
`tools/internal/qdl/PORTING.md` for the exact boundary. In particular, VIP signed
digest chains, multi-programmer/kickstart workflows, ramdump, installer ZIP/
contents.xml processing, nbdkit, irreversible provisioning and Windows QDLoader
COM-port transport are not implemented. Unsupported executable XML is rejected
during preflight. The Go CLI intentionally requires confirmation for writes
unless `-yes` is supplied.

## Build the host tools

Use Go 1.23 or later, a C compiler, pkg-config and libusb development files.

### macOS

```sh
brew install go libusb pkg-config
make tools-qualcomm
```

The tool uses libusb, consistent with the existing Diamond macOS MTK transport.
If interface capture reports access denied, use the appropriate local USB
permissions or run the specific flashing command with `sudo`.

### Linux

Install Go, a C compiler, pkg-config and your distribution's libusb development
package, then run:

```sh
make tools-qualcomm
```

Optional udev setup for the listed Qualcomm IDs:

```sh
sudo install -m 644 tools/drivers/99-mvii-qualcomm-edl.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=usb
```

The rule is deliberately limited to known EDL PIDs. Discovery also supports
new Qualcomm EDL PIDs; those may need a matching local access rule.

### Windows

Build with a compatible Go/cgo toolchain and libusb development installation
(for example a MinGW/MSYS2 toolchain). Bind the selected EDL interface to a
libusb-compatible WinUSB/libusbK driver. The native Qualcomm QDLoader COM driver
is not used by this port.

```sh
cd tools
CGO_ENABLED=1 go build -tags libusb -o mvii-flash.exe ./cmd/mvii-flash
CGO_ENABLED=1 go build -tags libusb -o qdl.exe ./cmd/qdl
```

Windows and macOS runtime behavior requires host/device testing. Linux cgo builds
and offline cross-compilation checks are reported in `VALIDATION.md`.

### Offline-only build and optional GUI

```sh
cd tools
CGO_ENABLED=0 go test ./...
CGO_ENABLED=0 go build ./cmd/qdl
cd ..
make tools-gui
```

Without `libusb`/cgo, offline dry-runs and protocol tests work; USB commands return
an explicit unavailable error. `make tools` automatically enables libusb when
pkg-config finds it. `make tools-qualcomm` requires libusb, so a missing development
dependency cannot silently produce an offline-only build.

## Detect Qualcomm devices

Put the device into its supported EDL mode, then:

```sh
build/package/tools/mvii-flash -backend qdl -list
build/package/tools/qdl list -json
```

Listing reads descriptors without claiming the flashing interface. A device can
be visible while permission/driver access is unavailable; this is reported as
an access error. Qualcomm diagnostic or network interfaces are not treated as
EDL solely because they use the same vendor ID.

Use the printed `usb:BUS:ADDR:INTERFACE` ID or a unique serial with `-device` or
`-serial`. USB IDs can change on re-enumeration. The GUI requires an explicit live
selection. When an automatic MVII invocation finds Qualcomm EDL without a flash
plan, it requests a programmer and rawprogram XML instead of sending an MTK
payload.

## Validate and flash a package

The programmer must match the exact device and its authentication policy. The
included 9006W candidate is `device/alcatel-9006w/firehose/prog_firehose.mbn`;
its original filename, signing identity and compatibility evidence are recorded
beside it. `MVIIFlash.bin` remains a MediaTek payload.

First validate the local inputs without opening USB:

```sh
build/package/tools/mvii-flash -backend qdl \
  -programmer /path/to/firmware/prog_firehose.mbn \
  -rawprogram /path/to/firmware/rawprogram0.xml \
  -patch /path/to/firmware/patch0.xml \
  -storage emmc -dry-run
```

Omit `-patch` if the package does not have or require it. Repeat `-rawprogram`,
`-patch` and `-include` for additional paths. Descriptor order is preserved,
including when flags and positional files are mixed. A dry-run checks local
structure and availability; only the target can authenticate the programmer,
and only a verified device layout establishes the intended flash destinations.

To run that same reviewed plan, replace `-dry-run` with `-yes`, and add the
selected `-device` or `-serial` if several devices are present. Without `-yes`,
the CLI requires the exact confirmation phrase `FLASH QUALCOMM` after displaying
the plan and selected device. A failed operation stops without issuing a reset.
The tool waits for the programmer's completion ACK; it does not claim an
independent readback verification of every programmed byte.

The standalone command accepts the common qdl argument layout:

```sh
build/package/tools/qdl --dry-run \
  /path/to/firmware/prog_firehose.mbn \
  /path/to/firmware/rawprogram0.xml \
  /path/to/firmware/patch0.xml
```

`-skip-reset` leaves Firehose running after flashing. A subsequent command can
use `-firehose` instead of `-programmer` to explicitly reuse that session.
`-timeout` controls protocol exchanges and `-wait` controls discovery. `-debug`
prints protocol logs. `-json` is available for list and dry-run results.

## Read backups

Read supports explicit physical partition/LUN, starting sector, sector count and
sector size. Use values from the device's captured geometry, with the sector
unit matching `-sector-size`:

```sh
build/package/tools/qdl read \
  -programmer /path/to/firmware/prog_firehose.mbn \
  -physical-partition 0 -sector-size 512 \
  -start-sector "$BOOT_START_SECTOR" -num-sectors "$BOOT_SECTOR_COUNT" \
  -output boot-backup.img
```

The destination must not exist. Interrupted data remains in a `.partial` file;
only a complete, ACKed read is published under the requested name. A SHA-256 is
printed. Reads leave the programmer running and do not reset the device.

## Adapt the Alcatel board

Follow `device/alcatel-9006w/README.md`. Its tools perform these steps:

1. Capture the device's primary/backup GPT and stock boot with the read-only
   EDL preparation helper. When Android/recovery works, the read-only ADB helper
   can also capture model, kernel architecture and by-name/sysfs geometry.
2. Build the exact vendor kernel with the Qualcomm configuration fragment, or
   supply a matching existing kernel; use an actual stock boot image as the
   header/device-tree reference.
3. Provide a compatible ramdisk, or build the diagnostic BusyBox initramfs.
4. Pack an Android/Qualcomm boot image and check its actual partition limit.
5. Generate a rawprogram XML using the captured geometry and selected images.
6. Validate the XML with `mvii-flash -backend qdl -dry-run` before running it.

The diagnostic initramfs exposes hardware information and a shell. It is not a
conversion of the J36 dashboard, its PMIC code, its gamepad, or its graphics stack.
Android audio/Wi-Fi/camera HAL configuration is retained as reference; those HALs
are not Linux kernel drivers and cannot be dropped into the J36 kernel.

The imported device tree's `msm8916`/arm64 build declarations conflict with leftover Idol 3
identity/display data. Partition sizes in that source are retained as unverified
reference values. The flash generator does not use them as physical offsets.
The actual panel, touch, PMIC, regulator and Wi-Fi drivers must come from the
matching kernel/device tree and be validated on the board.

## Validate this source

```sh
make test-qualcomm
cd tools
go test -race -tags libusb ./...
go test -tags gui,ci,libusb ./cmd/mvii-flash
```

`VALIDATION.md` records the checks actually performed for this archive. The
`ci` GUI build uses Fyne's headless test driver; it does not demonstrate that a
native display or a physical device was exercised.

## Follow-up build and Firehose compatibility changes

`make j36-ultra` replaces the former `make mali` spelling and is the default
release target. `make alcatel-pixi7` is an alias of `make alcatel-9006w`.
The Alcatel builder now discovers a validated capture in
`firmware/alcatel-9006w/`, extracts its actual stock kernel/DT, and derives the
boot capacity from the measured GPT. It reports all missing inputs together
instead of failing because a kernel argument was unconditionally required.

The included programmer is at
`device/alcatel-9006w/firehose/prog_firehose.mbn`. The user reported successful
USB enumeration on macOS and a completed Sahara upload routine, followed by
a Firehose configure timeout before any storage read. The follow-up Go changes
use upstream-style self-closing XML commands, consume startup logs, retry only
silent configure probes within one deadline, and expose exact TX/RX XML and
Sahara completion status through `-debug`. Storage commands are not automatically
retried. These changes passed simulated protocol tests; a successful hardware
retest is still required to establish the cause and resolution of that timeout.

The MSM8916 board/modem fragments were resolved with the actual pinned
`lineage_9006w_defconfig` and kernel Kconfig tools. This checks valid selections,
not a complete cross-compiled kernel or working cellular service. See
`device/alcatel-9006w/TELEPHONY.md` and the generated driver configuration report.
