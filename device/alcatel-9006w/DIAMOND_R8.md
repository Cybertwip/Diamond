> Historical Linux 3.10 / r8 reference. The normal targets now use the shared
> upstream pipeline. Use [the current numbered guide](../../BUILD_BOTH.md)
> from the repository root; do not reuse these old image hashes or sector counts.

# Diamond on Alcatel 9006W: r8 build and installation

This revision connects a source-built ARM32 MSM8916 kernel and board drivers
to the real Diamond Rust dashboard. The boot ramdisk starts the UI, the USB
shell and the software EDL helper. It uses the measured Pixi2_7_TMO board tree
and boot layout from the user's validated capture.

The supplied image is a built and checked hardware-test candidate. The kernel,
actual framebuffer, touchscreen and EDL roundtrip of r8 have not been exercised
on the physical tablet in this handoff. The previous stock-kernel r6 USB shell
is the confirmed hardware baseline. The first device boot is what determines
whether the new kernel and display/input path work together on the tablet.

## Exact supplied candidate

- Kernel release: `3.10.49-diamond-9006w-r8+`.
- Boot image: **10,631,168 bytes**, **20,764 sectors**.
- Boot SHA-256: `538eb2a8bbd3db47963252bacb08ad0a8645e27c40aee14e54f8d83761f81b03`.
- XML range: LUN 0, sectors **400480 through 421243**, inclusive.
- Validation: full source Make build, 21 driver object/link checks, 188 Python
  tests, four Go package suites, ARM UI execution/previews and 170 independent
  image/package checks passed. Physical r8 boot remains untested.

## 1. Choose the prebuilt image or compile it

### Supplied device bundle

`Diamond_9006W_Diamond_r8.zip` contains `9006w-diamond-r8/`. Extract that folder
under the existing Diamond checkout's `build/package/` directory:

```sh
unzip /path/to/Diamond_9006W_Diamond_r8.zip -d build/package
DIAMOND_PACKAGE=build/package/9006w-diamond-r8
```

The file to install is `$DIAMOND_PACKAGE/boot.img`, using the adjacent
`rawprogram0.xml`. The XML is specific to this user's validated capture:
eMMC LUN 0, 512-byte sectors, boot starting at sector 400480 with 65536 sectors
of capacity. It writes only this image's extent within that boot partition.
Do not use this measured plan for another tablet merely because its model
name or USB VID/PID matches. Use a new capture and build for another unit.

The supplied bundle includes the accepted programmer, EDL helper, RAM helper
installer, resolved kernel config, build/driver/DT reports, binary verification,
font notices, and previews rendered by the actual ARM dashboard under QEMU.
Those previews are not photographs or screenshots of the tablet.

### Compile the new default target

Overlay `Diamond_9006W_Update_r8.zip` onto the existing source tree, or use
`Diamond_Qualcomm_9006W_r8.zip`. Preserve your existing
`firmware/alcatel-9006w/` capture and BusyBox. On your Intel Mac, install
[Multipass](https://canonical.com/multipass/docs/latest/how-to-guides/install-multipass/)
if needed, then:

```sh
make alcatel-pixi7 -j16
DIAMOND_PACKAGE=build/package/alcatel-9006w
```

That single target compiles the kernel/drivers and UI and generates the XML.
It no longer needs `--kernel-source` merely to make the default command work.
On Intel macOS it uses the `diamond-9006w` Ubuntu builder; on x86_64 Linux it
runs locally. The first run obtains pinned source and compiler toolchains.
A failed compile is an error, with no fallback to the stock kernel. The
separate `make alcatel-diagnostic` target keeps the known stock-kernel runtime
available for diagnosis.

See [README.md](README.md) for dependency details and custom source/toolchain
locations. Python 3.12 or newer is recommended for the Linux bootstrap. The
Mac transfer/build/export plan has test coverage; an actual macOS VM build was
not run here. All compiler and image-building stages were run on Linux.

Verify the chosen package:

```sh
(
  cd "$DIAMOND_PACKAGE" || exit 1
  shasum -a 256 -c SHA256SUMS
)
```

Do not replace `boot.img` or reuse XML from r6/r7 after verification. A locally
rebuilt image can have a different hash and sector count; its own generated
XML and report are authoritative.

## 2. Return to EDL from the working shell

On the tablet's `diamond-9006w#` shell, the new helper's command is:

```sh
mixos-target edl
```

It requests Linux `RESTART2("edl")` after checking live MSM8916 identity. The
new source kernel includes the corresponding Qualcomm emergency-download
restart path. The dashboard also provides a separate confirmed EDL action.
Neither path is invoked automatically during startup.

If the running r6 helper does not recognize `edl`, or its old identity check
rejects the missing device-tree exports, install the new helper into RAM
through the already-working USB shell. Exit Miniterm with **Ctrl+]** first,
then run on the Mac:

```sh
python3 device/alcatel-9006w/install-target-helper.py \
  --port /dev/cu.usbmodem14301 \
  --helper "$DIAMOND_PACKAGE/mixos-target"
```

The bundle also includes `install-target-helper.py` if you have not updated the
source tree. This transfer validates the ARM executable, receives short checked
frames, and verifies its full size and SHA-256 before making it executable. It
prints the exact `/run/mixos-helper-.../mixos-target edl` command. It does not
reboot, replace the running ramdisk, or write a partition.

Reopen the tablet shell and run the exact command printed by the installer:

```sh
python3 -m serial.tools.miniterm /dev/cu.usbmodem14301 115200 --eol LF
```

Use the current serial port if macOS renumbered it. Omit `--echo`; the tablet
shell already echoes input. After requesting EDL, the serial port should
disconnect. Confirm the new USB state on the Mac:

```sh
./build/package/tools/qdl list
```

