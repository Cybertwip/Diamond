# 9006W diagnostic recovery notes

For the current source-built Diamond UI image, use [DIAMOND_R8.md](DIAMOND_R8.md).
The notes below preserve the r5–r7 diagnostic investigation and the working
USB-shell recovery route. The explicit current target for this older runtime
is `make alcatel-diagnostic`; normal `make alcatel-pixi7` now builds the kernel,
drivers and Diamond UI.

## Historical diagnostic boot and r7 helper notes

This is a stock-kernel diagnostic runtime for establishing usable hardware
observations before the Diamond UI and radio userspace are ported. It is not a
finished Diamond system. The user's r6 transcript now confirms hardware boot,
an interactive USB shell, and execution of the target status helper. The r7 EDL
command and the display, touch, and phone userspace still need hardware validation.

## Evidence from the supplied device

The supplied primary/backup GPT copies pass CRC, hash, geometry and agreement
checks. The captured boot partition is 32 MiB, LUN 0, start sector 400480, with
512-byte sectors. The inspected r5 and r6 images kept the stock kernel and QCDT exactly.
Stock boot SHA-256:

```text
3ef71674442952d1b7ad1725debec3769406c3edfa9662206b02479d297fce90
```

The actual kernel is ARM32 Linux 3.10.49-gae251e7. Its embedded configuration
selects `CONFIG_TCT_8X16_PIXI2_7_TMO=y`. The new builder extracts that configuration
with bounded decompression and records its SHA-256 in the driver report. It
never treats a source-tree defconfig as proof of what an existing kernel contains.

| Observed selection | Consequence for this runtime |
| --- | --- |
| `CONFIG_DEVTMPFS=n` | Init mounts tmpfs on `/dev`, creates core nodes, and runs `mdev`. |
| `CONFIG_VT=n` | A framebuffer text console cannot be assumed. |
| `CONFIG_SERIAL_MSM_HSL=n` | `console=ttyHSL0` in the stock header does not make that console available. |
| `CONFIG_USB_G_ANDROID=y`, `CONFIG_USB_F_ACM=y`, `CONFIG_USB_U_SERIAL=y` | The existing Android gadget provides a supported local USB tty route to test. |
| `CONFIG_MSM_DLOAD_MODE=y`, `CONFIG_POWER_RESET_MSM=y` | The kernel includes the machinery related to an explicit `edl` restart request; the roundtrip remains untested. |
| `CONFIG_SOC_BUS=y`, `CONFIG_PROC_DEVICETREE=n`, `CONFIG_IKCONFIG_PROC=n` | Supports legacy SoC-bus identity; exported device-tree and `/proc/config.gz` files cannot be required. |

The QCDT declares a 600x1024 HX8279A display and multiple candidate touch nodes.
The r6 live command line selects the HX8279A panel, and the input registry now
shows `goodix-ts` bound at `event5`. Framebuffer 0 reports 32 bits per pixel,
600x2048 virtual geometry, and a 2432-byte stride. These observations do not
establish visible geometry, color bitfields, touch axis ranges, successful touch
events, or display commit behavior. The shell provides a route to measure those
remaining properties. Related source evidence is referenced in
`target-tools/README.md`; the related source checkout is not claimed to reproduce
the supplied stock kernel byte for byte.

## Build and artifacts

For an existing valid capture and BusyBox:

```sh
make alcatel-diagnostic -j16
make alcatel-rawprogram
```

Keep `firmware/alcatel-9006w/stock-boot.img`, `capture.json`, and both GPT backups.
There is no need to recapture them for a runtime-only change. `alcatel-prepare`
intentionally preserves existing files. `make alcatel-busybox` is needed only
when the matching static runtime binary is absent.

The make target builds `mixos-target` with `CGO_ENABLED=0`, Linux ARM/ARM64 selected
from the inspected kernel, and ARMv7 for this device. The standalone module has
no external dependencies. Use `GO=/absolute/path/to/go` if Go is not on PATH.
Go 1.23 is the declared minimum; the delivered helper was built with Go 1.25.5.
The USB shell does not depend on the Go helper successfully starting.

