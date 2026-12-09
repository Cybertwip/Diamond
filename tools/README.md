# Diamond host tools

The normal deployment tool is **`flash`**, with MediaTek and Qualcomm support in
one native executable. Both full board Make targets build it automatically.

```sh
make j36-ultra -j16
make alcatel-pixi7 -j16
./flash list
./flash j36-ultra apps
./flash j36-ultra diamond
./flash alcatel-pixi7 apps
./flash alcatel-pixi7 diamond
# Skip typing FLASH when desired:
./flash j36-ultra apps --yes
# Reboot after the last image has passed readback:
./flash j36-ultra diamond --yes --reboot
```

Run the commands for the board being installed. Every write asks for one
confirmation before waiting; `--yes` skips that prompt. Let image verification
and preparation finish, then connect the device when `Waiting for ...` appears.
Write commands poll indefinitely until the selected download interface is ready;
Ctrl+C cancels. Automatic selection follows USB address changes before a session
starts. An explicit `--device` keeps waiting for that exact selector.
Reboot is disabled by default; manually power the device on when all writes
have finished, or add `--reboot` to the last image command. The explicit option
requests normal boot only after successful readback of that image. See [FLASHING.md](../FLASHING.md) for
the complete installation sequence and the system-partition replacement.

## Public interface

```text
flash list [j36-ultra|alcatel-pixi7]
flash j36-ultra diamond|apps [--yes] [--reboot] [--device ID] [--package DIR] [--dry-run]
flash alcatel-pixi7 diamond|apps [--yes] [--reboot] [--device ID] [--package DIR] [--dry-run]
```

`diamond` is `boot.img`; `apps` is `mixos-apps.img`. The board release manifest
selects the loader, image hashes and partition geometry. The default directory
is `build/package/arm/BOARD/`. `--package` accepts a complete portable release
directory without requiring its separate build reports.

The frontend rejects raw offsets and the old backend/programmer/payload/reuse/
debug switches. A dry-run performs no device enumeration or USB access, including
when `--reboot` is present.
`list` returns immediately. `--yes` preserves package, partition and readback
checks. Preparation seals an immutable image/loader copy before device selection,
including the full MTK stream hash, so hashing cannot consume the download window.
Ambiguous device discovery stops before a write. macOS J36 supports one connected
matching device at a time; use automatic selection there.

Alcatel verifies the captured primary and backup GPT against the attached device,
programs only the selected boot or system image, and verifies readback. Its
`--reboot` uses Firehose's existing power-reset request after the full image hash
matches. J36 checks its stock apps partition layout before apps writes and uses
the existing feed transport. Automatic startup/recovery resets remain disabled,
and default completion leaves either board in download mode. Polling retries
absence or a disconnect before connection; transport/protocol operations retain
their timeouts. A failed storage transaction stops the command and is never
automatically replayed. An explicit rerun verifies J36 ranges before skipping
already matching data.

For J36 `--reboot`, all earlier ranges must verify before the final transaction.
The existing payload allows reading while a transaction is active, so the tool
writes the final bounded range, verifies it by readback, then sends FINISH with
the existing normal-boot flag armed. A final range which already matches is
rewritten and verified for this explicit completion transaction. The separate
payload REBOOT command returns to BROM and is not used. Payload sources and
binaries are unchanged. A canceled or failed write/readback sends no reboot.
If the final reboot acknowledgment is lost, the tool reports that the image is
verified but reboot is unconfirmed; it does not repeat a write or reset.

## Native host build

```sh
make tools
```

This explicit rebuild is optional after a normal board build. Go 1.23 or newer,
pkg-config and native libusb are required. The output is
`build/package/tools/flash`, plus the existing `mixos-debug` helper. The build
clears target cross-compilation environment variables and uses the Go cache;
it atomically installs the finished native binary. It never copies a Linux VM
binary into the Mac host-tools directory. `make tools-qualcomm` is a compatibility
alias for the same build.

The repository's executable `./flash` launcher builds the host tool if missing.
No global PATH or system installation is required.

## Source organization and developer checks

The Go command source remains at `cmd/mvii-flash` to retain the existing
transport implementation and regression history. Its normal CLI entry point
is the small board frontend. `internal/qdl` supplies the Go Sahara/Firehose
engine directly; the normal release does not depend on a separate `qdl` process.
Older qdl/low-level command sources and their protocol tests remain for development
and prior-port history, and are not installed as additional normal flash tools.

`make alcatel-prepare ALCATEL_DEVICE=ID` invokes a bounded read-only capture API
inside the same `flash` executable. It preserves existing captures, reads the
measured GPT and stock boot, and records the programmer/read-framing identity.
It is not required again for an already captured board.

```sh
make test-qualcomm
```

The optional existing Fyne GUI remains a separate developer target,
`make tools-gui`; it is not part of the compact normal CLI. The older MVII
network/boot tools remain in this source module. Its original module path is
retained for compatibility.

The J36 release's payload provenance and source are described in
[boot/README.md](boot/README.md) and `MVII/flash/`. Qualcomm implementation coverage
is recorded in [PORTING.md](internal/qdl/PORTING.md). Physical Mac USB and device
acceptance must be tested on the user's hardware.
