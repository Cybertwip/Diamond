# Alcatel 9006W / Pixi 7: shared upstream build

`make alcatel-pixi7` uses the same host/VM, upstream-source and publication
pipeline as `make j36-ultra`. It compiles an ARM32 MSM8916 kernel, the board
DT and drivers, the Diamond dashboard and the USB/EDL helper, then packages a
boot-only update. The actual tablet is Qualcomm MSM8916, not MediaTek.

Start with [the numbered build guide](../../BUILD_BOTH.md). The single cumulative
source ZIP contains both board targets and the earlier Go qdl fixes. There is
no complete kernel checkout or prebuilt kernel in it. The normal target consumes
the moving `linux-6.12.y` branch already used by the J36 pipeline. Refresh it
once before rebuilding both boards:

```sh
make kernel-refresh
make j36-ultra -j16
make alcatel-pixi7 -j16
```

The default packages are `build/package/j36-ultra/` and
`build/package/alcatel-pixi7/`. Host tools remain in `build/package/tools/`.
`make alcatel-9006w` is an alias; plain `make` remains the J36 release with
Mali/Lima enabled. The board kernels, drivers, boot layouts and flash protocols
remain separate even though orchestration and upstream revision are shared.

## Host and VM behavior

Linux builds locally. On macOS, the shared runner uses Multipass with Ubuntu
24.04, default VM `darkos-r36`; `DIAMOND_VM` selects another shared builder.
It preserves J36's established `/home/ubuntu/j36-ultra-work` and uses a separate
Alcatel stage, with a shared Git object cache. Each board gets its own worktree
for the resolved commit. A refresh preserves modified older worktrees rather
than resetting them. Managed Alcatel overlay files and J36 patches refuse
unknown conflicting changes.

Transfers use unique run directories. Board locks cover compilation and
publication. The package is copied back only after complete checksum and
source/capture/image validation. A completed new package replaces the entire
board output directory, while the preceding package is retained under that
board's `previous-packages` stage. This avoids mixing a new kernel with an old
boot image after a kernel-only build.

The Mac VM flow is covered by mocked command/transfer tests. Actual compilation
for this revision was performed on Linux; a real Mac VM run was not performed
in this workspace. See [VALIDATION.md](../../VALIDATION.md).

## Captured inputs

Keep the existing `firmware/alcatel-9006w/`, or set `ALCATEL_INPUT_DIR` to the
original capture directory. The normal target requires:

- `capture.json` and its referenced primary/backup GPT dumps.
- The complete matching `stock-boot.img` partition backup.
- A matching static ARM BusyBox. `make alcatel-busybox` prepares or checks it.

The builder rechecks GPT CRCs, file hashes and capacity. Stock supplies load
addresses, QCDT selectors, wiring, panel data and memory reservations. It does
not supply the normal target's runtime kernel, kernel configuration or mainline
DT. Build failure never falls back to a stock or vendor kernel.

For a first capture only, from a fresh EDL session:

```sh
make tools-qualcomm
build/package/tools/qdl list
printf 'Paste the current usb:... ID from the list: '
read -r ALCATEL_DEVICE
make alcatel-prepare ALCATEL_DEVICE="$ALCATEL_DEVICE" \
  ALCATEL_CAPTURE_ARGS='--debug --read-mode direct'
make alcatel-busybox
```

Existing captures are preserved. The programmer previously accepted by this
unit is `firehose/prog_firehose.mbn`; its SHA-256 is recorded in the included
provenance. The direct-read option handles the observed programmer's raw-first
stream and still requires the final Firehose response. Do not use `-firehose`
for a fresh ROM/Sahara session merely because USB 9008 is visible.

## Build stages and board profile

The Linux board hook `build-diamond.py` receives the prepared upstream checkout
from the shared runner and invokes `mainline/build.py`. It resolves the explicit
mainline ARM32 profile, installs the board overlay, compiles zImage/DT/drivers,
checks selected configuration symbols and compiled ARM objects, and verifies
their function symbols in the final vmlinux. A fresh QCDTv3 preserves the
measured bootloader selector tuples. The build records the Git revision,
overlay hashes, tracked diff, compiler and product hashes.

The panel defaults to the capture's preferred phandle. If device testing shows
that the bootloader selects the other captured variant, choose it explicitly:

