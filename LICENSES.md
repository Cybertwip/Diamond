## Licenses

Diamond is a compact Linux-based gaming OS assembled from open-source components. Each
component is provided under its own licence, and a finished card is an aggregate of
all of them. This file says which is which.

The Diamond source work is licensed for commercial use under the terms below.
Separately identified vendor firmware retains its own terms and is outside that
grant; see the vendor-source and firmware notices below.

---

### The Diamond work — dual-licensed, MPL-2.0 or GPL-2.0-or-later

Copyright (c) 2025-present the Diamond project and contributors

```
SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
```

The original Diamond work — the J36 Ultra scripts, Rust runtime, and documentation
listed in the device license, and the J36 build entry points — may be used under **either** of:

* the [Mozilla Public License, version 2.0](https://www.mozilla.org/MPL/2.0/), or
* the [GNU General Public License, version 2 or later](https://www.gnu.org/licenses/old-licenses/gpl-2.0.html),

at your option. The full text and a file-by-file statement of exactly what is
covered is in [`device/j36-ultra/LICENSE`](device/j36-ultra/LICENSE).

**Why a dual licence.** Three requirements had to hold at once:

1. **Commercial use stays permitted.** Neither licence has a non-commercial clause.
   Diamond may be sold, shipped inside a product, and built into a device offered for
   money.
2. **The source stays under control.** MPL-2.0 is file-level copyleft: modify a
   Diamond file and the modified file must be published under MPL-2.0, so improvements
   return. MPL-2.0 §3.3 explicitly permits combining that file with proprietary code
   in a Larger Work, so a vendor's own application is not conscripted by shipping it
   on the same card or in the same binary.
3. **It has to be combinable with Linux.** This is what forced the change away from
   the Microsoft Public License. Ms-PL is not GPL-compatible — its §3(D) imposes a
   condition GPLv2 §6 forbids adding — so Diamond code could never be moved into,
   linked with or derived from the kernel it runs on. MPL-2.0 is built for exactly
   this case: §1.12 and §3.3 define GPL-family licences as *Secondary Licenses*, so
   MPL-2.0 code may be relicensed under the GPL when combined with GPL code, and
   offering GPL-2.0-or-later alongside it removes any remaining ambiguity.

**Superseded licence.** This work was previously offered under the Microsoft Public
License. Copies obtained under Ms-PL remain under Ms-PL; from this revision forward
the terms are the dual MPL-2.0 / GPL-2.0-or-later grant above.

---

### The GPL Diamond inherits, and cannot license around

Two of the things Diamond is made of are GPL, and that reaches every card.

#### The Linux kernel — GPL-2.0-only, not relicensed

Everything in `device/j36-ultra/linux/` is a Linux kernel module or a Linux kernel
patch:

* `j36_mt6592_input.c` — keypad matrix, GPIO keys and the analog sticks
* `j36_mt6592_audio.c` — the MT6592 AFE ASoC card
* `j36_mt6592_usb_phy.c` — the USB PHY and its VBUS/charger interlock
* `j36_mt6592_pmic.c` — battery gauge, charger and poweroff
* `j36_mt6592_backlight.c` — the BLS block behind the panel
* `j36_mt6592_wifi.c` — the CONSYS connectivity MCU bring-up
* `j36_jd9365_panel.c` — the JD9365 panel that adopts the bootloader's state
* `0001-mtk-sd-mt6592.patch`, `0002-drm-mediatek-mt6592.patch`

These derive from and link against GPL-2.0-only kernel internals. They carry
`SPDX-License-Identifier: GPL-2.0-only` and `MODULE_LICENSE("GPL v2")`, they are
**not** part of the dual grant above, and they are **not** relicensable — not to
MPL, not to anything else.

Distributing a device that runs this kernel is distributing GPL-2.0 software, and
the recipients are owed the corresponding source: this repository, plus the upstream
Linux tree and exact revision recorded in each generated `kernel-source.json`.
The shared source selection is implemented in `device/common/kernel_source.py`.

The Alcatel mainline panel driver, board DT and kernel patch under
`device/alcatel-9006w/mainline/` retain their file-level GPL-2.0-only notices.
They are Linux kernel work, outside the Diamond dual grant. The cumulative source
ZIP includes these adaptations and the build scripts; the upstream kernel tree
is fetched by the build and is not bundled as a snapshot.

#### Rust runtime and build components

The J36 images include the Diamond Rust init and dashboard. The Alcatel r9
image includes the same Diamond dashboard with a separate board backend. These
Rust executables link against Rust's standard library and musl. Those upstream components retain their own
licenses (Rust standard library MIT/Apache-2.0, musl MIT). The Linux build host
may be Ubuntu or another distribution; its packages are not included in the
J36 boot or USB images. The optional Mali image includes Mesa Lima, EGL, GLES2, GBM and the required
ARM runtime libraries. Their upstream licenses apply; the build stages
license notices and Mesa source identification under /gpu/licenses.
The migrated Go host tools retain their existing
copyright and license terms and their Go dependencies retain theirs.

---

### The build scripts — dArkOS, MIT

Copyright 2021-present dArkOS

The former image-assembly pipeline originated in dArkOS and retained its
copyright and [MIT licence](https://choosealicense.com/licenses/mit/).
The legacy pipeline and Rockchip tooling have been removed from this revision;
previously distributed copies retain their original terms.

dArkOS is in turn a Debian-based continuation of
[ArkOS](https://github.com/christianhaitian/arkos/wiki) by christianhaitian.
Neither dArkOS nor ArkOS endorses Diamond, is affiliated with it, or is responsible
for it, and neither should receive Diamond bug reports.

---

### Vendor sources

[Box86](apps/box86/LICENSE) and [Box64](apps/box64/LICENSE) retain their
upstream MIT licenses. The [x86 runtime notes](apps/VENDORED-X86.md)
record the Box64 archive and source revision. The component build stages
the selected emulator's license alongside the runtime.

The native Go Qualcomm protocol and USB transport in `tools/internal/qdl/`
are adapted from Qualcomm Download (`qualcomm/qdl`), revision
`0dfd7f490581d9b9a1e794dd53c9e8dc55b4a731`, under BSD-3-Clause. The upstream
copyright notices and complete license are retained in
`tools/internal/qdl/LICENSE.qdl`. The new shared Qualcomm command line and
standalone `qdl` entry point are BSD-3-Clause; see
`tools/internal/qdlcli/LICENSE`. Existing MVII tool files retain their own terms.

The Alcatel Android device-tree snapshot under `device/alcatel-9006w/upstream/`
retains its original file-level licenses and notices. Its source commit, imported
file hashes, and the boundaries between imported material and new board tooling
are recorded in that target's provenance and license files. The Android HAL and
firmware files are source/reference inputs, not replacements for a missing
device-specific Linux kernel. They are not relicensed by the Diamond dual grant.

The signed TCL/Qualcomm Firehose binary in
`device/alcatel-9006w/firehose/prog_firehose.mbn` is an unmodified public collection
artifact. That collection supplies no license grant for the binary. Its original
firmware terms apply; it is outside both the Diamond dual grant and qdl's BSD license.
The adjacent `evidence.json` and `SHA256SUMS` record its pinned source, original
filename, cryptographic identity, and limits of the compatibility checks.

`device/j36-ultra/mvii-board/` holds verbatim MediaTek/MVII board headers and driver
sources, redistributed unmodified so the device tree generator can be seen to parse
real vendor source. They are inputs, not Diamond work, and they carry whatever terms
their authors set; `mvii-board/PROVENANCE.txt` records a SHA-256 for each.

The extracted MVIIFlash source in `MVII/flash/` retains the original terms
in `MVII/LICENSE.md`. Original file hashes are in its provenance record.

The local original J36 LK backup in `MVII/lk/stock/lk.bin` and its padded
build artifact retain the original firmware terms. The backup is excluded
from Git and is outside the Diamond source license. Its original local source is
`Hardware/Virtua/Standalone/lk.bin`: 248,268 bytes, including the 512-byte MTK
header, SHA-256 `91bb0d3512ac150ddf7a816a34117f215b9444a8983135d76025ce80f93a4e06`.
No source license or redistribution grant has been established for that binary.

The original MediaTek connectivity firmware under
`device/j36-ultra/firmware/mediatek/mt6592/` was obtained from the device's stock
`/system/etc/firmware/`. These binary inputs retain MediaTek's original terms
and are outside this repository's source license. Their packaged identities
are recorded in `ARCHIVE_MANIFEST.json`; source-code changes do not relicense
the firmware.

---

### Trademarks

Neither half of the dual grant conveys any right in a trademark — MPL-2.0 §2.3 says
so explicitly, and the GPL has never granted one. Every trademark named anywhere in
this repository belongs to its respective owner, including "Microsoft", "X", "xAI",
"MediaTek", "Rockchip", "Debian" and "Qt". Naming them identifies the hardware, the
software and the parties involved; it transfers nothing.

Diamond is not affiliated with or endorsed by the Debian project, MediaTek Inc.,
Rockchip, the Mozilla Foundation or the Qt Company.
