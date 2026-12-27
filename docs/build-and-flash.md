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

## Build outputs

`build/` has two independent directories. Keep temporary files, compiler caches, logs and test results in `build/stage/`. Board reports go in `build/stage/reports/<architecture>/<board>/`. Keep only finished releases in `build/package/`. You can clear the staging directory once all builds have stopped. The flash tools use the release directory directly.

| Build | Published files |
| --- | --- |
| `make j36-ultra WITH_APPS=1 -j16` | `build/package/arm/j36-ultra/`, `build/package/arm/apps.img` and, when signed, `build/package/arm/update/` |
| `make stream -j16` | `build/package/stream/<platform>/` |
| `make tools` | `build/package/tools/` |
| `make dram` | `build/package/ram64/j36-ultra/` |

By default, board targets publish firmware to `build/package/arm/<board>/` without building,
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
Raw flashing accepts ARM32 packages only. Run `make apps -j16` and `make tools`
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

### GSV1201S USB-C to HDMI adapter

Use the adapter probe on a computer with USB-C DisplayPort Alt Mode.
The adapter can pass HDMI video without exposing a USB programming interface.
Run these commands from the project root.

```sh
./flash gsv1201s
./flash gsv1201s probe --compare
```

The first command shows currently detected displays. Follow the prompts
of the second command to disconnect the adapter and then reconnect it with
only an HDMI monitor attached. It shows both display readings and any new
USB devices. A monitor present in both readings is still connected.
A monitor alone indicates a display path. A Billboard or DFU
entry needs independent identification before it can be linked to the chip.
Use `./flash list gsv1201s --json` for a read-only USB report or
`--device VID:PID` to filter it.

`./flash gsv1201s --dry-run` works offline. Adding `--image FILE` reports
the local file size and SHA-256, which cannot establish compatibility.
Diamond has no verified GSV1201S programming protocol, recovery procedure
or MCU image. Live flash, backup, verification and reboot requests fail
without changing hardware, including when `--yes` is supplied. Keep the
adapter firmware intact. The [receiver guide](../device/gsv1201s/README.md)
covers the external receiver and board wiring.

## Full install

Run `./flash <board>` to install all supported components for one handheld.
Use a matching ARM32 board and apps build. Add `WITH_APPS=1` to the board
build command above to produce both together. A full install needs the
board directory and its apps image. Keep the default release layout when
using `--package DIR`, where DIR is the board directory.

**Back up stock data first.** On J36 Ultra an apps image over 1,200 MiB
uses stock CACHE and can overwrite USERDATA. The automatic LK backup
covers only the bootloader.

