# Diamond r22.3: one cumulative source ZIP

This archive contains the complete updated sources for **Alcatel OneTouch
Pixi 7 4G / 9006W** and **J36 Ultra**. It includes r21's applications, touch
interface and power-menu work, plus the boot-button shortcuts and Microsoft
splash assets and the fixes described in [R22_FIXED.md](R22_FIXED.md).
No earlier update ZIP needs to be applied. This delivery contains source and build assets; build the firmware locally with the commands below.

## 1. Extract and keep your original capture available

In Mac Terminal:

```sh
mkdir -p "$HOME/Projects/diamond-r22-3"
ditto -x -k "$HOME/Downloads/Diamond_Dual_Board_r22_3_Source.zip" "$HOME/Projects/diamond-r22-3"
cd "$HOME/Projects/diamond-r22-3/Diamond"
export ALCATEL_INPUT_DIR="${ALCATEL_INPUT_DIR:-$HOME/Projects/Diamond/firmware/alcatel-9006w}"
export DIAMOND_VM="${DIAMOND_VM:-${J36_VM:-darkos-r36}}"
```

Use the actual location of your original `capture.json`, GPT files and
`stock-boot.img` if different. Preserve your existing private signing-key
configuration when building J36 signed updates. Captures and private keys are
not in the source ZIP. Your existing checkout remains available for rollback.

## 2. Rebuild either board, or both

```sh
DIAMOND_JOBS=16 make alcatel-pixi7
DIAMOND_JOBS=16 make j36-ultra
```

Each normal target prepares the host flash tool and its required build inputs.
Alcatel prepares BusyBox within the same build. The existing Multipass startup
and shared upstream-kernel source selection are retained. Run as your normal
user; a native sudo prompt can appear if the Mac service needs starting.

The source kernel is compiled by the shared pipeline. The ZIP does not contain
a replacement kernel snapshot. `make kernel-refresh` deliberately advances the
shared branch selection; it is not required for this update. Both current
full-board profiles use ARM32. The checked `ARCHITECTURE=64` selector remains
available but rejects hardware profiles without a supported ARM64 boot path.

Outputs:

| Board | Flash package | Splash output |
|---|---|---|
| Alcatel | `build/package/arm/alcatel-pixi7/` | `splash.img` |
| J36 | `build/package/arm/j36-ultra/` | `mixos-lk.img` |

Both retain `boot.img`, `mixos-apps.img`, `firmware-version.txt`, `release.json`
and `SHA256SUMS`, with their board-specific loader files. Reports remain under
`build/reports/arm/<board>/`. The new flashable splash is separate from the
boot/apps pair.

## 3. Alcatel: install the splash first, followed by the matching apps and boot

The new shortcut becomes available only after r22 is installed. Enter EDL or
J36 download mode with the method that works on the currently installed image.
Start the flash command before connecting; it waits indefinitely. Connect only
the board being updated.

For Alcatel:

```sh
./flash alcatel-pixi7 splash --yes
./flash alcatel-pixi7 apps --yes
./flash alcatel-pixi7 diamond --yes --reboot
```

Run each command only after the preceding one reports successful verification.
The first two leave the programmer running; the final command reboots.
If you want to change only the splash, use
`./flash alcatel-pixi7 splash --yes --reboot` and stop there.

For J36:

```sh
./flash j36-ultra apps --yes
./flash j36-ultra diamond --yes --reboot
```

Use boot and apps from the same build. `--yes` skips the typing prompt; package
checks and readback remain mandatory. `--reboot` requests normal restart only
after verification. Omit it to power the device on manually after all writes.

## 4. Test Volume Up + Volume Down during startup

Hold **both volume buttons** while powering on with a brief Power press. Keep
holding until the **release both volume buttons** prompt appears, then release
both. The detector needs two continuous seconds after its own startup, followed
by a stable release. It makes one request:

| Board | Requested mode | Detection stage |
|---|---|---|
| Alcatel 9006W | EDL | Early Linux PID1, before apps/services/USB setup |
| J36 Ultra | BROM | Early source LK when installed; early PID1 fallback in `boot.img` |

