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