The output boot image includes `/init`, a verified static BusyBox,
`/sbin/mixos-usb-console`, and `/sbin/mixos-target`. The rawprogram describes only
the existing boot partition and needs no patch XML. Nothing flashes during
`make alcatel-diagnostic` or `make alcatel-rawprogram`.

## Verified boot and remaining test boundary

The user's r6 log confirms this tablet accepted the modified boot image and ran
the captured ARM32 kernel with the diagnostic ramdisk. That is a result for this
image and device, not a general statement about the bootloader's unlock policy
or its support for `fastboot boot`. The Android header digest remains an integrity
field, not an OEM authentication signature. Changes to later images still need
their own validation and a recovery path that works when the diagnostic runtime
cannot start.

The explicit EDL helper works only after the kernel and runtime have started.
It cannot recover an image that the bootloader rejects, a kernel panic before
init, or broken USB enumeration. Its restart request has not yet been followed
by a confirmed return to USB EDL on this tablet.

## USB shell

The runtime configures only the local ACM tty on
`/sys/class/android_usb/android0`. It sets `f_acm/acm_transports=tty` before the
first enable, uses `functions=acm`, and reads ttyGS0's actual device number from
sysfs when `mdev` cannot create it. The exported vendor/product IDs are preserved
and logged; this is not a claim of a factory pure-ACM identity.

On the Mac, inspect the serial ports:

```sh
ls /dev/cu.usbmodem*
```

Open the new device, substituting its actual name. If `screen` immediately
terminates or reports a PTY error, an existing PySerial installation can open
the serial device without allocating a terminal session:

```sh
screen /dev/cu.usbmodemACTUAL_NAME 115200
```

```sh
python3 -m serial.tools.miniterm --filter direct --eol LF --dtr 1 \
  /dev/cu.usbmodemACTUAL_NAME 115200
```

Expect a `Diamond 9006W USB diagnostic console (r7)` banner and a
`diamond-9006w#` prompt. This is a root diagnostic shell over the connected USB
cable, with no ADB or network service. The screen may remain black because the
runtime does not draw a user interface. The user's Mac has reported the product
`Diamond 9006W diagnostic` with VID/PID `18d1:0001`, confirming that the custom
startup reached USB configuration. The later r6 transcript additionally confirms
the prompt, `uname -a`, and `/sbin/mixos-target status` responses. The USB session
implementation is retained in r7; its banner now advertises `mixos-target edl`.

### Port opens but no prompt or command response

Close the existing serial terminal first so it cannot consume the same input.
Run the host probe, substituting the actual port if USB has re-enumerated:

```sh
python3 device/alcatel-9006w/console-probe.py \
  --port /dev/cu.usbmodem14301 --send-shell-probe
```

The probe uses the same Python/PySerial installation as Miniterm. It displays
serial-port metadata, falls back to native macOS IORegistry ancestry when old
PySerial versions report `n/a`, and captures bounded serial I/O. The explicit
`--send-shell-probe` option sends only a newline, `uname -a`, and a fixed printed
marker. Without that option it transmits no payload. The serial window defaults
to 15 seconds, with a 30-second overall worker watchdog including metadata
lookup. It requires no interactive keypresses and does not modify the boot image.

Returned bytes, open/write/read errors, and the summary identify the next step.
A completed host write does not prove that the tablet executed a command.
Likewise, a matching product descriptor does not prove the shell is ready. Save
the full probe output rather than inferring success from the port name or local
terminal echo. `--list` prints identities without opening a serial port.

The r6 target session keeps a read/write descriptor open while setting software
tty flags and running `setsid -c`. It does not request a target baud change:
the reviewed gserial driver retains its nominal B9600 rate, which made the r5
BusyBox `stty ... 115200` readback fail before reaching the shell. The host
terminal's 115200 setting may stay as shown. Full logs are available from the
shell instead of being transmitted before it starts.

