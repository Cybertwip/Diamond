# HyperRAM

Select a physical budget with the slider. The advertised Hyper RAM address space is **16 times that budget**. At 64 MB the program gets a 1 GB logical limit. At 16 GB it gets 256 GB. MB and GB use powers of 1024. The physical setting limits payload storage, not total process memory. Physical RAM is never multiplied. Compression varies with the data, so random bytes can exhaust backing before reaching the logical limit.

**Exhaustion Test** fills the entire 16× pool with a distinct compressible pattern for every 256 KB block. It checks that one more block fails and compares every byte on readback. Stop cancels the session. Start small. At large settings the complete test may take minutes and consume significant memory.

## Start the launcher

- **macOS 14+** — open `HyperRAM.app`. See the [native allocator details](macos/README.md) in the Diamond checkout. Use only disposable workloads and trusted builds that support custom allocators.
- **Windows** — extract the ZIP and run `HyperRAM.exe` (or `HyperRAM.cmd`) with Java 11 or newer installed.
- **Linux** — extract the ZIP and run `./HyperRAM` with a desktop Java 11 or newer runtime. Both desktop ZIPs support `java -jar HyperRAM.jar`.
- **Android 8+** — use the locally signed `HyperRAM-debug.apk`. Run the in-app test or choose an installed launcher activity. Android isolates app heaps. A compatible target can read the Intent extras and initialize its own HyperPool. A target which ignores those extras is unaffected. The test checks the Android heap allowance before attempting large settings.

## Launch interface

Every desktop launch sets decimal environment variables. Android passes the same names as Intent extras, with byte counts as long and other values as int.

| Name | Value |
|---|---|
| HYPERRAM_HOST_BYTES | RAM reported by the host |
| HYPERRAM_PHYSICAL_MB, HYPERRAM_PHYSICAL_BYTES | Selected physical budget |
| HYPERRAM_FACTOR | 16 |
| HYPERRAM_MB, HYPERRAM_BYTES | Logical capacity |

On macOS, eligible large malloc-family requests use the private pager. On Windows and Linux choose a native executable and optional quoted arguments. These programs can use the included `hyperram.h` block API. Unmodified programs receive the capacity values and continue to use the ordinary heap. The launcher reports when a program makes no pool requests. It never changes system RAM readings.

The desktop Java launcher owns the store and accepts one connection at a time on loopback only. The program uses `hr_open`, `hr_put`, `hr_read`, `hr_trim` and `hr_close` on zero-based 256 KB blocks. Each operation returns nonzero for success, except close which returns void. A read of a trimmed block returns zeros. A refused write preserves the previous contents. Use one thread per session. Keep the per-launch HYPERRAM_PORT and HYPERRAM_TOKEN private. Only run trusted programs. The launcher drops the pool when the child exits.

Try the included client from the extracted package. On Windows use MinGW and add `-lws2_32` to the compiler command.

```sh
cc Client.c -o client
java -jar HyperRAM.jar --run 64 ./client "two words"
java -jar HyperRAM.jar --test 64
```

## Build in Diamond

Run `make hyper` for Linux and Windows, plus macOS on Apple hosts and Android when the SDK is installed. Packages go in `build/package/hyperram/`. Run `make test-hyper` for builds and checks. Use `PLATFORM=macos`, `PLATFORM=linux`, `PLATFORM=windows` or `PLATFORM=android` to select one. Use a recent JDK, a host C compiler for checks, optional MinGW for the Windows .exe wrapper, Xcode Command Line Tools for macOS and the Android 36 SDK with build-tools 36.1.0 for Android. Set ANDROID_SDK_ROOT or ANDROID_BUILD_TOOLS for a different SDK location or build-tools version. The local Android debug key stays in build/stage. No board, network service or external checkout is required.
