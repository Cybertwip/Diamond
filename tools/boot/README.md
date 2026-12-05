# MVIIFlash firmware payload

Copied from the existing Power Engine Release build for ARMv7 MediaTek J36 Ultra, dated August 17, 2026. Its original license terms apply. It has not been hardware-tested in this migration.

SHA-256: `233de28ca0ae90721727f6c1011010a185c230b07589c106c9cdc1bb667a2356`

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

The local build produces `build/stage/mvii-flash/MVIIFlash.bin` (23,960 bytes in
the verified Clang 22.1.4 build). Its source regression passes and the
linker enforces the 128 KiB SRAM budget. The bundled 43,432-byte release
payload remains the default because its exact source revision is unknown
and the rebuilt payload has yet to be validated against hardware.

Use `-mtk-feed-payload tools/boot/MVIIFlash.bin` from the MixOS repository root when the MTK feed backend is appropriate.
