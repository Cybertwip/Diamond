# Retrieve the original Alcatel 9006W startup screen

**r22 Fixed status:** the original was supplied in `evidence(9).zip` and its
format has been verified. You do not need to capture it again to install this
release's Microsoft splash. Follow [QUICK_START_R22.md](QUICK_START_R22.md).
The instructions below remain available for future read-only diagnostics.

The previously supplied `evidence(8).zip` identifies a partition named exactly
`splash`, with 16,384 sectors of 512 bytes: **8,388,608 bytes (8 MiB)**. The
captured OEM bootloader contains `SPLASH!!` and messages for reading and
validating the splash header. The evidence ZIP did not include this partition's
contents. The measured evidence and hashes are recorded in
`device/alcatel-9006w/mainline/splash-evidence-r22.json`.

The stock startup screen belongs to the early bootloader display path. An
operating-system boot animation starts later. Reading the actual `splash`
partition lets us establish the original header, pixel format and any additional
images before making a replacement. The new Microsoft PNG is artwork, not a
flashable Alcatel partition image.

## Using the small capture update with your existing r21 project

Open Terminal in the **existing Diamond project directory**, where your working
host flash tool and original capture are already configured. Apply the small
update there:

```sh
ditto -x -k "$HOME/Downloads/Diamond_Splash_Capture_r22.zip" .
```

The complete r22 source archive already includes this update; do not apply the
small update a second time when using that archive.

## Read the partition

1. Keep your existing original capture folder and `ALCATEL_INPUT_DIR` setting.
   If no setting exists, the collector defaults to
   `firmware/alcatel-9006w` under the current project.
2. Put the tablet into a fresh **Qualcomm 9008 / EDL** session using the method
   that already works on it, and connect it to the Mac. r22 Fixed adds the
   native-key listener and supported OEM reset fallback; its physical mode
   entry still needs validation on this tablet's secure firmware.
3. Run:

```sh
python3 device/alcatel-9006w/collect-boot-evidence.py --include-splash
```

Use your original baseline explicitly if it lives elsewhere:

```sh
python3 device/alcatel-9006w/collect-boot-evidence.py \
  --input-dir "$ALCATEL_INPUT_DIR" \
  --include-splash
```

The explicit form requires `ALCATEL_INPUT_DIR` to be set to your real original
capture directory. It must contain its matching `capture.json`, GPT backups
and `stock-boot.img`. Do not create a replacement baseline from the currently
modified boot partition.

With one EDL interface, selection is automatic. With multiple interfaces,
list them first:

```sh
./flash list alcatel-pixi7
```

Add `--device` followed by the exact Alcatel ID printed by that command to
the collector command above. The collector's ambiguous-device error does
not itself list the IDs.

The capture uses the existing host binary, so this update alone needs no
kernel or application rebuild.

## What to send back

The command prints the actual output directory under
`build/diagnostics/alcatel-pixi7/`. Attach its completed **`evidence.zip`**.
With this option it contains `splash.bin` and a manifest recording the original
bytes' size and SHA-256, alongside the existing GPT/bootloader/boot evidence.

The collector reads partition bounds from both validated GPTs and checks them
against your existing baseline. It uses no hardcoded sector address. It does
not erase, program or reboot the tablet. A failed or incomplete read does not
produce a ZIP presented as complete. The optional splash read is capped at
16 MiB, which covers the observed 8 MiB partition.

## Verification of this update

The collector's 30 host tests and 18 existing optional-log tests passed with
simulated transport and real GPT parsing. No physical device was connected
or accessed during preparation. The original capture utility's tests are
distinct from the replacement format/build validation in `VALIDATION_R22.json`.
