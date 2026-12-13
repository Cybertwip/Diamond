# Build and flash Diamond

Diamond supports firmware installation on the **J36 Ultra (MT6592)** and **Alcatel OneTouch Pixi 7 / 9006W (MSM8916)**. Verify the exact model before installation. The [Joinet J13 port](../device/joinet-j13/KERNEL_PORT.md) uses `make joinet-j13 -j16` with a matching local stock capture to build an ARMv7 boot image, apps filesystem and splash in `build/package/arm/joinet-j13`. Use `./flash joinet-j13 verify` to check the release and `./flash joinet-j13 adfu info` for the native USB inquiry. J13 installation requires a verified ADFU NAND loader.

## Build

Use macOS with Multipass, or Linux with the required [build tools](../device/common/build.py). The host flash tool needs Go 1.23+, Python 3, `pkg-config` and libusb development files. Keep your existing J36 update key (`J36_UPDATE_KEY`) and custom ARMhf sysroot (`J36_ARM_SYSROOT`) if you configured them.

On macOS, the builder uses the `diamond` Multipass VM by default. Set `DIAMOND_VM` to reuse an instance with a different name. The builder waits for the Multipass service and, before creating a VM, the Ubuntu 24.04 image catalog. After startup it waits for the guest to accept commands before transferring files. This can take several minutes on the first run.

Keep the same Multipass VM between builds. The first build fills the cache; later builds can reuse the Debian runtime packages, the Android base libraries, and a completed ART build when their inputs are unchanged. A new source-transfer ID does not reset these caches. Look for `Reusing Android base checkpoint`, `Reusing Android art checkpoint`, or `Reusing extracted Debian runtime packages` in the build output.

The worker uses up to its allocated CPUs. For example, `make alcatel-pixi7 -j12` uses 12 jobs on a 12-core VM. Use `DIAMOND_JOBS=6` to set a lower limit explicitly. New Multipass workers get up to 12 CPUs by default.

Matching Debian 13 (Trixie) package selections stay pinned in the worker cache. Rebuilds verify the archive hashes locally and reuse the staged Wine32 and GPU firmware files. Runtime dependency changes are independent of the Android compiler environment. To pick up Debian updates, including security fixes, choose a new refresh label such as `DIAMOND_RUNTIME_REFRESH=2026-12 make alcatel-pixi7 -j12` and keep that label for subsequent builds. Removing the VM also removes its local caches.

Run from the repository root:

```sh
make tools
make j36-ultra      # J36 Ultra
# or
make alcatel-pixi7  # Pixi 7 / 9006W
```

For the default ARM32 build, packages land in `build/package/arm/<board>/` and reports in `build/reports/arm/<board>/`. Use `boot.img` and `diamond-apps.img` from the same build. The flash tool also accepts earlier packages with their original filenames. Keep those packages intact so the filenames and checksums match the manifest.

### Experimental Pixi 7 ARM64 build

Run the following command from the repository root.

```sh
make alcatel-pixi7 ARCHITECTURE=64 -j12
```

The kernel-only command is `make alcatel-kernel ARCHITECTURE=64 -j12`.
Packages go to `build/package/arm64/alcatel-pixi7/` and reports go to
`build/reports/arm64/alcatel-pixi7/`. The Linux worker needs both ARMhf and
AArch64 cross compilers, the ARM64 libc development sysroot and `squashfs-tools`.
The Multipass worker installs these dependencies automatically.

This profile builds an uncompressed AArch64 Linux `Image`, the native
MSM8916 device tree and an apps image with Box64, Box32 and Wine WoW64.
The dashboard, recovery utilities, services and Android runtime stay ARMhf
and use the kernel's AArch32 compatibility support. Set `DIAMOND_WIN32=0`
to omit Wine. ARM32 remains the default for both boards.

