# Vizio M260VA-MX board I/O

The native TV port has been tested with host fixtures and ARM926 QEMU.
The dashboard needs an initialized MT5387, display and peripherals.
The Linux diagnostic can also start without an active display. Cold panel
power-up and TV reception have yet to be demonstrated on an M260VA-MX.

See the [VGA pinout and Mega 2560 service guide](vizio/m260va/README.md)
for the experimental stock NOR adapter, wiring checks and flash commands.

The [Vizio manual, pp. 10–12](https://cdn.vizio.com/manuals/kb/legacy/m260va.pdf#page=10)
lists the side keys, remote sensor, two HDMI connectors, RF, composite,
component, RGB, headphones, optical audio and USB. The
[TPV service manual](https://www.manualslib.com/manual/3616384/Aoc-Vizio-M260va.html)
covers multiple board variants. See the [tuner](https://www.manualslib.com/manual/3616384/Aoc-Vizio-M260va.html?page=32),
[HDMI](https://www.manualslib.com/manual/3616384/Aoc-Vizio-M260va.html?page=36),
[keypad](https://www.manualslib.com/manual/3616384/Aoc-Vizio-M260va.html?page=40)
and [IR receiver](https://www.manualslib.com/manual/3616384/Aoc-Vizio-M260va.html?page=41)
sheets. A shared schematic does not identify the tuner fitted to a particular set.

The addresses below refer to the locally decoded V2.19 P935 application,
loaded at `0x10000`. The reference `VIZIO_M260VA.bin` has SHA-256
`6a14d807f986dca2d440d8ef600252099d334bd1e7343c792e22035b2595411f`.
Register offsets are in bytes. Pass mapped, clocked register blocks only.
The read helpers return unknown for a missing block or incompatible pad setup.

## Physical buttons

`tv_buttons_poll` reads the low six bits of PDWNC (`0x20028000`)
at `+0x374` and `+0x384`. The board table at `0x4c0a78` holds seven
16-byte entries with channel, high limit, low limit and button mask.
The inclusive comparison is at `0x1ed628`. Mapping the events at `0x1edee6`
back through the remote command table at `0x34d130` gives the following
[Vizio NEC commands](https://firmwarefile.org/en/remotes/vizio/vizio/).

| Side button | ADC | Counts | NEC hex | Dashboard |
| --- | --- | --- | --- | --- |
| Power | 0 | 4–14 | 08 | Power request |
| Menu | 0 | 19–29 | 43 | Select |
| Input | 0 | 34–44 | 2F | Inputs or back |
| Volume − | 4 | 3–13 | 03 | Previous |
| Volume + | 4 | 17–27 | 02 | Next |
| Channel − | 4 | 32–42 | 01 | Next |
| Channel + | 4 | 46–56 | 00 | Previous |

The scanner requires ADC enable bits 0 and 4 at `+0x304`, a 30 ms
release on both ladders, then 30 ms of one button. Holding a button at
boot or through a second confirmation cannot generate another press.
The default read-only driver assumes the ADC keeps refreshing. Check
that both values change during the handoff before relying on the keypad.
The remote uses the separate IR receiver driver in `mt5387.c`.

When the board grants exclusive access to both enabled key channels,
`tv_buttons_refresh` clears their low six bits as in `0x1e7c3c` and
`0x1db85c`. It returns immediately so remote cancellation remains available.
The next poll reads both values after at least 85 µs. A latch still at
zero after 100 ms or a sample gap of 500 ms invalidates pending presses
and requires a new stable release. The timeouts are Diamond policy.

## Display and audio

`tv_av_read` reads the V2.19 defaults without changing power, gain or PWM.
CKGEN (`0x2000d400`) uses GPIO output, direction and input banks at
`+0x100`, `+0x110` and `+0x120` (`0x18191c`, `0x1818d6`, `0x18199a`).
PDWNC uses `+0x084`, `+0x080` and `+0x088` for GPIO 200 and up
(`0x1e7610`). Pad functions follow `0x223804` and `0x223778`.

| Signal | Default wiring | Application evidence |
| --- | --- | --- |
| LVDS power request | GPIO 79 high | `0x17b8b8`, `0x17aa78`, settings 81/82 |
| Backlight request | GPIO 81 low | Same routines, settings 78/80 |
| Headphones inserted | GPIO 49 low | `0x28811e`, `0x178a02`, settings 187/188 |
| Amplifier gate | GPIO 203 high | `0x1fea52`, `0x178a02`, settings 153/155 |
| Ambient light | ADC 3, PDWNC `+0x380` | `0x1e114c`, raw 0–63, disabled returns −1 |

The output latches indicate requests. They cannot confirm panel light or
speaker playback. The stock audio path can delegate to a codec. The board
still needs audio routing, volume, mute sequencing and optical output.

## Two HDMI inputs

* `tv_hdmi_power` reads source 5 V on GPIO 205 for HDMI 1 and GPIO 200
  for HDMI 2 (`0x2034ac`, `0x1e0ede`). A powered cable can carry no signal.
* `tv_hdmi_selected` reads GPIO 57 and 5. The pairs (1,0) and (0,1) select
  HDMI 1 and 2 respectively (`0x2b8a4e`, `0x1e0e32`). A selected HDMI
  port can coexist with another active TV input.
* `tv_hdmi_select` only changes an already configured external selector.
  Its caller must own both GPIO banks, quiesce the receiver and reacquire
  the source. The function leaves HPD, EDID, the scaler and audio untouched.
* `tv_hdmi_read` samples the enabled receiver (`0x20022c00`) for clock
  and sync at `+0x04` bits 17 and 16 (`0x202bd4`, `0x203672`). With both
  present, it reads the upper 16 bits of `+0x4c` for active pixels and low
  12 bits of `+0x50` for active lines (`0x203a8c`, `0x203aac`). Mode 1
  at `+0x08` bits 5–4 doubles the pixel count. Interlace is `+0x54` bit
  10 (`0x203b6a`), so a line count can represent one field. These field
  names also appear in a [related MediaTek receiver header](https://github.com/balika011/lge_webos_boot/blob/master/kdriver/target/mt53xx_com/53xx_com_driver/nptv5399/inc/hw/hw_hdmi.h).

### EDID research from macOS

`tools/edid` uses Python 3 and the Xcode command line tools. It compiles
[the IOKit bridge](../tools/edid_macos.c) in a temporary directory. The
file commands also run on other hosts with Python 3. For live access the
external AppleDisplay must have one framebuffer I²C bus. The tool excludes
the built-in panel. Run `list` again after reconnecting because the registry
ID can change.

The following session stops at a preview. Substitute the ID from `list`
and use new filenames for each capture.

```sh
tools/edid list
id=0x100014166
tools/edid status "$id"
mkdir -p firmware/backups/edid
tools/edid read "$id" firmware/backups/edid/original.bin
tools/edid inspect firmware/backups/edid/original.bin
tools/edid edit firmware/backups/edid/original.bin firmware/backups/edid/demo.bin --name Diamond
tools/edid write "$id" firmware/backups/edid/demo.bin
```

`status` checks the live EDID and sends only DDC/CI Get VCP requests for
power mode, brightness and white backlight level. The two protocols share
the connection. A display can return its EDID without answering DDC/CI.
An unavailable reading leaves the panel state unknown. The command exits
with a nonzero status when it gets no valid feature replies.

`read` compares the direct DDC response with the macOS cache. If IOKit
denies bus access, `read --cached` saves only the registry copy. Live
access supports 128 and 256 bytes. Validation checks the EDID 1.x header,
extension count and every block checksum. It cannot establish whether
the TV accepts advertised modes. The name edit preserves all timings and
extension bytes.

On this Intel Mac, the M260VA-MX reported `VIZ0067`, EDID 1.3, with one
CTA extension. Both blocks matched macOS and passed their checksums.
The decoded V2.19 P935 payload contains three valid 256-byte images at
file offsets `0x5944b4`, `0x5945b4` and `0x5946b4`. All identify as
`MTK LCDTV` and differ from the live capture. Keep a separate capture
for each HDMI input.

**Persistent programming is experimental.** DDC reads succeeded. The
adapter's write support, the TV's storage type and its write protection
remain unknown. Confirm the hardware and have an independent recovery
method before attempting a write. An interrupted write may leave the
input undiscoverable, and this tool requires a valid starting EDID.

The `write` command only programs with `--apply`, `--expect` set to the
current SHA-256 from the preview, and `--backup` pointing to a new file.
It requires the same size and identity bytes 8–17, verifies the backup,
then reads the original again. It assumes a byte-addressed EEPROM at
DDC address `0x50` with a one-byte offset, as in the
[24LC02B protocol](https://ww1.microchip.com/downloads/en/DeviceDoc/24AA02-24LC02B-24FC02-Data-Sheet-20001709K.pdf).
It writes only changed bytes, waits 10 ms after each, and checks each byte
and the complete image. It stops on the first error without retrying or
attempting a rollback. After a successful write, reconnect and capture
again to check persistence.

Run `python3 -m unittest discover -s tests -p test_edid.py -v` for the
simulated EEPROM tests.

## Broadcast receiver and remaining sources

`tv_tuner_set` supports the PLL commands found for TCL DA58CT
(`0x2fca88`, `0x2fcaca`) and LG TDVWH810F (`0x2fd030`, `0x2fd076`).
The caller must identify the module and supply the dedicated tuner I²C
transport at 7-bit address `0x61`. Both variants use 44 MHz IF and
62.5 kHz steps. Supply the digital center or NTSC-M picture carrier
in kHz. The latter adds 1.75 MHz to obtain the center. Supported centers
start at 53 MHz and exclude 866 MHz and above.

`tv_tuner_pll_lock` reads bit 6 of the status byte (`0x2fce24`,
`0x2fd3d2`). A locked oscillator alone cannot confirm a channel.
Live TV still requires a board bus driver, IF and AGC setup, ATSC/QAM or
analog demodulation, decoding and display routing. AV, component and RGB
appear in the stock source order. Capture for these inputs still needs a
board service. USB media and the update reader use separate code.

Run `make test-vizio-drivers` for the host checks. `test_hardware.c`
uses register arrays and an I²C fixture. The tests cover key debounce and
timer wrap, pin direction and mux checks, both HDMI selections, progressive
and interlaced readings, PLL command bytes, status and transport errors.

## Entry from the V2.19 loader

The decoded X935 loader calls the P935 program with its entry address
in `r0`. The launcher recognizes `0x10000` and ignores `r1` in this case.
It expects supervisor mode with the MMU and data cache disabled. The
diagnostic assumes 64 MiB of RAM and a 27 MHz timer. It uses 32–48 MiB
for Linux staging and reserves 48–64 MiB for the on-screen display.
The physical handoff state, available memory and DMA activity are unverified.

The loader and main firmware agree on six 1366 × 768 panel profiles.
The panel setting refers to a separate EEPROM location at `0x39f`.
The NOR backup alone does not establish which profile is active. The
startup path leaves panel power and timings alone. It looks for both
power requests and an enabled OSD1 region in the reserved memory. If
present, it draws the splash and describes the framebuffer to Linux.
Otherwise the diagnostic leaves the framebuffer disabled. A visible
Vizio logo in stock firmware does not establish when OSD1 becomes active.

## Warm handoff to Linux

`make vizio-drivers` cross-compiles the ARM926EJ-S library and checks
that it links. `mt5387_start` expects an initialized OSD1 display plane
at `0x20021100`, a running BIM timer 2, IR and board services. The
display code accepts a single RGB565 or ARGB8888 region in an exclusively
owned OSD arena. It keeps the existing timing, panel and backlight.

The USB host driver expects a powered and quiescent controller. In the
V2.19 main image the descriptor at `0x75602c` identifies the block at
`0x20029000`. The PHY check at `0x2de44e` reads the ID at offset
`0x420`. The transmit and FIFO paths at `0x2d70a6` and `0x2d7638` use
the core at offset `0x800` and byte count at `0x6ec`. The board owner
must supply the clocks, PHY, VBUS, distinct TX1/RX2 FIFOs and exclusive
access with USB interrupts and DMA stopped. The reader uses the
[USB bulk-only transport](https://www.usb.org/sites/default/files/usbmassbulk_10.pdf)
to read a single mass storage drive. QEMU uses a separate OHCI driver.

The board supplies a page-aligned RAM window above or at 32 MiB with
no loader, stack, USB staging area or active buffers in it. The handoff
checks the TV's 64 MiB profile and refuses to overwrite the OSD. Offsets
are relative to the start of that window.

| Offset | Use |
| --- | --- |
| 0 | ARM zImage of up to 4 MiB |
| 4 MiB | Space reserved for decompressor BSS, stack and heap |
| 5 MiB | Private device tree with the actual timer rate and display |
| 6 MiB | Gzip initramfs and diagnostic PID 1 |

The board must reserve the whole OSD arena, including its descriptors,
outside the low 16 MiB. The handoff fills in the live framebuffer address,
stride and format, then calls the board's `quiesce` callback to prepare
for [ARM Linux entry](https://docs.kernel.org/arch/arm/booting.html).
The CPU must be in supervisor mode with identity-mapped code and stack,
MMU and data cache off, and DMA stopped apart from the reserved display.

`make vizio-kernel` builds the MT5387 machine description, primary BIM
interrupt controller and timer drivers. Timer 0 uses IRQ 3 for clock
events. Timer 2 counts down as a clock source. The register layout
is consistent with a [related BIM header](https://github.com/icplus/Umind-eCos-mt7628/blob/master/ra305x_ap_adv/ra305x_router/drivers/usbhost/include/inc/x_bim.h).
The actual board must establish the counter rate (27 or 54 MHz).
The [signed RAM test](emulator.md#signed-ram-diagnostic-for-a-running-diamond-loader)
prepares this tree and then runs Linux with QEMU peripherals. The
MT5387 interrupt delivery, clock rate and display still need hardware tests.
