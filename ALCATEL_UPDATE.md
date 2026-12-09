# r15 Alcatel-only update: four stages

This update targets the **Alcatel OneTouch Pixi 7 4G, model 9006W, MSM8916**.
The user confirmed that r14 still has a black screen and no tablet USB. J36 is
working; it does not need rebuilding or reflashing for this update.

r15 adds the missing panel power/bias sequence established from the actual
captured stock kernel. The normal build still compiles the upstream kernel,
drivers and device tree through the shared J36 host/VM pipeline. The known
working BusyBox is retained. This source correction has compiled and passed
driver tests; physical boot and the cause of missing USB remain unconfirmed.
See [VALIDATION.md](VALIDATION.md) for the measured evidence and limits.

## 1. Extract the cumulative ZIP and reuse the existing capture

Run in Mac Terminal:

```sh
mkdir -p "$HOME/Projects/diamond-r15"
unzip -q "$HOME/Downloads/Diamond_Dual_Board_r15.zip" -d "$HOME/Projects/diamond-r15"
cd "$HOME/Projects/diamond-r15/Diamond"
export ALCATEL_INPUT_DIR="$HOME/Projects/Diamond/firmware/alcatel-9006w"
```

Use the existing capture path from your earlier checkout. If you moved that
checkout, adjust only the exported path. Keep `capture.json`, both referenced
GPT dumps and the original `stock-boot.img` together. There is no need to
recapture the tablet or apply any earlier ZIP.

## 2. Build Alcatel

```sh
make alcatel-pixi7 ARCHITECTURE=32 -j16
```

This prepares the native host tools and matching BusyBox and starts Multipass
when required. It publishes the matching pair at:

- `build/package/arm/alcatel-pixi7/boot.img`
- `build/package/arm/alcatel-pixi7/mixos-apps.img`

The same directory includes `prog_firehose.mbn`, `firmware-version.txt`,
`release.json` and `SHA256SUMS`. Reports are separate under
`build/reports/arm/alcatel-pixi7/`. Its `diamond-build.json` must say `r15`.

The existing moving `linux-6.12.y` source selector is retained. `make
kernel-refresh` remains an optional deliberate source refresh; it is not
required to apply this board-driver change. There is no replacement prebuilt
kernel in the source ZIP. Keep the existing Mac/VM setup; the longer
[shared build guide](BUILD_BOTH.md) covers a fresh setup.

## 3. Enter EDL and write apps

With a black screen and no tablet USB console, use the hardware EDL route that
previously worked. A running Diamond shell is required for `mixos-target edl`.
Confirm that the Alcatel appears as Qualcomm `05c6:9008`, then write apps:

```sh
./flash list alcatel-pixi7
./flash alcatel-pixi7 apps --yes
```

Wait for successful readback verification before proceeding. This writes the
Alcatel system/apps partition. The original captured inputs are retained.
The write command waits indefinitely for a connection; Ctrl+C cancels waiting.

## 4. Write the matching Diamond boot image and request normal boot

```sh
./flash alcatel-pixi7 diamond --yes --reboot
```

`diamond` selects the newly built `boot.img`. The explicit reboot request comes
after readback verification. Omit `--reboot` if you prefer manual power-on.
Install this newly built pair together: boot pins the apps UUID, release and
manifest. Flash success establishes a verified write, not a successful OS boot.

## If r15 still has a black screen and no tablet USB

Do not replace the original stock capture with the installed Diamond image.
Re-enter a **fresh hardware EDL session**, then run from this same checkout and
Terminal session:

```sh
./flash list alcatel-pixi7
python3 device/alcatel-9006w/collect-boot-evidence.py
```

The command reads both GPT copies, validates their CRCs, geometry and hashes
against the existing capture, then reads only the named `aboot` and `boot`
partitions. It uses the bundled programmer, stays on the selected USB identity
and does not write storage or request a reboot. It names the installed image
`boot-current.img`, never `stock-boot.img`.

On success it prints a unique path under:

```text
build/diagnostics/alcatel-pixi7/<timestamp-random>/evidence.zip
```

Attach that one evidence ZIP with the result of the r15 boot test. This provides
the actual installed image and OEM bootloader for the next investigation.
If collection fails, paste its error; partial data and earlier captures are
preserved. It requires fresh EDL for each attempt. If more than one EDL device
is connected, disconnect the others or pass `--device` with the current exact
ID. `--input-dir PATH` can select the existing capture explicitly in a new
Terminal where `ALCATEL_INPUT_DIR` is unset.
