# Diamond Emulator

Boot the Diamond dashboard under full-system QEMU on Linux or macOS. All the
targets on this page are for development. Keep them out of the flash tools.

## Linux dashboard

Install Python 3.10 or newer, Make, `ar`, e2fsprogs and QEMU with ARM system
emulation and a graphical display. On macOS with the command line tools
installed, run `brew install qemu e2fsprogs`. On Ubuntu install
`qemu-system-arm qemu-system-gui e2fsprogs binutils`.

```sh
make diamond-virtual -j16
./emulate
make diamond-virtual ARCHITECTURE=64 -j16
./emulate ARCHITECTURE=64 --charging --battery 67 --rotation 180
```

The first build downloads the Rust toolchain and checks the SHA-256 digests
of Debian's Linux and BusyBox packages against
[debian.json](../device/diamond-virtual/debian.json). The package under
`build/package/<arch>/diamond-virtual/` contains a kernel, an initramfs and
a manifest. The [QEMU virt machine](https://www.qemu.org/docs/master/system/arm/virt.html)
uses 1 GiB of RAM, virtual graphics, tablet input, keyboard and Ethernet.
Use `--offline` to disconnect the network. Battery and charging are simulated.

- `./emulate` loads `build/package/arm/apps.img` read-only when present.
  ARM64 uses `build/package/arm64/apps.img`. The guest checks the architecture
  marker before starting the dashboard. Select `--apps PATH` or `--no-apps`
  to override automatic selection.
- Interactive runs keep a 256 MiB data disk and a 512 MiB SD disk under
  `build/stage/emulator/<arch>/<profile>/`.
- `--sd PATH` and `--usb PATH` accept directories or raw ext4 or FAT
  filesystem images. Each directory seeds a temporary 512 MiB disk. QEMU
  applies guest writes to a temporary snapshot for an existing image.
  The originals stay unchanged.
- `make test-emulator ARCHITECTURE=32` and `make test-emulator ARCHITECTURE=64`
  run headless boots with disposable storage. The tests check serial output,
  the framebuffer and a simulated press. Look under `build/stage/reports/<arch>/<profile>/`
  for `serial.log` and `dashboard.ppm`.

## Native Android ARM32 tests

After building the 32-bit virtual board, use a local Android ARMv7 system directory
or raw ext4 system image. It must have a conventional `bin/linker` and
`lib/libc.so` for little-endian ARM32, plus the libraries your programs use.
For example, use the unpacked system from an Android 7 ARMv7 emulator image.
The default probe checks the runtime and starts a shell. Add a directory with
a readable `run.sh` to run your own native program.

```sh
./emulate --android32 /path/to/system
mkdir -p /tmp/android-example
cp /path/to/armv7/probe /tmp/android-example/probe
chmod 755 /tmp/android-example/probe
printf '%s\n' 'exec /data/probe' > /tmp/android-example/run.sh
./emulate --android32 /path/to/system --android-data /tmp/android-example --timeout 300
```

Both inputs are mounted read-only. The guest starts in `/tmp` with UID 10123,
disposable writable storage, 2 GiB of memory and no network or dashboard disks.
Use `/data` to read the test files. A nonzero script status fails the run.
The guest supplies BusyBox sh when a minimal runtime lacks `/system/bin/sh`.
This mode tests ARM32 ELF programs and Bionic. Use the dashboard with its
matching apps image for APK Starter and ART.

### Preparing a minimal ARM32 runtime

Choose a linker that supports the program's target Android version. For example,
Android's packed `DT_ANDROID_RELR` relocations require API 28 or newer. The
Android 7 linker can start older programs but cannot load those relocations.

Use Python 3.10+ and `debugfs` from e2fsprogs to prepare a new system directory
from a local [AOSP Runtime APEX](https://android.googlesource.com/platform/prebuilts/runtime/+/refs/heads/main/mainline/runtime/apex/).
Supply the `.apex` archive directly. Its `apex_payload.img` must contain an
ext2, ext3 or ext4 filesystem.
If your program depends on `liblog.so`, supply the 32-bit library from an
Android system tree. Otherwise omit `--liblog`.

```sh
python3 device/diamond-virtual/android32-runtime.py \
    /path/to/com.android.runtime-arm.apex build/stage/emulator/arm/bionic \
    --liblog /path/to/system/lib/liblog.so
./emulate --android32 build/stage/emulator/arm/bionic --android-data /tmp/android-example --timeout 300
```

The helper reads only local inputs, checks the ARM32 ELF headers and copies
the linker and libraries without changing their contents. It leaves an existing
output directory untouched. Verify the source of your inputs before use.
The tested `com.android.runtime-arm.apex` had SHA-256
`241c75aad360db80b64ac820bd309ec501d916d9299f44c16b3dfff936b9d359`.
The optional `liblog.so` came from the Android SDK system image
`system-images;android-24;default;armeabi-v7a`, revision 7, with library SHA-256
`b523f127b429530ef141a19c735b9be09b19303009dc0212277b76866dd6112a`.

## Galaxy A series

```sh
make samsung -j16
./emulate galaxy-a06-4g
./emulate galaxy-a55-5g --native-resolution
./emulate galaxy-a15-5g --diagnostic
make test-samsung -j16
```

The [model list](../device/samsung/boards.json) separates LTE and 5G models.
Identifiers can be checked against [Google's supported devices list](https://storage.googleapis.com/play_public/supported_devices.csv).

| Samsung model | Target | Device | Portrait pixels |
| --- | --- | --- | --- |
| [Galaxy A06 LTE](https://www.samsung.com/ru/smartphones/galaxy-a/galaxy-a06-light-blue-128gb-sm-a065flbgcau/) | `galaxy-a06-4g` | a06 | 720 × 1600 |
| [Galaxy A06 5G](https://www.samsung.com/ae/smartphones/galaxy-a/galaxy-a06-5g-black-128gb-sm-a066ezkpmea/) | `galaxy-a06-5g` | a06x | 720 × 1600 |
| [Galaxy A15 LTE](https://www.samsung.com/ph/smartphones/galaxy-a/galaxy-a15-blue-black-128gb-sm-a155fzkdphl/) | `galaxy-a15-4g` | a15 | 1080 × 2340 |
| [Galaxy A15 5G](https://www.samsung.com/in/smartphones/galaxy-a/galaxy-a15-5g-blue-black-128gb-sm-a156ezkpins/) | `galaxy-a15-5g` | a15x | 1080 × 2340 |
| [Galaxy A55 5G](https://www.samsung.com/uk/smartphones/galaxy-a/galaxy-a55-5g-awesome-iceblue-256gb-sm-a556blbceub/) | `galaxy-a55-5g` | a55x | 1080 × 2340 |

The interactive profile runs the ARM64 Linux dashboard in landscape at a
scaled resolution by default. `--diagnostic` boots the selected model's actual
diagnostic initramfs in portrait with a synthetic device ID and a virtual
display. It uses RAM only. `make test-samsung` exercises both paths for all
five profiles at full resolution.

Individual targets such as `make galaxy-a15-4g` emit `initramfs.cpio.gz`,
`kernel.fragment` and `manifest.json` in `build/package/arm64/<target>/`.
They stop if the boot identity is missing or conflicting. Hardware bring-up
still requires the matching Samsung kernel, device tree, panel and input
drivers, boot packaging and tests on the phone. QEMU cannot verify those
components or the physical modem, cameras or GPU.

## Vizio M260VA and M260VA-MX

Both names run the same native ARM926 prototype. Install `arm-none-eabi-gcc`
and `arm-none-eabi-objcopy` in addition to QEMU. Photo export uses FFmpeg.

```sh
make vizio-emulator
./emulate vizio-m260va
make vizio-usb-photos
```

`vizio-m260va-mx` is an equivalent emulator profile. Use Left and
Right to choose an app, Enter to open it and Escape to return home. Enter
starts or pauses the stopwatch and Left resets it. In Display, Enter cycles
through a test pattern and solid colors. To interact on the TV, connect the
host's video output to HDMI and put the emulator window on that screen.
I opens the inputs screen, P blanks or wakes the display, and Left or
Right on System opens the hardware page. The input readings in QEMU are
simulated. See the [board I/O notes](vizio-hardware.md) for hardware coverage.

### ARM926 Linux and USB

**Stock Vizio V2.19 cannot run a Diamond CTW.** Leave the update drive
disconnected from a stock TV. The first installation still requires a
an authenticated Vizio USB package. The stock entry point has only run in
simulation. The TV's RAM, clocks and panel state at entry remain unknown.

These tests are independent of the firmware backup and the release key.
Install the GNU ARM bare-metal toolchain with newlib, a C compiler, QEMU
system ARM, OpenSSL 3 and the device tree compiler including `fdtget`
and `fdtput`. The local Linux build uses the Diamond VM on macOS or the
Linux host with `arm-linux-gnueabihf-gcc`, Git, make, bc, flex and bison.

```sh
make test-vizio-drivers
make test-vizio-linux
make test-vizio-kernel
```

`test-vizio-linux` downloads the [QEMU ARMv5 test kernel and device tree](https://github.com/qemu/qemu/blob/master/tests/functional/arm/test_tuxrun.py)
and checks both file hashes. Run `./emulate vizio-m260va-mx --linux --offline`
to reuse them. `test-vizio-kernel` builds and boots the local kernel with
both MT5387 and Versatile/PB support. The two tests exercise a signed RAM
boot and an update to an inactive bank simulated entirely in memory. Each
checks cancellation, confirmation, USB readback and Linux reaching PID 1.
For an interactive run, use the test packages from the most recent run.

```sh
tv=build/stage/armv5te/vizio-m260va-mx/linux-ram
./emulate vizio-m260va-mx --usb "$tv/boot-test.ctw"
./emulate vizio-m260va-mx --usb "$tv/upgrade-test.ctw"
```

Open System, press Enter to check the drive, then Enter again to confirm
or Escape to cancel. These packages have a QEMU board ID and disposable
test key. Test images, ELF files, drivers and kernel objects stay under
`build/stage/`. Serial logs and screen captures go to
`build/stage/reports/armv5te/vizio-m260va-mx/linux-ram/`.

### Signed RAM diagnostic for a running Diamond loader

```sh
make vizio-m260va-mx
make test-vizio-package
```

The first command uses the normal Diamond update signer and publishes
`build/package/armv5te/vizio-m260va-mx/DIAMOND.CTW`.
The second command reads the packaged CTW and repeats the test. Both run the ARM926 board library's
FAT reader, signature check, device-tree preparation and RAM layout checks
in QEMU. Linux then uses the Versatile/PB peripheral tree with the exact
kernel and initramfs from the CTW. The test checks for the kernel version
from PID 1. It cannot validate the physical TV's clocks, USB PHY or panel.

Only a board already running the Diamond loader can read this file from
the root of a FAT16 or FAT32 drive. The diagnostic runs from RAM, prints
the Linux release and waits. It leaves flash unchanged. A persistent
Diamond upgrade requires an inactive bank and a recoverable boot selector.
Neither has been established on this TV's NOR layout.

### Fitting Diamond to the Vizio backup

When `firmware/vizio-m260va-mx/VIZIO_M260VA.bin` is present, the board
build also checks an offline TPV `firm` record. Run `make vizio-fit`
to repeat that stage with the existing signed diagnostic. The build reads
the backup, verifies its checksums, and uses its P935 header layout and
load address. It encodes the ARM926 launcher, dashboard, drivers and
embedded CTW using LZHS. The encoder transforms Thumb branch offsets,
selects LZSS matches of 3–34 bytes in a 4 KiB window and emits the
MediaTek Huffman codes. It updates the component length and checksum,
leaving the unknown header fields unchanged.

The fit test checks the resource boundary at `0x5e0000` and compares
the complete encoded component, rounded up to 64 KiB, with the erased
blocks after the original firmware. Erased space alone cannot establish
that the bootloader can use it as a second bank. Nothing is written to
those blocks or to the backup.

The test decodes the record and compares the recovered program byte for
byte with the original build. QEMU runs it at `0x10000` in four cases.

* A test caller uses the entry address in `r0`, as seen in the V2.19
  X935 loader. It checks the original loader's read-only configuration,
  panel and filename helpers, then tests entry into the Linux kernel
  without an active display.
* With a valid display descriptor but the simulated LVDS power and backlight
  off, the launcher must leave the pixels and power outputs untouched and
  reach the kernel with the framebuffer disabled. A dark panel can therefore
  coexist with successful kernel entry. HDMI identification cannot establish
  whether the TV accepted a package or reached this point.
* With simulated panel power and an active 1366 × 768 display, the same
  entry draws the Diamond splash. The test checks the pixels, row padding
  and framebuffer properties passed to Linux. See `startup.ppm` in the
  reports folder. All three X935 cases stop at the kernel entry point.
* A Diamond caller supplies a simulated display and a RAM window. The
  launcher verifies its embedded CTW and prepares the MT5387 device tree.
  The test copies the X935 simulation's display and reserved memory nodes
  into the Versatile/PB tree. Linux must reserve the display memory,
  attach the framebuffer console at 1366 × 768 and reach PID 1.

* The internal record is `build/stage/armv5te/vizio-m260va-mx/warm/diamond.tpv-records`.
* Measurements and serial output are in `build/stage/reports/armv5te/vizio-m260va-mx/warm/`.

**Do not flash this record.** It lacks the authenticated stock USB envelope.
These tests exercise neither the TV's installer nor cold panel power-up.

For the known V2.19 loader the fit step separately exports the tested P935
component as `build/package/armv5te/vizio-m260va-mx/diamond-vga.p935`.
See the [experimental VGA service
guide](vizio/m260va/README.md) for the hardware limitations and the image
picker. Keep `diamond-virt.bin` in QEMU.

### Building a headerless package

After staging the Linux diagnostic with `make vizio-ram-update`, run
`make vizio-pkg-unsigned`. The command builds and tests the firmware
and writes one file to the board output directory.

```text
build/package/armv5te/vizio-m260va-mx/diamond-unsigned.pkg
```

**Offline use only. Do not flash this file.** It begins with the TPV `firm`
record and contains the P935 Diamond program, including its signed Linux
diagnostic. The outer USB authentication header is absent. Stock V2.19
cannot install this package. The original loader, storage map and panel
settings are excluded. The authenticated target never falls back to this
format. Set `EPK2EXTRACT` to cross-check the payload before publishing.

### Preparing a stock USB package

`make vizio-fit` also places `package-request.json` next to the fitted
record for the known V2.19 loader. The request contains the model, project,
product family, installed version and hashes of the backup and new firmware.
It contains no authentication data. The backup does not supply an
authenticated envelope for the new bytes.

`make vizio-pkg` repeats the fit tests and stops before publishing unless
`VIZIO_TPV_PACKAGER` names an authorized local packaging adapter by absolute
path. No such adapter is bundled or available for this board. The following
interface belongs to Diamond and has not been tested with TPV tooling.

* `pack REQUEST RECORD OUTPUT` must create the manufacturer's authenticated
  package for the specified model. Diamond accepts a single `firm` record
  after the 152-byte envelope. It excludes bootloader, storage map and
  picture setting changes. Acceptance on the TV is unknown.
* `verify REQUEST OUTPUT` must use the vendor verifier to check the package
  against the installed version and requested identity. On success it prints
  JSON with `model`, `project`, `family`, `installed_version`, the package
  `sha256`, and true values for `authenticated` and `newer_than_installed`.
  If the packager adds the versioned iMtK header, the verifier must also
  confirm support for this layout on the requested board by returning
  `media_version_supported` as true and `media_version` matching the
  four-character version in that record. The P935 must remain byte-identical.
  Both commands must exit with an error on failure.

Diamond checks the returned identity, package hash and exact firmware bytes.
Only then can it publish `build/package/armv5te/vizio-m260va-mx/upgrade.pkg`.
If that directory already contains the CTW, VGA image or offline `diamond-unsigned.pkg`,
the verified output goes into its own `usb/` subdirectory.
The adapter is responsible for authentication. Hardware validation and a
recovery path are still required before installing a new build.

**Keep the TCL 32M150 package off the Vizio.** Its `upgrade.pkg` contains
an MT5365 application, a loader and picture settings mapped to NOR index 7.
The M260VA-MX backup targets MT5387 and uses NOR index 5 for those settings.
The inspector recognizes the TCL application's `v052` media header. The
publisher rejects the known TCL envelope even if copied onto a Diamond record.
Neither the version tag nor the envelope authenticates a replacement payload.

### USB photo test

1. Use an empty FAT32 drive of at least 1 GB. [Vizio's photo instructions](https://cdn.vizio.com/manuals/kb/legacy/m260va.pdf#page=30)
   specify a write speed above 10 Mb/s and no unrelated files.
2. Copy **only** `DIAMOND.JPG` and `COLORS.JPG` from
   `build/stage/armv5te/vizio-m260va-mx/usb/` to the root of the drive.
3. Open the pictures in the TV's photo viewer. `DIAMOND.JPG` shows a still
   frame of the dashboard. Use `COLORS.JPG` to check color order, grayscale,
   cropping at the 0%, 2.5% and 5% guides, and whether the circle stays round.

**Never flash `diamond-virt.bin` or `diamond-virt.elf` to the TV.** They use
the [QEMU Versatile/PB](https://www.qemu.org/docs/master/system/arm/versatile.html)
memory map, display controller, timer and keyboard. The virtual machine has
64 MiB of RAM. The apps are freestanding ARM code with no Android, Windows
or Box86 dependency.

### What is known about the TV

The [shared service manual](https://www.manualslib.com/manual/3616384/Aoc-Vizio-M260va.html)
lists separate TPV builds for these regional models. Parts listings for
the U.S. M260VA include both [715G3711-M01](https://www.shopjimmy.com/vizio-cbpftqacb2k003-main-board-for-m260va/)
and [715G3711-M02](https://shortcircuitsolution.com/products/vizio-cbpftxacb2k003-main-board-for-m260va).
A shared model family alone cannot establish firmware compatibility.

The [mainboard schematic](https://www.manualslib.com/manual/3616384/Aoc-Vizio-M260va.html?page=33)
shows a MediaTek MT5387. [Documentation for the same processor](https://www.manualslib.com/manual/4332473/Sharp-Lc-22ls511ut.html?page=33)
identifies its 32-bit ARM926EJ-S core. The [DDR2 schematic](https://www.manualslib.com/manual/3616384/Aoc-Vizio-M260va.html?page=34)
shows a [512 Mbit Nanya NT5TU32M16CG-25C](https://www.alldatasheet.com/datasheet-pdf/pdf/1820402/NANYA/NT5TU32M16CG-25C.html)
and marks the second chip NC. This suggests 64 MiB of RAM on that board.
The supplied backup contains an 8 MiB NOR layout. The exact flash chip, CPU
clock, installed RAM and any additional storage remain unverified on the set.

[Vizio describes USB as a photo and service port](https://cdn.vizio.com/manuals/kb/legacy/m260va.pdf#page=12).
The [official firmware lookup](https://support.vizio.com/s/firmware-search?language=en_US)
provided no downloadable image for the tested set. The V2.19 loader has a USB
upgrade path. HDMI is useful for display. No HDMI flash procedure is known.

### Inspect an original file

The reference TV reported software V2.19 under [Help → System Info](https://cdn.vizio.com/manuals/kb/legacy/m260va.pdf#page=38).
[FIX13 lists a U.S. M260VA.BIN](https://fix13.mx/archivo/respaldo-vizio-m260va-46738/)
as an unverified memory backup. Keep raw backups off the USB drive.
Vizio's [M220MV instructions](https://cdn.vizio.com/documents/downloads/hdtv/M220MV/781M220MV%20Firmware%20Instruction.pdf)
and [VM230XVT instructions](https://cdn.vizio.com/documents/downloads/hdtv/VM230XVT/545Upgrade%20Firmware%20Instructions%20for%20VM230XVT%20Series.pdf)
use different image names. Neither procedure establishes what the M260VA expects.

Keep the original in the ignored directory `firmware/vizio-m260va-mx/`.

```sh
make vizio-inspect
make vizio-stock
```

`vizio-inspect` reads the files in that directory and its `reference/`
subdirectory. For unknown formats it
reports candidate strings only. To inspect an individual file elsewhere, use
`python3 device/vizio-m260va-mx/inspect_firmware.py "/path/to/update.pkg"`.
`vizio-stock` reads `VIZIO_M260VA.bin` and
checks the boot area, X935 loader, P935 payload and decoded firmware using
the original checksums. The decoder implements [MediaTek LZHS](https://github.com/openlgtv/epk2extract/tree/master/include/lzhs).
The report and original inner component are saved under
`build/stage/reports/armv5te/vizio-m260va-mx/stock/`. To use another file, run
`python3 device/vizio-m260va-mx/stock.py "/path/to/original.bin"`.

The supplied V2.19 software contains both M260VA and M260VA-MX in its model
table. The loader and main image both identify the project as
`5387DTD_TPVLST_P_atdna`. The main image references Nucleus PLUS and a
64 MiB MT5387 memory profile. The profile matches the emulator RAM setting.
Confirm actual memory and the panel separately on the TV.

At power-on the V2.19 loader checks USB before loading the main firmware.
It allows five seconds for detected media and searches the FAT root for
`VIZIO_VA19222426_USA_MT5387_ALL_ATSC_*.pkg`, then `upgrade.pkg`. The running
TV application has a separate update path tied to a specific wake reason.
Finding a filename is only the first step. The loader checks the firmware
identity, version and HMAC before installation.

**Keep `stock-firm.p935` and the raw backup off the USB drive.** Renaming
either one cannot supply the outer package. A usable Diamond update still
needs the correct TPV package format and packaging tools, a hardware port of
the TV drivers, and verification on the target panel with a recovery path.

### UpdateLogic UTV files

The local copy of Vizio's `2.0.17MG521.zip` contains `V2.0.17.utv` and
`updatelogic.txt`. The text file names the UTV. Its 168,623,872-byte payload
has a BDC/CDB header and exceeds the V2.19 loader's 64 MiB file limit.
It cannot supply the VA package envelope. The inspector recognizes this
container even after a rename and reports the MG521 release only for a
matching SHA-256 digest. Keep both files off the M260VA-MX update drive.

### Checking extraction with OpenLGTV

To compare with [epk2extract](https://github.com/openlgtv/epk2extract),
build its CLI separately and use the normal `vizio-fit` prerequisites.
The check runs locally in a temporary staging directory. It requires
neither a vendor signing service nor any keys for extraction.

```sh
EPK2EXTRACT=/path/to/epk2extract make test-vizio-epk
```

The test extracts the X935 loader's compressed member, the installed P935
firmware and Diamond's fitted P935. It compares every decoded byte and
checks the Diamond result against the ARM926 program used in QEMU. When
the known AOC reference is present, the test repacks all 14 extracted
record bodies and compares the full archive SHA-256 with the original.
The AOC header is only included in that hash. Setting `EPK2EXTRACT` for
`make vizio-pkg` or `make vizio-pkg-unsigned` runs the same checks before
publishing.
Results go to `build/stage/reports/armv5te/vizio-m260va-mx/warm/epk2extract.json`.

[Revision ea8ef804](https://github.com/openlgtv/epk2extract/tree/ea8ef80472030cebe7bcbe116a120b3eb3979cdb)
reported the whole VA NOR and the MG521 UTV as unsupported. The scanner
located the two valid LZHS members in the NOR at `0x2780` and `0x30090`.
It found none in the UTV. Extraction does not authenticate an update.

### Comparing TPV packages

The [AOC LE32D3330 support page](https://aoc.portaltpv.com.br/produto/le32d3330)
provides a useful **incompatible** example in its V2.05 ZIP archive.
The optional local comparison file belongs at
`firmware/vizio-m260va-mx/reference/upgrade_loader.pkg`. Both it and the
original Vizio backup are excluded from Git.

The inspector verifies the boot checksum and decodes the X935 loader inside
`upgrade_loader.pkg`. Its product family is `AOC_MT5366_LINUX_BZ_GINGA`.
The Vizio requires `VIZIO_VA`. Matching loader formats alone cannot establish
that the outer package or the firmware is compatible. Keep this reference
away from the TV and off any update drive.

Run `make vizio-records` to reconstruct the Vizio components for offline
comparison. The output appears in `build/stage/reports/armv5te/vizio-m260va-mx/stock/`.
`distribution_record_offsets` reports framed components found in the original
NOR bytes and the decoded loader and application. All three were empty for
the supplied backup. The same scan found `cfig`, `load` and `pqda` in the AOC
reference. When present, `report.json` also includes a byte-for-byte
round-trip check of the reference records, both storage maps and extra Vizio
record names. All payloads in `stock.tpv-records` come from the Vizio backup.

The V2.19 loader reads 120 bytes followed by 32 bytes at the start of an
update. The reference package starts its 14 records at that same 152-byte
offset. Each starts with a four-byte tag, flags and a little-endian length.
The outer header stays opaque. The two devices use different storage layouts.
In particular, the AOC picture settings use NAND index 14 and the Vizio
settings use NOR index 5. The AOC package lacks the Vizio `firm` record.

| Reconstructed tag | Source in the V2.19 backup |
| --- | --- |
| `cfig` | Storage map at `0x700000` |
| `load` | Original boot area through the TPV trailer |
| `firm` | P935 main component at `0x30000` |
| `pqda` | Occupied 64 KiB picture settings blocks from `0x600000` |

**The reconstructed records cannot be installed.** The record order and
picture settings extent are inferred. The stream omits the USB header and
uses the original TV firmware throughout. It contains no Diamond code.
