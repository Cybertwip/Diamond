# Paired USB Debug on Alcatel Pixi 7 (9006W)

USB Debug is off by default and only available on the full Diamond mainline
image. Attach a data cable, dismiss the usual three-choice USB attachment
menu, then open **Settings → USB Mode → USB Debug**. Pair from the host
with `tools/diamond-debug.py pair` (pass `--port` before the subcommand when
needed). Check the computer key shown on its terminal before tapping **Trust**.
The tablet accepts only paired status/diagnostics and scoped file and app
operations, not a shell or arbitrary host command. Explicitly select
**Exit Debug** under USB Mode or unplug the cable to end the USB session.
The USB mode resets after disconnect or reboot. Approved computers remain
paired when internal storage is available. To clear the list, select
**Settings → Restore / Recovery → Revoke all debug pairings** and confirm.
The connected computer also needs approval again.

## Transferring files in PC Mode

On an ext4 card, the tablet stores **DIAMOND** in `storage/share.img`.
The first mount allocates half the available space for this partitioned
FAT32 disk. Existing images are reused. Private profiles stay on ext4.
The tablet leaves other files on the card in place. It does not copy them
into the public disk or reformat the card. A native FAT or exFAT card is
shared directly, including all files on the selected volume.

Close apps using local SD files or profiles and exit USB Debug. Select **Settings → USB Mode
→ PC Mode** once. On macOS, open **DIAMOND**
in Finder. If macOS says the disk is unreadable, choose **Eject** and
leave the card unmodified. While the computer owns the disk, **Storage**
can browse the FAT32 image read-only. Changes may appear after the host
flushes the transfer. Apps using device storage can keep running.
Eject before playing SD media or launching an app that requires an SD profile.

Copy files to the card. Create any missing folders. Keep each Windows app
with its companion files. For example, the card could contain

```text
DIAMOND/
  android/Reader.apk
  windows/Setup.msi
  windows/Editor/Setup.msi
  windows/Editor/Data.cab
  windows/Player/Player.exe
  windows/Player/plugins/
  books/Novel.epub
```

Let transfers finish before restarting or shutting down. Diamond disconnects
the share automatically during shutdown and restart. Eject the volume on
the computer before unplugging or choosing **Settings → USB Mode → Exit PC Mode**.
Once the tablet remounts it, open **Android → Add apps** and select a
package in the SD app library. In **Windows**, select an **Install MSI**
tile and confirm **Install**, or tap a **Portable** tile to open its EXE.
Use only packages you trust.

Android and Windows need a writable ext4 SD card for installed apps and
private data. The launchers read the public folders without changing them.
A portable app needs its folder every time it runs. Installed Windows apps
in standard Program Files folders can run after you remove the MSI.
**Media** indexes music and videos in DIAMOND, skipping hidden folders.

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
is separate from Android userdata, the SD card and the verified
read-only app image. Without it, consent expires after reboot and only
diagnostics work. Installed native ARMhf apps use the existing private
Pixi application supervisor with an unprivileged UID and literal
arguments. Launch status and stdout/stderr refer to one run. APK
install-only uses the real APK Starter and requires the writable ext4
Android SD environment; it does not launch the app. Windows apps require
the optional trusted ARMhf Box86/i386 Wine app payload and a separate
ext4 SD profile. Neither guest runtime changes device/bootloader support.

On a normal boot, **Charge Only** keeps an idle serial interface for USB
power negotiation. There is no console reader or debug service in this
mode. With USB Debug enabled, `./diamond-debug power` reports the active
charger policy, voltage and USB allowance. Battery current is not measured.

Use `./diamond-debug status` to check the mounted SD volume and
`./diamond-debug services` to see service startup results. The paired
`modem`, `wifi`, `audio`, `storage` and `gamepad` commands read the respective
health, regulatory, audio, storage and USB controller reports when present.
These reports require the updated device bridge.

In **Storage**, **DIAMOND** represents the public SD library. The device
can use an unpartitioned card or an existing partition. It never reformats
the card. FAT and exFAT are read-only on the tablet. External USB drives
appear only when mounted on a host-capable port. The Pixi 7 port currently
operates in peripheral mode.

Power Engine uses the paired Linux ARMhf target. For a debugger launch the
supervisor gives that process read-only access to its own PowerBridgeDebug
session. The editor can publish breakpoints and commands while the app runs.
