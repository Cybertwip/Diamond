# Diamond Hyper64

The J36 Ultra, Pixi 7 (ARM32 and ARM64), Joinet J13 mainline and Vizio
MT5387 diagnostic Linux builds include
`CONFIG_DIAMOND_RAM64=y`. The Linux driver creates `/dev/diamond-ram64` with
**16 times the physical memory visible to Linux** at driver initialization.
Diamond checks the disk identity and size, then activates it as swap at
priority 100. Processes use it through the normal Linux memory manager.
The driver formats only its newly allocated volatile disk.

On the J36 Ultra, `/init` activates RAM64 before looking for dashboard media.
The embedded dashboard can use it even when no apps volume is present.
This startup code ships in `boot.img`. Updating `apps.img` alone leaves it unchanged.

**Device Info** shows the logical Hyper RAM maximum and physical RAM separately.
`target (16x, offline)` means Diamond could not verify the kernel disk.
`max (16x, offline)` means the disk passed the capacity checks but Diamond
could not confirm it in `/proc/swaps`. An active disk shows `max (16x)`.
The stock J13 recovery build, standard emulator and third-party kernels can
still use the existing zram fallback when available. Ordinary swap and zram
do not count toward the Hyper RAM maximum.

The sparse page table omits zero pages and shares identical contents. The
RAM64 word codec compresses each distinct page and stores incompressible
pages verbatim. A replacement becomes visible only after storage succeeds.
The zsmalloc pool is capped at one quarter of physical RAM. Metadata also
uses memory. **16× is an address limit.** Actual capacity depends on the
workload. A full pool can refuse writes and the OS can run out of memory.
The swap header consumes one page. Linux can impose additional swap limits.

## CPU64 and VRAM64

The same driver provides `/dev/hyper64-cpu` and `/dev/hyper64-vram` for
CPU buffers and GPU staging data. An open descriptor owns a private sparse
map. Use aligned, page-sized positional reads and writes. Read unwritten
pages as zeros, write a zero page to trim it, and close to release all pages.
The codec, deduplication table and zsmalloc limit are shared with RAM64.
Both caches together are charged up to 1/16 of visible physical RAM,
including a conservative allowance for sparse mapping metadata. Rejected
writes preserve previous pages. The cache devices never access live GPU
pointers or change hardware cache sizes.

The handheld and touch dashboards park background previews here and restore
them on demand. A full cache or absent device keeps the original pixels in
memory. For Samsung diagnostic images the matching kernel is supplied
separately. Apply `device/common/hyperram/install.py` to compatible Linux 6.12
sources before using the Samsung kernel fragment. A stock recovery kernel,
the stock emulator kernel and standalone firmware cannot acquire this
driver by installing an apps image.

## Check a running system

```sh
cd /sys/block/diamond-ram64
cat physical_bytes hyperram_bytes ram64_stats hyper64_stats
cat /proc/swaps
```

Check that `hyperram_bytes` equals `physical_bytes * 16` and that
`/dev/diamond-ram64` appears in the swap list. The counters show mapped
pages, unique objects, allocated payload bytes and refused writes.

Run `python3 -B device/common/hyperram/test_hyperram.py` to check the source
overlay and codec. The native driver uses zsmalloc directly. The same codec
is available separately as `hyperram` on compatible zram kernels.

On an isolated Linux test guest with the driver loaded, compile and run
`test_hyper64.c` to check CPU64 and VRAM64 bounds, descriptor isolation,
restoration and trim. It only accesses the two volatile cache devices.
