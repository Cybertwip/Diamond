# Diamond r21: one ZIP, four steps

This is the complete cumulative **source** archive for both boards. You do not
apply older ZIPs. The commands below rebuild and update the Alcatel OneTouch
Pixi 7 4G / 9006W from the existing verified capture and your working Mac build
setup. J36 sources and its hardware profile remain included.

## 1. Extract and select the original capture

Run in Mac Terminal:

```sh
mkdir -p "$HOME/Projects/diamond-r21"
ditto -x -k "$HOME/Downloads/Diamond_Dual_Board_r21.zip" "$HOME/Projects/diamond-r21"
cd "$HOME/Projects/diamond-r21/Diamond"
export ALCATEL_INPUT_DIR="$HOME/Projects/Diamond/firmware/alcatel-9006w"
export DIAMOND_VM="${DIAMOND_VM:-${J36_VM:-darkos-r36}}"
```

Change `ALCATEL_INPUT_DIR` only if your original capture is elsewhere. Keep the
original `capture.json`, GPT files and `stock-boot.img` together. There is no
need to recapture or delete them. The source archive does not include your
private backups, NV contents or J36 signing key.

## 2. Build the matching Alcatel boot/apps pair

```sh
DIAMOND_JOBS=16 make alcatel-pixi7
```

This target prepares the host flash tool and BusyBox, starts the installed
Multipass service/VM when necessary, builds the selected source kernel and
board drivers, builds Diamond, assembles the actual ARMhf application runtime,
and publishes the package. A native sudo prompt may appear when the Mac's
Multipass service must be started. Run the build as your normal user.

The first full application build downloads authenticated Debian ARMhf packages
and compiles openxcloud. It needs more time and VM disk space than the earlier
dashboard-only build; allow roughly 10 GiB of free build space. Existing cache
and source work directories are reused. The selected kernel is the shared
J36 `linux-6.12.y` source revision. Use `make kernel-refresh` when you deliberately
want to advance that shared source selection, not before every rebuild.

The flashable output directory is:

```text
build/package/arm/alcatel-pixi7/
  boot.img
  mixos-apps.img
  firmware-version.txt
  release.json
  SHA256SUMS
  prog_firehose.mbn
```

Build reports and standalone tools are separated into
`build/reports/arm/alcatel-pixi7/` and `build/package/tools/`.

## 3. Enter EDL using your working method and flash apps

Use the hardware EDL method that already works on this tablet. The running
mainline firmware still does not provide a verified software-EDL path.

```sh
./flash alcatel-pixi7 apps --yes
```

The tool waits indefinitely for the device; Ctrl+C cancels waiting. This writes
the measured system/apps slot and verifies readback. It leaves the device in
the flashing session. `--yes` skips the typing prompt, not package, geometry or
readback verification.

## 4. Flash the matching boot image and restart

```sh
./flash alcatel-pixi7 diamond --yes --reboot
```

Use both images from this build. The boot image verifies the apps release it
was built with; an older apps image does not activate the new full runtime.
`--reboot` requests restart only after successful image verification. Without
that flag, power on manually after the writes finish.

## Using r21

Swipe the band and tap an app directly. App Back is in the title bar. The
keyboard button opens touch text entry; Xbox/native games have a virtual
gamepad. Display orientation remains landscape, with the opposite landscape
side available in Settings and sensor-based switching when the captured IMU
is functioning. Choose Wi-Fi from Settings. The Phone app reads actual modem,
SIM, call and SMS state.

Tap Power, or hold the physical power button for about **1.2 seconds**, release
it, and choose **Power off**. This stops the owned processes and prepares the
PM8916 shutdown type before the kernel releases power. A much longer hold
still reaches the OEM emergency reset threshold; it is not the normal menu
shutdown. Power-off with or without a connected charger still needs a device
test; the build does not claim that a physical test has already passed.

The browser, Xbox client and media player are real programs. Xbox sign-in shows
Microsoft's device-code instructions; finish that step on your Mac or another
device. Media and native ARMhf games are selected from Device storage; games,
ROMs and subscription access are not bundled. Two-way cellular call audio is
not configured. A battery percentage remains unknown until the fitted battery
profile is identified. Read [ALCATEL_RUNTIME_R21.md](ALCATEL_RUNTIME_R21.md) for
the runtime and hardware boundaries.

## J36 build command

```sh
DIAMOND_JOBS=16 make j36-ultra
```

Its outputs remain in `build/package/arm/j36-ultra/`. Both current hardware
profiles use ARM32. `ARCHITECTURE=64` remains a checked selector that rejects
unsupported full-board builds; it does not turn the ARMv7 J36 into ARM64.

## If an Alcatel service is unavailable

From the tablet's USB shell, run:

```sh
mixos-status
cat /run/diagnostics/services-state.json
cat /run/mixos-audio/status.json
```

These report actual initialization and availability. Keep the independent USB
shell and [saved-log/recovery workflow](ALCATEL_EMMC_LOGS.md) available while
testing the new radio, sound, orientation and shutdown paths. No physical
device was flashed by the build-validation environment.