On J36's new LK, the release prompt also lights the LED green. The detector
cancels if the keys are not released within eight seconds of arming. This
prevents a still-held chord from repeatedly rebooting a device. An unsupported
handler or failed request is logged; it is not retried in a loop.

No modified/shorting cable is needed for this software shortcut. An ordinary
USB cable is still required for the Mac to detect and flash EDL/BROM. If a boot
fails before the installed detector runs, use the existing hardware recovery
method. Read [BOOT_KEYS_R22.md](BOOT_KEYS_R22.md) for timing and logs.

## 5. Install the Microsoft splash separately

This is the standalone splash command if it was not already installed in step 3.
After re-entering the board's flashing mode:

```sh
./flash alcatel-pixi7 splash --yes --reboot
```

For J36:

```sh
./flash j36-ultra splash --yes --reboot
```

Alcatel writes the dedicated splash image after checking both live GPT copies
and the inspected OEM bootloader identity. It does not modify `aboot`. The
complete original 8 MiB splash partition is saved first; the new image writes
only its 1,843,712-byte prefix and leaves the tail intact.

J36's earliest source splash is part of `mixos-lk.img`, so this command updates
UBOOT/LK, including the early boot-key detector. It requires a live named PMT
with the expected UBOOT bounds and saves the complete original 2 MiB partition
before writing. **If only a scatter fallback is available, the command stops
without writing.** The normal J36 boot image still contains the Linux splash
and PID1 shortcut. Do not substitute raw offsets to bypass a refused LK write.

Backups are retained in unique directories below `build/backups/<board>/`, with
`original.bin` and `backup.json`. Keep them. `--dry-run` checks local package
inputs only; live device checks and the backup happen during an actual command.
Neither `diamond` nor `apps` automatically writes a splash/bootloader.

## 6. Collect the result

On the first Alcatel UI start, tap each of the five calibration crosses and
lift your finger between taps. Settings includes **Calibrate Touch** for
repeating it. The transform is retained with the dashboard settings.

The r22 build and protocol tests do not establish physical mode entry or screen
orientation. On the Alcatel shell, the new handler and shortcut report are:

```sh
cat /sys/kernel/diamond_edl/ready
cat /sys/kernel/diamond_edl/method
cat /run/diagnostics/boot-keys.log
cat /proc/asound/cards
cat /run/mixos-audio/status.json
```

Expected ABI: `msm8916-scm-edl-v2`. The method is `boot-call` or `tcsr-io-write`.
From the Mac, use `./flash list alcatel-pixi7` or `./flash list j36-ultra` after
the request. Do not infer the actual mode from a black display alone.

[SPLASH_R22.md](SPLASH_R22.md) documents the formats, reproducible artwork and
the untested physical landscape direction. [VALIDATION_R22_3.json](VALIDATION_R22_3.json)
records the current validation scope. [R22_FIXED.md](R22_FIXED.md) identifies
which observed limitations remain. Earlier r21 hardware/runtime limitations
remain documented in [ALCATEL_RUNTIME_R21.md](ALCATEL_RUNTIME_R21.md).

## 7. Reboot without selecting an image

From the rebuilt source checkout, with the board in its supported download
mode, use exactly:

```sh
./flash alcatel-pixi7 --reboot
./flash j36-ultra --reboot
```

These are normal reboot requests with no partition write. The board-specific
transport still needs its programmer/feed input; an image package is not
required. If applying sources over a checkout that already has a host tool,
run `make tools` first. [REBOOT_ONLY_R22_3.md](REBOOT_ONLY_R22_3.md) explains the
transport prerequisites and dry-run behavior.

For the new Alcatel touch mapping, rebuild and install both the kernel/DT and
apps from this release. Old v1/v2 calibration is intentionally invalidated.
After calibration, see [R22_FIXED.md](R22_FIXED.md) for the short graphics,
Wi-Fi, modem and audio checks. Do not reuse the previous undersized RMTFS DT.