**Build and inspect only.** The stock Pixi 7 boot path is ARM32. The ARM64
profile derives a separate load layout from the Linux Image header and
retains the captured QCDT selectors and partition bounds. The stock firmware's
ability to start Linux in AArch64 with working PSCI has yet to be verified.
See the [Linux AArch64 boot requirements](https://docs.kernel.org/arch/arm64/booting.html).
The flash tool accepts ARM32 releases. Keep the experimental outputs separate
from the installation steps below.

### Build only the x86 emulator

Run `make x86-runtime ARCHITECTURE=64 -j12` to cross-compile Box64 with
experimental Box32 support. This standalone target runs locally and requires
Python 3, CMake, Make, rsync and `aarch64-linux-gnu-gcc` with its Linux sysroot.
The result is `build/stage/diamond/x86-runtime/arm64/usr/bin/box64`.
Use `ARCHITECTURE=32` and `arm-linux-gnueabihf-gcc` for Box86.

See the [runtime choices and source revision](../apps/VENDORED-X86.md) for
the Linux and Windows guest layouts.

## Install

Back up your data first. Use a healthy battery charged to **at least 50%** and a reliable USB data cable. Do not disconnect or power off during writes or verification. Stop if the flasher reports a model, layout or verification mismatch. Never change offsets to force a match.

Set `board` to your exact target, then check both local images without writing anything or opening USB:

```sh
board=j36-ultra  # or: board=alcatel-pixi7
./flash "$board" apps --dry-run
./flash "$board" diamond --dry-run
```

To select an individual file on either board, pass `--image FILE`. Relative paths start in your current directory. For example, you can check three Pixi 7 files with these commands.

```sh
./flash alcatel-pixi7 apps --image path/to/apps.img --dry-run
./flash alcatel-pixi7 splash --image path/to/splash.img --dry-run
./flash alcatel-pixi7 diamond --image path/to/boot.img --dry-run
```

The tool still uses the loader and partition layout from `build/package/arm/<board>/` or `--package DIR`. [Sealed Pixi 7 apps](../device/alcatel-9006w/APPS-VERITY.md) must match that package's `boot.img`. For J36, the `splash` action takes an LK image (`diamond-lk.img`).

An explicit image can differ from the package checksum. Verify the displayed SHA-256 against your trusted source before writing. Omit `--dry-run` to write and add `--yes` to skip the confirmation prompt.

For `apps` and `diamond`, the flasher saves SHA-256 hashes of 1 MiB blocks
in available partition space after verifying the image. Later flashes read
the list once and program only changed ranges. The flasher still verifies
the complete updated image before publishing a new list. Interrupted updates
leave the previous list invalid. Missing or unusable lists cause a full write.
The tool preserves unknown tail data and the Pixi boot log reservation.
On J36, use `--no-pre-read` to force a full write. Splash updates use their existing
backup and leave the OEM layout unchanged.

If the correct device is already in download mode, `./flash list "$board"` shows compatible connections. A list result does not replace the flasher's model and partition checks.

Start each write command before connecting the powered-off J36 or entering Pixi EDL. Enter download mode as needed for each write:

- **J36 Ultra:** With the device powered off and its battery connected, hold **Power + L1** and connect the data cable to the **OTG** port. This is the owner's reported BROM sequence. If the board repeatedly resets before detection, recharge and retry rather than flashing an unstable device.
- **Pixi 7 / 9006W:** Use the installed Diamond **Volume Up + Volume Down** recovery gesture if the device reaches its early boot handler. Otherwise use the verified model-specific OEM service procedure for Qualcomm EDL.

Pixi 7 writes use ranges of up to 16 MiB. The programmer acknowledges each
range before the next begins. If the connection drops, the current image may
be incomplete. Restore reliable power and a fresh EDL connection, then repeat
the failed image from the beginning. Wait for verification to succeed before
moving on to the next image.

Install the apps image first. After successful verification, install Diamond and request a normal reboot:

```sh
./flash "$board" apps
./flash "$board" diamond --reboot
```

Keep the interactive confirmation enabled. If either write fails, stop and resolve the error before continuing. For signed, targeted updates on an existing installation, see [Component OTA](../device/common/COMPONENT-OTA.md).
