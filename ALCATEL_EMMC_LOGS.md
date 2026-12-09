# Alcatel r19: display correction, saved startup logs and BusyBox recovery

For the **Alcatel OneTouch Pixi 7 4G, 9006W, Qualcomm MSM8916**.
The single cumulative source archive is `Diamond_Dual_Board_r19.zip`.
No earlier source ZIP needs to be applied. Keep the original device capture;
it is a local build input and is not included in this archive.

## What the uploaded r18 evidence establishes

`evidence(7).zip` contains a decoded persistent console. The installed image's
logging ID matches the backend activation ID. This confirms that the r18
parent-MMC correction allowed the logger to save messages on the tablet.

| Time since kernel start | Recorded event | Meaning |
| --- | --- | --- |
| 0.322 s | `Run /init as init process` | Mainline starts the BusyBox runtime. |
| 0.450 s | `gadget.0` probe succeeds | USB gadget software probes; this alone does not establish a physical USB connection. |
| 0.468–0.492 s | MDP5 v1.6, KMS failure, then `-16` | The display component fails during KMS initialization. |
| 0.654 s | eMMC is detected | Linux can access the internal storage. |
| 1.127 s | `DIAMOND_BOOTLOG_ACTIVE` | The console backend activates for this installed image. |
| 1.559 s | Apps filesystem mounted read-only | Startup progresses through apps discovery and mounting. |

The trace and exact 6.12.121 source identify an ARM32 IOMMU ownership conflict.
The architecture's DMA layer attaches an initial domain; the MSM display driver
tries to attach its private domain while that earlier owner remains. The IOMMU
core rejects that with `EBUSY`. The 16 ms interval after MDP5 identification
matches the source path leading to the failed attachment. The panel's probe
error propagates this KMS failure; it is not a recorded panel DCS failure.

r19 adds a checked handoff restricted to `alcatel,9006w` and `qcom,mdp5`.
It releases only the known ARM DMA mapping, requires a single-device group,
and keeps ordinary IOMMU ownership enforcement. Foreign owners are rejected.
Candidate-allocation, attach-failure and KMS cleanup paths are covered by tests.
This is a source correction for the recorded initialization obstruction;
physical display output after the correction has not been tested here.

The USB PHY, ChipIdea and gadget probes also succeed, but the old capture has
no saved userspace USB or dashboard logs. r19 therefore adds three background
snapshots, around 2, 10 and 65 seconds. They record USB binding, UDC state,
extcon cable state, controller power state and the final 160 bytes of the boot,
apps and dashboard RAM logs. There are eight bounded, escaped records per
snapshot, tagged `diamond-userspace`; the helper then exits. It does not alter
USB state or open storage. The existing kernel console backend persists them.

The same log separately reports failed secondary-CPU setup and unavailable
mainline SCM EDL support. r19 leaves those paths unchanged. Do not rely on
normal Diamond's software EDL action for this hardware test: use the known
hardware EDL method, or `mixos-target edl` from the working stock-kernel
recovery shell.

The evidence hashes, distinction between printed facts and source inference,
and build/attempt freshness limits are recorded in
[r18-hardware-log-analysis.json](device/alcatel-9006w/mainline/r18-hardware-log-analysis.json)
and [drm-dma-domain-evidence.json](device/alcatel-9006w/mainline/drm-dma-domain-evidence.json).
The original capture, userdata, panel wiring, CPU policy and J36 source remain
unchanged by this revision.

## 1. Extract the update and select the original capture

Run in Mac Terminal:

```sh
mkdir -p "$HOME/Projects/diamond-r19"
unzip -q "$HOME/Downloads/Diamond_Dual_Board_r19.zip" -d "$HOME/Projects/diamond-r19"
cd "$HOME/Projects/diamond-r19/Diamond"
export ALCATEL_INPUT_DIR="$HOME/Projects/Diamond/firmware/alcatel-9006w"
```

Adjust the last path if the earlier checkout moved. This directory must still
contain the original `capture.json`, `gpt_main0.bin`, `gpt_backup0.bin` and
`stock-boot.img`. A current Diamond readback is not a replacement for the stock
backup. The diagnostic target explicitly verifies the recorded original BOOT
SHA-256 before reusing its kernel and QCDT.

## 2. Build normal Diamond and the separate recovery image

