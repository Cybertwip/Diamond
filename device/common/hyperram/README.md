# Diamond Hyper RAM

The J36 Ultra, Pixi 7 (ARM32 and ARM64) and Joinet J13 mainline builds include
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

## Check a running system

```sh
cd /sys/block/diamond-ram64
cat physical_bytes hyperram_bytes ram64_stats
cat /proc/swaps
```

Check that `hyperram_bytes` equals `physical_bytes * 16` and that
`/dev/diamond-ram64` appears in the swap list. The counters show mapped
pages, unique objects, allocated payload bytes and refused writes.

Run `python3 -B device/common/hyperram/test_hyperram.py` to check the source
overlay and codec. The native driver uses zsmalloc directly. The same codec
is available separately as `hyperram` on compatible zram kernels.
