# Alcatel recovery and persistent eMMC logs

**Current release: r21.** For normal builds and flashing, use
[QUICK_START_R21.md](QUICK_START_R21.md). The user has confirmed r20 display,
Diamond and USB-shell operation. The r19/r20 diagnosis below is retained as
historical recovery documentation; it is not the current hardware status.
The diagnostic target and saved-log collection remain available in r21.

For the **Alcatel OneTouch Pixi 7 4G, 9006W, Qualcomm MSM8916**.
The single cumulative source archive is `Diamond_Dual_Board_r21.zip`.
No earlier source ZIP needs to be applied. Keep the original device capture;
it is a local build input and is not included in this archive.

## What the uploaded r19 evidence establishes

`evidence(8).zip` contains the installed r19 image and its persistent console.
The image's logging ID matches the backend activation ID. The user also reports
that the display now shows output. The earlier display initialization failure
is no longer present at that point in the trace; Diamond's userspace startup
and the USB connection have separate, recorded failures.

| Time since kernel start | Recorded event | Meaning |
| --- | --- | --- |
| 0.476–0.477 s | ARM DMA mapping released; MSM DRM initialized | The r19 ownership handoff passes the previous KMS obstruction. |
| 1.058–1.085 s | Framebuffer console, `fb0` and HX8279A panel register | The kernel display path initializes; this does not create Diamond's required userspace device by itself. |
| 1.131 s | `DIAMOND_BOOTLOG_ACTIVE` | The console backend activates for this installed image. |
| 1.470 s | `gadget.0` probe succeeds | The gadget software binds; host enumeration is a separate result. |
| 1.593 s and saved apps log | Apps mounted read-only; verified release activated | The matching apps are available to the runtime. |
| About 2, 11 and 66 s | `no fb0 device node`, `ui-ready=absent` | Diamond repeatedly exits before its first framebuffer frame. |
| The same three checkpoints | UDC bound, `USB=1`, state `not attached` | The software sees VBUS, but the host USB connection is not established. |

The embedded kernel configuration has `CONFIG_FB_DEVICE` unset. Mainline can
provide its in-kernel framebuffer console without the legacy `/dev/fb0`
character interface that Diamond opens. Manually creating a device node would
not supply the missing driver. **r20 enables `CONFIG_FB_DEVICE=y`**, checks the
resolved configuration, and requires both `fb_register_chrdev` and
`fb_device_create` from their compiled objects in the linked kernel.

The Alcatel dashboard now obtains the foreground virtual console in graphics
mode before unblanking the framebuffer. Its guard restores the previous text
mode on ordinary exit or returned errors. It accepts a stock recovery kernel
without a usable VT; it does not promise restoration after an abort, fatal
signal or power loss. The working J36 dashboard path is unchanged.

r20 also adds `extcon = <&pm8916_usbin>` to the USB controller, alongside the
existing PHY hook. Both receive the same observed PM8916 VBUS source, and the
compiled device tree is checked. This addresses the missing controller cable
notification; successful host enumeration remains a hardware test.

The earlier r18 logger correction and r19 display DMA handoff are retained.
Three background snapshots remain scheduled around 2, 10 and 65 seconds. They
record USB binding, UDC/extcon/provider state and 160-byte fragments of the boot,
apps and dashboard logs. r20's binding record also reports `fb0.dev` and
`fb0.node`. There are eight bounded, escaped records per checkpoint, tagged
`diamond-userspace`; the helper then exits. It neither changes USB state nor
opens storage. The existing kernel console backend persists these records.

The log separately reports failed secondary-CPU setup and unavailable mainline
SCM EDL support. r20 leaves those paths unchanged. Use the known hardware EDL
method, or `mixos-target edl` from the working stock-kernel recovery shell.
Do not depend on normal Diamond's software EDL action.