```sh
make alcatel-pixi7 ARCHITECTURE=32 -j16
make alcatel-diagnostic ARCHITECTURE=32
```

The normal target prepares native host tools and BusyBox, starts the existing
Multipass builder when necessary, and compiles the current selected kernel
through the shared J36-derived pipeline. The display ownership correction and existing console backend are compiled
into that kernel; the new snapshot helper is packaged in its ramdisk. `make kernel-refresh` remains the deliberate command to advance
the shared upstream branch; it is not required just to build these changes.

The diagnostic target builds a new BusyBox recovery ramdisk and the current
target helper around the **exact original stock ARM32 kernel and QCDTv3**. This
is the kernel/device-tree combination that previously exposed the tablet's
working USB shell. The recovery target is separate from normal Diamond and
does not publish over its images. It can assemble locally on the Mac; it does
not need another source-kernel compile.

| Purpose | Package directory | Images |
| --- | --- | --- |
| Normal Diamond | `build/package/arm/alcatel-pixi7/` | `boot.img`, `mixos-apps.img` |
| BusyBox log recovery | `build/package/arm/alcatel-pixi7-diagnostic/` | `boot.img` |

Each package also has its programmer, `release.json`, `SHA256SUMS` and
`firmware-version.txt`. Build details are kept separately under
`build/reports/arm/<package-name>/`.

Optional package-only checks, which do not open USB:

```sh
./flash alcatel-pixi7 diamond --dry-run
./flash alcatel-pixi7 diagnostic --dry-run
```

J36 is reported working and does not need rebuilding or flashing for this
Alcatel update. Its source and normal build/flash behavior are unchanged.

## 3. Install the normal r19 pair and attempt a boot

If the working diagnostic shell is still open, run this at the tablet's
`diamond-9006w#` prompt:

```sh
mixos-target edl
```

Then leave Miniterm with **Ctrl+]**. Otherwise use the tablet's working hardware
EDL method. Back in Mac Terminal, run:

```sh
./flash list alcatel-pixi7
./flash alcatel-pixi7 apps --yes
./flash alcatel-pixi7 diamond --yes --reboot
```

The normal build generates a matching apps identity in the boot ramdisk, so
install both newly built images. The first write leaves the tablet in its
download session. The second requests
a normal reboot only after successful image readback. Without `--reboot`, power
the tablet on manually. The flash command still waits indefinitely for the
matching device and supports Ctrl+C while waiting. `--yes` skips only the typed
confirmation; it does not skip package, live GPT, bounds or readback checks.

The normal kernel automatically includes `initcall_debug`, timestamps, a 1 MiB
printk buffer and a unique `diamond.bootlog_id=<32hex>` for this packed image.
The existing `cpuidle.off=1` compatibility setting remains present. No manually
entered offsets or additional flash options are needed.

**Allow about two minutes after the boot attempt before collecting evidence.**
This includes the third userspace snapshot, scheduled after 65 seconds, and
allows time for storage flushes. The storage attach worker retries for up to
120 attempts at one-second intervals; this is not a guarantee that a stalled
kernel will progress. If the display works, report that result and USB state.
If either still fails, collect the saved log in step 4 before replacing BOOT.

## 4. Recover the saved log over EDL

Re-enter a **fresh hardware EDL session**, using the method that already works
on this tablet. In the same Mac Terminal and checkout:

```sh
./flash list alcatel-pixi7
python3 device/alcatel-9006w/collect-boot-evidence.py
```

Do not add `--kernel-log` for this workflow. That older option attempts the
retained-RAM diagnostic; the new eMMC decoder runs automatically.

The collector already reads the complete BOOT partition, both GPT copies and
OEM `aboot`. It now decodes the log tail from the local BOOT capture, adding no
extra USB reads or device writes. It prints the path to one archive:

```text
build/diagnostics/alcatel-pixi7/<timestamp-random>/evidence.zip
```

Attach that single file. It includes `emmc-bootlog.json`, and includes
`emmc-bootlog.txt` when a supported nonempty console was recovered. If the log
is unavailable or invalid, the reason and the completed storage evidence remain
in the archive. Do not replace the original stock capture with these files.

The JSON compares the saved activation marker with the installed image ID.
The marker is emitted by the backend, not inferred from a command-line echo.
IDs distinguish builds; repeating the same build can leave an older attempt's
records, so even a matching ID is not proof that a record came from the latest
power-on. The ring format has structural checks but no checksum or atomic-write
guarantee. The reader reports those limits and escapes terminal controls.