Proceed when the tablet appears as `USB 05c6:9008`. The bus/address can change;
the commands below use `-device auto -wait 0` with exactly one EDL device
connected. The software command requires a running kernel and shell. Keep the
hardware EDL method you already demonstrated available for a source-kernel
failure that occurs before the shell can start.

## 3. Validate the write plan, then install boot.img

Run these commands from the Diamond checkout. Use this project's Go tool at
`./build/package/tools/qdl`; an independently installed upstream qdl may use
different command syntax.

```sh
./build/package/tools/qdl \
  -device auto -wait 0 \
  -programmer device/alcatel-9006w/firehose/prog_firehose.mbn \
  -storage emmc -max-payload 8192 -timeout 15s \
  -rawprogram "$DIAMOND_PACKAGE/rawprogram0.xml" \
  -dry-run
```

The plan must contain exactly one `program` operation for `boot`, LUN 0,
start sector 400480 and the current image's size. It must not contain erase,
patch, GPT, modem, calibration or userdata operations. No `patch0.xml` is
needed because the existing partition table is preserved.

From a **fresh** EDL session, install the verified image:

```sh
./build/package/tools/qdl \
  -device auto -wait 0 \
  -programmer device/alcatel-9006w/firehose/prog_firehose.mbn \
  -storage emmc -max-payload 8192 -timeout 15s \
  -rawprogram "$DIAMOND_PACKAGE/rawprogram0.xml" \
  -debug
```

Type `FLASH QUALCOMM` at the tool's confirmation prompt to execute that plan.
The default successful flash sends the programmer's reset command. If you
have deliberately kept an already-configured Firehose session open, use
`-firehose` instead of `-programmer ...`; do not combine them or assume that
USB enumeration alone means a programmer is resident.

The accepted programmer SHA-256 remains:

```text
9da07dbe925d832a93a9aae02b7a3f1837adce443f8af4833d38d65c606c74c4
```

A successful upload/write/reset log proves transfer progress. It does not
prove that the source kernel booted or that the physical screen is working.

## 4. First boot checks

The intended startup is: source-built Linux initializes the board, `/init`
creates the RAM runtime and device nodes, the USB shell starts independently,
and the Diamond supervisor launches the static dashboard.

On the screen, check the Diamond home carousel, touch navigation and Settings.
Use Settings to test brightness and rotation. Theme and orientation choices
persist across dashboard restarts within this boot, but settings are in RAM
and are lost after a full reboot. The app tiles truthfully show unavailable
runtimes where the corresponding application has not been packaged.

The USB product string remains `Diamond 9006W diagnostic` to preserve the
working console identity; that string does not imply a diagnostic-only image.
The console banner says r8 when the new ramdisk is running. From its shell:

```sh
uname -a
mixos-target status
cat /run/diagnostics/diamond.log
cat /run/mixos-ui-ready
```

The dashboard log records measured fbdev geometry/stride and selected touch
input, or the exact initialization failure. The readiness marker contains
`fbdev-commit-completed` after a framebuffer commit ioctl returns successfully.
The marker is evidence of that call, not proof that pixels were visible.

If the display remains black while the USB shell works, also collect:

```sh
cat /proc/fb
cat /proc/bus/input/devices
cat /run/diagnostics/boot.log
dmesg | tail -n 120
```

The supervisor retries a failed dashboard without restarting the USB console.
For a deliberate diagnostic build without UI, use `make alcatel-diagnostic`;
for a development command-line override, `mixos.ui=off` disables UI startup.
There is no need to change the USB VID/PID to make the EDL flash tool detect
the running Linux serial console: the console and EDL are different modes.

## 5. Returning to the saved stock image

If r8 does not reach a usable screen/shell, enter EDL using the known hardware
method. The existing `stock-boot.img` is preserved and remains the restoration
source. Generate a separate plan beside that backup:

```sh
python3 device/alcatel-9006w/generate-gpt-rawprogram.py \
  --capture firmware/alcatel-9006w/capture.json \
  --image firmware/alcatel-9006w/stock-boot.img \
  --output firmware/alcatel-9006w/restore-stock.xml
```

This validates the backup and capture again and creates only a boot write.
Use that XML with the same qdl dry-run and fresh-EDL flashing sequence above,
substituting `firmware/alcatel-9006w/restore-stock.xml` for the r8 XML. It does
not restore or rewrite modem, GPT, calibration, recovery or userdata partitions.

## What this revision delivers and what remains

| Layer | r8 state |
| --- | --- |
| Kernel and board drivers | Source build with recorded patches and resolved config; compiled object/hash evidence. Physical boot and driver behavior still need a tablet test. |
| Board tree | Regenerated Pixi tree using exact captured missing battery calibration and measured QCDT IDs. Comparison report is included. |
| Diamond desktop | Real shared renderer/assets, Alcatel fbdev/touch backend, navigation/settings/device info and confirmed EDL action; static ARM binary exercised under QEMU. |
| Recovery shell | Independent USB supervisor and packaged `mixos-target edl`; r6 shell is hardware-confirmed, new r8 roundtrip remains untested. |
| Game/browser/media runtimes | Not packaged; their tiles say so. |
| Wi-Fi, audio and telephony services | Kernel interfaces are compiled. Compatible firmware, service integration and hardware validation remain; no working calls/SMS/data claim. |
| Internal storage/settings | RAM runtime; no automatic Android filesystem formatting or mounting. Persistent storage integration remains separate. |

The source archive, compiled receipts and validation report make the actual
build inspectable. See [kernel/README.md](kernel/README.md),
[diamond-ui/README.md](diamond-ui/README.md), [TELEPHONY.md](TELEPHONY.md) and
[../../VALIDATION.md](../../VALIDATION.md) for the implementation evidence.
