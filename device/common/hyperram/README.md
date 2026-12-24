# Diamond Hyper RAM

The J36 and Pixi 7 mainline kernel builds register the RAM64 word codec alongside the kernel's other zram backends. The shared init and tablet swap setup select `hyperram` when the unused device advertises it. Existing swap, memory limits, device identity checks, and fallback behavior remain in place.

Linux uses one dictionary per compression stream and its own page size. The kernel handles repeated-value pages, incompressible pages, memory accounting and reclaim. The J36 firmware's 16× logical address window does not apply to Linux swap. Actual savings depend on the data.

Run `python3 -B device/common/hyperram/test_hyperram.py` to exercise the C callbacks on a host and verify the source overlay is idempotent. A device check after a kernel and userland rebuild should show `[hyperram]` in `/sys/block/zram0/comp_algorithm` once swap is active. Check `/proc/swaps` and `/sys/block/zram0/mm_stat` for utilization.
