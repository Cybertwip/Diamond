# Hyper64

One launcher sets a physical payload budget for **RAM64**, **CPU64** and
**VRAM64**. The shared block store exposes up to **16×** that budget. For
example, 64 MiB gives a 1 GiB logical limit across the three namespaces.
The actual capacity depends on compression. Random data may exhaust the
backing store much earlier. The limit excludes metadata, temporary buffers
and the rest of the application.

RAM64 stores application data, CPU64 stores reusable CPU data, and VRAM64
stores CPU-accessible copies of graphics or accelerator data. Applications
must synchronize GPU work before staging bytes. Hardware memory sizes,
processor caches and GPU memory reporting stay unchanged.

## Build and run

Run `make hyper` from Diamond. Use `make test-hyper` for packaging checks.
The output directory remains `build/package/hyperram/`.

| Target | Package | Requirements |
| --- | --- | --- |
| `make hyper PLATFORM=macos` | `Hyper64.app`, `Hyper64-macOS.zip` | Xcode Command Line Tools. The universal app runs on macOS 14+. |
| `make hyper PLATFORM=windows` | `Hyper64-Windows.zip` | Go 1.23+ and MinGW windres. Run `Hyper64.exe` on x64 Windows. |
| `make hyper PLATFORM=linux` | `Hyper64-Linux.zip` | Go 1.23+. Run `./Hyper64` on x86-64 Linux with Zenity for GTK dialogs. The CLI works without Zenity. |
| `make hyper PLATFORM=android` | `Hyper64-debug.apk` or signed `Hyper64.apk` | Go 1.24+, SDK 36, build tools 36.1.0, NDK r28+, JDK for signing, and librsvg2-bin on Linux. Android 8+ on ARM or x86, 32 or 64 bit. |

The default targets are Windows and Linux, plus macOS on Apple hosts and
Android when the SDK is detected. Set `ANDROID_SDK_ROOT`, `ANDROID_BUILD_TOOLS`
or `ANDROID_NDK_HOME` to override the defaults. The desktop launchers run
without a Java installation.

The Android NativeActivity combines the launcher and LAN worker in the same
APK. It contains native libraries and no DEX. Keep the app visible while
sharing with Conquest. Leaving the app stops the worker. The Android package
uses the existing RAM64 worker package ID and signing settings. A compatible
target must consume the budget from the launch intent. Android isolates each
app's heap.

## PowerEngine, Intelligence and Conquest

PowerEngine and its inference workers include the native Hyper64 runtime.
Launch a rebuilt editor or Conquest normally. Each process detects its
physical memory limit and allocates compressed backing on demand. In the
editor, **Project Settings** shows the Hyper64 mode, limits and live
RAM64, CPU64 and VRAM64 data sizes. Set `HYPER64_PHYSICAL_MB` to lower
the limit or `POWER_HYPER64=0` to disable the built-in cache.

Axmol can also use the desktop launcher for CPU64 and VRAM64. The launcher
shows cumulative block writes, including writes for resources later freed.
CPU64 holds decoded pixels and immutable buffer copies. VRAM64 can release
idle file textures and re-upload their pixels on demand. GPU allocations
that are still in use stay resident. The inference workers share a native
budget among streamed weights, CPU prepack and accelerator staging caches
within each worker.

On macOS the optional [native allocator](macos/README.md) also handles
eligible heap allocations in compatible processes. Use trusted builds and
disposable workloads.

## Test a program

The exhaustion test writes distinct compressible patterns, checks rejection
at the logical limit and compares every byte on readback. Start small. The
Windows, Linux and Android test distributes pages across all three namespaces.
The macOS test uses the native allocator.

From the extracted Linux package, try the supplied C client. On Windows use
MinGW, add `-lws2_32`, and run the corresponding `.exe` files.

```sh
cc Client.c -o client
./Hyper64 --run 16 ./client "two words"
./Hyper64 --test 16
```

All platforms supply `HYPER64_HOST_BYTES`, `HYPER64_PHYSICAL_MB`,
`HYPER64_PHYSICAL_BYTES`, `HYPER64_FACTOR`, `HYPER64_MB` and
`HYPER64_BYTES`. The legacy `HYPERRAM_` names are still supplied. Desktop
values are decimal environment strings. Android byte counts are long intent
extras and the other values are integers.

On desktop, `hyperram.h` exposes `hr_open`, `hyper64_put`,
`hyper64_read`, `hyper64_trim` and `hr_close`. Choose `H64_RAM64`, `H64_CPU64`
or `H64_VRAM64`. Each index selects one 256 KiB block in that domain.
The original `hr_put`, `hr_read` and `hr_trim` address RAM64. Reads of
unwritten or trimmed blocks return zeros. A rejected write leaves the old
contents intact. On macOS the header and sample are in the app's
`Contents/Resources` folder and blocks use the in-process allocator.
On Windows and Linux one client at a time can connect on loopback. Keep
`HYPERRAM_PORT` and `HYPERRAM_TOKEN` private. The store expires on child exit.
