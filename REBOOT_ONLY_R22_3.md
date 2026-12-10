# Reboot without flashing — r22.3

The board command accepts `--reboot` without an image action:

```sh
./flash alcatel-pixi7 --reboot
./flash j36-ultra --reboot
```

This requests normal boot of the installed system through the selected board's
download connection. It does not require a boot/apps image or initiate a
partition write. The explicit flag is the authorization; there is no `FLASH`
confirmation and `--yes` is unnecessary.

If using an existing checkout with an older host binary, rebuild only the host
tool first:

```sh
make tools
```

The `./flash` launcher builds a missing host tool automatically. Reboot-only
does not require running either complete firmware build target.

## Connection and supported modes

- **Alcatel:** connect in Qualcomm EDL. A fresh Sahara session uses the bundled,
  hash-verified Alcatel signed programmer; an already responding Firehose
  session uses its normal reset command. The programmer is a RAM input and
  does not require a firmware release package.
- **J36 Ultra:** use its MediaTek download connection. The updated resident
  MVIIFlash loader advertises a distinct normal-reboot capability. Fresh
  BROM/preloader connections use the device's permitted register protocol after
  the MT6592 identity and access checks. No RAM loader is uploaded for that
  direct reset path.

An older resident J36 loader without the capability is reported as unsupported.
The tool does not substitute the older BROM-recovery reset. A running storage
transaction must complete before the new resident reset can be accepted.
Targets that deny the required protocol access return an error.

These are download-connection commands, not ADB or Diamond USB-shell commands.
A normal operating-system USB connection is not automatically converted into
download mode. The command waits for a matching download interface; Ctrl+C
cancels waiting. Ambiguous selections stop rather than choosing another board.
On macOS, connect only one J36, as required by the existing USB selector.

If the reset request may have been sent but the acknowledgement is lost, the
tool reports an unconfirmed reboot and stops. It does not reconnect and repeat
the reset. An acknowledged request is not proof that the installed OS booted.

## Local dry run

```sh
./flash alcatel-pixi7 --reboot --dry-run
./flash j36-ultra --reboot --dry-run
```

Dry-run never opens or enumerates USB. The existing image-write form keeps its
meaning: `./flash BOARD diamond --yes --reboot` writes and verifies the selected
image, then requests normal boot. Use that flag on the final image write in a
paired boot/apps update.

See `VALIDATION_R22_3.json` for the current source checks, protocol tests, host
build and validation limits. Physical reset behavior remains a device test.
