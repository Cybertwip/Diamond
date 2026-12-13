# Build and flash Diamond

Choose the exact board. Back up your data, charge to at least 50% and use a USB data cable. Keep power and USB connected until verification finishes. Stop on any mismatch.

| Device | Build from the project root | Install through |
| --- | --- | --- |
| Alcatel Pixi 7 / 9006W | `make alcatel-pixi7 -j16` | [Qualcomm EDL](#pixi-7-edl-cable) |
| J36 Ultra | `make j36-ultra -j16` | [MediaTek BROM](#pixi-7-and-j36-ultra) |
| Joinet J13 | `make joinet-j13 -j16` after [stock capture](../device/joinet-j13/KERNEL_PORT.md#build-from-the-tablet) | [Stock recovery](#joinet-j13) · experimental |

Build firmware on Linux or on macOS with Multipass. Alternatively, download matching [nightly artifacts](nightly-firmware.md) for your board and architecture.

Board files live in `build/package/arm/<board>/`. All three ARM32 builds share
`build/package/arm/apps.img`. The experimental Pixi build with `ARCHITECTURE=64`
uses `build/package/arm64/alcatel-pixi7/` and `build/package/arm64/apps.img`.
The flasher accepts ARM32 packages only. If a new apps build changes the digest,
rebuild the other boards before flashing them to refresh their boot images and manifests.

## Host tools

Run `make tools` for the project launcher `./flash`. For standalone packages, choose a platform.

```sh
make tools PLATFORM=macos
make tools PLATFORM=windows
make tools PLATFORM=linux
```

Outputs go to `build/package/tools/<platform>/`. Keep the support folder next to `flash` or `flash.exe`.
Use Go, Python 3, a C compiler and pkg-config. Native builds require libusb development files.
Build macOS tools on a Mac with the Apple SDK. Cross builds target x86-64 and require
`x86_64-w64-mingw32-gcc` for Windows or `x86_64-linux-gnu-gcc` for Linux.
The cross builder downloads a hash-pinned libusb source archive and bundles the Windows DLL.
Linux requires the libusb runtime. J13 recovery writes also need ADB and the local stock backup.
On Windows install pyserial for `diamond-debug.py`.

## Pixi 7 and J36 Ultra

J36 uses LK for the splash. Its 2 GB eMMC has a 1,200 MiB ANDROID slot.
If the apps dry run reports that the shared image exceeds this slot, skip the apps write.
The embedded dashboard can run from boot alone. For a signed J36 update using an image that fits,
use `bash build-device.sh j36-ultra --mali` with the signing key.

1. Set `board` once and check the package offline.

   ```sh
   board=alcatel-pixi7   # or j36-ultra
   ./flash "$board" apps --dry-run
   ./flash "$board" diamond --dry-run
   ```

2. Start each command below separately. When prompted, connect the powered-off device in its download mode. Verify each write before continuing.

   - **Pixi 7** — Use the [EDL cable](#pixi-7-edl-cable). If Diamond's early boot handler is already installed, holding both volume buttons can also enter EDL.
   - **J36 Ultra** — Leave the battery connected, hold **Power + L1** and plug the data cable into **OTG**.

   ```sh
   ./flash "$board" apps
   ./flash "$board" diamond --reboot
   ```

The splash is optional. Run `./flash "$board" splash` before the final reboot. On J36 this updates LK. If a connection drops, re-enter download mode and repeat the failed command. Wait for verification.

## Pixi 7 EDL cable

Some Pixi 7 tablets only enter Qualcomm **9008** with a switched cable. Use a purpose-built EDL cable or the switch shown here.

![Pixi 7 Micro-B to USB-A data cable with a normally open push button between D+ and ground](images/pixi7-edl-cable.jpeg)

1. Power off the Pixi 7. Hold the cable button while connecting USB.
2. Release the button so USB data can flow. Keep the cable connected.
3. The waiting flash command should detect **9008**. To check detection separately, run `./flash list alcatel-pixi7`.

**Wiring** — With both ends unplugged, add a normally open momentary switch between **D+** and **GND**. Leave the four USB wires connected through the cable. Verify the [Micro-B pins](https://www.analog.com/media/en/technical-documentation/data-sheets/max14585evkit.pdf#page=5) with a meter. D+ is pin 3 and ground is pin 5. Wire colors vary. **Never connect the switch to +5 V (VBUS, pin 1).** Insulate the joints and check that the switch opens when released.

## Joinet J13

Use a **normal data cable**. Dashboard boot, landscape rotation and custom splash display work on the tested J13. Apps and stock restore still need hardware tests.

| Mode | From power off | Purpose |
| --- | --- | --- |
| Stock recovery | Hold **Volume Down** while connecting USB, or press **Power + Volume Down** | Backup, install and restore |
| Actions ADFU | Hold **Volume Up** while connecting USB, or press **Power + Volume Up** | USB identification with `./flash joinet-j13 adfu info` |

1. Check the package with `./flash joinet-j13 verify`. From Android, `adb reboot recovery` also enters stock recovery. Wait for `adb devices` to show **recovery**.
2. Run `adb root`, wait for USB to reconnect, then run `./flash joinet-j13 recovery`. Save the [factory backup](../device/joinet-j13/KERNEL_PORT.md#stock-recovery) once before installing.
3. Run one command at a time. Skip apps for a dashboard-only build. Splash is optional.

   ```sh
   ./flash joinet-j13 apps
   ./flash joinet-j13 splash
   ./flash joinet-j13 diamond
   ```

4. Wait for **Verified actb/boot.img after remount**. If space is tight the updater installs stock boot first, then Diamond. Select **Reboot system now** after the final verification.

To roll back, return with **Volume Down**, run `adb root`, then `./flash joinet-j13 diamond --stock`. To restore the original picture, use `./flash joinet-j13 splash --stock`.

**Keep the whole recovery volume intact.** Boot and splash are files on a shared FAT filesystem. Writing `boot.img` directly over `actb` destroys other files the tablet needs.

## Build options

<details>
<summary>Dependencies, cache and custom images</summary>

Use Go 1.23+, Python 3, `pkg-config` and libusb development files for the host tools. See the [Linux build helper](../device/common/build.py). Preserve any custom `J36_UPDATE_KEY` and `J36_ARM_SYSROOT`.

The default macOS worker is `diamond`. Set `DIAMOND_VM` for another instance and `DIAMOND_JOBS` to limit jobs. New workers use up to 12 CPUs. Reuse the VM to retain Debian, Wine, GPU and Android build caches. Set a new `DIAMOND_RUNTIME_REFRESH` label to refresh Debian packages, then keep that label for subsequent builds.

For Pixi 7 and J36, `--image FILE` selects one image and `--package DIR` selects a release. Check the SHA-256 independently when overriding an image. [Sealed Pixi apps](../device/alcatel-9006w/APPS-VERITY.md) must match the boot image. Both boards verify full images after incremental writes. See [Component OTA](../device/common/COMPONENT-OTA.md) for signed updates.

</details>

### Experimental Pixi 7 ARM64 build

**Build and inspect only.** The Pixi bootloader's AArch64 handoff remains unverified. Use `make alcatel-pixi7 ARCHITECTURE=64 -j12` or `make alcatel-kernel ARCHITECTURE=64 -j12`. Output goes under `build/package/arm64/alcatel-pixi7/` and `build/reports/arm64/alcatel-pixi7/`.

The Linux worker needs ARMhf and AArch64 cross compilers, an ARM64 libc sysroot and `squashfs-tools`. It builds a native kernel, Box64, Box32 and optional Wine WoW64 (`DIAMOND_WIN32=0` omits Wine). The ARMhf dashboard, services and Android runtime use AArch32 compatibility. See [Linux boot requirements](https://docs.kernel.org/arch/arm64/booting.html).

### Build only the x86 emulator

Use `make x86-runtime ARCHITECTURE=64 -j12` for Box64 with experimental Box32 or `ARCHITECTURE=32` for Box86. This local target requires Python 3, CMake, Make, rsync and the matching GNU cross compiler with its Linux sysroot. See [runtime layouts](../apps/VENDORED-X86.md).
