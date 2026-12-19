# Vizio M260VA / M260VA-MX VGA service with a Mega 2560

**Experimental. The UART contacts, voltage, boot timing and NOR operations still
need validation on a physical TV.** Keep the TV disconnected while preparing
the Mega. The first TV test is receive-only. A failed single-bank write can leave
the TV unbootable. Have stable power and independent NOR recovery available.

## Prepare the Mega over USB

Disconnect the Mega from the TV and all Magnos equipment, including its power
stage. Upload replaces the existing sketch. Close any serial monitor. Install
Arduino IDE 2 or Arduino CLI with **Arduino AVR Boards** and use Python 3.10+
with PySide6 for the graphical app. Windows also needs `pyserial` for serial operations.
Set `ARDUINO_CLI` or `PYTHON` to override executable discovery.

```sh
make tools
build/package/tools/flash vizio-m260va-mx gui
```

In Finder, open `build/package/tools/Diamond Flash.app` and select
**Vizio M260VA / M260VA-MX**. The app watches for serial ports without
opening them. It selects a single port automatically. Confirm the port belongs
to the Mega, then use **Check build**, **Upload sketch** and **Probe**.
If disconnected, try **Rescan** and a known USB data cable directly to the Mac.
Check that macOS lists the board under USB in System Information.
The app and CLI share the same operations. Keep the packaged
`support/` directory beside `flash`. The repository launcher `./flash` accepts
the same commands. Building tools leaves the hardware untouched and excludes
private NOR images.

```sh
FLASH=build/package/tools/flash
"$FLASH" vizio-m260va-mx ports
"$FLASH" vizio-m260va-mx check
PORT=/dev/cu.usbmodem12301  # substitute the port reported for your Mega
"$FLASH" vizio-m260va-mx upload --port "$PORT"
"$FLASH" vizio-m260va-mx probe --port "$PORT"
```

