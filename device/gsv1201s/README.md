# GSV1201S HDMI receiver prototype

This project uses the `32#_GSV1201S_3in1_PD_V1.6` adapter as the **last stage**
of a display. It leaves the converter's embedded firmware intact.

Start with `./flash gsv1201s probe --compare` on a DP-capable computer.
Follow the two prompts to isolate the adapter and HDMI monitor from
devices already present. The [flash guide](../../docs/build-and-flash.md#gsv1201s-usb-c-to-hdmi-adapter)
explains which checks are available and why hardware writes are disabled.

## Video and data paths

On the March 2024 board, the back traces near `A6` and `A7` appear to run
toward USB-A. On the component side, two pairs near `A2/A3` and `B11/B10`
appear to reach the converter through four series components. Separate
traces lead from the converter to the center HDMI socket. These are photo
observations. Continuity has not been measured. The [GSV1201S specification,
section 1.3.1](https://www.onwaytech.com/static/upload/file/20231213/1702437265597444.pdf#page=5)
shows a DisplayPort video input and a separate USB 2.0 Billboard function.
It documents no interface for sending pixels over USB to the HDMI transmitter.
The chip's instruction set, memory map, programming interface and pixel input
would need to be established before targeting its internal MCU.

To check the routing on this board, unplug **all** cables and power sources.
With a multimeter and a USB-A breakout, check the two expected connections
from [USB Type-C table 3-19](https://www.usb.org/sites/default/files/USB%20Type-C%20Spec%20R2.0%20-%20August%202019_0.pdf#page=86).

| Cable pad | USB-A contact |
| --- | --- |
| A6 (D+) | 3 (D+) |
| A7 (D−) | 2 (D−) |

Continuity on both supports a direct data path to USB-A. To check for a
branch to the converter, also check A6 to chip pin 41 and A7 to pin 40
if the pads can be identified and reached individually. A missing connection
could indicate a switch or different routing. Even a connection to the
chip's USB pins would only establish wiring.

### Chip reference for tracing

[Figure 12 of CN119357101A](https://patentimages.storage.googleapis.com/1c/67/c0/c16c58a6e2436c/CN119357101A.pdf#page=18)
uses the same chip in a different design. The following are package pin
numbers. The unlabeled round pads beside the converter on this adapter
have no confirmed assignment.

| Function in the reference schematic | GSV1201S pins |
| --- | --- |
| USB D+, D− | 41, 40 |
| DisplayPort lane 0 and lane 1 (−/+) | 43/44 and 46/47 |
| DisplayPort AUX (+/−) | 5/6 |
| HDMI clock, data 0, data 1, data 2 (−/+) | 13/14, 16/17, 18/19, 21/22 |
| Multiplexed JTAG signals, reset | 30, 31, 32 |
| Multiplexed I²C clock/data, UART transmit/receive | 33/34, 35/36 |

For a future MCU port, first map the round pads to those pins with power
removed. Leave them undriven until the I/O voltage, active pin functions
and vendor programming procedure are known.

### Programming the converter

[Acroview's AP8000 software support table](https://www.acroview.cc/rjgx/5189.html)
lists GSV1201S in a 6 × 6 mm QFN48 package with socket `QFN48(6x6)-AG145`.
That entry describes a chip fixture. It gives no in-circuit programming
sequence for the populated adapter and no way to upload firmware via its
USB-C cable. Keep the chip on the board. Confirm the board revision, obtain
the stock image and recovery instructions, and establish whether Acroview
or the board vendor supports this board in circuit before connecting a
programmer. The prototype has no MCU binary for this chip.

## Bench setup

```text
J36 USB Debug ──USB 2.0──► Linux host ──DP Alt Mode──► GSV1201S ──HDMI──► monitor
```

1. Plug the adapter's captive USB-C cable into a host with DP Alt Mode.
   Connect the HDMI monitor to the adapter.
2. Connect the J36 OTG port to the host over USB data. The adapter's USB-A
   port can serve as this connection if the J36 enumerates there.
3. For live video, run a J36 board build containing the `video-dvf1` debug capability. Select
   PC Mode with USB Debug and use a paired host. The viewer occupies the debug
   port while running. Close it before using OTA or deployment tools.

On the host, build the viewer from the repository root with a C compiler,
Make and the SDL2 development package. The USB client needs Python 3,
OpenSSH's `ssh-keygen` and read/write access to the J36 serial device.
Pair once on each new host and accept the prompt on the J36.

```sh
make gsv1201s-viewer
./build/stage/gsv1201s/receiver-sdl --list
./build/stage/gsv1201s/receiver-sdl --bars
./diamond-debug pair
./diamond-debug video --follow | ./build/stage/gsv1201s/receiver-sdl
```

The bars exercise the encoder, decoder and host screen for five seconds
without a connected J36. The last command opens a live window.
Add `--display INDEX` to the receiver command to select a specific fullscreen
display from `--list`. Escape exits. During motion, the viewer reports decoded
updates per second and payload MiB/s on stderr. Unchanged frames are skipped,
so measure the 30 or 24 fps target on a continuously changing scene. To save a
single frame, run `./diamond-debug video > frame.dvf`. On the handheld,
`diamond-mirror -w` can also produce a stream without the debug transport.

## Porting the receiver

For a Linux companion with a cross toolchain, specify a separate output
directory and use the SDL2 headers and libraries from the target sysroot.
For example, with `SYSROOT` pointing to an armhf Debian SDK, run from the
repository root.

```sh
lib="$SYSROOT/usr/lib/arm-linux-gnueabihf"
make -C device/gsv1201s viewer OUT=../../build/stage/gsv1201s/armhf \
  CC="arm-linux-gnueabihf-gcc --sysroot=$SYSROOT" \
  SDL2_FLAGS="-I$SYSROOT/usr/include/SDL2 -I$SYSROOT/usr/include/arm-linux-gnueabihf -L$lib -Wl,-rpath-link,$lib -lSDL2"
```

The freestanding decoder in [receive.c](../common/usb-video/receive.c) takes
an ordered byte reader. The [wire format](../common/usb-video/stream.h) uses
640×480 RGB565, 32×16 tiles and either run lengths or raw pixels. The first
frame covers every tile. Unchanged frames carry no pixels. USB Debug answers
each `VIDEO-NEXT` poll with a length, including zero for a static screen.
Only the DVF1 payload goes to the decoder.

Provide 614,400 bytes of pixel staging memory, room for the decoder state
and one tile of stack scratch, plus a separate scanout buffer. Present only
after `DV_FRAME`. Restart with a full frame after an error. A standalone
receiver needs a USB host for this transport and a display transmitter.
Reusing this particular dongle requires native DisplayPort output from
the receiver. Hardware with its own HDMI transmitter can drive HDMI directly.

With the Arm GNU bare-metal toolchain and QEMU installed, run
`make test-gsv1201s` to exercise the sender, viewer and emulated board.
`receiver-versatilepb.elf` targets the ARM Versatile/PB emulator only.
The test uses a virtual UART to feed the decoder and checks PL110 scanout.
It does not measure physical USB throughput or HDMI timing. Never flash
this ELF to the adapter or handheld.
