# Alcatel r17 update

The current cumulative archive is `Diamond_Dual_Board_r17.zip`.
Follow [ALCATEL_EMMC_LOGS.md](ALCATEL_EMMC_LOGS.md) for the full numbered guide:

1. Extract the archive and select the original validated stock capture.
2. Run `make alcatel-pixi7` and `make alcatel-diagnostic`.
3. Install the normal matching apps/boot pair and attempt a boot.
4. Enter EDL and run `python3 device/alcatel-9006w/collect-boot-evidence.py`.
5. If needed, install the separate diagnostic image and run `mixos-status` in its USB shell.
6. Use `mixos-target edl` and restore the normal Diamond boot when ready.

The source-built kernel logs to a bounded BOOT tail after eMMC becomes usable.
The diagnostic image preserves that tail and reuses the original stock kernel
specifically for recovery. Normal Diamond keeps the shared upstream build
pipeline. There is no demonstrated fix yet for the black screen, and missing
saved logs do not prove the kernel never ran.

The previous RAM-only attempt is retained as historical documentation in
[ALCATEL_TRACE.md](ALCATEL_TRACE.md). It recovered no kernel bytes on the tested
programmer. The new eMMC workflow requires a new r17 boot attempt; it cannot
retroactively create logs for r16.
