# GSV1201S HDMI receiver prototype

This project uses the `32#_GSV1201S_3in1_PD_V1.6` adapter as the **last stage**
of a display. It leaves the converter's embedded firmware intact.

The photographed board exposes separate cable pads for USB 2.0 D+ and D−
(`A6` and `A7`) and the high-speed pairs. The visible routing suggests a USB-A
pass-through. Continuity has not been measured. The [GSV1201S specification,
section 1.3.1](https://www.onwaytech.com/static/upload/file/20231213/1702437265597444.pdf#page=5)
shows a DisplayPort video input and a separate USB 2.0 Billboard function.
It documents no interface for sending pixels over USB to the HDMI transmitter.
The chip's instruction set, memory map, programming interface and pixel input
would need to be established before targeting its internal MCU.

## Bench setup

1. Plug the adapter's captive USB-C cable into a host with DP Alt Mode.
   Connect the HDMI monitor to the adapter.
2. Connect the J36 OTG port to the host over USB data. The adapter's USB-A
   port can serve as this connection if the J36 enumerates there.
3. For live video, run a J36 board build containing the `video-dvf1` debug capability. Select
   PC Mode with USB Debug and use a paired host. The viewer occupies the debug
   port while running. Close it before using OTA or deployment tools.

Build and check the receiver from the repository root with SDL2, Arm GNU
Toolchain, Python 3 and QEMU installed.

```sh
make test-gsv1201s
./build/gsv1201s/receiver-sdl --list
./build/gsv1201s/receiver-sdl --bars
./diamond-debug video --follow | ./build/gsv1201s/receiver-sdl
```

The bars exercise the encoder, decoder and host screen for five seconds
without a connected J36. The last command opens a live window.
Add `--display INDEX` to the receiver
command to select a specific fullscreen display. Escape exits. To save a
single frame, run `./diamond-debug video > frame.dvf`. On the handheld,
`diamond-mirror -w` can also produce a stream without the debug transport.

## Porting the receiver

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

`receiver-versatilepb.elf` targets the ARM Versatile/PB emulator only.
The test uses a virtual UART to feed the decoder and checks PL110 scanout.
It does not measure physical USB throughput or HDMI timing. Never flash
this ELF to the adapter or handheld.
