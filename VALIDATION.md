# Validation of the Qualcomm / Alcatel source adaptation

Prepared for the 7 December 2026 handoff. This report describes checks actually
run on this source. The archive is a source deliverable; generated test fixtures,
host binaries, downloaded toolchains, build directories and Git internals are
excluded.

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
reset or booted. USB descriptor matching and transfer behavior were tested with
host-side fixtures/transcripts. Native macOS/Windows USB execution and the native
GUI display have not been exercised.

## Device build limitation

The supplied Android device repository contains no actual vendor kernel source,
stock boot image, verified 9006W device tree or accepted OEM Firehose programmer.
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
