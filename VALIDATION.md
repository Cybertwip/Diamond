# Validation of the Qualcomm / Alcatel source adaptation

Updated for the 8 December 2026 r7 handoff. This report describes checks actually
run on this source. The archive is a source deliverable; generated test fixtures,
host binaries, downloaded toolchains, build directories and Git internals are
excluded.

## r7 software EDL and the confirmed r6 shell

The newly supplied transcript shows a working `diamond-9006w#` prompt, successful
`uname -a`, and execution of the ARM32 target helper on Linux
3.10.49-gae251e7. This supersedes the r6 pre-handoff absence of shell output
recorded below. The user also read SoC ID `206` at `/sys/devices/soc0/soc_id`
and the exact `/proc/cpuinfo` Hardware name `Qualcomm Technologies, Inc MSM8916`.
The old helper's DT-only identity condition would reject this actual runtime,
because neither live device-tree path is exported.

r7 adds the requested `edl` command, retains `reboot-edl`, and validates the
confirmed legacy identity when DT is unavailable. Readable conflicting DT/SoC
identity is rejected. The target-only action syncs, then makes one
`RESTART2("edl")` request. Host builds have no restart syscall implementation;
tests inject that action. Status directly reads the working `ttyGS0` node,
includes legacy identity, and avoids the write-only ACM transport attribute.

Checks actually performed for this update:

| Check | Result |
| --- | --- |
| Go target helper | PASS: unit tests with race detection; `go vet`; both command spellings, exact legacy identity, conflicting/missing identities, privilege/host/output refusals |
| Static ARM32 helper | PASS: Go 1.25.5 / CGO0 / GOARM7 build; valid ELF, no PT_INTERP or PT_DYNAMIC; no ARM execution in the build environment |
| Runtime/packaging tests | PASS: 15 tests, including real host PTY shell command/response and restart after exit |
| RAM installer tests | PASS: 11 focused cases, including full-size modeled transfer, acknowledgement/echo failures, checksum failure, static-ELF validation, and host watchdog |
| Real PySerial 3.4 / host PTY | PASS: 1769656-byte helper, 3073 frames, complete-byte comparison and executable mode; deliberate bad SHA rejected without executable publication |
| PTY receiver scope | Native bash/coreutils substitute for BusyBox; no USB tablet operation or target executable invocation |
| BusyBox 1.31 compatibility review | Removed unsupported timeout `-k`; verified `read -r -t -n` and `timeout -s`; one-byte serial reads avoid per-ACK timeout delays |
| Actual `make alcatel-pixi7 -j16` | PASS: 8773632-byte r7 image with new helper and banner |
| Independent image checks | PASS: 30 checks; unchanged captured kernel/QCDT/BusyBox; only target helper and console banner differ from r6 ramdisk; original backup hashes preserved |
| QDL and mvii-flash offline plans | PASS: identical single boot write, LUN 0, sector 400480, 17136 sectors, 8773632 bytes; no device access or patches |

The prebuilt helper SHA-256 is
`2391618e50fb74f10fd045ffc54b7ac2e03e84e8cb617b8cbb24632851aa01cf`.
The r7 boot SHA-256 is
`3d57f53f4755b4f8a3365a13a51a74d127638974af15205b00df9976e7530c34`.
Use its newly generated XML: the prebuilt r7 image contains 17136 sectors,
whereas the prebuilt r6 image contained 17128. Locally built images can differ.

The receiver installs only to a fresh directory on the existing `/run` tmpfs,
checks the final byte count and hash, and does not execute the helper or replace
the boot image. This provides a way to try software EDL entry from the already
working r6 shell without first flashing. The new helper's physical EDL roundtrip,
the r7 boot image on hardware, a rendered Diamond UI, and telephony operation
remain unverified. No modem firmware or radio userspace is added by r7.

The older sections are release-time records; their hardware status is
superseded by the observations at the start of this section.

## r6 console compatibility fix and observed USB progress

The user's Mac now enumerates `Diamond 9006W diagnostic`, VID/PID `18d1:0001`,
on `/dev/cu.usbmodem14301`. The port disappears when that tablet is unplugged.
The custom startup has reached USB gadget setup. A bounded host probe reported
DSR and CD asserted, a completed host write of 51 command bytes, and zero bytes
received over its 15-second capture. That host write is not evidence of command
execution on the tablet; no interactive shell response has been observed.

