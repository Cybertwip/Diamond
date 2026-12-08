# Follow-up r4: Pixi 7 direct-read compatibility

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
reports their configuration as unknown.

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
