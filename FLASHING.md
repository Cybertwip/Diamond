# Flash Diamond with one command

## Current update: r22.3 boot keys, splash and reboot-only command

Use [QUICK_START_R22.md](QUICK_START_R22.md) for the complete numbered update.
Normal board builds retain the shared source pipeline and publish the new
optional splash action alongside boot/apps. `flash BOARD splash` is separate:
Alcatel uses its dedicated splash partition; J36 uses the source LK image after
a live named PMT check. Both save the full original partition before writing.
[BOOT_KEYS_R22.md](BOOT_KEYS_R22.md) and [SPLASH_R22.md](SPLASH_R22.md) describe
hardware-test boundaries and the explicit install steps.

The normal host tool is `flash`. Both `make j36-ultra` and
`make alcatel-pixi7` build it for the host automatically, including Qualcomm USB
support. Run the `./flash` launcher from this checkout. It builds the native
tool if missing; no `FLASH=` variable or shell array is needed.

## Reboot the installed system without flashing

```sh
./flash alcatel-pixi7 --reboot
./flash j36-ultra --reboot
```

Use the board's download connection (Alcatel EDL or J36 MediaTek download
mode). These commands require no boot/apps image and perform no partition
write. `--yes` is unnecessary. `--dry-run` checks the standalone action without
opening USB. Rebuild an existing older host binary with `make tools`; a fresh
checkout's launcher builds it automatically. See
[REBOOT_ONLY_R22_3.md](REBOOT_ONLY_R22_3.md) for supported connection states,
resident-loader compatibility and unconfirmed-reset handling.

## 1. Build the board you are installing

```sh
make j36-ultra -j16
make alcatel-pixi7 ARCHITECTURE=32 -j16
```

Run either or both. Alcatel automatically prepares or validates its matching
static BusyBox. The host needs Go, pkg-config and libusb; on macOS, the normal
build starts the installed Multipass service and selected VM as needed.
Building never flashes a device.

For a host-tool update with already built packages, `make tools` rebuilds only
the native tool. Both normal board targets also do this automatically.

For a host-tool-only update from a fresh checkout, use an existing complete
J36 release with `--package`:

```sh
make tools
./flash j36-ultra apps --yes --package "$HOME/Projects/Diamond/build/package/arm/j36-ultra"
```

Wait for `Waiting for ...` before connecting the J36. After verified success,
the matching boot write uses `diamond` with the same package directory. Omit
`--package` when the images are already under this checkout's default directory.
This reuses the existing image size. To obtain the r14 content-sized apps image,
run the normal board build and flash its newly generated boot/apps pair.

For the Alcatel dashboard/USB investigation, follow the r20 sequence in
[ALCATEL_EMMC_LOGS.md](ALCATEL_EMMC_LOGS.md): build the normal matching pair,
optionally build recovery, test the pair, then collect the saved eMMC log
through EDL if either interface still fails.
The collector uses its normal invocation without `--kernel-log`. The separate
diagnostic flash offers a BusyBox reader when needed. J36 needs no new write.

Each board directory under `build/package/arm/` has `boot.img`, `mixos-apps.img`,
`firmware-version.txt`, `release.json` and `SHA256SUMS`, plus its necessary loader
and, on J36, the existing LK and signed update. Detailed reports live under
`build/reports/arm/BOARD/` and are not needed to use a copied release directory.

## 2. Inspect a package without opening USB

```sh
./flash j36-ultra apps --dry-run
./flash j36-ultra diamond --dry-run
./flash alcatel-pixi7 apps --dry-run
./flash alcatel-pixi7 diamond --dry-run
```

`diamond` selects `boot.img`; `apps` selects `mixos-apps.img`. The manifest fixes
the board, architecture, image hashes, loader and partition bounds. Dry-run
checks local files only. It does not enumerate devices or read their storage.

**The apps write replaces the board's existing Android system partition.**
Alcatel's earlier capture contains GPT and stock boot backups, not a complete
stock system backup. Retain a separate system backup if you need to restore
Android. These commands do not write the GPT, recovery, userdata, modem or
bootloader partitions.

## 3. Start the command before connecting the device

```sh
./flash list
```

`list` shows devices present now and returns immediately. A write command, in
contrast, prepares its image and waits indefinitely for its download connection.
Start the write command first, wait for its waiting-for-device message, then
power off/reconnect the board in download mode. Ctrl+C cancels the wait. This
avoids racing J36's short download window.

For J36, use its existing MediaTek download connection. On macOS, connect one
J36 at a time. Before an apps write, the tool checks the live partition layout.
It uses the matching
release payload. It probes for an already running payload and handles reuse
internally. If the current preloader state needs a reset, follow its manual
power-cycle instructions; the tool does not reset the device itself.

For Alcatel, use Qualcomm EDL, USB `05c6:9008`. A Diamond USB console or a black
screen alone does not establish EDL. From the working stock-kernel recovery shell:

```sh
mixos-target status
mixos-target edl
```

