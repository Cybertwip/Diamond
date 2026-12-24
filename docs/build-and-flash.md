# Build and flash Diamond

Choose the exact board. Back up your data, charge to at least 50% and use a USB data cable. Keep power and USB connected until verification finishes. Stop on any mismatch.

| Device | Build from the project root | Install through |
| --- | --- | --- |
| Alcatel Pixi 7 / 9006W | `make alcatel-pixi7 -j16` | [Qualcomm EDL](#pixi-7-edl-cable) |
| J36 Ultra | `make j36-ultra -j16` | [MediaTek BROM](#pixi-7-and-j36-ultra) |
| Joinet J13 | `make joinet-j13 -j16` builds [mainline](../device/joinet-j13/KERNEL_PORT.md#mainline-kernel) and the recovery package | [Stock recovery](#joinet-j13) · recovery package only |

For Vizio M260VA / M260VA-MX NOR service, run `make tools` and follow
the [Mega 2560 and VGA guide](vizio/m260va/README.md) before connecting the TV.

Build firmware on Linux or on macOS with Multipass. Alternatively, download matching [nightly artifacts](nightly-firmware.md) for your board and architecture.

Board targets publish firmware to `build/package/arm/<board>/` without building,
reading or replacing `build/package/arm/apps.img`. Run `make apps -j16` separately
to publish that image without rebuilding any board.

Multipass reuses `~/diamond-work/workspaces/<architecture>/<target>/` for each
build. Builds for the same target and architecture wait for the same lock.
Each build uploads its own source archive with `multipass transfer`. The VM
verifies its SHA-256 checksum before unpacking it and removes the archive
after extraction. Extracted sources and exports are cleared on exit.
Set `DIAMOND_KEEP_VM_RUN=1` to keep them for inspection until the next build
in that directory. Board outputs, compiler caches and the shared apps bundle
live separately. Android reuses one native build tree and clears incompatible
output when the source or compiler recipe changes.

The Joinet J13 recovery boot discovers a versioned ARM32 apps image on internal
storage. J36 also discovers a compatible apps volume independently. The Pixi
requires `WITH_APPS=1` to mount apps. On the Pixi and J13, this option builds
and pins a matching apps image. Building apps later leaves that binding unchanged.
The experimental Pixi build with `ARCHITECTURE=64`
uses `build/package/arm64/alcatel-pixi7/` and `build/package/arm64/apps.img`.
The flasher accepts ARM32 packages only. Run `make apps -j16` and `make tools`
to flash apps independently. Keep the apps checksum or signed index beside
the shared image. A board directory is unnecessary for `./flash <board> apps`.
Use a current apps-enabled boot image on the device.

## Host tools

Run `make tools`, then open `build/package/tools/Diamond Flash.app` in Finder
on macOS or run `./flash gui` on any supported host. The app uses Python 3.10+
and PySide6 (`python3 -m pip install PySide6`). Use the board selector,
or open a specific board directly with a command such as `./flash joinet-j13 gui`.
Use `./flash --help` for terminal commands.

For Pixi 7, J36 Ultra and Joinet J13, choose a component and click **Check offline**
to validate local files. Leave the paths empty for the local build. Use **Flash**
and review the destination, warnings and SHA-256 before confirming. Verification
is selected by default in the window. **Cancel wait** is available while the
tool is waiting for a download device. Keep power and USB connected during writes.
J13 also offers recovery inspection and backup. Vizio has a separate set of
Mega upload, VGA and NOR controls in the same window. **Show log** expands
the live output. The CLI works without PySide6.

For standalone packages, choose a platform.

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

### Optional flash verification

The `diamond`, `apps` and `splash` commands check the local image and device
before writing. By default they finish without reading the installed image back.
Add `--verify` to check the complete result, including any skipped blocks.
For example, `./flash j36-ultra diamond --verify --reboot` requests a reboot
only after verification succeeds. On Pixi 7, `--device-digest` also enables
verification for `diamond` and `apps`, using the programmer's SHA-256 when
available and falling back to readback. On J36, `--no-pre-read` forces a full
write. The tool still looks up any saved block hashes so it can invalidate them
before writing.

## Pixi 7 and J36 Ultra

J36 uses LK for the splash. **A shared image larger than 1,200 MiB overwrites
stock CACHE and USERDATA without a backup or migration.** Use the updated
Diamond boot and LK before starting the device. The expanded layout uses
1,712 MiB from the 80 MiB offset of the 2 GB eMMC after checking its live
capacity and partition map. The partition table stays in place. In this layout
private settings use temporary memory and reset on reboot. Internal swap is
disabled. Use the validated shared package for this write. The raw `--image`
override is unavailable for the expanded layout.
The embedded dashboard can run from boot alone. For incremental updates after the initial installation,
see [Diamond updates](updates.md).

1. Set `board` once and check the package offline. Skip both `apps` commands
   below for a board-only installation.

   ```sh
   board=alcatel-pixi7   # or j36-ultra
   ./flash "$board" apps --dry-run
   ./flash "$board" diamond --dry-run
   ```

2. Start each command below separately. When prompted, connect the powered-off device in its download mode. Wait for each command to finish before continuing.

   - **Pixi 7** — Use the [EDL cable](#pixi-7-edl-cable). If Diamond's early boot handler is already installed, holding both volume buttons can also enter EDL.
   - **J36 Ultra** — Leave the battery connected, hold **Power + L1** and plug the data cable into **OTG**.

   ```sh
   ./flash "$board" apps
   ./flash "$board" diamond --reboot
   ```

The splash is optional. Run `./flash "$board" splash` before the final reboot.
On **J36 Ultra**, `./flash j36-ultra lk` and `./flash j36-ultra splash` both
install the LK bootloader in UBOOT. The flasher verifies the live partition
map and saves the full original slot before writing. On older J36 boards
with PMT 1.1 it compares the primary and mirror entries. A dry run checks
the package only. Use one board with stable power and the battery connected.
If a connection drops, re-enter download mode and repeat the failed command.
Add `--verify` to check the installed image after the retry.

## Pixi 7 EDL cable

Some Pixi 7 tablets only enter Qualcomm **9008** with a switched cable. Use a purpose-built EDL cable or the switch shown here.

![Pixi 7 USB wiring with a normally open push button between D+ and ground](images/pixi7-edl-wiring.svg)

See the [cable photo](images/pixi7-edl-cable.jpeg) for the physical layout.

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
3. Run one command at a time. If a versioned ARM32 apps image is already installed,
   update just the boot file with `./flash joinet-j13 diamond`. Apps and splash are optional.

   ```sh
   ./flash joinet-j13 apps
   ./flash joinet-j13 splash
   ./flash joinet-j13 diamond
   ```

4. Wait for the final install to complete before selecting **Reboot system now**. If space is tight the updater installs stock boot first, then Diamond. With `--verify`, it checks the staged file and checks the installed file again after remounting read-only.

To roll back, return with **Volume Down**, run `adb root`, then `./flash joinet-j13 diamond --stock`. To restore the original picture, use `./flash joinet-j13 splash --stock`.

**Keep the whole recovery volume intact.** Boot and splash are files on a shared FAT filesystem. Writing `boot.img` directly over `actb` destroys other files the tablet needs.

## Build options

<details>
<summary>Dependencies, cache and custom images</summary>

Use Go 1.23+, Python 3, `pkg-config` and libusb development files for the host tools. See the [Linux build helper](../device/common/build.py). Preserve any custom `J36_UPDATE_KEY` and `J36_ARM_SYSROOT`.

The default macOS worker is `diamond`. Set `DIAMOND_VM` for another instance and `DIAMOND_JOBS` to limit jobs. New workers use up to 12 CPUs. Reuse the VM to retain Debian, Wine, GPU and Android build caches. Set a new `DIAMOND_RUNTIME_REFRESH` label to refresh Debian packages, then keep that label for subsequent builds.

For Pixi 7 and J36, `--image FILE` selects one image and `--package DIR` selects a release. Check the SHA-256 independently when overriding an image. [Sealed Pixi apps](../device/alcatel-9006w/APPS-VERITY.md) must match the boot image on initial installation. Both boards can reuse saved block hashes for incremental writes. Changing the image invalidates the old list. Only verified writes save new hashes, so the next update after an unverified write may need to rewrite the whole image. See [Diamond updates](updates.md) for signed updates.

</details>

### Experimental Pixi 7 ARM64 build

**Build and inspect only.** The Pixi bootloader's AArch64 handoff remains unverified. Use `make alcatel-pixi7 ARCHITECTURE=64 -j12` or `make alcatel-kernel ARCHITECTURE=64 -j12`. Output goes under `build/package/arm64/alcatel-pixi7/` and `build/reports/arm64/alcatel-pixi7/`.

The Linux worker needs ARMhf and AArch64 cross compilers, an ARM64 libc sysroot and `squashfs-tools`. It builds a native kernel, Box64, Box32 and optional Wine WoW64 (`DIAMOND_WIN32=0` omits Wine). The ARMhf dashboard, services and Android runtime use AArch32 compatibility. See [Linux boot requirements](https://docs.kernel.org/arch/arm64/booting.html).

### Build only the x86 emulator

Use `make x86-runtime ARCHITECTURE=64 -j12` for Box64 with experimental Box32 or `ARCHITECTURE=32` for Box86. This local target requires Python 3, CMake, Make, rsync and the matching GNU cross compiler with its Linux sysroot. See [runtime layouts](../apps/VENDORED-X86.md).