| Board | Offline preview | Install order |
| --- | --- | --- |
| J36 Ultra | `./flash j36-ultra --dry-run` | LK with splash in UBOOT, Diamond in BOOTIMG, apps |
| Pixi 7 | `./flash alcatel-pixi7 --dry-run` | Splash, apps, Diamond. Keeps the OEM aboot. Requires `WITH_APPS=1`. |
| Joinet J13 | `./flash joinet-j13 --dry-run` | Splash, apps, Diamond files. Keeps the OEM bootloader. Requires [stock recovery and factory backups](#joinet-j13). |

A dry run checks the local release without opening USB. The live command
asks once, uses one device session and stops at the first failure. Earlier
writes remain in place. Do not boot a partially installed release. Correct
the error and repeat the full install with `--verify`.

For example, use these commands for J36 Ultra from the project root.

```sh
make j36-ultra WITH_APPS=1 -j16
./flash j36-ultra --dry-run
./flash j36-ultra --yes --verify --reboot
```

Omit `--yes` to confirm interactively. Omit `--reboot` to stay in download
mode or recovery. Use `./flash <board> all --reboot` for a prompted full
install followed by reboot. **On J36 and Pixi, `--reboot` alone still
requests a reboot only. Adding `--yes` to `--reboot` now installs the full
release without a prompt.** Use `--device ID` where supported or
`--serial ID` for J13. On macOS connect only one J36.

To change just one component, name it explicitly, for example
`./flash j36-ultra diamond --verify --reboot`. Use `--image FILE` only
with a supported single component. For updates on running devices see
[Signed updates](#signed-updates).

### Optional flash verification

Full installs and individual commands check local images and the device
before writing. By default they finish without reading the installed image back.
Add `--verify` to check the complete result, including any skipped blocks.
`--verify --reboot` requests a reboot only after verification succeeds.
Readback confirms the installed bytes. A reboot acknowledgement confirms
that the device received the request. Neither checks whether Linux started.
On Pixi 7, `--device-digest` also enables
verification for `diamond` and `apps`, using the programmer's SHA-256 when
available and falling back to readback. On J36, `--no-pre-read` forces a full
write. The tool still looks up any saved block hashes so it can invalidate them
before writing.

## Signed updates

Use `./flash BOARD --ota [APP ...]` while Diamond is running. This
requires an installed boot and apps release with the updater, plus a mounted
writable SD card or supported USB drive with enough free space. Keep the
drive attached and power connected through each restart.

In **PC Mode / USB Debug**, run `./diamond-debug pair` and approve the
computer on the device. The tool looks for the paired device on the same
trusted private network, then tries USB Debug. Add `--usb` to use USB only.

For **J36 Ultra**, use the configured release signing key to build both
packages. Stage the dashboard first if the dashboard or app runner changed.
This updates the boot image, including the kernel, and leaves LK in place.

```sh
make -j16 j36-ultra WITH_APPS=1
./flash j36-ultra --ota dashboard
```

After verification, the dashboard schedules a restart. Older dashboards
may prompt you to choose **Restart now** once. Wait for Home before
starting the apps update. Pair again if you approved the computer for
one boot only.

```sh
./flash j36-ultra --ota
```

To update only Virtua and its required components, use
`./flash j36-ultra --ota virtua` in place of the last command. This
includes Windows, Android and Aurora Store. Wait for the automatic
restart and installation to finish. The dashboard still needs a separate
command and restart.

Use `./flash j36-ultra --ota --list` for app names. Add `--dry-run` to
verify local packages offline or `--check` to compare with the device
without staging. See [Diamond updates](updates.md#send-an-update-from-a-computer)
for package paths, other boards and connection options.

## Pixi 7 and J36 Ultra

Use the [full install](#full-install) for a new device. For each live command,
connect one powered-off device in download mode when prompted. Keep the
battery connected and wait for verification to finish. If the connection
drops, re-enter download mode and repeat the command with `--verify`.

### J36 Ultra

**Back up stock data first.** An apps image over 1,200 MiB uses stock CACHE
and can overwrite USERDATA without backup or migration. Install the matching
Diamond boot and LK before booting with expanded apps. The `diamond` command
writes BOOTIMG only. Both `lk` and its alias `splash` replace the bootloader
in UBOOT. Keep the original firmware available for recovery.

Hold **Power + L1** and connect the data cable to **OTG** when prompted.
Release the buttons before normal startup. Leave the cable connected
through all three images. For individual updates, run only the commands
you need. Request a reboot on the last write.

```sh
./flash j36-ultra lk --verify
./flash j36-ultra diamond --verify
./flash j36-ultra apps --verify --reboot
```

Always specify the board when flashing an image. Both `./flash j36-ultra apps`
and `./flash j36-ultra diamond` start over the boot ROM connection. The
current loader then reconnects on the same USB port before any writes.
Leave the cable in place. Look for `J36 USB high-speed (480 Mbit/s, 512-byte
bulk packets)`. The MiB/s line reports image bytes acknowledged by the
loader, including the time to write them to eMMC. Compression can change
that rate. With `--verify`, the tool also reports readback speed.

If the tool reports ROM USB, power off and re-enter download mode to
replace an older loader still in RAM. `make tools` refreshes the loader
for shared apps. `make j36-ultra` builds the loader pinned by the board
package for Diamond and explicit board packages. A 12 Mbit/s connection
after the switch indicates full speed. Check the OTG cable and hub.
If reconnection fails, power off and set `MVII_MTK_FEED_ROM_USB=1` on
the next command to stay on the original ROM connection.

For a dashboard-only test on stock firmware, you can keep the stock LK.
Run only the `diamond` commands and add `--reboot` to the verified write.

For the faster startup on an existing Diamond installation, use the verified
`diamond` and `lk` commands above. Leave apps in place. A signed boot update
alone leaves the existing loader and its image verification speed unchanged.

In PC Mode with USB Debug enabled, run `./build/package/tools/diamond-debug status`
after a cold boot. **LK loading and verification** already includes **LK eMMC
reads** and **LK SHA-1**. Kernel decompression follows LK. **First dashboard
frame** measures Linux uptime from its own clock, which starts after
decompression. The decompressor also reports whether the MMU, data cache
and Cortex-A7 SMP mode were all enabled during unpacking. Older firmware
may omit some of these measurements.

#### J36 games using native GLES2

The Linux ARMv7 PowerGame export includes GLES2 shaders and a version marker
at `axslc/diamond-gles2` containing `1` followed by a newline. The J36
launcher passes the Lima render node in `DIAMOND_RENDER_NODE` and leaves
presentation to the game. A desktop OpenGL 3.3 export needs to be rebuilt
and redeployed with its matching shaders. Flashing Diamond alone leaves
the installed game's renderer unchanged.

After starting an installed game from Games, connect in PC Mode with
USB Debug enabled. On a paired computer, use the installed package ID
to inspect the latest run, including its renderer and any exit status.

```sh
./build/package/tools/diamond-debug logs APP_ID
./build/package/tools/diamond-debug app-status APP_ID --json
```

Both the embedded dashboard and the internal apps runtime detect microSD
insertion and removal. Diamond uses an existing ext4 volume when available.
For a writable card without ext4, press **B** to leave the card untouched or
**A** to review initialization. **Y erases every partition on the card** and
creates a single ext4 filesystem. Back up the card first. Keep it inserted
until initialization finishes. Removing or replacing the card cancels a
pending confirmation.

The expanded apps area starts at 80 MiB and ends at 1,792 MiB, for a maximum
of 1,712 MiB. The flasher checks live capacity and the stock partition map,
leaves the table in place and protects the final 21 MiB. Use the validated
shared package. The expanded layout disables `--image`, uses temporary
private settings that reset on reboot and disables internal swap.

#### J36 partition checks and boot loops

The **4 GB J36** with `0xe9000000` bytes of eMMC USER space (3,728 MiB) is
a known layout. Capacity alone cannot identify the board. During the size
probe, a read at sector `0x00748000` is just past the end. An out-of-range
response there is expected if the tool then reports that capacity.

Before writing LK, the flasher checks the live UBOOT location and saves the
full 2 MiB slot as `original.bin` with `backup.json` under
`firmware/backups/j36-ultra/`. Keep both files. On this
layout the PMT 1.1 pages at `0xe8f00000` and `0xe8f01000` must agree. The
final USER marker `BMTPOOL` at `0xffff00a8` can report 21 MiB or zero. Both
encodings reserve the full 21 MiB. If a check fails, stop and save the exact
error. Never force a raw offset.

If apps and BOOTIMG already verified but the console loops with stock LK,
use a Windows tools package containing the PMT fix and the **same**
`boot-j36-ultra-arm32` package as the installed boot image. With the default
[package paths](nightly-firmware.md), run these from the project root in
PowerShell. There is no need to rewrite apps.

```powershell
.\build\package\tools\windows\flash.exe j36-ultra lk --dry-run
.\build\package\tools\windows\flash.exe j36-ultra lk --verify --reboot
```

If the console still resets, record the nightly run, whether the Diamond LK
splash appears, the last visible message or LED color and any serial boot log.

### Pixi 7

Use the [EDL cable](#pixi-7-edl-cable). If Diamond's early boot handler is
already installed, holding both volume buttons can also enter EDL.
A full install checks the live partition layout and OEM bootloader,
backs up splash and installs the three images. To leave splash unchanged,
run `./flash alcatel-pixi7 apps --verify` and
`./flash alcatel-pixi7 diamond --verify --reboot` separately.

```sh
make alcatel-pixi7 WITH_APPS=1 -j16
./flash alcatel-pixi7 --dry-run
./flash alcatel-pixi7 --verify --reboot
```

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
3. For a full install, preview all three files and then install them through the same stock recovery connection. Use `--stock-dir DIR` if you stored the verified backups elsewhere.

   ```sh
   ./flash joinet-j13 --dry-run
   ./flash joinet-j13 --verify --reboot
   ```

4. For a single file, select `apps`, `splash` or `diamond` explicitly, for example `./flash joinet-j13 diamond --verify`. Without `--reboot`, wait for completion before selecting **Reboot system now**. If space is tight the updater installs stock boot first, then Diamond. With `--verify`, it checks the staged file and checks the installed file again after remounting read-only.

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

**Build and inspect only.** The Pixi bootloader's AArch64 handoff remains unverified. Use `make alcatel-pixi7 ARCHITECTURE=64 -j12` or `make alcatel-kernel ARCHITECTURE=64 -j12`. Output goes under `build/package/arm64/alcatel-pixi7/` and `build/stage/reports/arm64/alcatel-pixi7/`.

The Linux worker needs ARMhf and AArch64 cross compilers, an ARM64 libc sysroot and `squashfs-tools`. It builds a native kernel, Box64, Box32 and optional Wine WoW64 (`DIAMOND_WIN32=0` omits Wine). The ARMhf dashboard, services and Android runtime use AArch32 compatibility. See [Linux boot requirements](https://docs.kernel.org/arch/arm64/booting.html).

### Build only the x86 emulator

Use `make x86-runtime ARCHITECTURE=64 -j12` for Box64 with experimental Box32 or `ARCHITECTURE=32` for Box86. This local target requires Python 3, CMake, Make, rsync and the matching GNU cross compiler with its Linux sysroot. See [runtime layouts](../apps/VENDORED-X86.md).