```sh
make alcatel-pixi7 -j16 ALCATEL_ARGS='--panel txd-boe'
```

`--panel hx8279a` and `--panel preferred` are also accepted. No panel variant
is guessed from a failed transfer or a black screen.

The dashboard is the actual shared Diamond Rust renderer/assets built with the
Alcatel entry feature for static ARMv7 musl. It queries fbdev geometry, stride,
color layout and evdev ranges at runtime. Mainline PMIC Power/RESIN inputs are
recognized alongside Goodix touch. Brightness uses the unique upstream PWM
backlight, with the observed legacy LED path retained for diagnostic builds.

Init mounts proc/sys/RAM filesystems, creates device nodes, starts the configfs
ACM console and independently supervises the Diamond UI. A display failure
therefore does not intentionally remove the shell. The mainline console
adapter selects the unique Qualcomm ChipIdea UDC and shares the existing
interactive tty handling. The vendor `ttyHSL0` boot argument is mapped to the
built mainline `ttyMSM0` console unless an explicit command line is supplied.

## Products

All normal products are under `build/package/alcatel-pixi7/`:

| File | Purpose |
| --- | --- |
| `boot.img` | Source-built kernel, new QCDT and Diamond/USB-shell initramfs. |
| `rawprogram0.xml` | Boot-only plan derived from this image and the verified GPT. No patch XML is needed. |
| `boot.img.json`, `rawprogram0.xml.json` | Image hashes, load layout, runtime and measured write geometry. |
| `dashboard`, `dashboard.json` | Static ARM executable and source/toolchain receipt. |
| `mixos-target` | Status, console probe and explicit guarded software EDL helper. |
| `kernel.config` | Actual resolved mainline configuration. |
| `kernel-build-manifest.json` | Source, overlay, driver object/link, memory and product evidence. |
| `kernel-config-report.json`, `kernel-dt-report.json` | Required options and captured/new-DT mappings. |
| `driver-config-report.json` | Configuration/driver checks used by the boot packer. |
| `kernel-source.json`, `diamond-build.json`, `SHA256SUMS` | Shared-source selection, build summary and complete checksums. |

Full-package kernel manifests are build evidence; their relative intermediate
paths refer to the kernel stage. `make alcatel-kernel` instead exports a
self-contained kernel product manifest and every file it references. It does
not produce `boot.img` and preserves the previous complete board package.

`make alcatel-diagnostic` retains the explicit captured-stock USB diagnostic
path under `build/package/alcatel-pixi7/diagnostic/`. The lower-level
`build-alcatel-9006w.sh` still accepts explicit binary/ramdisk inputs; reports
distinguish those origins from the normal source build. The old `kernel/` and
`linux/` vendor profiles are historical development references, not normal
build inputs.

## EDL and present hardware limits

The command in the tablet shell is `mixos-target edl`. Mainline's ordinary
PS_HOLD restart driver does not implement that command, so this port includes
an explicit MSM8916 SCM/warm-reset patch and a kernel readiness ABI. The helper
requires the exact registered ABI before issuing the syscall. The observed
stock `3.10.49-gae251e7` path remains the narrow legacy exception. Readiness
proves registration and software dependencies, not a physical EDL roundtrip.

The new upstream port has not been physically boot-tested here. Panel power
and bias GPIO sequencing is not established by the available source, so the
current panel depends on bootloader-enabled external rails. Charging and BMS
drivers compile, but their DT nodes stay disabled pending battery/policy work.
Goodix VDDIO is unspecified in the captured vendor description. These are
concrete first-boot limits, not successful hardware claims.

The Alcatel runtime provides Diamond navigation, display/touch handling,
brightness, RAM settings, orientation, device status and an EDL action. It does
not include a complete radio manager, operational calls/SMS/data, Wi-Fi/audio
services, or the J36 apps filesystem. See [mainline/README.md](mainline/README.md)
and [TELEPHONY.md](TELEPHONY.md).

For EDL installation, use the new generated XML and commands in
[BUILD_BOTH.md](../../BUILD_BOTH.md). Keep the original stock backup and the
working hardware EDL route for failures before the shell starts. No fastboot
path is assumed. Older image hashes and sector counts do not carry forward.
