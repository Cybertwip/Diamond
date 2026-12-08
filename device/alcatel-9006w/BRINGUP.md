# 9006W r5 diagnostic boot notes

This is a stock-kernel diagnostic runtime for establishing usable hardware
observations before the Diamond UI and radio userspace are ported. It is not a
finished Diamond system. Host-side checks do not establish hardware bootability.

## Evidence from the supplied device

The supplied primary/backup GPT copies pass CRC, hash, geometry and agreement
checks. The captured boot partition is 32 MiB, LUN 0, start sector 400480, with
512-byte sectors. The old generated image kept the stock kernel and QCDT exactly.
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

The QCDT declares a 600x1024 HX8279A display and multiple candidate touch nodes.
That does not prove the currently bound touchscreen, its axis ranges, framebuffer
memory format, or display commit behavior. The new shell is intended to collect
that missing live information. Matching source evidence is referenced in
`target-tools/README.md`; the related source checkout is not claimed to reproduce
the supplied stock kernel byte for byte.

## Build and artifacts

For an existing valid capture and BusyBox:

```sh
make alcatel-pixi7 -j16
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
`make alcatel-pixi7` or `make alcatel-rawprogram`.

## Boot test boundary

The stock kernel and DT are preserved, but changing the ramdisk changes the boot
image. The Android header digest is not an OEM authentication signature. The
bootloader's acceptance policy remains unknown. A valid layout and a successful
QDL read do not prove that a modified image will boot.

First establish bootloader acceptance and a recovery path that works without
the replacement Android/diagnostic image running. Where supported, a temporary
RAM boot through the bootloader is preferable for an initial test. Do not assume
this vendor implements `fastboot boot` or that an unsupported property means the
bootloader is unlocked. Do not unlock or erase a device merely to test this image.

The explicit EDL helper works only after the kernel and runtime have started.
It cannot recover an image that the bootloader rejects, a kernel panic before
init, or broken USB enumeration. No persistent flash or hardware boot was
performed when producing these files.

## USB shell, once a controlled boot succeeds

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

Expect a `Diamond 9006W USB diagnostic console (r6)` banner and a
`diamond-9006w#` prompt. This is a root diagnostic shell over the connected USB
cable, with no ADB or network service. The screen may remain black because the
runtime does not draw a user interface. The user's Mac has reported the product
`Diamond 9006W diagnostic` with VID/PID `18d1:0001`, confirming that the custom
startup reached USB configuration. An interactive prompt has not yet been
confirmed; enumeration alone does not establish that a shell is attached.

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

The user's bounded probe on the earlier image opened the port, observed
DSR/CD true, completed a host write of 51 command bytes, and received zero
bytes. These observations establish neither command execution nor an EDL
return path. Stock Android's `adb reboot edl` was the only demonstrated EDL
entry, and this diagnostic runtime has no ADB service. A source rebuild alone
does not update the currently installed boot image.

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

To explicitly request a return to EDL from a running diagnostic shell:

```sh
mixos-target reboot-edl
```

This command checks Linux ARM32, root, and the exact `qcom,msm8916` device-tree
compatible token, then calls `RESTART2` with `edl`. It is not an alias for
BusyBox `reboot edl`. No watchdog or automatic reboot is installed. A successful
USB 9008 enumeration must still be observed with the host QDL tool afterward;
the shell disconnecting alone is not proof of EDL.

## What remains

The stock kernel retains its board and modem transport drivers. The runtime does
not include a Diamond dashboard, working display/touch UI, vendor radio service,
SIM registration, calls, SMS, mobile data, audio policy, or device firmware mount
arrangement. Those require live hardware observations and additional integration.
The boot-only XML changes neither GPT nor modem/NV/calibration/userdata partitions.