Like Magnos, the uploader compiles a private copy of
[`M260VA.ino`](../../../firmware/vizio-m260va-mx/M260VA/M260VA.ino) for
`arduino:avr:mega:cpu=atmega2560`, runs
[Arduino CLI upload with verification](https://docs.arduino.cc/arduino-cli/commands-reference/arduino-cli_upload/)
and checks the running sketch over USB. A successful probe confirms the Mega
only. Unidentified adapters require you to check the physical USB port yourself.

## VGA pinout

Use an unpowered, fully wired DE-15 breakout at the TV's
[RGB PC connector](https://cdn.vizio.com/manuals/kb/legacy/m260va.pdf#page=25).
Check the molded numbers and continuity through the disconnected cable. Some
cables omit ID contacts. These are **mating faces**, wide edge up. The solder
side is mirrored. See the [female connector drawing](https://globalamericaninc.com/manuals/3301560.pdf#page=33).

![VGA socket and plug faces. Pins 12 and 15 are DDC. UART on 4 and 11 is unconfirmed. Verify ground on 5 or 10. Leave 9 open.](vga-pinout.svg)

| Pin | VGA function or service candidate | Connection |
| ---: | --- | --- |
| 1 | Red | Leave open |
| 2 | Green | Leave open |
| 3 | Blue | Leave open |
| 4 | ID / reserved | Possible UART pair with 11. Direction unknown |
| 5 | Ground | Verify the TV-side reference on this board |
| 6 | Red return | Leave open |
| 7 | Green return | Leave open |
| 8 | Blue return | Leave open |
| 9 | VGA +5 V | **Never connect to the adapter** |
| 10 | Sync ground | Verify the TV-side reference on this board |
| 11 | ID / reserved | Possible UART pair with 4. Direction unknown |
| 12 | DDC data (SDA) | Leave open. UART mode unconfirmed |
| 13 | Horizontal sync | Leave open |
| 14 | Vertical sync | Leave open |
| 15 | DDC clock (SCL) | Leave open. UART mode unconfirmed |

**Diamond uses a UART boot console.** The Mega sketch cannot program the
TV over the [VGA DDC I²C bus](https://pinoutguide.com/Video/VGA15_pinout.shtml).
The [CN105 sheet](https://www.manualslib.com/manual/3616384/Aoc-Vizio-M260va.html?page=37)
for 715G3711-M0F-000-0040 lists VGASDA_IN, VGASCL_IN and a VGA EEPROM.
The proposed UART mode on pins 12 and 15 needs separate board-specific evidence.

The [MT5387 sheet](https://www.manualslib.com/manual/3616384/Aoc-Vizio-M260va.html?page=33)
also identifies U0TX and U0RX. The available schematic text does not resolve
their routing through R191/R192 or establish directions on pins 4 and 11.
Continuity alone cannot confirm a pin's active mode or voltage. **Do not
drive either pair or try swapping wires.** Leave the shell and RGB returns
unused. Use only a verified signal reference on the isolated TV side.

### Confirm the electrical interface first

- Keep the TV closed. Follow the [service safety precautions](https://www.manualslib.com/manual/3616384/Aoc-Vizio-M260va.html).
  Have a qualified technician confirm the ground reference, logic levels and
  outbound signal with isolated high-impedance measurement equipment. Unplug
  power before changing connections. Avoid back-powering either device.
- The [Mega is a 5 V board](https://store.arduino.cc/products/arduino-mega-2560-rev3).
  Use a non-inverting, isolated logic UART interface with the correct voltage
  on each side and independent isolated TV-side power. Keep the grounds on
  their respective sides of the isolation barrier. See [TI's two-direction
  digital isolator specifications](https://www.ti.com/product/ISO6721) for the
  supply and signal constraints. Never use an RS-232 driver or direct Mega TX.
- Use [Serial1 on the Mega](https://docs.arduino.cc/resources/pinouts/A000067-full-pinout.pdf).
  Leave D0/D1 free for USB. The sketch expects 115200 baud, 8 data bits,
  no parity and 1 stop bit on both links.

![Isolated TV UART to Mega Serial1, showing the physically open return path during listening](mega-uart.svg)

| Confirmed TV signal | Through the isolated interface | Arduino Mega |
| --- | --- | --- |
| TV TX (U0TX) | TV → Mega | D19 / RX1 |
| TV RX (U0RX) | Mega → TV, disconnected for the first test | D18 / TX1 |
| TV signal reference | TV-side GND only | Mega GND to USB-side GND only |

## Test the TV connection

1. With power disconnected, wire **only the confirmed TV transmit path**.
   Physically disconnect the interface output toward the TV and D18. An
   external driver can still drive a line while the Mega pin is an input.
2. Choose **Listen only** or run the first command below. Apply TV power when
   prompted. The sketch waits up to 60 seconds for the MT5387 boot banner
   without enabling TX. Stop if it fails. A banner confirms only TV TX.
3. Power down before adding the transmit path. Independently verify TV RX
   on the correct board revision before connecting it. Run **Identify NOR**
   on a fresh cold boot. Each TV command requires its own boot at the prompt.

```sh
"$FLASH" vizio-m260va-mx listen --port "$PORT"
"$FLASH" vizio-m260va-mx identify --port "$PORT"
```

Identification requests the stock boot menu, checks the running X935 NOR
handlers and requires an 8 MiB map of 128 contiguous 64 KiB erase blocks.
If any check fails, stop. The TV may remain at the loader prompt afterwards.

## Choose the TV firmware

Use **Choose image** to override the suggested file. The app first looks for
the fitted Diamond P935 component, then `firmware/vizio-m260va-mx/VIZIO_M260VA.bin`.
If both are missing, the field stays empty and the picker remains available.

Run `make vizio-m260va` with the local stock backup and Diamond signing setup
to build the experimental TV component. After the ARM926 handoff tests pass,
the fit step exports `diamond-vga.p935`. The service tool checks the P935
checksum, warm entry and embedded Linux diagnostic, then checks the loader
and header on the live backup. It preserves the set's own non-firmware data.
Physical startup, panel initialization and recovery remain untested.

**Never select `diamond-virt.bin`.** That binary runs only in QEMU. USB `.pkg`,
Diamond `.ctw`, TPV records and standalone RAM diagnostics are outside this
workflow. To restore stock, select a **matching full 8 MiB VA NOR backup from
this set**. It must pass the [stock image checks](../../../device/vizio-m260va-mx/stock.py).
A valid file alone cannot establish compatibility with a particular TV.

## Back up, compare and program

```sh
IMAGE=build/package/armv5te/vizio-m260va-mx/diamond-vga.p935
"$FLASH" vizio-m260va-mx flash --dry-run --image "$IMAGE"
"$FLASH" vizio-m260va-mx backup --port "$PORT" --backup "$HOME/M260VA/original.bin"
"$FLASH" vizio-m260va-mx verify --port "$PORT" --image "$IMAGE"
```

**Check image** works offline. **Save backup** requires two identical reads,
writes a new private file, verifies it from disk and reports its SHA-256.
**Verify TV** compares the selected firmware area or the entire raw backup. Allow
hours for service at this baud rate and keep the computer awake. Store backups
privately, outside the repository.

Only proceed after confirming the board, backup and recovery method. Use
**Back up and flash TV** or the command below. Supply a fresh backup filename
for every attempt. Type `FLASH` when prompted. Both upload and flash accept
`--yes` for unattended confirmation.

```sh
"$FLASH" vizio-m260va-mx flash --port "$PORT" --image "$IMAGE" \
    --backup "$HOME/M260VA/before-programming.bin"
```

The tool first makes another verified backup. It rejects differences outside
P935 (`0x030000` through `0x5DFFFF` inclusive), preserving the loader,
resources, picture data and settings. It rechecks each changed block, verifies
the staged RAM contents, writes the block, then reads it back. It processes
the P935 header block last and verifies the complete NOR at the end. An
identical image causes zero writes. This is a single-bank operation. A power
loss can damage the installation even with the header written last.

After success, power down before disconnecting the adapter and boot normally.
If a write is interrupted or verification fails, keep the backup and log.
Avoid blind retries or power cycles. Use qualified recovery assistance.

## Protocol evidence and open checks

These values come from static inspection of the local V2.19 X935 loader
described in the [hardware notes](../../vizio-hardware.md). Offsets below are
relative to the decoded loader at `0x00D00000`.

| Offset | Evidence used by the adapter |
| --- | --- |
| `+0x520`, `+0x499C` | MT5387 boot banner and ESC boot-menu check |
| `+0x3740` | Console echo, CR execution and `DTV>` prompt |
| `+0x952C`, `+0x9586` | Word dump and RAM staging |
| `+0x1B46`, `+0x158E`, `+0x1654` | Erase map, NOR read and auto-erasing block write |

The running handler check hashes 4096 bytes at `0x00D01000`. The adapter
assumes the inactive P935 destination is available for two 64 KiB buffers at
`0x10000` and `0x20000` before application startup. Hardware tests still need
to establish console availability, timing, RAM availability and actual
read/write behavior on the target revision.