The evidence hashes, direct observations and freshness limits are recorded in
[r19-hardware-log-analysis.json](device/alcatel-9006w/mainline/r19-hardware-log-analysis.json).
The earlier [r18 analysis](device/alcatel-9006w/mainline/r18-hardware-log-analysis.json)
and [DMA ownership evidence](device/alcatel-9006w/mainline/drm-dma-domain-evidence.json)
explain the retained display correction. r20's source and build checks are in
[VALIDATION.md](VALIDATION.md); r20 was subsequently confirmed working by the user; r21 validation is recorded separately.

## 1. Extract the update and select the original capture

Run in Mac Terminal:

```sh
mkdir -p "$HOME/Projects/diamond-r21"
unzip -q "$HOME/Downloads/Diamond_Dual_Board_r21.zip" -d "$HOME/Projects/diamond-r21"
cd "$HOME/Projects/diamond-r21/Diamond"
export ALCATEL_INPUT_DIR="$HOME/Projects/Diamond/firmware/alcatel-9006w"
```

Adjust the last path if the earlier checkout moved. This directory must still
contain the original `capture.json`, `gpt_main0.bin`, `gpt_backup0.bin` and
`stock-boot.img`. A current Diamond readback is not a replacement for the stock
backup. The diagnostic target explicitly verifies the recorded original BOOT
SHA-256 before reusing its kernel and QCDT.

## 2. Build normal Diamond; optionally prepare recovery

```sh
make alcatel-pixi7 ARCHITECTURE=32 -j16
```

The normal target prepares native host tools and BusyBox, starts the existing
Multipass builder when necessary, and compiles the current selected kernel
through the shared J36-derived pipeline. It includes the framebuffer interface,
display ownership correction, controller extcon connection and existing console
backend. The current dashboard and snapshot helper are packaged with the matching
apps runtime. `make kernel-refresh` remains the deliberate command to advance
the shared upstream branch; it is not required just to build these changes.

Optionally build the separate BusyBox recovery package for step 5:

```sh
make alcatel-diagnostic ARCHITECTURE=32
```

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
```

If you built recovery, also run `./flash alcatel-pixi7 diagnostic --dry-run`.

J36 is reported working and does not need rebuilding or flashing for this
Alcatel update. Its source and normal build/flash behavior are unchanged.

## 3. Install the normal r20 pair and attempt a boot

If the working stock-kernel diagnostic shell is still open, run this at the tablet's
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

Expected startup is kernel text followed by Diamond when the dashboard opens
the framebuffer and commits its first frame. Kernel text alone establishes
display output, not a working Diamond dashboard. USB enumeration is independent.

**Allow about two minutes after the boot attempt before collecting evidence.**
This includes the third userspace snapshot, scheduled after 65 seconds, and
allows time for storage flushes. The storage attach worker retries for up to
120 attempts at one-second intervals; this is not a guarantee that a stalled
kernel will progress. Report whether Diamond itself appears, whether touch
works and whether the Mac sees the tablet USB interface. If the dashboard or
USB still fails, collect the saved log in step 4 before replacing BOOT.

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

If needed, build the optional diagnostic package from step 2. Collect the EDL
archive first when possible, then enter EDL again if necessary:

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
is used only for this explicitly selected recovery target. The r19 capture
confirms mainline init, display initialization, verified apps activation and
saved userspace checkpoints; the user reports display output. Earlier terminal
logs confirm the stock-kernel recovery shell and read-only reader. r20 dashboard
output, host USB enumeration, touch and telephony operation are not established
by the build checks. Details are in [VALIDATION.md](VALIDATION.md).

The upstream console-zone behavior, header layout and separate requirements
for panic I/O are documented in the
[Linux pstore block documentation](https://docs.kernel.org/admin-guide/pstore-blk.html).
The board implementation is in
[`mainline/diamond-bootlog.c`](device/alcatel-9006w/mainline/diamond-bootlog.c);
the host decoder and target reader share the checked profile in
[`bootlog_profile.json`](device/alcatel-9006w/bootlog_profile.json).