The user's bounded probe on the earlier r5 image opened the port, observed
DSR/CD true, completed a host write of 51 command bytes, and received zero
bytes. The later r6 shell transcript resolves that console failure. Stock
Android's `adb reboot edl` remains the demonstrated software route into EDL;
this diagnostic runtime has no ADB service, and the new helper route is still
untested on hardware. A source rebuild alone does not update the installed
boot image or the helper in an already running ramdisk.

At the tablet's shell:

```sh
mixos-target status
cat /run/diagnostics/boot.log
cat /run/diagnostics/dmesg.log
```

`status` reads only bounded, selected procfs/sysfs files. It does not open
framebuffer/input device nodes, mount partitions, trigger display ioctls, or
restart the device. It reports missing attributes individually. Save this output
for the display/touch integration; it cannot itself establish color bitfields
or touchscreen axis calibration.

In the earlier status helper, the 64-entry directory limit could hide `ttyGS0`
before the tty prefix filter was applied. That inventory message did not mean
the working serial driver was absent. `f_acm/acm_transports` is a write-only
vendor attribute, so a read permission error there is expected. The legacy
gadget's `CONFIGURED` state and actual command responses establish the working
USB connection even when the UDC class reports `not attached`.

## Update the running r6 helper in RAM

The r6 helper cannot use the new legacy identity fallback. A corrected source
file or a newly built boot image also leaves the helper in the already running
ramdisk unchanged. To update the current session, cross-build `mixos-target`
using `target-tools/README.md`, then run this from the Diamond repository root
on the computer:

```sh
python3 device/alcatel-9006w/install-target-helper.py \
  --helper build/package/alcatel-9006w/mixos-target --dry-run
```

Close Miniterm before opening the same serial port for transfer:

```sh
python3 device/alcatel-9006w/install-target-helper.py \
  --port /dev/cu.usbmodem14301 \
  --helper build/package/alcatel-9006w/mixos-target
```

Use the actual port if its name has changed. The installer uses the existing
PySerial environment and the working r6 BusyBox shell. It validates the local
static ARM32 ELF, verifies that `/run` is tmpfs, transfers to an exclusive new
`/run/mixos-helper-<nonce>/mixos-target` path, and verifies the transferred bytes.
Dry-run prints the size, SHA-256, and frame count without opening USB.

The installer prints the exact helper path and a separate command for requesting
EDL. Reopen the serial terminal and use that printed full path. The existing
`/sbin/mixos-target` still names the old helper. Transfer does not reboot or flash
the tablet, and the new RAM copy disappears on restart. A later image rebuilt
from the updated source includes the corrected helper for subsequent boots.

## Explicit return to EDL

On a runtime already built with the r7 helper, request EDL from its shell with:

```sh
mixos-target edl
```

The original `mixos-target reboot-edl` spelling remains accepted. Both commands
check Linux ARM32 and real/effective root identity. They require an exact
`qcom,msm8916` live device-tree token or, when the device tree is not exported,
both decimal SoC ID `206` and the exact `/proc/cpuinfo` Hardware value
`Qualcomm Technologies, Inc MSM8916`. The user has now confirmed both fallback
values on the live tablet: `/sys/devices/soc0/soc_id` returns `206`, and the CPU
Hardware field matches exactly. Readable conflicting DT or SoC evidence is
rejected; there is no force option. See `target-tools/README.md` for the bounded
sysfs sources and the limits of this SoC check. When using the RAM update above,
invoke the installer's printed full path instead of the old command in `/sbin`.

After the checks, the helper calls Linux `sync`, followed by `RESTART2` with
`edl`. No watchdog or automatic reboot is installed. Confirm the resulting EDL
enumeration with the host QDL tool; the shell disconnecting alone is not proof
of EDL. This r7 restart path still needs its first physical roundtrip test.

## What remains

The stock kernel retains its board and modem transport drivers. The runtime does
not include a Diamond dashboard, working display/touch UI, vendor radio service,
SIM registration, calls, SMS, mobile data, audio policy, or device firmware mount
arrangement. Those require live hardware observations and additional integration.
The boot-only XML changes neither GPT nor modem/NV/calibration/userdata partitions.
