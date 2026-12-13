# x86 applications on ARM

Select the emulator by the **ARM userspace ABI**. A 64-bit CPU running an
ARMhf image still uses Box86.

| Diamond userspace | Source | Linux guests | Build command |
| --- | --- | --- | --- |
| ARMhf | [Box86](box86/) | i386 | `make x86-runtime ARCHITECTURE=32 -j12` |
| AArch64 | [Box64](box64/) with Box32 | x86-64 and experimental i386 | `make x86-runtime ARCHITECTURE=64 -j12` |

The ARM64 build uses one AArch64 executable with the ARM dynamic recompiler
and [Box32](box64/docs/COMPILE.md) enabled. It uses native 64-bit host
libraries and works without an ARMhf userspace. Launch a Linux guest with
`/usr/bin/box64 ./program`. Some applications also need their own x86
libraries. The component build installs no system handlers or bundled guest
libraries on the host.

On Linux with x86-64 GNU binutils, run the exit-status regression test
with `DIAMOND_TEST_BOX64=/usr/bin/box64 python3 tests/test_box64_execution.py`.
The variable can also contain a QEMU command followed by the Box64 path.
The test checks both guest widths with the dynamic recompiler on and off.

## Proposed Windows runtime for ARM64

Use an x86-64 [Wine WoW64 build](box64/docs/WINE.md) under Box64 for both
PE32 and PE32+ applications. Wine handles the 32-bit Windows environment,
so the Windows path can operate independently of experimental Box32.
Box64's CMake `WOW64` option produces a separate PE component for a different
Wine configuration. Diamond builds the Linux executable here.

Before enabling Windows on an ARM64 board, stage and verify Wine and its
dependencies, update the deploy validator and launcher for both PE widths,
and test both on the device. The current ARMhf boards retain their existing
Box86 and i386 Wine path.

## Box64 source snapshot

| Item | Value |
| --- | --- |
| Release | [v0.4.4](https://github.com/ptitSeb/box64/releases/tag/v0.4.4) |
| Revision | [`2f130fab1d6e1a4ee8a71dc60cfdfcc839ad192a`](https://github.com/ptitSeb/box64/commit/2f130fab1d6e1a4ee8a71dc60cfdfcc839ad192a) |
| Archive | [Box64 source ZIP](https://codeload.github.com/ptitSeb/box64/zip/refs/tags/v0.4.4) |
| ZIP SHA-256 | `71585e05c2f74e32bed783c55e52facf0ed52e9fd64abf39f47240db35cc1e89` |
| License | [MIT](box64/LICENSE) |

Diamond moves `_GNU_SOURCE` above the first system header in
[`wrappeddbus.c`](box64/src/wrapped/wrappeddbus.c) so glibc declares
`vasprintf` when cross-compiling with GCC 15. The [interpreter](box64/src/emu/x64run.c)
also checks for termination immediately after an i386 system call so it stops
at `sys_exit` even when the dynamic recompiler is disabled.

To update, extract the release ZIP into a temporary directory, check the ZIP
comment against the upstream commit and record its SHA-256. Compare the
extracted directory with `apps/box64/` and preserve any local patches.
The upstream ignore rules omit prebuilt shared libraries from version
control. Diamond builds from the local sources in a separate working copy
so wrapper generation leaves the vendored tree untouched.