Source review found that r5 requests a target tty baud change before its shell.
The related vendor gserial implementation has no `set_termios` callback and
defaults to B9600, so the tty fallback preserves the old speed and BusyBox's
readback check rejects the requested 115200. r6 removes the speed request,
retains one RDWR tty descriptor across configuration and shell sessions, uses
BusyBox `setsid -c`, and sends a short versioned banner before the prompt.
Only that script changes inside the new ramdisk. The related source is evidence
for the correction, not proof of the exact build provenance of the stock kernel.

Checks actually run for r6:

| Check | Result |
| --- | --- |
| Complete Python board-tool suite | PASS: 121 tests |
| New host serial probe | PASS: 14 focused fake-serial tests, syntax compilation and CLI help; no real USB ports opened in the build environment |
| USB runtime suite | PASS: 8 tests, including a real host PTY command/response, controlling-terminal access and a second working shell after exit |
| PTY test scope | Native host utilities substitute for BusyBox; numeric target baud and `stty -F` are rejected by the shim; returned complete markers cannot be satisfied by input echo |
| Actual `make alcatel-pixi7 -j16` | PASS: 8769536-byte image using the validated captured kernel/QCDT and unchanged static BusyBox/target helper |
| Independent binary comparison and provenance | PASS: 30 checks; only `sbin/mixos-usb-console` changes within the ramdisk; stock kernel/QCDT exact; stock/GPT inputs and r5 image unchanged |
| Both Go QDL entry points, offline dry-run | PASS: identical single boot write, LUN 0, sector 400480, 17128 sectors, 8769536 bytes; no patches or device access |
| Source archive and ZIP validation | Recorded in the archive manifest and packaging receipts after packaging |

The r6 boot image SHA256 is
`a7d74a0a9e8da7439cabfbd709c9f3ebd1c0f8f60c349fd14ef6099fb7cf4631`.
The original stock boot remains
`3ef71674442952d1b7ad1725debec3769406c3edfa9662206b02479d297fce90`.
The new image requires its new 17128-sector XML; the r5 descriptor covered
17124 sectors. The corrected runtime has not yet been tested on the tablet.

The user confirmed that stock Android's `adb reboot edl` was their only working
EDL route. The running diagnostic gadget provides no ADB service, and its
`mixos-target reboot-edl` command needs a working shell. Installing r6 therefore
depends on establishing a recovery/EDL route from the current state. The host
probe does not provide that route or modify the installed image.

Primary source review:

