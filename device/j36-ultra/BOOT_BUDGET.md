# J36 r22 boot-image budget

The J36 BOOTIMG partition is **9 MiB (9,437,184 bytes)**. Both the ARM kernel
and the compressed initial ramdisk share that space, including the Android
header, the two MediaTek component headers, and page alignment.

The reported r22 build had 1,316,352 bytes available for its ramdisk. Its
smallest compression attempt was 1,505,220 bytes, exceeding that allocation
by 188,868 bytes. Trying more ramdisk codecs did not change the kernel's share
of the partition.

The build now explicitly selects `CONFIG_KERNEL_XZ=y` instead of inheriting
gzip from `multi_v7_defconfig`. An ARM zImage contains its own decompressor;
the LK bootloader continues to load the normal ARM zImage. No partition size
or flash bound is increased. The dashboard, button recovery, diagnostics and
boot modules remain in the initial ramdisk. The ramdisk packer still selects
the fastest enabled codec that fits the space left by the actual new kernel.

Rebuild from the updated source with the existing build inputs and signing
configuration:

```sh
DIAMOND_JOBS=16 make j36-ultra
```

The incremental kernel build applies the new configuration automatically;
deleting the VM or application caches is unnecessary. A direct invocation of
`build-usb.sh` with old gzip-kernel artifacts now stops before rebuilding the
applications and asks for the full board build.

The completed build writes `boot-layout.json`, containing the actual kernel
and ramdisk sizes, padded sizes, remaining partition space and final boot-image
size. The common pipeline retains it in `build/reports/arm/j36-ultra/` and
checks its hash with the other build artifacts. Every image still passes the
9 MiB limit immediately before publication. A ramdisk that exceeds its
calculated allowance by even one byte is rejected.

XZ changes the kernel's boot-time decompression cost. It does not change the
running kernel's instruction optimization or remove drivers to recover space.
Actual J36 boot time and the final size from the user's full VM build still
require measurement on that build and device.
