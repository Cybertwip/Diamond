> Historical Linux 3.10 / r8 source profile. This is not the normal target.
> See [the shared pipeline guide](../../../BUILD_BOTH.md) and
> [the current MSM8916 profile](../mainline/README.md).

# Source-built Alcatel 9006W kernel

This directory builds an ARM32 kernel and its board drivers from source. It
does not copy the captured kernel into the result. The stock boot input supplies
the measured configuration, missing battery calibration values and a reference
for checking the rebuilt device tree. The separate diagnostic target can still
reuse the known-working captured kernel.

## Source and toolchain

The primary source is
[pixi7-lineage/android_kernel_alcatel_msm8916](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/tree/9f357467cef16b34bae36692f20cc6d51d555a67),
pinned at `9f357467cef16b34bae36692f20cc6d51d555a67`. It includes the
`pixi2_7_tmo` device-tree directory, HX8279A panel definitions, Goodix GT9xx,
MSM8916 storage/USB/display/modem support and the internal audio codec.
This is a related vendor Linux 3.10.49 tree. It is **not** the exact
`gae251e7` revision observed in the captured stock kernel.

The default compiler is the official AOSP
[ARM EABI GCC 4.8 prebuilt](https://android.googlesource.com/platform/prebuilts/gcc/linux-x86/arm/arm-eabi-4.8/+/26e93f6af47f7bd3a9beb5c102a5f45e19bfa38a),
pinned at `26e93f6af47f7bd3a9beb5c102a5f45e19bfa38a`.
`manifest.json` records its archive size, SHA-256 and compiler executable hash.
Preparation checks the archive and extracted cached files before returning the
compiler path. The prebuilt runs on **Linux x86_64**. An ARM64 Linux VM needs a
compatible explicitly supplied ARM32 cross compiler or a working x86_64
execution environment; creating an ARM64 VM alone does not satisfy this.

Host prerequisites are Python 3.12 or newer, Git, GNU Make, a native C compiler,
Perl and `bc`, plus the selected ARM32 cross compiler. The builder uses
`HOSTCFLAGS='-O2 -fcommon'` for the old device-tree compiler's common-symbol
definitions with modern host GCC. It does not install system packages.

## Build interface

From the Diamond repository root:

```sh
python3 device/alcatel-9006w/kernel/prepare.py \
  --cache-dir build/alcatel-9006w/kernel-cache \
  --output build/alcatel-9006w/prepared.json
```

The JSON contains `source_directory` and `cross_compile`. Pass those exact
values to the builder:

```sh
python3 device/alcatel-9006w/kernel/build.py \
  --source /absolute/path/from/source_directory \
  --cross-compile /absolute/prefix/from/cross_compile \
  --output-dir build/alcatel-9006w/kernel-products \
  --stock-boot firmware/alcatel-9006w/stock-boot.img \
  --jobs 8
```

The output directory is the Kbuild `O=` directory itself. Reusing it retains the
build products. This old vendor Kbuild has a known `#` escaping incompatibility
in its command-cache files with newer GNU Make, so an unchanged build may still
recompile objects. The four recorded patches keep that performance issue
separate from the board changes; allow time for another compile. Build progress
goes to stderr and `build.log`; stdout and
`manifest.json` contain the product manifest. Kernel source and output must be
separate, and output paths may not alias protected inputs.

The builder extracts IKCONFIG from the captured ARM32 kernel, merges the three
board Linux fragments and `config/9006w.config`, then runs `olddefconfig`.
Every requested value must survive configuration resolution. It builds with
`ARCH=arm TARGET_PRODUCT=pixi2_7_tmo`; omitting `TARGET_PRODUCT` would select the
vendor tree's generic Qualcomm DTS directory. The result is a separate
`zImage` plus QCDTv3 `dt.img`, matching this device's actual boot-image layout.

## Recorded source repairs

Each patch has a SHA-256 plus source-file preimage/postimage hashes. The builder
accepts the pinned pristine tree or that exact patched state and rejects other
tracked changes.

| Repair | Reason and scope |
| --- | --- |
| Python 3 GCC wrapper | Runs the old warning checker on current hosts, retaining its warning/error policy. |
| Audio build guards and pinctrl object | Fixes a duplicate headset button case, excludes quaternary DAI entries when their existing option is disabled, and links the pinctrl helper used by the selected audio machine code. Physical codec routing remains in the measured DT. |
| Idol camera helper annotations | Marks five board-specific helper functions unused when their existing Idol-only call sites are excluded. |
| Goodix Kbuild selection | The upstream common-board Makefile omitted the Pixi GT9xx directory despite enabled touchscreen options. The patch actually compiles that driver for this board. |
| Missing infrared header | Restores the original `peelir.h` from a public stock tree with the same companion driver; preserves its ioctl ABI and copyright notice. |

The infrared header comes from
[TeamRegular's stock source at 26d2b57cdfeda7a3ba63c9c44cb4b99c0fe22d4a](https://github.com/TeamRegular/android_kernel_alcatel_msm8916-stock/blob/26d2b57cdfeda7a3ba63c9c44cb4b99c0fe22d4a/drivers/spi/peelir.h).
Its SHA-256 is
`72757878d20874356f024a1def6b843ea9b981a0d678141f114b6a0c11229ae4`.
The companion driver matches this pinned Pixi tree after newline normalization.
The header's ioctl encoded size is one byte even though its implementation
copies a transfer structure; the original definitions are retained exactly.

The newer in-tree Pronto WLAN implementation uses the feature set already
selected in this source's `lineage_9006w_defconfig`. The older captured config
predates that in-tree implementation. Newer selected audio objects also need
SoundWire/controller support, and the built-in FM driver needs its transport
built in. These configuration changes are listed explicitly in
`config-report.json`, alongside all changes from the captured config.

Goodix automatic firmware updating and the I2C debug programming interface are
disabled. Final symbol checks reject the known update/debug entry points if
they accidentally reappear in the linked kernel. Normal volatile touchscreen
configuration remains part of the driver.

## Battery data and matching DT

The public source omits three battery-data includes referenced by its Pixi DTS.
`device_tree.py` reconstructs only those calibration subtrees from the user's
captured QCDT. It preserves each property's raw bytes, including zero cells,
signed table entries and strings. Numeric phandle definitions are omitted so
the new compiler can assign its own; unexpected hardware references cause a
failure instead of being copied as unresolved integers.

The generated includes stay in the local source cache and build output. The
generic source package contains the reconstruction code and provenance, not
the user's captured boot image. The resulting QCDT derives its SoC/board/PMIC
selection entries from the compiled DTS and compares them against the capture.
Panel/touch descriptors and all battery calibration values must match. The
report also states whether the complete FDT payloads and QCDT image match.

With the supplied device capture, the restored source compiled to the exact
168,372-byte stock DTB payload and exact 172,032-byte QCDTv3 image. The QCDT
SHA-256 is
`d01ab95d753d7893e2ab85b8ab10602e660d73b164364d4b08f1cafb09934a97`.
That equality demonstrates the board-data reconstruction for this capture; it
does not establish that every kernel source change matches the stock binary.

## Product evidence and remaining hardware checks

`manifest.json` uses schema `diamond.alcatel9006w.kernel-build.v1`. It records
relative paths, sizes and hashes for `zImage`, `dt.img`, `kernel.config`, reports
and `vmlinux`; source/toolchain pins; patches; generated calibration hashes;
and a regular-file inventory of compiled modules. It copies modules directly
from Kbuild outputs and does not export `modules_install` source/build links.
The captured configuration also selects several test/debug modules, including
MMC test drivers. Packaging those modules does not load them; the runtime must
not automatically insert every module in the inventory.

For the display, Goodix, USB ACM, eMMC, power/EDL, charger/battery, audio, GPU,
modem transports, WLAN and infrared drivers, the manifest records actual ARM32
object hashes and a corresponding entry point present in the linked
`vmlinux`. This verifies compilation and linkage. It does not establish
hardware operation, supply proprietary firmware, or implement a RIL, calls,
SMS, cellular data or Android userspace services.

The memory report includes `_text` through `_end` (including BSS), uncompressed
Image size, and the captured uncompressed Image size. The observed stock header
addresses are retained. The working stock Image itself is larger than the
gap between its nominal kernel and ramdisk addresses, so that header gap alone
cannot establish LK's actual placement/relocation behavior. A source-built
kernel remains a new hardware boot test even with exact matching DT data.

Focused host tests are run with:

```sh
python3 -m unittest discover -s device/alcatel-9006w/tests \
  -p test_kernel_source.py -v
```

The downloaded Linux sources and the kernel patch content retain their original
GPL-2.0 licensing and notices. The helper scripts identify their own license
in their SPDX headers. Keep the source pins and patches with any distributed
source-built kernel artifact.
