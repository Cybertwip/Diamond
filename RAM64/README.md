# RAM64

RAM64 turns a set of ARM boards into a pool of memory and FP32 math workers.
Each board runs a freestanding ARMv7 program. The Android boot image carries
that program in the kernel slot and an empty archive in the ramdisk slot.
There is no Linux kernel, Android process, ADB service or device-side GUI.

**Bring-up status** — The three payloads run under QEMU. Physical boots,
USB controller initialization, storage and power management are unverified.
Keep the installed Diamond boot images in place. A normal boot of these
experimental images would leave the worker waiting for a mailbox producer
that the existing bootloaders do not supply.

## Try the solver

From the Diamond root on a Mac with Python 3.10+, a C compiler, the
`arm-none-eabi` GCC toolchain and `qemu-system-arm` on PATH, run

```sh
make -C RAM64 demo
```

This starts [the solver](http://127.0.0.1:8764/) on loopback. It launches
three independent ARM guests, multiplies two generated matrices once, then
waits. Choose **Enter values** to provide actual rows or **Repeat** to keep
solving until **Stop**. Hover for zero-based coordinates. CSV includes all
values even when the heatmap is sampled. Ctrl+C closes the server and guests.

* `make -C RAM64 native` uses the host C compiler and Python alone. It runs
  the same math and protocol code in three local test processes.
* `make -C RAM64 test` builds the raw images and runs the available tests.
* `make -C RAM64 check` packs all boards, tests the containers and performs
  offline dry runs through the Diamond flasher for J36 and Pixi. This needs
  the flasher and an existing matching Pixi 7 ARM32 Diamond boot image.
* `python3 RAM64/samples/solver.py --demo --http 8765` uses another local
  port. The demo enables QEMU semihosting for the test monitor, so only use
  your own local builds.

Speed includes the round trip to the worker. Card speed covers its most
recent tile. The output panel measures the full job. Load measures time
spent transferring data and computing during the preceding two seconds.
Totals count completed tiles. Simulated rates depend on the host computer.

## Build and inspect the boot images

```sh
python3 RAM64/build.py --pack
# For a different matching Pixi 7 QCDT source, use
# python3 RAM64/build.py --pack --pixi-boot /path/to/alcatel-pixi7/boot.img
```

Outputs are in `build/ram64/<board>/`. Each includes `worker.elf`,
`worker.bin`, `image.json` and, with `--pack`, `boot.img`. The JSON file lists
the entry, addresses, pool size and hashes. Only use a container if its
SHA-256 matches the current manifest. A raw build does not refresh boot.img.

| Board | Container and physical entry | Initial RAM pool | Physical interface |
| --- | --- | ---: | --- |
| J36 Ultra | MTK component headers, `0x80008000` | 24 MiB | Mailbox or optional UART0. One diamond frame in the MVII LK splash buffer at the normal address. |
| Alcatel Pixi 7 / 9006W | Qualcomm QCDT, `0x80008000` | 12 MiB | Mailbox. Leaves loader display state alone. |
| Joinet J13 | Raw ARM Image and uncompressed newc, `0x00008000` | 12 MiB | Mailbox. Leaves loader display state alone. |

The J36 header carries the literal `rdinit=/init` token required by
[Diamond LK](../MVII/lk/src/lib.rs). RAM64 ignores its command line. The
Pixi packer extracts only the device-tree table from the reference image.
The J13 packer verifies its output with the existing board parser.

### Flashing and rollback

**A real install replaces boot.** It would violate the requirement to keep
the current boot intact. The following checks are offline and perform no
device writes. Both commands must keep `--dry-run` for this stage.

```sh
./flash j36-ultra diamond --image build/ram64/j36-ultra/boot.img --dry-run
./flash alcatel-pixi7 diamond --image build/ram64/alcatel-pixi7/boot.img --dry-run
```

The tool reports the destination and checksum. The warning about differing
from the Diamond release is expected. A successful plan checks the image
and target layout. It cannot check the bootloader handoff or USB link.

* **J36 Ultra** uses BOOTIMG and the Diamond download path. The project
  documents Power + L1 while connecting the powered-off unit through OTG.
  A separate experimental `python3 RAM64/build.py --pack --j36-uart` build
  selects UART0 at reset. It replaces the J36 build outputs. Rebuild with
  plain `--pack` to restore the mailbox variant. This UART polls for input
  and needs a verified board connection. OTG alone does not provide UART0.
* **Pixi 7** uses the boot partition through Qualcomm EDL. A USB device named
  QHSUSB__BULK with ID `05c6:9008` is consistent with that mode. Verify the
  exact model separately. EDL cannot answer RAM64 math requests.
* **J13** uses NAND. Stock recovery (Volume Down with USB) manages
  `/misc/boot.img` as a file on the shared actb volume. The [J13 package
  verifier](../device/joinet-j13/package.py) requires the stock kernel hash.
  The current flasher accepts `--image` only for apps on this board. There
  is no supported RAM64 install through that path. Never write boot.img
  directly over actb.

Before any future installation, validate a temporary RAM launch on the
actual board, the return path to download mode, the transport, thermal and
battery handling, and a known-good device-specific boot backup and restore.
A persistent install needs a separate decision to replace boot or an
independent boot path. See [Diamond's board-specific recovery notes](../docs/build-and-flash.md).
There is no need to install apps, change LK, replace recovery or repartition
storage to run the simulator.

## Hardware handoff

The program expects a privileged 32-bit ARM handoff with accessible DRAM,
the MMU and data cache off, and VFPv3 available. It enables VFP, clears its
assigned pool and runs on the boot CPU. Other CPU cores, GPU, DSP and
controller SRAM remain untouched until a board port can establish ownership.
No task redraws the screen. The J36 path assumes the live 640 × 480 Diamond
LK framebuffer at `0x82700000`. The display can still require panel power.

* Entry **+0** normally publishes HELLO in the mailbox at load address +
  64 KiB and idles in WFE. A coherent external producer waits for state 1,
  copies a frame at byte 12, publishes state 2 with a memory barrier and
  signals an ARM event. It waits for state 1 again before reading the reply.
  An ordinary USB cable does not create this producer.
* Entry **+4** takes exact-length receive and send callbacks in r0 and r1
  and an optional trusted `struct resources *` in r2. See
  [worker.h](firmware/worker.h). Both callbacks return zero on success.
  The [QEMU monitor](firmware/monitor.c) demonstrates the contract. It is
  separate from the packed images. The simulator exercises this entry for
  interactive jobs. Cold-start tests exercise +0 at a relocated address.
* Entry **+8** selects the existing J36 UART0 code on that board. It falls
  back to mailbox on the other boards.

The host monitors dedicated RAM64 serial bridges. For a specified bridge use
`python3 RAM64/samples/solver.py --port /dev/cu.YOUR_BRIDGE --open`. Repeat
`--port` for multiple devices. Select only a dedicated RAM64 link running
at 115200 8N1. The dashboard requires a valid handshake and never deploys
firmware. Standard Diamond debug ports use a different protocol.

## Memory and storage

The host reserves the first 3 MiB of each node for the math buffers.
`Memory` maps the remaining RAM first, followed by each worker's private
temporary file. Offsets use 32-bit words. The mapping is volatile and bound
to the original workers. Rebuild it after a disconnect. Reads and writes
can cross nodes. A failed multi-node write may have partly completed.

A trusted monitor can provide a larger validated contiguous RAM span
beginning at `worker.ram`. For storage the firmware requests all
filesystem-available bytes rounded down to 4 KiB. The monitor must reserve
a new private zero-filled temporary file and release it on shutdown.
The worker reports zero spill space if the filesystem callbacks are missing
or reservation fails. Neither simulator ever requests the host's full disk.
Each simulated volume is capped at 128 MiB.

**Physical eMMC is currently unused.** J36 and Pixi need a board storage
controller and filesystem allocator to implement those callbacks. J13 needs
a NAND-aware equivalent. RAM64 has no raw-sector commands. Existing files,
boot, recovery and storage metadata must remain outside the pool.

## Host API and wire format

From the Diamond root after building, a small standalone client looks like this.

```python
from RAM64.host.ram64 import Fleet, Memory, decode, encode, solve

with Fleet("qemu") as fleet:
    nodes = fleet.snapshot()
    pool = Memory(nodes)
    pool.write(0, encode([1, 2, 3, 4]))
    a = decode(pool.read(0, 4))
    answer, counts = solve(nodes, "matmul", a, [5, 6, 7, 8], 2, 2, 2)
    assert answer == [19, 22, 43, 50]
```

`solve(nodes, op, left, right, m, n, k=0)` accepts flat row-major matrices.
Matmul uses M×K and K×N. Add and mul use equal shapes. Supply an empty right
operand for ReLU, SiLU, tanh-approximation GELU, softmax, RMSNorm and LayerNorm.
Normalization operates per row with epsilon 1e-5 and no affine parameters.
Bounds are 1–4096 rows and 1–512 columns or inner values. The scheduler
splits rows into tiles of up to 64, caches the right-hand matrix per worker,
and retries unfinished tiles on surviving workers.

Frames use eleven little-endian uint32 fields followed by up to 4096 FP32
words. The last header field is CRC-32 over the header with that field
zeroed plus the payload. Opcodes follow the enum in `worker.h`.

| Direction | Header fields in order |
| --- | --- |
| Request | magic `R6M1`, sequence, op, A, B, output, M, N, K, payload words, CRC |
| Reply | magic, sequence, op, status, RAM words, board ID, solved tiles, max payload words, max dimension, payload words, CRC |

HELLO returns a little-endian uint64 spill capacity in bytes. SAVE and LOAD
use A for the RAM word offset, B and output for the low and high halves of
the file word offset, and N for the count. Requests are range checked.
The protocol accepts math and buffer operations only.
