# Nightly firmware

Run **Actions → Nightly firmware → Run workflow** or use the daily run at 08:37 UTC.
The workflow runs on public repositories and keeps release inputs for one day.
Choose a board and its matching apps artifact from the **same run**. Each apps job
builds one filesystem. Board jobs check its source key, architecture and hashes
and fail if their import differs.

| Artifact | Destination | Main files |
| --- | --- | --- |
| `boot-j36-ultra-arm32` | `build/package/arm/j36-ultra/` | `boot.img`, `diamond-lk.img`, `MVIIFlash.bin` |
| `boot-alcatel-pixi7-arm32` | `build/package/arm/alcatel-pixi7/` | `boot.img`, `splash.img`, `prog_firehose.mbn` |
| `boot-alcatel-pixi7-arm64` | `build/package/arm64/alcatel-pixi7/` | Experimental Pixi boot, splash and programmer |
| `boot-joinet-j13-arm32` | `build/package/arm/joinet-j13/` | `boot.img`, `splash.img`, `stock-boot.img` |
| `joinet-j13-mainline-arm32` | `build/package/arm/joinet-j13-mainline/` | Development only, `zImage`, DTB and boot container |
| `apps-arm32` | `build/package/arm/` | `apps.img` |
| `apps-arm64` | `build/package/arm64/` | `apps.img` |
| `tools-linux` | `build/package/tools/linux/` | `flash`, `diamond-debug`, board support |
| `tools-macos` | `build/package/tools/macos/` | `Diamond Flash.app`, `flash`, `diamond-debug`, board support |
| `tools-windows` | `build/package/tools/windows/` | `flash.exe`, libusb DLL, `diamond-debug.py`, board support |
| `stream-linux` | `build/package/stream/linux/` | `diamond-stream`, desktop entry and icons |
| `stream-macos` | `build/package/stream/macos/` | Universal `Diamond Stream.app` for Intel and Apple Silicon |
| `stream-windows` | `build/package/stream/windows/` | `diamond-stream.exe` with embedded icons |

Use [Diamond Stream](../tools/stream/README.md) for a J36 Ultra preview over
USB Debug or a paired Wi-Fi connection. The TV connects to the computer.
Monthly releases include `diamond-stream-<platform>.zip` in the signed checksum list.
After extracting a nightly artifact on Linux or macOS, restore execute
permission on `diamond-stream` if necessary. The monthly ZIPs preserve it.

Extract the entire board folder including its release manifest and checksums.
For apps, keep `apps.img` and its `apps.img.sha256`, `SHA256SUMS` or signed
`update/full/apps.ctw` index. A standalone apps flash works without the board
folder. Keep the
tools folder together, including `support/`. Run `flash gui` with Python 3.10+
and PySide6 for the graphical board selector. On Linux or macOS, run `chmod +x flash diamond-debug`
in the extracted tools directory if needed. Install libusb on the host.
From the project root, for example, run
`build/package/tools/linux/flash alcatel-pixi7 diamond --dry-run`.
See [Build and flash](build-and-flash.md) for device-specific instructions.

ARM64 is a build-only Pixi profile. The USB flasher accepts ARM32 releases.
The J36 board package includes BOOTIMG and LK. Flash them separately with
`diamond` and `lk`. Before installing expanded apps, read the
[J36 installation steps](build-and-flash.md#j36-ultra). This layout can
overwrite stock CACHE and USERDATA.

## Optional signed updates

See [Diamond updates](updates.md) for the monthly release cutoff and administrator publication steps.

The nine artifact names stay the same. For signed runs, the two apps artifacts
contain `update/<component>/component.ctw` with independent blocks for each
app and shared runtime, plus `update/full/apps.ctw` and the full replacement blocks.
Each of the four board artifacts also includes its own `update.ctw`. The
J13 stock boot image stays in the J13 artifact. Keep it for recovery.

Configure the Actions secret `DIAMOND_UPDATE_KEY` with the Ed25519 private PEM
matching [the embedded public key](../device/j36-ultra/resources/update-public.pem).
Restrict changes to the default branch and workflows to trusted maintainers.
Only default-branch runs in the original repository use the signing steps.
Each step writes its key to a private temporary file outside the artifact,
signs the completed image and removes the file. A missing secret, a fork or
another branch produces raw artifacts. A configured key that fails verification
stops publication of that artifact.

Apps and boot carry independent increasing versions. The workflow checks each
signed target and version against its build receipt. For a tablet with the
local updater installed, use `./flash j36-ultra --ota books` with the
appropriate board name. For manual updates, copy the selected folders
and [required runtimes](updates.md#app-dependencies-and-installed-versions)
to the same paths on the SD card or USB drive. For a complete replacement
copy the contents of `update/full/` to an empty `update/` instead. Add the
matching board's `update.ctw` there only when updating boot. For a J13 boot
update, include its `stock-boot.img` in that same directory. The updater checks
SD first and tries USB if there is no eligible SD update. It skips installed
versions and refuses downgrades.

To transfer only changed app blocks, save the previous installed release's
`apps.ctw` before extracting the new release. Run this example for ARM32 with
an empty output folder, then copy the resulting `update/` to the card or drive.

```sh
python3 device/common/split_ctw.py delta build/package/arm/update previous-apps.ctw staging/update
```

Use `arm64` for the corresponding ARM64 build. Keep the complete apps artifact
available for devices on other versions.

## Joinet J13 ARM32

**Joinet J13 ARM32 inputs** starts alongside the apps builds. It checks the
62 files in [stock-inputs.zip](../device/joinet-j13/kernel/stock-inputs.zip)
against the board's pinned hashes and verifies the ARM32 kernel inside the
stock boot image. The runner needs no separate download URL or J13 secret.

**Joinet J13 ARM32** starts when the input check and **Apps ARM32** succeed.
It verifies the finished package and checks that the shared apps image is
unchanged. ARM64 runs independently. Download `boot-joinet-j13-arm32` and
`apps-arm32` from the same run.

The same job uploads `joinet-j13-mainline-arm32` separately for seven days.
It contains the [source-built development kernel](../device/joinet-j13/KERNEL_PORT.md#mainline-kernel)
with RAM64, its device tree, boot container, configuration and build records.
Only the recovery package is eligible for installation.

The bundled `stock-inputs.zip` contains the stock boot image, kernel modules, board resources
and PowerVR files. Keep the tablet's [recovery backup](../device/joinet-j13/KERNEL_PORT.md#stock-recovery)
local for flashing and rollback.
