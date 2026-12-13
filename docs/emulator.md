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
  `build/emulator/<arch>/<profile>/`.
- `--sd PATH` and `--usb PATH` accept directories or raw ext4 or FAT
  filesystem images. Each directory seeds a temporary 512 MiB disk. QEMU
  applies guest writes to a temporary snapshot for an existing image.
  The originals stay unchanged.
- `make test-emulator ARCHITECTURE=32` and `make test-emulator ARCHITECTURE=64`
  run headless boots with disposable storage. The tests check serial output,
  the framebuffer and a simulated press. Look under `build/reports/<arch>/<profile>/`
  for `serial.log` and `dashboard.ppm`.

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
make vizio-m260va
./emulate vizio-m260va
make vizio-usb-photos
```

`vizio-m260va-mx` is an equivalent build and emulator target. Use Left and
Right to choose an app, Enter to open it and Escape to return home. Enter
starts or pauses the stopwatch and Left resets it. In Display, Enter cycles
through a test pattern and solid colors. To interact on the TV, connect the
host's video output to HDMI and put the emulator window on that screen.

### USB photo test

1. Use an empty FAT32 drive of at least 1 GB. [Vizio's photo instructions](https://cdn.vizio.com/manuals/kb/legacy/m260va.pdf#page=30)
   specify a write speed above 10 Mb/s and no unrelated files.
2. Copy **only** `DIAMOND.JPG` and `COLORS.JPG` from
   `build/package/armv5te/vizio-m260va-mx/usb/` to the root of the drive.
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
`build/reports/armv5te/vizio-m260va-mx/stock/`. To use another file, run
`python3 device/vizio-m260va-mx/stock.py "/path/to/original.bin"`.

The supplied V2.19 software contains both M260VA and M260VA-MX in its model
table. The loader and main image both identify the project as
`5387DTD_TPVLST_P_atdna`. The main image references Nucleus PLUS and a
64 MiB MT5387 memory profile. The profile matches the emulator RAM setting.
Confirm actual memory and the panel separately on the TV.

The loader looks for a `.pkg` with the prefix
`VIZIO_VA19222426_USA_MT5387_ALL_ATSC` and contains a fallback name
`upgrade.pkg`. It separately checks the package identity, version and
integrity before installation. The NOR backup contains the installed
components. It does not include a verified distribution package.

**Keep `stock-firm.p935` and the raw backup off the USB drive.** Renaming
either one cannot supply the outer package. A usable Diamond update still
needs the correct TPV package format and packaging tools, a hardware port of
the TV drivers, and verification on the target panel with a recovery path.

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
comparison. The output appears in `build/reports/armv5te/vizio-m260va-mx/stock/`.
When the reference is present, `report.json` includes a byte-for-byte
round-trip check of its records, the two storage maps and any extra Vizio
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
