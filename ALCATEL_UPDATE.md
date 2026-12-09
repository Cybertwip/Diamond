# Alcatel r20 update

The current cumulative archive is `Diamond_Dual_Board_r20.zip`.
Follow [ALCATEL_EMMC_LOGS.md](ALCATEL_EMMC_LOGS.md) for the full numbered guide:

1. Extract the archive and select the original validated stock capture.
2. Run `make alcatel-pixi7 ARCHITECTURE=32 -j16`; optionally prepare recovery with `make alcatel-diagnostic ARCHITECTURE=32`.
3. Install the matching pair: `./flash alcatel-pixi7 apps --yes`, then `./flash alcatel-pixi7 diamond --yes --reboot`.
4. If the dashboard or USB fails, wait about two minutes, enter hardware EDL and run `python3 device/alcatel-9006w/collect-boot-evidence.py`.
5. If needed, install the separate diagnostic image and run `mixos-status` in its USB shell.
6. From that stock-kernel recovery shell, use `mixos-target edl` and restore the normal Diamond boot when ready.

The r19 hardware capture confirms DRM/framebuffer initialization and verified
apps activation, and the user reports display output. Diamond itself failed
with `no fb0 device node`: the embedded kernel omitted `CONFIG_FB_DEVICE`.
r20 enables and checks the required framebuffer character interface, gives
the Alcatel dashboard graphics ownership of the virtual console before
unblanking, and supplies the USB controller with the existing PM8916 VBUS
extcon connection. Expected startup is kernel text followed by Diamond when
the runtime succeeds. r20 hardware results remain untested; see
[VALIDATION.md](VALIDATION.md).

The source-built kernel still logs to a bounded BOOT tail after eMMC becomes usable.
The diagnostic image preserves that tail and reuses the original stock kernel
specifically for recovery. Normal Diamond keeps the shared upstream build
pipeline. Missing saved logs do not prove the kernel never ran. Mainline
SCM/EDL and secondary-CPU startup are unchanged; rely on the working hardware
EDL route or the stock recovery shell. The working J36 target is unchanged.

The previous RAM-only attempt is retained as historical documentation in
[ALCATEL_TRACE.md](ALCATEL_TRACE.md). It recovered no kernel bytes on the tested
programmer. Persistent logs cannot retroactively recover a boot attempt from
before the logger was installed.
