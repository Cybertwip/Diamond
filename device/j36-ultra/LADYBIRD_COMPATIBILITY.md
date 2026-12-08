# Ladybird compatibility with the current Diamond targets

Checked on 8 December 2026 against official Ladybird commit
[`b4397215b63e87ad45ec455f4c61a5eb779e3328`](https://github.com/LadybirdBrowser/ladybird/tree/b4397215b63e87ad45ec455f4c61a5eb779e3328).

**The requested Firefox replacement is not completed. Current Ladybird cannot
build unchanged for either current Diamond ARM32 runtime.** J36 Ultra uses the
ARMv7 MT6592; the Alcatel Pixi 7 package currently uses an ARM32 kernel and
userspace. A Ladybird name or icon would not provide a working browser.

## Source-level architecture blockers

| Official source at the inspected commit | Requirement |
| --- | --- |
| [LibGC/NanBoxedValue.h](https://github.com/LadybirdBrowser/ladybird/blob/b4397215b63e87ad45ec455f4c61a5eb779e3328/Libraries/LibGC/NanBoxedValue.h), line 17 | An unconditional assertion requires pointers to be the same size as `u64`. ARM32 pointers are four bytes. |
| [LibGC/HeapRegion.h](https://github.com/LadybirdBrowser/ladybird/blob/b4397215b63e87ad45ec455f4c61a5eb779e3328/Libraries/LibGC/HeapRegion.h), lines 17–28 | The shared GC region is 32 GiB, with a 4 GiB low guard. |
| [LibGC/CompressedPointer.h](https://github.com/LadybirdBrowser/ladybird/blob/b4397215b63e87ad45ec455f4c61a5eb779e3328/Libraries/LibGC/CompressedPointer.h), lines 16–19 | Compressed-pointer decoding is checked against the complete 32 GiB region. |
| [LibGC/BlockAllocator.cpp](https://github.com/LadybirdBrowser/ladybird/blob/b4397215b63e87ad45ec455f4c61a5eb779e3328/Libraries/LibGC/BlockAllocator.cpp), lines 38–67 | The allocator requires at least 64-bit pointer-sized integers and temporarily reserves twice the region size for alignment. |
| [LibGC/PrimitiveStorage.h](https://github.com/LadybirdBrowser/ladybird/blob/b4397215b63e87ad45ec455f4c61a5eb779e3328/Libraries/LibGC/PrimitiveStorage.h), lines 34–41 | Backing storage defines a 4 TiB address region with a 32 GiB guard and compile-time checks. |

These are **virtual-address reservations**, not a claim that Ladybird needs
32 GiB or 4 TiB of physical RAM. They still cannot fit a 32-bit process address
space. A compiler probe using the project's ARM hard-float GCC confirmed
four-byte pointers and `size_t`; the equivalent pointer-width assertion fails
as expected. This was a focused compatibility check, not a full browser build.

Ladybird has an optional JavaScript JIT and an interpreter fallback, but turning
off `ENABLE_JS_JIT` does not remove these core GC and storage requirements.
An ARM32 port needs changes to value representation, compressed pointers,
allocator/address-space assumptions and associated Rust/C++ layouts, followed
by engine testing. Removing one assertion is insufficient. Changing the J36
build to ARM64 cannot make its ARMv7 CPU execute ARM64 code.

## Dependencies and installation size

The inspected [dependency configuration](https://github.com/LadybirdBrowser/ladybird/blob/b4397215b63e87ad45ec455f4c61a5eb779e3328/Meta/CMake/check_for_dependencies.cmake)
requires Qt 6.10 or newer for the desktop UI, exact ICU 78.3, Skia and additional
graphics, media, networking and data libraries. The official
[build instructions](https://github.com/LadybirdBrowser/ladybird/blob/b4397215b63e87ad45ec455f4c61a5eb779e3328/Documentation/BuildInstructionsLadybird.md)
explicitly identify Debian 13's Qt 6.8 as too old. The existing J36 Debian 13
ARMhf sysroot therefore also needs dependency work for any future port.

On a compatible target, Ladybird supports installing its runtime component
without development files and stripping its binaries:

```sh
cmake --install BUILD_DIR --component ladybird_Runtime --strip
```

The [install rules](https://github.com/LadybirdBrowser/ladybird/blob/b4397215b63e87ad45ec455f4c61a5eb779e3328/UI/cmake/InstallRules.cmake)
include the browser, helper processes, required libraries, resources and the
runtime dependency closure. This option does not make Ladybird ARM32-compatible.
The relevant [build options](https://github.com/LadybirdBrowser/ladybird/blob/b4397215b63e87ad45ec455f4c61a5eb779e3328/Meta/CMake/cmake_options.cmake)
also permit disabling tests, installed headers and selected optional features.

No complete Ladybird package was built for these boards, so this audit makes
**no claim that Ladybird would produce a smaller apps image or use less RAM**
than the packaged Firefox runtime. Image compaction can be implemented and
measured separately while retaining the working browser integration. A future
browser replacement must pass architecture, launch and complete dependency
checks before the project selects it.
