# r16 Alcatel update: four stages

For the **Alcatel OneTouch Pixi 7 4G, model 9006W, Qualcomm MSM8916**.
The user confirmed r15 still has a black screen and no tablet USB. The uploaded
capture contains the real r15 panel changes and the expected BusyBox runtime;
it does not reveal where execution stopped. J36 is working and needs no update.

r16 preserves the stock kernel's shallow CPU-idle policy with the mainline
`cpuidle.off=1` option. The old `lpm_levels.sleep_disabled=1` was carried into
mainline but has no handler there. This is a verified compatibility correction,
not proof that CPU idle caused the failed boot. The shared source-kernel build,
drivers, device tree, panel changes and BusyBox remain in use.

**Run stage 2 before replacing the installed r15 images.** The optional log
reader is matched to the exact kernel in the uploaded capture. It may recover
startup messages from retained RAM without another image write. A different
kernel automatically skips that RAM read. Details and limits are in
[VALIDATION.md](VALIDATION.md).

## 1. Extract the one cumulative ZIP and select the existing capture

Run in Mac Terminal:

```sh
mkdir -p "$HOME/Projects/diamond-r16"
unzip -q "$HOME/Downloads/Diamond_Dual_Board_r16.zip" -d "$HOME/Projects/diamond-r16"
cd "$HOME/Projects/diamond-r16/Diamond"
export ALCATEL_INPUT_DIR="$HOME/Projects/Diamond/firmware/alcatel-9006w"
```

Keep the original `capture.json`, its two GPT dumps and `stock-boot.img`
together. Adjust the exported path only if that earlier checkout moved. No
earlier source ZIP needs applying. A new extraction preserves the older source
and its build products.

## 2. Try the read-only kernel-log capture before flashing

Build the updated native host tool:

```sh
make tools
```

Enter a **fresh hardware EDL session** using the method that already worked on
this tablet. If practical, enter EDL immediately after the failed r15 boot;
power loss or EDL initialization may clear the RAM that would contain a log.
Then run:

```sh
./flash list alcatel-pixi7
python3 device/alcatel-9006w/collect-boot-evidence.py --kernel-log
```

The helper reads and validates both GPT copies, the OEM `aboot` and current
`boot` partition. It verifies the installed kernel hash before trying a fixed,
bounded printk snapshot through the unchanged OEM programmer. A code
fingerprint and log layout must match before the larger log arrays are read.
It does not write storage, change boot firmware, or request a reset.

On success it prints the path to **one** archive:

```text
build/diagnostics/alcatel-pixi7/<timestamp-random>/evidence.zip
```

Attach that file even when it says the retained log is unavailable. Unsupported,
cleared, incomplete or inconsistent RAM is recorded in `kernel-log-result.json`;
the completed storage evidence is still included. Valid finalized records also
produce `kernel-log.txt`. Empty or unavailable logs do not prove Linux never
ran, and retained data cannot independently identify which boot attempt created
it. The optional RAM reader is bounded to five minutes; Ctrl+C interrupts it.
If the overall storage collection fails, paste the error; partial evidence is
preserved.

This stage can be run on its own before deciding whether to test r16. If
multiple EDL devices are connected, disconnect the others or supply the exact
current `--device usb:BUS:ADDR:IFACE`. Use `--input-dir PATH` instead of the
environment variable if preferred. Each new collection requires fresh EDL.

## 3. Build the Alcatel idle-policy correction

```sh
make alcatel-pixi7 ARCHITECTURE=32 -j16
```

The normal target builds host tools, prepares/validates BusyBox, starts the
existing Multipass service/VM when needed, and uses the shared upstream kernel
pipeline. No stock kernel is substituted. `make kernel-refresh` remains an
optional deliberate source refresh; it is not required for this correction.

The matching outputs are:

- `build/package/arm/alcatel-pixi7/boot.img`
- `build/package/arm/alcatel-pixi7/mixos-apps.img`

The directory also contains the programmer, `firmware-version.txt`,
`release.json` and `SHA256SUMS`. Reports stay under
`build/reports/arm/alcatel-pixi7/`. Check the revision and effective command line:

```sh
python3 - <<'PY'
import json
from pathlib import Path
r = Path('build/reports/arm/alcatel-pixi7')
print('Revision:', json.loads((r / 'diamond-build.json').read_text())['revision'])
print('Command line:', json.loads((r / 'boot.img.json').read_text())['cmdline'])
PY
```

For the supplied capture and the default command line, expect `r16` and exactly
one `cpuidle.off=1`. A complete explicit `--cmdline` override is honored as-is;
it bypasses stock-command-line adaptation. Keep the default for this test.

## 4. Write the new pair and request normal boot

Use a fresh EDL session, then run:

```sh
./flash alcatel-pixi7 apps --yes
./flash alcatel-pixi7 diamond --yes --reboot
```

Run the second command only after the first reports successful verification.
The commands wait indefinitely for the matching download connection; Ctrl+C
cancels waiting. `diamond` selects the newly built `boot.img`. The explicit
reboot happens after its write/readback verification. Omit `--reboot` for manual
power-on. Install the pair together because boot pins the apps UUID and release.

A verified flash is not a boot test. Report whether this Alcatel now shows the
Diamond UI or exposes a tablet USB interface. If it still fails, the same
evidence command collects its new installed image. If the rebuilt kernel hash
differs from the current fixed log profile, RAM reads are skipped until that
exact build has been independently profiled; ordinary storage capture still
works. Keep the original stock capture unchanged.
