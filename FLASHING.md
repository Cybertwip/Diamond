# Flash Diamond with one command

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

For the reported r11 Alcatel black-screen/no-USB failure, rebuild from r12 before
the next write. The corrected ARM32 ABI is in the newly compiled kernel; another
write of the old boot image cannot supply it. Reuse the existing capture and
install the new matching apps/boot pair. The user has confirmed hardware EDL
recovery; successful flashing will still need a separate boot/display test.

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

## 3. Connect the device in its download mode

```sh
./flash list
```

For J36, use its existing MediaTek download connection. On macOS, connect one
J36 at a time. The tool checks the live partition layout and uses the matching
release payload. It probes for an already running payload and handles reuse
internally. If the current preloader state needs a reset, it stops and asks for
a manual power cycle instead of resetting the device itself.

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
./flash j36-ultra apps
./flash j36-ultra diamond
```

For Alcatel:

```sh
./flash alcatel-pixi7 apps
./flash alcatel-pixi7 diamond
```

Each command shows its exact device, image, hash and destination and asks for
one confirmation. It copies the confirmed image and loader to private temporary
files so a concurrent build cannot change the bytes during the write. J36
validates its live stock layout. Alcatel compares both live GPT copies with the
capture bound to this release before writing, then verifies image readback.

**Neither command requests a reboot or reset.** Leave the device in download
mode between writes. After both commands finish successfully, disconnect and
manually power it on. If USB disappears or a session stops responding, manually
re-enter download mode and rerun the command. Ctrl+C closes the connection
without requesting a reboot. There is no public `--yes`, raw-offset, backend,
payload, reuse, erase, patch, reboot or debug option.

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