## 5. Use the BusyBox recovery shell if needed

Collect the EDL archive first when possible, then enter EDL again if necessary:

```sh
./flash alcatel-pixi7 diagnostic --yes --reboot
```

This selects the separate diagnostic package automatically. It writes only the
header-declared BOOT image prefix. **It preserves the final 2 MiB containing the
saved console.** It does not write apps, userdata, the partition table, modem
partitions, recovery, or bootloader firmware.

Find the tablet's current serial port:

```sh
ls /dev/cu.*
```

Use the actual port listed for the tablet. The latest working recovery log
used `/dev/cu.usbmodem14101`; use it only if that is still the tablet's
current port:

```sh
python3 -m serial.tools.miniterm --filter direct --eol LF --dtr 1 /dev/cu.usbmodem14101 115200
```

At the **tablet's** `diamond-9006w#` prompt, run:

```sh
mixos-status
```

It prints current kernel/procfs/sysfs status followed by the saved mainline
console. The helper verifies the original primary GPT, disk and BOOT identity
before reading the fixed tail. It opens storage read-only, performs no mount or
erase, and offers no arbitrary device or offset option. After flashing recovery,
the installed header has no mainline logging ID. If a supported saved console
contains one valid activation marker, it is marked `saved-image-unbound` and
its own activation ID is printed. An empty or unavailable console retains an
unknown freshness result; a missing recovery image ID is expected.

To request EDL from this working shell:

```sh
mixos-target edl
```

The previous `mixos-target status` command is also retained. These are tablet
commands, not Mac commands. If recovery does not expose its USB shell, use the
working hardware EDL route and collect the archive instead; a successful image
write alone does not establish that the bootloader accepted or ran the image.

## 6. Restore the built Diamond boot image when ready

After `mixos-target edl`, leave Miniterm with Ctrl+] and run in Mac Terminal:

```sh
./flash alcatel-pixi7 diamond --yes --reboot
```

This restores the normal `boot.img` from step 2. The diagnostic flash did not
replace its matching apps image. If you have since rebuilt normal Diamond,
install the new matching apps/boot pair from step 3 instead.

## Storage location and limits

The captured BOOT partition is 32 MiB. Its original final 2 MiB is all zero;
r17 and later reserve that tail for an upstream pstore/zone console. The image prefix
must fit within 30 MiB. Both package builders and `flash` enforce the boundary.
The kernel additionally verifies the internal SDCC1 eMMC, BOOT UUID/geometry,
installed Android header extent and matching activation ID before enabling
tail writes. No partition is resized and Android userdata is not used.

The backend starts from an asynchronous filesystem init worker and replays
buffered printk messages when eMMC becomes usable. A board-only initialization
hook makes pstore available before late initcalls; no USB gadget or PID 1 is
needed for this path. Writes use synchronous ordinary-context block I/O.
Interrupt, atomic and panic contexts defer instead of calling the MMC driver
unsafely. There is no panic-safe raw eMMC writer.

Consequently this can retain early messages **only if execution reaches working
storage and completes a flush**. It cannot recover a decompressor failure,
pre-storage hang, or overwritten RAM messages that were never saved. Power
loss during writes can leave incomplete data. A missing log does not prove
Linux never ran. The additional initcall logging and storage I/O also change
timing, so an apparent improvement would still need investigation.

Normal builds use the shared moving-upstream source selection. The stock kernel
is used only for this explicitly selected recovery target. The uploaded r18
capture confirms mainline init, eMMC and log persistence; the earlier terminal
logs confirm the stock-kernel recovery shell and read-only reader. Display,
mainline USB and telephony operation after r19 are not claimed. Build/test
details are in [VALIDATION.md](VALIDATION.md).

The upstream console-zone behavior, header layout and separate requirements
for panic I/O are documented in the
[Linux pstore block documentation](https://docs.kernel.org/admin-guide/pstore-blk.html).
The board implementation is in
[`mainline/diamond-bootlog.c`](device/alcatel-9006w/mainline/diamond-bootlog.c);
the host decoder and target reader share the checked profile in
[`bootlog_profile.json`](device/alcatel-9006w/bootlog_profile.json).
