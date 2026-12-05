# Original J36 Ultra Little Kernel

Local firmware input `lk.bin` was copied from
`Hardware/Virtua/Standalone/lk.bin`, the original LK used by that project's
documented framebuffer and custom boot.img handoff. It is 248268 bytes with a
512-byte MTK LK header and 247756-byte payload. SHA-256:

`91bb0d3512ac150ddf7a816a34117f215b9444a8983135d76025ce80f93a4e06`

Keep this file intact. `LK_STOCK_RECOVERY=1 make lk` verifies its digest and preserves every byte,
adding only trailing zero padding to the flash sector boundary and producing
`mixos-lk-stock-recovery.img`. The regular `make lk` builds the source port. It preserves
the original hardware initialization, charging policy, panel setup and kernel
handoff. The binary is a local firmware backup, with no established source
license or redistribution grant. It is excluded from Git; supply the same
local backup at this path when building on another host. The MixOS source
license does not cover this binary.
