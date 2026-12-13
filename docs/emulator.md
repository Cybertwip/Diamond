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
does not confirm the total RAM fitted to a specific set. The flash part,
capacity, presence of eMMC and CPU clock also remain unverified.

[Vizio describes USB as a photo and service port](https://cdn.vizio.com/manuals/kb/legacy/m260va.pdf#page=12).
The [official firmware lookup](https://support.vizio.com/s/firmware-search?language=en_US)
provided no downloadable image for the tested set. A hardware port needs a
verified update package or service procedure for the exact board and panel,
plus MediaTek-specific drivers. No USB update format or HDMI flashing method
has been established.

### Inspect an original file

The reference TV reported software V2.19 under [Help → System Info](https://cdn.vizio.com/manuals/kb/legacy/m260va.pdf#page=38).
[FIX13 lists a U.S. M260VA.BIN](https://fix13.mx/archivo/respaldo-vizio-m260va-46738/)
as an unverified memory backup. Keep raw backups off the USB drive.
Vizio's [M220MV instructions](https://cdn.vizio.com/documents/downloads/hdtv/M220MV/781M220MV%20Firmware%20Instruction.pdf)
and [VM230XVT instructions](https://cdn.vizio.com/documents/downloads/hdtv/VM230XVT/545Upgrade%20Firmware%20Instructions%20for%20VM230XVT%20Series.pdf)
use different image names. Neither procedure establishes what the M260VA expects.

Place an unpacked original in the ignored directory `firmware/vizio-m260va-mx/`
and run `make vizio-inspect`. To select a single file, run
`python3 device/vizio-m260va-mx/inspect_firmware.py "/path/to/original.bin"`.
The read-only report includes the file size, SHA-256 and byte offsets of
model, version and candidate filename strings. An empty result is inconclusive.
The tool never builds or publishes an update from those strings.
