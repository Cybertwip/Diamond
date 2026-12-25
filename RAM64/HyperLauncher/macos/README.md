# Hyper64 on macOS

Build with `make hyper PLATFORM=macos` from the repository root, using Xcode Command Line Tools with a recent macOS SDK. Open `Hyper64.app` on macOS 14 or newer. The script also creates `build/package/hyperram/Hyper64-macOS.zip`. Both Intel and Apple silicon binaries are included. The build is ad hoc signed for local use.

1. Choose a physical budget from 16 MB up to installed memory (implementation ceiling 1 TB) with the slider or its presets. The logical limit is 16× that amount. On a 16 GB Mac, the maximum is 256 GB logical. The default is 64 MB physical for 1 GB logical. Each MB represents 1,048,576 bytes and each GB represents 1,024 MB.
2. Click **Exhaustion Test** to start a dedicated process covering the full 16× logical pool. It fills every 256 KB block with an identifiable repeating pattern, requests one extra block, checks for rejection, and compares every byte on readback. The test requires actual compression and restoration to pass. The activity bar shows written blocks in yellow and verified blocks in amber. Stop cancels the test. The process releases its memory on exit and the panel retains the final counters.
3. To try a program, drop a trusted native executable or app bundle onto the launcher, or click **Choose**. Optionally enter arguments with single or double quotes and backslash escapes. Click **Launch**. The app starts the bundle's executable directly. There is no shell expansion. For interactive CLI programs launch from Terminal instead.
4. **Connected** confirms the allocator loaded. **In use** confirms the program made eligible allocations. A clean exit without any eligible request is reported separately. **Stop program** requests termination and may discard unsaved work. Closing the window stops a test but leaves a launched program running.

## Program interface

The program gets the host size as `HYPERRAM_HOST_BYTES`, the physical budget in `HYPERRAM_PHYSICAL_MB` and `HYPERRAM_PHYSICAL_BYTES`, the multiplier in `HYPERRAM_FACTOR` and the decimal strings `HYPERRAM_MB` and `HYPERRAM_BYTES` in its environment. These indicate the requested logical capacity. Ordinary OS queries continue to report physical RAM. Child processes may inherit these size variables. Only the selected process receives the allocator configuration.

To confirm that the allocator loaded and read current capacity, look up these optional functions with `dlsym(RTLD_DEFAULT, name)`. All three return `uint64_t`.

- `hyperram_physical_bytes()` returns the selected physical payload budget.
- `hyperram_capacity_bytes()` returns total logical capacity.
- `hyperram_available_bytes()` returns capacity less reserved blocks. Fragmentation can limit the largest contiguous allocation.

The same numbers appear in the launcher. Labels for cache and storage count active uncompressed blocks plus backing slots in use, excluding metadata, free slots and normal process memory. The space ratio divides touched bytes by this sum.

## Limitations

This experimental allocator is intended for disposable workloads and trusted native builds. Save your work first. System, privileged, sandboxed and explicitly restricted executables remain excluded. Hardened apps are eligible only if their existing signature permits both dynamic loader environment variables and external libraries. PowerEngine’s local developer build already opts in through `PowerSuite.entitlements`. Hyper64 checks the selected executable’s signed permissions on every launch. The launcher does not change a program's signing policy or any machine-wide settings. Read [Apple’s description of loader environment restrictions](https://developer.apple.com/documentation/BundleResources/Entitlements/com.apple.security.cs.allow-dyld-environment-variables).

Large malloc-family requests from 256 KB up are rounded to 256 KB blocks. Small allocations, custom allocators, direct mappings, alignment above 256 KB, GPU buffers and stacks are outside the pool. The pager installs its handlers on the first managed allocation and forwards unrelated faults to the application's earlier handlers. A program that replaces the handlers again later, closes unrelated file descriptors, or forks without exec may fail.

For direct file reads during startup, new and resized buffers that fit in the hot cache are prepared before the allocator returns. They count as touched even before the caller writes them. Larger buffers are demand paged. An evicted block or a buffer larger than the cache can still cause a direct kernel I/O request to fail. Use a small ordinary staging buffer when developing applications that stream files into the pool. The launcher does not attach to existing processes. No external device, LAN service or disk-backed memory store is used.

Capacity is virtual and depends on compressibility. Below 256 MB the cache uses a quarter of the physical budget. At 256 MB and above it uses three quarters, capped at 1.5 GB. Threads can first-touch newly mapped contiguous buffers in parallel. Evictions and restores still run through a single pager. Cold blocks use LZ4 with raw fallback. The rest of the selected physical budget is available for backing slots. Cache and slot storage are allocated on demand. Metadata, temporary buffers, free slots and unrelated process allocations also consume RAM. Normal logical exhaustion returns ENOMEM. If the backing limit is reached during a page fault the child exits with code 74 to avoid silent data loss. A test pass with repeating data cannot predict how much random data will fit.

### PowerEngine and Ultimate

PowerEngine's native Hyper64 cache runs on ordinary launches. Rebuild the
editor and Axmol together. Launching through this app additionally routes
eligible heap allocations through the macOS allocator. New CPU64 and
VRAM64 blocks can be compressed immediately. The counters report accepted
blocks over the session, including blocks that have since been released.

Use **2 GB physical** for the tested Ultimate startup. This provides a 1.5 GB hot cache and a 32 GB logical limit. The guest runtime installs its own fault handlers during startup. Large active buffers must stay writable together or the guest can stop before its first frame. Use the [handover](../../HANDOVER.md) for a reproducible launch. The default 64 MB is for small workloads.

## Terminal and verification

```sh
launcher=build/package/hyperram/Hyper64.app/Contents/MacOS/Hyper64
"$launcher" --test 64
"$launcher" --run 64 /path/to/compatible/program "argument with spaces"
python3 RAM64/HyperLauncher/macos/tests/check.py
```

The CLI writes reports to stderr, preserves a failed child's exit code and returns a nonzero status for an unconfirmed or unused pool. The regression test compiles a separate C client, exercises both a native executable and an app bundle, checks capacity queries, multithreaded operations, raw and compressed blocks, overflow and cancellation, and rejects incompatible executables.
