# Go Qualcomm Download core

This package ports the ordinary Sahara/Firehose block-storage flashing workflow
from [Qualcomm QDL](https://github.com/qualcomm/qdl), pinned to
`0dfd7f490581d9b9a1e794dd53c9e8dc55b4a731`. It executes the protocol in Go;
it does not launch a `qdl` binary. USB transport uses libusb when built with the
`libusb` tag. Protocol, descriptor and sparse-image code use the Go standard
library and can be tested without libusb or hardware.

The original BSD-3-Clause license and copyright notices are retained in
`LICENSE.qdl` and the corresponding sources. The upstream source files consulted
were `src/sahara.c`, `src/firehose.c`, `src/program.c`, `src/patch.c`,
`src/sparse.c`, `src/usb.c` and `include/qdl.h`.

## Implemented behavior

| Area | Coverage |
| --- | --- |
| Sahara | HELLO version negotiation, 32-bit and 64-bit read requests, range-checked EHOSTDL image 13 delivery, authentication/error reporting, END/DONE, explicit single-image DONE-pending compatibility option |
| USB | Qualcomm VID plus EDL interface classification, descriptor-derived bulk endpoints, deterministic device selection, context cancellation, short transfers, packet-aligned transfers and zero-length termination |
| Firehose | Block-storage configure and payload negotiation, bounded XML parsing, logs before/after ACK, exact ACK/NAK and raw-mode checks, program, explicit-range erase, DISK patches, read API, reset |
| Rawprogram | Local preflight of every referenced image, descriptor-relative and include-directory resolution, file sector offsets, numeric and supported `NUM_DISK_SECTORS` expressions, final-sector zero padding |
| Android sparse | RAW, FILL and DONT_CARE, with DONT_CARE regions left untouched; optional CRC32 records and image checksums validated before flashing |
| Patches | DISK patches of 1, 2, 4 or 8 bytes; supported numeric, `NUM_DISK_SECTORS` and `CRC32(start,length)` expressions are sent to the target without guessing disk capacity |
| Dry run | `LoadPlan` needs no device and performs all local descriptor/image checks; source paths, offsets and actual transfer sizes are available in `Plan` |

Sahara reads request exactly the protocol packet bytes from `Transport`, so
Firehose startup data coalesced into the same underlying USB transfer remains
available to the next session. Firehose accepts fragmented XML documents and
preserves raw binary data received together with a raw-mode ACK.
For USB transfers, the optional `LastReadEndedTransfer` transport marker lets
the read API remove an XML frame's trailing whitespace/NUL padding before the
next raw frame. It does not trim the actual raw frame. A custom byte-stream
transport without this marker must preserve an unambiguous XML/raw boundary;
the core cannot infer whether a newline after XML belongs to arbitrary binary
data and will preserve it.

## Deliberate limits relative to upstream

This is the **core flashing port**, not feature parity with every upstream QDL
subcommand. The following upstream features are not implemented:

- Multi-image Sahara mappings, Sahara XML/archive formats, kickstart, chipinfo
  and RAM-dump collection. Only one EHOSTDL programmer (image ID 13) is served.
- VIP signed digest tables, UFS provisioning, NAND/OOB programming and the
  Windows Qualcomm COM/QUD backend. USB on Windows uses a libusb-compatible
  WinUSB driver.
- Installer ZIP/contents.xml/flashmap selection, GPT-name lookup, automatic
  storage/sector-size detection, nbdkit and disk-image simulation.
- SHA256 skip-block reflashing and device-side digest verification.
- Truncating an oversized raw image to a partition. This port reports the
  mismatch before USB access. Split raw images whose remaining source bytes
  exceed a descriptor's stated span must be split into separate files first;
  a nonzero file offset is supported when the remaining data fits the span.
- Whole-physical-partition erase without an explicit positive range, arbitrary
  XML commands, arbitrary expression evaluation and implicit timeout-based
  assumption that a Firehose programmer is already running.

Unknown executable descriptor tags and unsupported image formats fail during
local preflight. Empty-filename layout entries and non-DISK patches are listed
as skipped, matching upstream QDL's flash behavior. A new plan must be loaded
if its public operations or source file identity, size or modification time
changes. This metadata recheck is not a filesystem snapshot; do not modify
firmware files during a flashing session.

The raw-mode program ACK is required to include `rawmode="true"`; a programmer
that omits this field is rejected instead of receiving raw bytes while its
protocol state is ambiguous.

## Hardware requirements

An OEM-signed programmer compatible with the exact device and its secure-boot
configuration is still required. The target performs authentication; this code
does not create programmers, replace signature checks or unlock a device.
Use firmware-matched rawprogram/patch XML files. Android recovery fstab paths,
partition sizes and a device-tree repository do not determine EDL sector
addresses and cannot be used to fabricate them.

The library can read an explicitly supplied block range for backups or
verification. A successful program command means that the programmer returned
ACK; it is not an independent read-back comparison. The accompanying automated
tests use protocol transcripts and synthetic images. They establish host-side
behavior, not that a physical Alcatel 9006W has been flashed or booted.

## Checks

From `tools/`:

```sh
go test -race ./internal/qdl
go test -tags libusb ./internal/qdl
go vet ./internal/qdl
```

The second command requires the libusb development headers and pkg-config.
Tests cover Sahara 32/64-bit requests, fragmentation, short writes, startup-data
handoff, authentication/range failures, ACK/NAK behavior, payload renegotiation,
raw sector padding, read data coalesced with XML, sparse gaps/fills/checksums,
malformed descriptors, file/plan changes, cancellation and bounded log floods.
