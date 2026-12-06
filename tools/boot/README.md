# MVIIFlash firmware payload

The bundled MVIIFlash.bin is built from the J36 source below. It requests the fastest supported SDR bus profile implemented by the board driver (8-bit, up to 50 MHz), checks invariant EXT_CSD fields over the negotiated bus and falls back to legacy timing if negotiation fails. Actual end-to-end write speed also depends on the card and USB transport.

The minimal source closure (26 files including the linker script) is now
vendored at `MVII/flash/`. Original source hashes and licensing are recorded
in `MVII/flash/PROVENANCE.txt` and `MVII/LICENSE.md`. MixOS has no build
dependency on a sibling OS checkout.

The local firmware rejects DRAM handoff during flashing and supports 64 KiB
feed chunks and MSDC bursts. Build it with Clang, LLD and LLVM objcopy:

```sh
make firmware
make firmware-check
```

The local build produces `build/stage/mvii-flash/MVIIFlash.bin`. The linker enforces the 128 KiB SRAM budget.

Use `-mtk-feed-payload tools/boot/MVIIFlash.bin` from the MixOS repository root when the MTK feed backend is appropriate.
