# Nightly firmware

Run **Actions → Nightly firmware → Run workflow** or use the daily run at 08:37 UTC.
The workflow runs on public repositories and keeps successful artifacts for one day.
Choose a board and its matching apps artifact from the **same run**. Each apps job
builds one filesystem. Board jobs check its source key, architecture and hashes
and fail if their import differs.

| Artifact | Destination | Main files |
| --- | --- | --- |
| `boot-j36-ultra-arm32` | `build/package/arm/j36-ultra/` | `boot.img`, `diamond-lk.img`, `MVIIFlash.bin` |
| `boot-alcatel-pixi7-arm32` | `build/package/arm/alcatel-pixi7/` | `boot.img`, `splash.img`, `prog_firehose.mbn` |
| `boot-alcatel-pixi7-arm64` | `build/package/arm64/alcatel-pixi7/` | Experimental Pixi boot, splash and programmer |
| `boot-joinet-j13-arm32` | `build/package/arm/joinet-j13/` | `boot.img`, `splash.img` |
| `apps-arm32` | `build/package/arm/` | `apps.img` |
| `apps-arm64` | `build/package/arm64/` | `apps.img` |
| `tools-linux` | `build/package/tools/linux/` | `flash`, `diamond-debug`, J13 support |
| `tools-macos` | `build/package/tools/macos/` | `flash`, `diamond-debug`, J13 support |
| `tools-windows` | `build/package/tools/windows/` | `flash.exe`, libusb DLL, `diamond-debug.py`, J13 support |

Extract the entire board folder including its release manifest and checksums.
For apps, only `apps.img` is needed for flashing. The other files include its
checksums, build receipts, launcher and BusyBox build inputs for CI. Keep the
tools folder together. On Linux or macOS, run `chmod +x flash diamond-debug`
in the extracted tools directory if needed. Install libusb on the host.
From the project root, for example, run
`build/package/tools/linux/flash alcatel-pixi7 diamond --dry-run`.
See [Build and flash](build-and-flash.md) for device-specific instructions.

ARM64 is a build-only Pixi profile. The USB flasher accepts ARM32 releases.
The J36 uses LK for splash and the raw package has no signed update container.
The shared apps build leaves the J36 partition map untouched. If the image
exceeds the stock 1,200 MiB ANDROID slot, skip apps and use the embedded
dashboard. Boot and LK are independent of the size of that image.

## J13 runner inputs

The J13 needs its matching stock kernel, modules and PowerVR libraries.
Create the minimal archive from a [verified capture](../device/joinet-j13/KERNEL_PORT.md#build-from-the-tablet).

```sh
python3 device/joinet-j13/ci-inputs.py export build/j13-inputs.zip --stock firmware/joinet-j13/stock
```

Make this ZIP available to the runner over HTTPS only if redistribution of
the required files is permitted. Configure the repository secret or variable
`J13_STOCK_URL` with the download URL and the variable `J13_STOCK_SHA256`
with the printed digest. The runner checks the ZIP and every input against
the pinned hashes. The raw NAND backups and recovery image stay local.
The J13 job reports a missing configuration independently of the other boards.