- [Related vendor u_serial.c](https://raw.githubusercontent.com/pixi7-lineage/android_kernel_alcatel_msm8916/9f357467cef16b34bae36692f20cc6d51d555a67/drivers/usb/gadget/u_serial.c): B9600 initialization, no termios callback, and reset-on-last-close behavior.
- [Related vendor tty_ioctl.c](https://raw.githubusercontent.com/pixi7-lineage/android_kernel_alcatel_msm8916/9f357467cef16b34bae36692f20cc6d51d555a67/drivers/tty/tty_ioctl.c): fallback preserving hardware terminal attributes.
- [Official BusyBox 1.31.0 source](https://busybox.net/downloads/busybox-1.31.0.tar.bz2): `coreutils/stty.c` readback validation and `util-linux/setsid.c` support for `-c`.
- [Alcatel 9006W manual](https://nasupport.alcatelmobile.com/hc/en-us/article_attachments/115004553008): restart and recovery-menu entry; it does not document direct EDL entry.

## r5 actual-device input validation and USB diagnostic runtime

The user supplied the binary primary/backup GPT, full stock boot partition, and
their generated diagnostic boot image. Unlike the earlier transcript-only
checks below, these files were parsed and their hashes/CRCs validated. Both GPT
copies agree. The old generated image preserves the stock ARM32 kernel and QCDT
exactly. The supplied boot partition is 32 MiB at sector 400480 (LUN 0, 512-byte
sectors); no donor-tree partition numbers were used.

The actual stock kernel contains a 102217-byte embedded configuration, SHA-256
`dc210488c0ce0ca8d7c3f7187ced73daeba5795baf0fa17b0bed106d756136db`.
It disables devtmpfs, VT, and the HSL serial driver named by the stock cmdline,
and includes Android USB ACM. r5 changes init and gadget setup accordingly,
adds a static target status/explicit EDL helper, and records observed kernel
configuration without claiming source fragments were applied.

Checks run for r5:

| Check | Result |
| --- | --- |
| Complete Python board-tool suite | PASS: 106 tests, including bounded IKCONFIG parsing, mocked USB sysfs setup, runtime packaging, and input/source preservation |
| Static Go target helper | PASS: 9 top-level tests and 18 subcases with race detection; `go vet`; Linux ARMv7/CGO0 cross-build with Go 1.25.5 |
| Actual `make alcatel-pixi7 -j16` using the supplied stock/GPT and verified BusyBox | PASS: 8767488-byte image, below measured 33554432-byte capacity |
| Source configuration observation | PASS: extracted stock IKCONFIG matches the independently inspected configuration exactly; fragments_applied remains empty |
| Both compiled QDL CLI entry points, offline dry-run | PASS: one boot program operation, start 400480, 17124 sectors, 8767488 bytes; no USB access, patches or other operations |
| Build command/source review | PASS: relative Go paths resolved before changing directory; early alias protection covers new staged outputs and runtime source files |
| Original stock/GPT backup preservation | PASS: source captures are read-only build inputs; no replacement or hardware write requested |

The binary candidate is delivered separately from the source archives. The
generic source ZIP does not contain the user's stock boot/GPT captures or built
candidate. The USB console, bootloader acceptance, framebuffer/input operation,
and explicit EDL return are not hardware-tested. The user reported only
`adb reboot edl` as their demonstrated EDL route; both queried Android boot-lock
properties were empty. Neither result establishes acceptance of an unsigned
replacement boot image or recovery after failure before Android starts.

The older sections below describe evidence as it existed at each release;
their former absence of a complete capture is superseded by the r5 binary
validation. No new modem firmware, Android radio stack, or Diamond dashboard
is included in this diagnostic runtime.

## r4 direct-read compatibility update

The user's next r3 run accepted the complete programmer through Sahara with
END_OF_IMAGE status zero and DONE status zero. The running Firehose returned a
configure ACK for target 8916/eMMC, advertising 8192 bytes to the target and 4096
bytes from the target. This is positive user-reported programmer-startup and
configure evidence. The subsequent read delivered binary bytes containing the
GPT signature followed by a finished-sector log. r3 incorrectly parsed them as
the expected opening XML ACK and retained a failed partial backup.

r4 adds explicit `read -read-mode direct` to both Go CLI entry points and
`--read-mode direct` to the capture helper. The generic default remains standard.
Direct mode preserves exactly the requested number of opaque bytes, then
requires a terminal ACK; a missing initial ACK never changes write behavior.
Success progress is emitted only after the terminal ACK in both read modes.

Checks run for r4:

| Check | Result |
| --- | --- |
| Full Go suite, `go test -race -tags libusb -count=1 ./...` | PASS |
| New direct-read protocol tests | PASS: leading zeros/whitespace, XML-like sector contents, fragmented reads, multiple 4096-byte target chunks, raw and terminal XML in one buffer, terminal NAK/missing ACK/truncation, and pending-control rejection before sending a read |
| USB-enabled `make tools-qualcomm` and `go vet -tags libusb ./...` | PASS |
| Independent review against the r3 archive | PASS |
| CLI mode preflight and offline dry-run | PASS: direct mode is read-only, invalid modes are rejected, selected mode is reported, and dry-run creates no backup files |
| Capture/GPT suite | PASS: 22 Python tests, including propagation of direct mode through all five capture reads and invalid-mode rejection before output creation |

These tests use synthetic data and protocol transcripts. No complete physical
GPT/boot backup or r4 hardware read has yet been observed; programmer startup
and configure succeeded in the user's r3 trace. The source archive contains no
fabricated real-device GPT/XML or recovered data from the displayed log.

## r3 Sahara status diagnostic update

The user subsequently ran the r2 binary on macOS: its `Firehose TX` trace was
followed by `Sahara packet 0x4 (length 16)`. That is an END_OF_IMAGE reply,
not its status code. r2 did not print the embedded image ID/status, so that trace
does not prove that a programmer was authenticated, rejected, or running.

r3 decodes those fields during an unexpected Sahara reply, retains statuses
received before HELLO during upload, and names the phase of receive timeouts.
It does not reset the target, switch protocols, or send DONE in response to an
unsolicited packet. The instructions now begin with a fresh EDL session and
`-programmer`; `-firehose` is reserved for an already successful session.

Checks run for r3:

| Check | Result |
| --- | --- |
| Full Go suite, `go test -race -tags libusb -count=1 ./...` | PASS |
| `go vet -tags libusb ./...` | PASS |
| USB-enabled `make tools-qualcomm`, followed by inspection of the rebuilt qdl diagnostic strings | PASS |
| Four added protocol regression groups | PASS: early END_OF_IMAGE/status errors, all receive-timeout phases, complete fragmented END_OF_IMAGE replies before/after configure, and truncated replies that must not become silence/retries |
| Independent source review against the r2 archive and pinned upstream status table | PASS |

The diagnostics preserve numeric unknown statuses and distinguish status zero
from a rejection. The incomplete-packet tests check that no configure is sent
after a Sahara header and that no configure retry follows a partial reply.
This is host-side validation. The r3 executable has not been run on the user's
tablet, and no successful physical storage read is claimed.

## r2 follow-up validation for the build and Firehose fixes

The follow-up source has been rebuilt and checked after the reported macOS
Firehose configure timeout. Results run for the r2 source:

| Check | Result |
| --- | --- |
| Full Go suite, `-race -tags libusb -count=1` | PASS: 111 top-level tests (78 MVII, 26 qdl core, 7 qdl CLI) |
| Board helper suite | PASS: 71 Python tests |
| USB-enabled `make tools-qualcomm` | PASS |
| `go vet -tags libusb ./...` | PASS |
| Headless GUI/Qualcomm routing suite | PASS |
| Actual pinned MSM8916 `defconfig` / merged fragments / `olddefconfig` | PASS: all 66 requested selections resolved; fragment hashes rechecked |
| Signed programmer certificate chain, segment hashes and image signature | PASS; unmodified file at the requested `firehose/` path |
| Actual official BusyBox download and diagnostic initramfs build | PASS; ARM binary was inspected, not executed |
| Capture, boot packaging and XML generation with a synthetic device | PASS; both rebuilt Go CLI entry points accept the generated XML in offline dry-run |
| Default, `j36-ultra`, and `alcatel-pixi7` Make dispatch | PASS; J36 default/explicit paths pass `J36_JOBS=16` for `-j16` |
| Shell syntax, Python compilation and patch whitespace | PASS |

New protocol regressions exercise self-closing XML/attribute escaping, startup
logs that block outgoing configure, a silently discarded initial configure,
delayed and fragmented ACKs without duplicate OUT commands, bounded retries,
duplicate configure responses, returned Sahara packets and signed-validation
startup messages. Storage commands are never automatically retried.

The Python tests cover dynamic-length GPT acquisition (including 66-sector
primary tables), both GPT CRCs and agreement, no-write capture behavior,
stock/image provenance, no-argument builds, architecture changes, fresh module
staging, runtime rebuilding, corrupted inputs, and preservation of backups when
output/report/Kbuild paths overlap inputs.

The synthetic boot/GPT/BusyBox fixtures are excluded from this ZIP. No generated
XML is presented as a physical 9006W's partition layout.

### Physical result reported by the user

On macOS the earlier tools enumerated `05c6:9008`, interface 0, bulk endpoints
`0x81` and `0x01`, with an empty serial. The programmer's whole-file hash matched.
The Sahara upload routine returned without error, but Firehose configure timed
out before any requested storage read. At the r2 handoff the corrected source
had not been retested on that device. The later r2 Sahara reply is recorded in
the r3 section above. Successful programmer execution remains unconfirmed.

No full vendor kernel/modules cross-compilation, Alcatel boot, or working
calls/SMS/mobile-data test is claimed. Source Kconfig resolution validates
selection compatibility, not hardware operation. The remaining sections retain
the original adaptation's baseline checks and limitations.

## Environment

- Linux x86-64 build host.
- Go 1.25.5; module retains its existing Go 1.23 requirement.
- Python 3.12.16.
- GCC/cgo and libusb development headers; installed libusb runtime reported
  version 1.0.28.11946 during the discovery attempt.
- Fyne `ci` headless driver for GUI tests.

## Results

| Check | Result | Meaning |
| --- | --- | --- |
| `go test -race -tags libusb -count=1 -json ./...` | PASS, 106 top-level tests | Existing MVII regressions plus Qualcomm protocol, transport-selection and CLI checks; no race reports |
| MVII package in that run | PASS, 78 tests | Includes existing MediaTek flashing tests and Qualcomm routing/target isolation |
| qdl core package in that run | PASS, 21 tests | Includes transcript subtests, sparse images, malformed input and changed-identity failures |
| qdl shared CLI in that run | PASS, 7 tests | Argument order, conflicting flags, preflight, dry-run and backup destination handling |
| `go test -tags gui,ci,libusb -count=1 ./cmd/mvii-flash -run 'TestGUI\|TestQualcomm'` | PASS, 13 tests | Headless GUI/routing checks, including shared busy state and input snapshots |
| `python3 -m unittest discover -s device/alcatel-9006w/tests -v` | PASS, 24 tests | Boot-image layout, architecture, DT bounds, initramfs, geometry conversion and output/input alias protection |
| `go vet -tags libusb ./...` | PASS | Go static checks |
| `make tools-qualcomm` | PASS | All six Go host commands build with the libusb backend |
| macOS ARM64, `CGO_ENABLED=0 go build ./cmd/...` | PASS | Offline/portable code compiles; no macOS USB runtime validation |
| macOS x86-64, `CGO_ENABLED=0 go build ./cmd/...` | PASS | Offline/portable code compiles; no macOS USB runtime validation |
| Windows x86-64, `CGO_ENABLED=0 go build ./cmd/...` | PASS | Offline/portable code compiles; no Windows USB runtime validation |
| Compiled `mvii-flash` Qualcomm JSON dry-run | PASS | Synthetic 768-byte image plans two 512-byte sectors without opening USB |
| Compiled standalone `qdl` JSON dry-run | PASS | Same plan and byte count using qdl-style positional arguments |
| Compiled repeated-backend routing smoke check | PASS | Final Qualcomm backend value wins before any MTK path is entered |
| Compiled missing-image preflight check | PASS | Fails on the missing image before USB initialization |
| Imported device tree | PASS, 236 files | Every imported byte, size and SHA-256 matches the pinned source clone |
| New shell entry point and diagnostic init syntax | PASS | `bash -n` / `sh -n` |
| `git diff --check` | PASS | Modified tracked source has no patch whitespace errors |

Counts are top-level tests; parameterized subtests are additional checks inside
those tests. The GUI/routing suite overlaps with a routing test in the main Go
suite, so its count should not be added as a unique-test total.

## Cases exercised

The tests exercise Sahara 32/64-bit image requests, programmer-range and
authentication errors, short transfers, coalesced Sahara/Firehose handoff,
Firehose ACK/NAK state, payload renegotiation, final-sector padding, sparse
RAW/FILL/DONT_CARE behavior and CRC checks, XML/binary framing during reads,
bounded responses, cancellation, integer overflow and required XML attributes.

Selection tests reject ambiguous or changed device identities before interface
claiming. GUI tests reject programmer/XML/image changes while confirmation is
open, including same-size changes with the original modification time restored.
The CLI revalidates its plan and programmer digest after confirmation.

Alcatel tests cover stock-header preservation, ARM32/ARM64 matching, appended DTB
and QCDT validation, partition capacities, observed-sector conversion, geometry
identity/overlap errors, static BusyBox checks, cpio encoding, and direct,
symlink or hardlink output aliases to input/backup files. Normal generated-output
rebuilds remain supported through atomic replacement.

## Physical USB limitation observed

The compiled USB-enabled tools were invoked for live listing. The installed
libusb runtime failed to initialize because this execution environment does not
expose a mounted USB sysfs and cannot initialize its udev hotplug monitor:

```text
libusb: sysfs not mounted
libusb: could not initialize udev monitor
libusb: error starting hotplug event monitor
qdl: initialize libusb: LIBUSB_ERROR_OTHER
```

This is recorded as a **blocked live-enumeration check**, not a successful device
detection. No connected Qualcomm target was enumerated, programmed, read back,
reset or booted in this build environment. The subsequent user-reported macOS
enumeration and Firehose timeout are recorded in the follow-up results below. USB descriptor matching and transfer behavior were tested with
host-side fixtures/transcripts. Native macOS/Windows USB execution and the native
GUI display have not been exercised.

## Device build limitation

The supplied Android device repository contains no actual vendor kernel source,
stock boot image or verified 9006W device tree. The follow-up includes a signed
programmer candidate with verified signing evidence; device acceptance through
a successful Firehose configure/read remains unconfirmed.
No real vendor kernel was compiled and no final Alcatel MixOS gaming image was
built. The source includes executable build/packaging tools and a diagnostic
runtime so the exact device components can be supplied without importing J36
register maps, flash offsets or unverified donor calibration.

An ACK from Firehose is a successful programmer response. This implementation
does not claim an independent automatic readback comparison of every programmed
byte. Use the explicit read path when a separate comparison is required.

## Reproduce

```sh
make tools-qualcomm
make test-qualcomm
cd tools
go test -race -tags libusb ./...
go vet -tags libusb ./...
go test -tags gui,ci,libusb ./cmd/mvii-flash -run 'TestGUI|TestQualcomm'
```

`SOURCE_REVISIONS.json` identifies the three pinned repositories.
`device/alcatel-9006w/SOURCE-MANIFEST.json` identifies every imported device-tree
file. `ARCHIVE_MANIFEST.json` records the files packaged in this source archive.
