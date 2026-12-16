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

On Linux with x86-64 GCC, run
`DIAMOND_TEST_BOX86=/usr/bin/box86 python3 tests/test_box86_execution.py`
to check the libc calls used by Wine's i386 address parser and registry reader.
For a cross-build, set the variable to
`qemu-arm-static -L /usr/arm-linux-gnueabihf /path/to/box86`.
The fixture links a tiny i386 program without installing i386 system libraries.

On Linux with x86-64 GNU binutils, run the exit-status regression test
with `DIAMOND_TEST_BOX64=/usr/bin/box64 python3 tests/test_box64_execution.py`.
The variable can also contain a QEMU command followed by the Box64 path.
The test checks both guest widths with the dynamic recompiler on and off.

## Pixi 7 Windows runtime for ARM64

The experimental [Pixi 7 firmware profile](../docs/build-and-flash.md#experimental-pixi-7-arm64-build)
uses the Linux Box64 executable and x86-64 Wine 10. Wine provides WoW64 for
32-bit Windows apps. Box32 handles 32-bit Linux guests. Box64's CMake
`WOW64` option builds a separate Windows PE component and stays off.

The stager verifies matching signed Debian AMD64 and i386 Wine releases.
It packages the x86-64 Unix loader and server, both widths of Windows modules,
and the WoW64 DLLs in a compressed read-only filesystem. The supervisor mounts
it privately for a Windows launch. Deploy a directory with
`./diamond-debug install path/to/app --exec Game.exe`. Both PE32 and PE32+
use a per-app `prefix64` under `.diamond-windows` on the ext4 SD card.
The existing ARMhf Box86 and Wine32 path uses its original `prefix`.
Linux x86 apps keep the shared `.diamond-box86/apps` SD location.

The ARM64 profile needs hardware boot and guest execution tests before use
on a tablet. The standalone emulator command above only builds Box64.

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
