# Paired USB Debug on Alcatel Pixi 7 (9006W)

USB Debug is off by default and only available on the full Diamond mainline
image. Attach a data cable, dismiss the usual three-choice USB attachment
menu, then open **Settings → USB Mode → USB Debug**. Pair from the host
with `tools/diamond-debug.py pair` (pass `--port` before the subcommand when
needed). Check the computer key shown on its terminal before tapping **Trust**.
The tablet accepts only paired status/diagnostics and scoped file and app
operations, not a shell or arbitrary host command. Explicitly select
**Exit Debug** under USB Mode or unplug the cable to end the USB session.
USB Debug is not remembered after disconnect or reboot.

## Transferring files in PC Mode

Close Books and exit USB Debug. Select **Settings → USB Mode → PC Mode**.
The computer should mount a 128 MiB volume named **DIAMOND**. For example,
copy an ebook into `books/`. Eject **DIAMOND** on the computer before
switching modes or disconnecting. Check **Storage → DIAMOND** on the tablet.
This volume is separate from the ext4 SD card that stores Android apps,
Windows programs and Linux programs.

## Debug connection

The paired device advertises a standalone CDC ACM function as
`1209:0004`, `Diamond Pixi 7 USB Debug`. It uses a validated `ttyGS1`
through `ttyGS7`, never the `ttyGS0` miniterm reader. The regular PC,
Charge Only and Gamepad personalities do not expose the debug protocol.
Normal Diamond boots do not start the unauthenticated root miniterm
console. To diagnose a freeze with the original root console, boot a
diagnostic image or boot separately with `diamond.usb_console=on`. That
explicit recovery boot does not offer USB Debug. With
`diamond.usb_console=off` the legacy USB setup is disabled entirely.

Deployment requires the validated writable internal ext4
`userdata/Diamond/system` mount. In it, `usb-debug/{apps,files,paired-hosts}`
is separate from Android userdata, the public FAT share and the verified
read-only app image. Without it, consent expires after reboot and only
diagnostics work. Installed native ARMhf apps use the existing private
Pixi application supervisor with an unprivileged UID and literal
arguments. Launch status and stdout/stderr refer to one run. APK
install-only uses the real APK Starter and requires the writable ext4
Android SD environment; it does not launch the app. Windows apps require
the optional trusted ARMhf Box86/i386 Wine app payload and a separate
ext4 SD profile. Neither guest runtime changes device/bootloader support.

Use `./diamond-debug status` to check the mounted SD volume and
`./diamond-debug services` to see service startup results. The paired
`modem`, `wifi`, `audio`, `storage` and `gamepad` commands read the respective
health, regulatory, audio, storage and USB controller reports when present.
These reports require the updated device bridge.

In Files, **DIAMOND** is the dedicated PC transfer volume. **SD Card** shows
files on the removable card. FAT and exFAT are mounted read-only. A writable
ext4 card can also hold the private Android and Windows profiles. The device
can use an unpartitioned card or an existing partition. It never reformats
the card or shares it with the PC.

Power Engine uses the paired Linux ARMhf target. For a debugger launch the
supervisor gives that process read-only access to its own PowerBridgeDebug
session. The editor can publish breakpoints and commands while the app runs.
