# Flash Diamond with one command

For the r16 Alcatel black-screen investigation, the focused four-step rebuild
and installation guide is [ALCATEL_UPDATE.md](ALCATEL_UPDATE.md). It also
documents the optional retained-log read before replacing the failed r15 image.

The normal host tool is `flash`. Both `make j36-ultra` and
`make alcatel-pixi7` build it for the host automatically, including Qualcomm USB
support. Run the `./flash` launcher from this checkout. It builds the native
tool if missing; no `FLASH=` variable or shell array is needed.

## 1. Build the board you are installing

```sh
make j36-ultra -j16
make alcatel-pixi7 -j16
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

For the Alcatel black-screen/no-USB failure confirmed on r15, first use the
read-only `--kernel-log` evidence command in [ALCATEL_UPDATE.md](ALCATEL_UPDATE.md).
Its fixed profile matches the exact uploaded kernel and may recover retained
startup messages. Then the normal r16 source build translates the captured
shallow-idle policy to `cpuidle.off=1`. Reuse the existing capture and install its
new matching apps/boot pair. Physical boot remains to be tested; the policy
correction does not establish the cause of missing USB. J36 needs no new write.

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
screen alone does not establish EDL. From a working supported tablet shell:

```sh
mixos-target status
mixos-target edl
```

The software command requires a running supported kernel and its registered
handler. Keep the independent hardware EDL route for an early boot failure.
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

**Use `--reboot` only on the final write in the pair.** It requests normal boot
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

## The remaining options

| Command or option | Purpose |
| --- | --- |
| `flash list [BOARD]` | List matching download interfaces |
| `--device ID` | Select a listed device when supported; macOS J36 requires one connected device and automatic selection |
| `--package DIR` | Use another complete release directory |
| `--dry-run` | Validate and show the local write plan without USB access |
| `--yes` | Skip typing `FLASH`; keep package, board, layout and readback validation |
| `--reboot` | Request normal boot after successful verification; use on the final image write |
| `--help` | Show the compact usage reference |

For example:

```sh
./flash alcatel-pixi7 diamond --package /path/to/alcatel-pixi7 --dry-run
```

Both current full board profiles are ARM32. The build selector reserves an
ARM64 output namespace but rejects unsupported ARM64 builds before starting.

## Alcatel first-boot checks

Open the current USB console without local echo:

```sh
python3 -m serial.tools.miniterm /dev/cu.usbmodem14301 115200 --eol LF
```

Use the port assigned on your Mac if it changed. In the tablet shell:

```sh
uname -a
mixos-target status
cat /run/diagnostics/apps.log
cat /run/diagnostics/diamond.log
cat /proc/fb
cat /proc/bus/input/devices
```

The Alcatel apps filesystem currently contains its compiled dashboard,
`mixos-target`, BusyBox and small utilities. It does not contain the J36 browser,
media and game runtime. The mainline port still requires physical validation of
boot, display, touch, charging and software EDL; host tests cannot establish
those results. See the board README and `TELEPHONY.md` for the implemented
driver and userspace boundaries.