The software command requires a running supported kernel and its registered
handler. The r19 mainline capture reports SCM EDL unavailable, and r20 does not
change that path. Use the working stock recovery shell or the independent
hardware EDL route; do not depend on normal Diamond's software EDL action.
The host identifies Sahara or a responding Firehose session and handles the
known Alcatel programmer internally. Its captured read framing is recorded in
the package; no protocol flag is needed.

## 4. Write apps, then Diamond

For J36:

```sh
./flash j36-ultra apps --yes
./flash j36-ultra diamond --yes --reboot
```

For Alcatel:

```sh
./flash alcatel-pixi7 apps --yes
./flash alcatel-pixi7 diamond --yes --reboot
```

Run the commands in order and proceed to the second only after the first
reports success. `--yes` skips typing `FLASH`; all other checks remain. Without
`--yes`, the image confirmation happens before waiting for the device, so typing
does not consume the connection window. Image hashing and immutable temporary
copies are also prepared before connection. The tool identifies the selected
device when it appears. J36 validates its live stock layout before apps writes.
Alcatel compares
both live GPT copies with the capture bound to the release before writing, then
verifies image readback.

**For image writes, use `--reboot` only on the final write in the pair.** It requests normal boot
only after successful readback verification. Without it, the tool leaves the
device in download mode and you power it on manually. Errors and cancellation
do not request a reboot. A successful reboot request does not prove the new OS
has booted. Transient absence before a write session returns to waiting.
A failed write is reported without automatically replaying the write transaction;
manually re-enter download mode and rerun the same command for its checks and
readback/resume handling. There is no public raw-offset, backend, payload, reuse,
erase, patch or debug option.

For an Alcatel rebuild, install its matching boot/apps pair: the boot image pins
the apps UUID, release identity and file manifest. A missing or mismatched apps
image leaves the embedded dashboard and USB console available, and is reported
in `/run/diagnostics/apps.log`.

## Alcatel BusyBox log recovery

Build the separate package using the original capture:

```sh
make alcatel-diagnostic ARCHITECTURE=32
./flash alcatel-pixi7 diagnostic --dry-run
./flash alcatel-pixi7 diagnostic --yes --reboot
```

The diagnostic action selects `build/package/arm/alcatel-pixi7-diagnostic`.
It verifies the recovery role, stock kernel/QCDT provenance, live GPT and image
extent, then writes only BOOT's declared prefix. The final 2 MiB log area is
preserved. It has no apps write and does not select an ARM64 or J36 recovery.
Normal r17 and later Alcatel packages declare the same reserved-tail bound.

After recovery boot, run `mixos-status` at the tablet shell for saved logs;
`mixos-target edl` returns through the existing software EDL path. See
[ALCATEL_EMMC_LOGS.md](ALCATEL_EMMC_LOGS.md) for EDL evidence collection before
recovery flashing and for the limits of persistent diagnostics.

## The remaining options

| Command or option | Purpose |
| --- | --- |
| `flash list [BOARD]` | List matching download interfaces |
| `--device ID` | Select a listed device when supported; macOS J36 requires one connected device and automatic selection |
| `--package DIR` | Use another complete release directory |
| `--dry-run` | Validate and show the local write plan without USB access |
| `--yes` | Skip typing `FLASH`; keep package, board, layout and readback validation |
| `--reboot` | Without an image action, reboot only; with an image action, request normal boot after successful verification |
| `--help` | Show the compact usage reference |

For example:

```sh
./flash alcatel-pixi7 diamond --package /path/to/alcatel-pixi7 --dry-run
```

Both current full board profiles are ARM32. The build selector reserves an
ARM64 output namespace but rejects unsupported ARM64 builds before starting.

## Alcatel first-boot checks

Expected r20 startup is kernel text followed by Diamond once the dashboard
opens the framebuffer and commits a frame. Kernel text alone is not proof
that the dashboard started. USB enumeration is a separate check. If no tablet
USB interface appears, allow about two minutes for the saved checkpoints, use
the known hardware EDL route, and run:

```sh
./flash list alcatel-pixi7
python3 device/alcatel-9006w/collect-boot-evidence.py
```

Attach the single `evidence.zip` whose path is printed. Do this before replacing
BOOT with recovery. If the tablet exposes a USB console, open it without local echo:

```sh
ls /dev/cu.*
python3 -m serial.tools.miniterm /dev/cu.usbmodem14101 115200 --eol LF
```

Use the port assigned on your Mac if it changed. In the tablet shell:

```sh
uname -a
mixos-target status
cat /run/diagnostics/apps.log
cat /run/diagnostics/diamond.log
cat /proc/fb
cat /sys/class/graphics/fb0/dev
ls -l /dev/fb0
cat /proc/bus/input/devices
```

The Alcatel apps filesystem currently contains its compiled dashboard,
`mixos-target`, BusyBox and small utilities. It does not contain the J36 browser,
media and game runtime. r19 confirms mainline boot, display initialization and
apps activation, but r20's dashboard and USB changes need a new hardware test.
Touch, charging and mainline software EDL are not established. See the board
README and `device/alcatel-9006w/TELEPHONY.md` for the implemented
driver and userspace boundaries.
