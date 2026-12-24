# Diamond Hyper RAM

The J36 Ultra, Pixi 7 (ARM32 and ARM64) and Joinet J13 mainline builds include
`CONFIG_DIAMOND_RAM64=y`. The Linux driver creates `/dev/diamond-ram64` with
**16 times the physical memory visible to Linux** at driver initialization.
Diamond checks the disk identity and size, then activates it as swap at
priority 100. Processes use it through the normal Linux memory manager.
The driver formats only its newly allocated volatile disk.

**Device Info** shows the logical Hyper RAM maximum and physical RAM separately.
An offline target means that the current kernel lacks a verified RAM64 disk.
A verified disk that is absent from `/proc/swaps` also shows as offline.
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
